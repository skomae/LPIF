"""The orchestrator: runs the turn loop between a game backend and a model provider.

The UI (TUI or headless printer) subscribes to events and calls the control methods
(say, set_goal, player_command, set_mode, approve, reject, stop).
"""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import loops, prompts
from .backends import GameBackend, TurnResult
from .backends.base import menu_prompt, modal_screen
from .log import RunLog
from .providers import Acted, Action, Failed, Notice, Provider, Text, Thinking, Usage
from .saves import SaveBank
from . import vocab
from .state import DIGEST_LINES, NOTEBOOK_MAX, GameState, _object_of, looks_invalid

MODES = ("auto", "step", "manual", "pause")
_SAVE_CMD = re.compile(r"^(save|restore)\s+([abc])\b\s*(.*)$", re.I | re.S)

# How long to wait before asking a server that is out of room (memory guard, 429, 503) again.
# The same observation is re-sent, because a failed turn never advanced the game.
SERVER_BACKOFF = (5.0, 15.0, 45.0)


def parse_slot_command(cmd: str) -> tuple[str, str, str] | None:
    """`save a "before the well"` / `save a before the well` / `restore b` -> (verb, slot, label).

    The label is optional and is only ever for the human (and the model) reading the slot list; it
    is stripped of quotes because people type them and models like to emit them.
    """
    m = _SAVE_CMD.match(cmd.strip())
    if not m:
        return None
    verb, slot, label = m.group(1).lower(), m.group(2).lower(), m.group(3).strip()
    label = label.strip("\"'`\u2018\u2019\u201c\u201d").strip()
    return verb, slot, label[:60]


BLOCKED = {"save", "restore", "undo", "oops", "quit", "q", "script", "unscript", "transcript", "noscript"}


# --------------------------------------------------------------------------- events

@dataclass
class GameText:
    text: str
    command: str | None = None
    by: str = "agent"              # agent | player | system


@dataclass
class AgentThinking:
    text: str                       # streamed piece


@dataclass
class AgentText:
    text: str                       # streamed piece of visible reply text


@dataclass
class TurnStarted:
    turn: int


@dataclass
class AgentAction:
    action: Action
    pending: bool = False           # waiting for the player's approval (step mode)


@dataclass
class StateChanged:
    state: GameState


@dataclass
class Info:
    text: str
    level: str = "info"             # info | warn | error | good


@dataclass
class UsageUpdate:
    stats: Any


@dataclass
class ModeChanged:
    mode: str


@dataclass
class Finished:
    reason: str
    summary: dict


@dataclass
class MoveLimit:
    """The budget is spent and the run is waiting, not over: `extend_moves()` buys another."""
    limit: int
    step: int


# --------------------------------------------------------------------------- config

@dataclass
class SessionConfig:
    goal: str = ""
    mode: str = "auto"
    max_moves: int = 400
    extend_moves: bool = False       # at the move limit, wait for another budget instead of stopping
    max_cost: float | None = None
    max_deaths: int = 20
    save_mode: str = "earned"
    delay: float = 0.0               # seconds between moves in auto mode
    cooldown: float = 0.0            # minimum seconds between agent actions, in any mode
    valid_actions: bool = False      # ask Jericho for valid actions each turn (slow, supported games only)
    stall_moves: int = 40            # nudge after this many moves without progress
    server_retries: int = 4          # attempts per turn when the server is out of resources
    log_dir: str | None = "runs"
    stop_when_won: bool = True
    collect_endings: bool = False    # keep restarting after a win and hunt for other endings


@dataclass
class _Decision:
    approve: bool
    command: str | None = None
    note: str = ""


class Session:
    def __init__(self, backend: GameBackend, provider: Provider, cfg: SessionConfig, game_name: str = "game"):
        self.backend = backend
        self.provider = provider
        self.cfg = cfg
        self.game_name = game_name
        self.state = GameState(game=game_name, goal=cfg.goal or prompts.DEFAULT_GOAL)
        # The digest stands in for turns that have aged out of the window; it is capped by lines, so
        # a long game refills context slowly instead of on a curve.
        self.state.digest_cap = max(4, int(provider.cfg.extra.get("digest_lines", DIGEST_LINES)))
        self.saves = SaveBank(mode=cfg.save_mode)
        self.mode = cfg.mode
        self.listeners: list[Callable[[Any], None]] = []
        self.log = RunLog(cfg.log_dir or ".", game_name, provider.cfg.name, enabled=cfg.log_dir is not None)

        self._pending_text: list[str] = []          # game output the agent has not seen yet
        self._player_msgs: list[str] = []
        self._warnings: list[str] = []
        self._system_note: str | None = None
        self._manual: asyncio.Queue[str] = asyncio.Queue()
        self._wake = asyncio.Event()
        self._decision: asyncio.Future[_Decision] | None = None
        self._stop_reason: str | None = None
        self.finished: Finished | None = None
        self.agent_moves = 0
        self.player_moves = 0
        # One grant of more moves buys another budget the size of the one the run started with,
        # so a 400-move session extended twice reads 400 → 800 → 1200 and never drifts.
        self._move_step = max(1, cfg.max_moves)
        self._awaiting_more = False
        self._announced_limit: int | None = None
        self._consecutive_failures = 0
        # The last agent turns, for the repetition guard (loops.py); player turns are not in it.
        self._loop_turns: list[dict] = []
        self._loop_level = 0
        self._loop_room: str | None = None
        self._loop_score: int | None = None
        self._warned_out: set[str] = set()     # notes we have already given, so they are not repeated
        self._unknown_streak = 0
        self._modal_escapes = 0                # help menus / pagers we have had to close
        self._menu: str | None = None          # the end-of-game question, once we have seen it
        self._last_progress_move = 0
        self._last_action_at = 0.0
        self._t0 = time.monotonic()

    # ------------------------------------------------------------------ events
    def emit(self, event: Any) -> None:
        for fn in list(self.listeners):
            fn(event)

    def subscribe(self, fn: Callable[[Any], None]) -> None:
        self.listeners.append(fn)

    # ------------------------------------------------------------------ controls (called by the UI)
    def say(self, text: str) -> None:
        """Advice or an instruction for the agent; it sees it on its next turn."""
        self._player_msgs.append(text.strip())
        self.log.write("player_message", text=text)
        self.emit(Info(f"You → agent: {text}"))
        self._wake.set()

    def set_goal(self, goal: str) -> None:
        self.state.goal = goal.strip()
        self._system_note = f"The player has set a new goal: {self.state.goal}"
        self.log.write("goal", goal=goal)
        self.emit(Info(f"New goal: {goal}", "good"))
        self.emit(StateChanged(self.state))
        self._wake.set()

    def player_command(self, command: str) -> None:
        """A command the player types straight into the game."""
        self._manual.put_nowait(command)
        self._wake.set()

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        self.mode = mode
        self.emit(ModeChanged(mode))
        if mode != "step" and self._decision and not self._decision.done():
            self._decision.set_result(_Decision(True))   # leaving step mode approves the pending move
        self._wake.set()

    def approve(self, command: str | None = None) -> None:
        if self._decision and not self._decision.done():
            self._decision.set_result(_Decision(True, command or None))

    def reject(self, note: str = "") -> None:
        if self._decision and not self._decision.done():
            self._decision.set_result(_Decision(False, note=note))

    @property
    def awaiting_approval(self) -> bool:
        return self._decision is not None and not self._decision.done()

    @property
    def waiting_for_moves(self) -> bool:
        """True while the run sits at its move limit waiting for `extend_moves()`."""
        return self._awaiting_more

    @property
    def move_step(self) -> int:
        """How many moves one grant buys: the size of the budget the run started with."""
        return self._move_step

    def extend_moves(self, moves: int | None = None) -> int:
        """Grant another budget after the move limit. Returns the new limit.

        The session keeps playing the same game, with its map, notes, notebook, saves and
        transcript intact — this is not a restart and not a new run.
        """
        step = max(1, int(moves)) if moves is not None else self._move_step
        self.cfg.max_moves += step
        self.log.write("extend_moves", limit=self.cfg.max_moves, by=step)
        self.emit(Info(f"Move limit raised to {self.cfg.max_moves} — {step} more moves to play.", "good"))
        self._wake.set()
        return self.cfg.max_moves

    def stop(self, reason: str = "stopped by player") -> None:
        self._stop_reason = reason
        if self._decision and not self._decision.done():
            self._decision.set_result(_Decision(False, note="stopping"))
        self._wake.set()

    # ------------------------------------------------------------------ main loop
    async def run(self) -> Finished:
        self.provider.start(prompts.system_prompt(self.game_name, self.state.goal, self.saves.mode,
                                                  hunt_endings=self.cfg.collect_endings),
                            saves_enabled=self.saves.enabled)
        self.log.write_json("meta.json", {
            "game": self.game_name, "model": self.provider.cfg.name, "model_id": self.provider.cfg.model,
            "server": self.provider.cfg.server, "backend": self.backend.name, "config": self.cfg.__dict__,
        })
        self.log.write("system_prompt", text=self.provider.system)
        result = await asyncio.to_thread(self.backend.start)
        await self._after_turn(None, result, by="system")
        self.emit(ModeChanged(self.mode))
        try:
            while self._stop_reason is None:
                while not self._manual.empty():
                    await self._run_player_command(self._manual.get_nowait())
                if self._stop_reason:
                    break
                reason = self._limit_reached()
                if reason:
                    if self.cfg.extend_moves and reason.startswith("move limit"):
                        await self._await_more()
                        continue
                    self._stop_reason = reason
                    break
                if self.mode in ("pause", "manual"):
                    self._wake.clear()
                    await self._wake.wait()
                    continue
                await self._agent_turn()
                if self.mode == "auto" and self.cfg.delay and self._stop_reason is None:
                    self._wake.clear()
                    try:
                        await asyncio.wait_for(self._wake.wait(), self.cfg.delay)
                    except asyncio.TimeoutError:
                        pass
        except Exception as e:  # never take the UI down with us; report it as the finish reason
            self._stop_reason = f"error: {type(e).__name__}: {e}"
            self.log.write("crash", error=repr(e))
        finally:
            fin = Finished(self._stop_reason or "stopped", self.summary())
            self.finished = fin
            self.log.write("finished", reason=fin.reason)
            self.log.write_json("summary.json", fin.summary)
            self.log.close()
            self.emit(fin)
        return fin

    async def _await_more(self) -> None:
        """Spend no more moves until the player grants another budget or stops the run.

        Ending the run at the limit made a 400-move game deliver 400 moves and then throw the
        session away mid-puzzle. With `extend_moves` on, the loop parks here instead: the app says
        what happened and how to go on, and nothing is lost — the interpreter, the map, the notes,
        the notebook, the slots and the transcript all stay live.

        It also wakes for a player's own command (`_manual`), which must not wait behind a limit
        it does not spend, and for advice; neither grants moves, so it parks again without
        repeating the notice.
        """
        limit = self.cfg.max_moves
        if self._announced_limit != limit:
            self._announced_limit = limit
            self.log.write("move_limit", limit=limit, step=self._move_step)
            self.emit(MoveLimit(limit, self._move_step))
        self._awaiting_more = True
        try:
            def still_waiting() -> bool:
                return (self._stop_reason is None and self.agent_moves >= self.cfg.max_moves
                        and self._manual.empty())
            while still_waiting():
                self._wake.clear()
                if not still_waiting():     # it was granted between the check and the clear
                    break
                await self._wake.wait()
        finally:
            self._awaiting_more = False
            self.emit(StateChanged(self.state))

    async def _dismiss_modal(self, result: TurnResult) -> tuple[TurnResult, str | None]:
        """Get out of a help menu or pager, which is not the game and eats every command.

        HELP is offered to the model as a way to learn a dialect, and in an Inform game it opens the
        interpreter's own menu: the command that opened it returns nothing useful and the next ones
        vanish. Pressing the menu's own resume key costs nothing and turns a dead run into one turn
        with a note attached.
        """
        modal = modal_screen(result.text)
        if not modal:
            return result, None
        key, why = modal
        if self._modal_escapes >= 3:
            return result, (f"That is {why} again. Nothing you type will reach the game while it is "
                            f"open, and I have stopped pressing keys at it — treat this as a dead end.")
        try:
            resumed = await asyncio.to_thread(self.backend.send, key)
        except Exception:
            return result, (f"That command opened {why}, which is not the game and swallows what you "
                            f"type. It would not close. Avoid HELP and COMMANDS.")
        self._modal_escapes += 1
        self.log.write("modal", why=why, key=key, resumed=resumed.text, room=resumed.room)
        text = TurnResult(text=f"{result.text.strip()}\n\n[{why} — closed with {key!r}]\n{resumed.text}",
                          status=resumed.status, room=resumed.room or result.room, score=resumed.score,
                          moves=resumed.moves, died=resumed.died, won=resumed.won,
                          game_over=resumed.game_over)
        return text, (f"That command opened {why}, which is not the game: it takes one key and swallows "
                      f"any command typed at it. I pressed {key!r} and the game resumed. Do not use "
                      f"HELP or COMMANDS again — read the game's own replies instead.")

    def _limit_reached(self) -> str | None:
        if self.state.won and self.cfg.stop_when_won:
            return "won"
        if self.agent_moves >= self.cfg.max_moves:
            return f"move limit ({self.cfg.max_moves})"
        if self.cfg.max_cost is not None and self.provider.stats.cost >= self.cfg.max_cost:
            return f"budget reached (${self.provider.stats.cost:.2f})"
        if self.state.deaths >= self.cfg.max_deaths:
            return f"died {self.state.deaths} times"
        return None

    # ------------------------------------------------------------------ agent turn
    def _observation(self) -> str:
        text = "\n\n".join(self._pending_text)
        obs = prompts.observation(text, self.state.render(), self.saves.describe(),
                                  self._player_msgs, self._warnings)
        self._pending_text, self._player_msgs, self._warnings = [], [], []
        return obs

    async def _agent_turn(self) -> None:
        obs = self._observation()
        note, self._system_note = self._system_note, None
        self.state.turns += 1
        self.emit(TurnStarted(self.state.turns))
        self.log.write("observation", turn=self.state.turns, text=obs, system_note=note)
        # A server that is out of its own resources (memory guard, OOM, rate limit, 503) has not
        # judged the model or the game: the same observation goes back after a wait, the turn does
        # not spend one of the three strikes, and the model is never told about the server's RAM.
        attempts = max(1, self.cfg.server_retries)
        action: Action | None = None
        failed: Failed | None = None
        thinking: list[str] = []
        text: list[str] = []
        attempt = 0
        for attempt in range(1, attempts + 1):
            action, failed = None, None
            thinking, text = [], []
            async for ev in self.provider.step(obs, note, digest=self.state.digest_lines(),
                                               turn=self.state.turns):
                if isinstance(ev, Thinking):
                    thinking.append(ev.text)
                    self.emit(AgentThinking(ev.text))
                elif isinstance(ev, Text):
                    text.append(ev.text)
                    self.emit(AgentText(ev.text))
                elif isinstance(ev, Usage):
                    self.emit(UsageUpdate(self.provider.stats))
                elif isinstance(ev, Notice):
                    self.log.write("notice", text=ev.text)
                    self.emit(Info(ev.text, "warn"))
                elif isinstance(ev, Acted):
                    action = ev.action
                elif isinstance(ev, Failed):
                    failed = ev
            self.log.write("agent", turn=self.state.turns, attempt=attempt, thinking="".join(thinking),
                           text="".join(text), action=action.__dict__ if action else None,
                           failed=failed.reason if failed else None)
            # What the request carried besides the observation: how many turns were still raw, and
            # the summary that stood in for the rest. The one record that shows memory at work.
            if getattr(self.provider, "sent_summary", ""):
                self.log.write("memory", turn=self.state.turns, attempt=attempt,
                               raw_turns=self.provider.raw_turns_sent,
                               summary=self.provider.sent_summary)
            if failed is None or failed.kind != "server_resource" or attempt >= attempts:
                break
            short = failed.short or f"{self.provider.cfg.server} error"
            delay = SERVER_BACKOFF[min(attempt - 1, len(SERVER_BACKOFF) - 1)]
            self.log.write("server_retry", attempt=attempt, delay=delay, short=short, reason=failed.reason)
            self.emit(Info(f"{short} — the server is busy, retrying in {delay:g}s "
                           f"(attempt {attempt + 1} of {attempts}).", "warn"))
            await self._server_wait(delay)
            if self._stop_reason is not None:      # the player gave up on the wait
                return

        if failed is not None and failed.kind == "server_resource":
            # Out of attempts: a short, classified finish line. The whole message stays in the
            # transcript (the 'agent' and 'server_failed' records) for whoever debugs it.
            short = failed.short or f"{self.provider.cfg.server} error"
            self.log.write("server_failed", attempts=attempt, short=short, reason=failed.reason)
            self.emit(Info(f"{short} — stopped after {attempt} attempt(s).", "error"))
            self._stop_reason = f"error: {short}"
            return

        if failed or action is None:
            reason = failed.reason if failed else "no action"
            self._consecutive_failures += 1
            self.emit(Info(reason, "error"))
            if (failed and failed.fatal) or self._consecutive_failures >= 3:
                self._stop_reason = f"error: {reason}"
            else:
                self._pending_text.append(f"(Your previous turn could not be used: {reason}. Please continue.)")
            return
        self._consecutive_failures = 0

        if action.notes is not None:
            self.state.notes = action.notes
        if action.notebook is not None:
            kept, dropped = self.state.set_notebook(action.notebook)
            if dropped:
                self._warnings.append(
                    f"Your notebook holds {len(kept)} items; {len(dropped)} more were dropped. "
                    f"It is a list of {NOTEBOOK_MAX} short lines, not a log — keep the ones that "
                    f"still matter and drop what you have used.")
        else:
            # Add and drop without re-sending the page, so a one-item change cannot lose the rest.
            if action.notebook_drop:
                _, unmatched = self.state.notebook_drop(action.notebook_drop)
                if unmatched:
                    self._warnings.append(
                        f"Nothing in the notebook matched {', '.join(map(str, unmatched))} — items "
                        f"are numbered as shown in the NOTEBOOK block, or name a word from the line.")
            if action.notebook_add:
                _, refused = self.state.notebook_add(action.notebook_add)
                if refused:
                    self._warnings.append(
                        f"The notebook is full ({NOTEBOOK_MAX} items), so these were not written: "
                        + "; ".join(refused) + ". Drop one you have finished with, then add.")
        echoes = self.state.notebook_echoes_state()
        if len(echoes) >= 2 and "notebook-echo" not in self._warned_out:
            self._warned_out.add("notebook-echo")
            self._warnings.append(
                "Your notebook is restating what STATE already prints every turn — the map, the room, "
                "the object list. Spend those lines on what STATE cannot say: who someone is, what you "
                "tried and what it did, a place to return to and why.")
        if action.subgoal is not None:
            self.state.subgoal = action.subgoal
        if (action.notes is not None or action.subgoal is not None or action.notebook is not None
                or action.notebook_add or action.notebook_drop):
            self.emit(StateChanged(self.state))

        if self.mode == "step":
            self._decision = asyncio.get_running_loop().create_future()
            self.emit(AgentAction(action, pending=True))
            decision = await self._await_decision()
            self._decision = None
            if self._stop_reason:
                return
            if not decision.approve:
                msg = f"The player did not let you do '{action.describe()}'."
                if decision.note:
                    msg += f" They said: {decision.note}"
                self._pending_text.append(msg)
                self.log.write("rejected", action=action.describe(), note=decision.note)
                self.emit(Info("Move rejected.", "warn"))
                return
            if decision.command and action.kind == "command" and decision.command != action.command:
                self._pending_text.append(f"(The player changed your command '{action.command}' to '{decision.command}'.)")
                action.command = decision.command
        else:
            self.emit(AgentAction(action))
        await self._execute(action)

    async def _await_decision(self) -> _Decision:
        """Wait for approve/reject, running any commands the player types in the meantime."""
        assert self._decision is not None
        while not self._decision.done():
            while not self._manual.empty():
                await self._run_player_command(self._manual.get_nowait())
            self._wake.clear()
            waker = asyncio.ensure_future(self._wake.wait())
            await asyncio.wait({self._decision, waker}, return_when=asyncio.FIRST_COMPLETED)
            waker.cancel()
        return self._decision.result()

    async def _execute(self, action: Action) -> None:
        if action.kind == "save":
            await self._save(action.slot, action.label or "")
            return
        if action.kind == "restore":
            await self._restore(action.slot)
            return
        cmd = action.command.strip()
        parts = cmd.split()
        word = parts[0].lower() if parts else ""
        # "save a 'before the well'" / "restore a" typed as commands mean *our* slots, exactly as in
        # the browser app. The bare verbs stay blocked so the game's own SAVE cannot dodge the tokens.
        slot_cmd = parse_slot_command(cmd)
        if slot_cmd:
            verb, slot, label = slot_cmd
            if verb == "save":
                await self._save(slot, label)
            else:
                await self._restore(slot)
            return
        if word in BLOCKED and not (word == "undo" and self.saves.mode == "unlimited"):
            have = ", ".join(self.saves.slots) or "none yet"
            self._pending_text.append(
                f"> {cmd}\n[ifagent] '{word.upper()}' is handled outside the game here."
                + (f" Use save_game / restore_game, or type 'save <slot>' / 'restore <slot>'."
                   f" Slots: {have}." if self.saves.enabled else " Saving is turned off."))
            self.emit(Info(f"Blocked meta-command: {cmd}", "warn"))
            return
        if word == "restart" and cmd.lower() in ("restart", "restart game"):
            if not self.state.game_over:
                self._pending_text.append(f"> {cmd}\n[ifagent] RESTART is only allowed after the game has ended.")
                return
            await self._cooldown()
            self.agent_moves += 1
            await self._restart_game("agent")
            self._last_action_at = time.monotonic()
            return
        await self._cooldown()
        self.agent_moves += 1
        result = await asyncio.to_thread(self.backend.send, cmd)
        await self._after_turn(cmd, result, by="agent")
        self._last_action_at = time.monotonic()

    async def _restart_game(self, by: str) -> None:
        """Start the game over. The one thing that clears `game_over`.

        `GameState.game_over` is sticky on purpose — a turn that merely fails to re-detect the
        ending must not convince the app the game is playable again. But that means the restart has
        to clear it *explicitly*, and there are two restart paths (the agent types RESTART, or the
        player does). They were written twice and only one of them cleared the flag, so a session
        whose agent restarted kept announcing a finished game for ever, and the model kept
        restarting in response. One helper, called by both.
        """
        result = await asyncio.to_thread(self.backend.start)
        self.state.forget_inventory()          # a restart wipes whatever we thought we carried
        self.state.game_over = False
        self._menu = None                      # the old prompt no longer applies
        self._unknown_streak = 0
        self._modal_escapes = 0                # a new game may open its own menus
        self._recent, self._recent_out = [], []
        await self._after_turn(None, result, by=by, label="RESTART")

    async def _cooldown(self) -> None:
        """A floor on how fast the agent may act, in every mode.

        Distinct from cfg.delay, which only paces auto mode: this also applies to
        approved moves in step mode, so the agent can never run ahead of the
        player's ability to watch or interrupt it.
        """
        secs = float(self.cfg.cooldown or 0)
        if secs <= 0:
            return
        while self._stop_reason is None:
            remaining = secs - (time.monotonic() - self._last_action_at)
            if remaining <= 0:
                return
            await asyncio.sleep(min(0.25, remaining))

    async def _server_wait(self, secs: float) -> None:
        """Wait out a server's resource problem, but not through a player's stop.

        Same shape as _cooldown: sleep in slices so `stop()` and the UI stay responsive during a
        45-second wait.
        """
        end = time.monotonic() + max(0.0, secs)
        while self._stop_reason is None:
            remaining = end - time.monotonic()
            if remaining <= 0:
                return
            await asyncio.sleep(min(0.25, remaining))

    async def _run_player_command(self, cmd: str) -> None:
        cmd = cmd.strip()
        if not cmd:
            return
        self.player_moves += 1
        if cmd.lower() == "restart":
            await self._restart_game("player")
            return
        slot_cmd = parse_slot_command(cmd)
        if slot_cmd:
            verb, slot, label = slot_cmd
            if verb == "save":
                await self._save(slot, label)
            else:
                await self._restore(slot)
            return
        result = await asyncio.to_thread(self.backend.send, cmd)
        await self._after_turn(cmd, result, by="player")

    async def _after_turn(self, cmd: str | None, result: TurnResult, by: str, label: str | None = None) -> None:
        result, modal_note = await self._dismiss_modal(result)
        if modal_note:
            self._warnings.append(modal_note)
        facts = await asyncio.to_thread(self.backend.facts, self.cfg.valid_actions)
        carried = list(self.state.inventory)      # before apply: the digest says what changed hands
        changes = self.state.apply(cmd, result, facts)
        if cmd or label:
            gained = [self.state.display_name(i) for i in self.state.inventory if i not in carried]
            lost = [self.state.display_name(i) for i in carried if i not in self.state.inventory]
            self.state.note_turn(max(1, self.state.turns), cmd or label, self.state.room, changes,
                                 gained, lost, by)
        shown = cmd or label
        self.log.write("game", by=by, command=shown, text=result.text, room=self.state.room,
                       score=self.state.score, moves=self.state.moves)
        self.emit(GameText(result.text, shown, by))
        prefix = ""
        if by == "player" and shown:
            prefix = f"> {shown}   (typed by the player)\n"
        elif shown and by == "agent":
            prefix = f"> {shown}\n"
        self._pending_text.append(prefix + result.text)

        # An ending is one of the things worth remembering: games with several win states are only
        # navigable if the player knows which ones they have already seen.
        if result.won or self.state.game_over:
            ending = self.state.note_ending(result.text, bool(result.won))
            if ending is not None:
                kind = "win" if ending.won else "death"
                self.emit(Info(f"Ending E{ending.n} recorded ({kind}): {ending.line}", "good" if ending.won else "warn"))
                self.log.write("ending", n=ending.n, won=ending.won, line=ending.line)
                if self.cfg.collect_endings:
                    self._warnings.append(
                        f"That was ending E{ending.n} ({kind}), and it is now recorded. This run is "
                        f"looking for *other* endings: RESTART and take a different path — a game "
                        f"that ends one way usually ends several. You have found "
                        f"{len(self.state.endings)} so far.")

        earned = self.saves.on_progress(changes["score_delta"], changes["new_room"])
        if earned:
            self._warnings.append(earned)
            self.emit(Info(earned, "good"))
        if changes["score_delta"] > 0 or changes["new_room"]:
            self._last_progress_move = self.agent_moves
        if changes["score_delta"]:
            self.emit(Info(f"Score {'+' if changes['score_delta'] > 0 else ''}{changes['score_delta']} → {self.state.score}", "good"))
        if changes["won"]:
            self.emit(Info("The game is won!", "good"))
        elif self.state.game_over:
            self.emit(Info("The game has ended (probably a death).", "error"))
            ask = menu_prompt(result.text) or self._menu
            self._menu = ask
            # Warn on *every* turn while the game is over, not only on the turn that ended it.
            # "The game has ended" once, then nothing, is how the agent ends up reading the game's
            # rejection of a guess as a broken game. This is the one fact blocking progress.
            where = f' It is asking: "{ask}"' if ask else ""
            self._warnings.append(
                f"The game has ended.{where} Answer that prompt — RESTART plays again"
                + (", or restore one of your save points with restore_game" if self.saves.enabled else "")
                + ". Nothing else will be accepted until you do.")
        if cmd and by == "agent":
            self._check_loops(cmd, result.text)
            self._check_vocabulary(cmd, result.text)
        self.emit(StateChanged(self.state))

    def _check_vocabulary(self, cmd: str, text: str) -> None:
        """Report that the game refused the command — and stop there.

        This used to say "that word is not in this game's vocabulary", which is a diagnosis the app
        cannot make: the refusal may be about the noun, the grammar, the object not being here, or
        the player not being allowed to do it. A model told the verb is wrong goes hunting for
        synonyms of a word the game knows perfectly well. So quote what the game actually said and
        offer ways to find out more; the model can read the evidence itself.
        """
        if not looks_invalid(text):
            self._unknown_streak = 0
            return                                  # it was understood; the streak is broken
        self._unknown_streak += 1
        said = next((line.strip() for line in (text or "").splitlines() if line.strip()), "")
        quoted = ' It said: "' + said + '"' if said else ""
        hint = (f"The game did not accept '{cmd}'." + quoted +
                " That can be the verb, the thing named, the order they are in, or the situation —"
                " the game's own words are the evidence, so read them. Rephrase, try another word,"
                " or ask what it knows: COMMANDS, VERBS, INFO. (HELP usually opens the "
                "interpreter's own menu rather than the game's — the app closes it for you, but it "
                "tells you nothing about this game.)")
        if self._unknown_streak >= 2:
            hint += (f" That is {self._unknown_streak} commands refused in a row — try COMMANDS, or "
                     f"re-read the room description, rather than guessing another phrasing.")
        # The interpreter's object table is the only list of names the parser will accept. It is not
        # shown to the model — the spellings are mangled — but when what it typed is close to
        # something that is actually here, quoting the real name is evidence, not a diagnosis.
        thing = _object_of(cmd)
        if thing:
            here = [n for n in (self.state.objects_here + self.state.inventory)
                    if vocab.presentable(n)]
            hit = vocab.closest(thing, here, cutoff=0.78)
            if hit and vocab.normalise(hit[0]) != vocab.normalise(thing):
                shown = self.state.display_name(hit[0])
                hint += (f" There is something here close to '{thing}': the game calls it "
                         f"'{shown}'. If that is what you meant, use that name.")
        self._warnings.append(hint)
        self.emit(Info(f"The game did not accept '{cmd}'.", "warn"))

    def _check_loops(self, cmd: str, text: str) -> None:
        """Tell the model when it is repeating itself — and, at ten turns, tell it to stop.

        The detection lives in loops.py (mirrored by web/js/loops.js) because the old key here —
        room + command + the whole answer, hashed — could not see a game that appends a random
        sentence to the same answer, and never noticed A, B, A, B at all.
        """
        # A new room or a point is the game saying something changed; a loop is only a loop while
        # nothing does.
        if self.state.room != self._loop_room or self.state.score != self._loop_score:
            self._loop_turns = []
            self._loop_level = 0
        self._loop_room, self._loop_score = self.state.room, self.state.score
        self._loop_turns = (self._loop_turns + [{"cmd": cmd, "text": text or ""}])[-12:]

        note = loops.repeat_note(self._loop_turns)
        if note:
            self._warnings.append(note["text"])
            if note["level"] > self._loop_level:
                self._loop_level = note["level"]
                said = (f"{note['count']} turns of '{note['cmd']}' with the same answer — the model "
                        "has been told to do something else.") if note["level"] >= 3 else \
                       f"The model is repeating itself: {note['count']} turns of '{note['cmd']}'."
                self.emit(Info(said, "warn" if note["level"] < 3 else "error"))

        # The same *answer* to different commands is a prompt we are not speaking: a death menu, a
        # y/n question, a "press SPACE". Repeating a guess cannot clear it.
        lock = loops.answer_lock_note(self._loop_turns)
        if lock and lock["text"] not in self._warned_out:
            self._warned_out.add(lock["text"])
            ask = menu_prompt(text)
            hint = f' It is asking: "{ask}"' if ask else ""
            self._warnings.append(lock["text"].replace("or type RESTART.", f"or type RESTART.{hint}"))
            self.emit(Info("Stuck on a prompt: repeating guesses will not clear it.", "warn"))


        if self.agent_moves - self._last_progress_move >= self.cfg.stall_moves:
            self._last_progress_move = self.agent_moves
            self._warnings.append(f"No new rooms or points in the last {self.cfg.stall_moves} moves. "
                                  "Review your notes and map, and try unexplored exits or unsolved puzzles.")

    # ------------------------------------------------------------------ saves
    async def _save(self, slot: str, label: str = "") -> None:
        # A save taken at the end-of-game prompt is a photograph of the death screen: restoring it
        # lands you back at the menu with no way out. This one is worth refusing loudly.
        if self.state.game_over:
            why = ("the game has ended — a save now would only remember the death screen. "
                   "Type RESTART to play again.")
            self._pending_text.append(f"[ifagent] Could not save: {why}")
            self.emit(Info(f"Save refused: {why}", "warn"))
            return
        ok, why = self.saves.can_save(slot)
        if not ok:
            self._pending_text.append(f"[ifagent] Could not save: {why}")
            self.emit(Info(f"Save refused: {why}", "warn"))
            return
        snap = await asyncio.to_thread(self.backend.save_state)
        msg = self.saves.save(slot, (snap, self.state.snapshot()), self.state.room, self.state.score,
                              self.state.moves, label)
        self._pending_text.append(f"[ifagent] {msg}")
        self.log.write("save", slot=slot, name=label)
        self.emit(Info(msg, "good"))

    async def _restore(self, slot: str) -> None:
        try:
            saved = self.saves.get(slot)
        except (KeyError, PermissionError) as e:
            self._pending_text.append(f"[ifagent] Could not restore: {e.args[0]}")
            self.emit(Info(f"Restore failed: {e.args[0]}", "warn"))
            return
        snap, st = saved.snapshot
        dead_slot = bool(st.get("game_over"))
        try:
            # Never type into a game that is waiting on an answer: at a death menu a LOOK is an
            # invalid answer, and the complaint it prints ("Please give one of the answers above")
            # reads to the agent like a corrupt game rather than an unanswerable prompt.
            result = await asyncio.to_thread(self.backend.restore_state, snap, not dead_slot)
        except Exception as e:  # a dead interpreter almost always fails here
            why = f"the game could not go back to it ({e})"
            self._pending_text.append(f"[ifagent] Could not restore: {why}")
            self.emit(Info(f"Restore failed: {why}", "warn"))
            return
        self.state.restore_from(st, keep_memory=self.state.turns > 0)
        self.state.restores += 1
        self.saves.restores_made += 1
        self.log.write("restore", slot=slot)
        self.emit(Info(f"Restored slot {slot!r}.", "good"))
        await self._after_turn(None, result, by="system", label=f"RESTORE {slot}")
        self._pending_text[-1] = f"[ifagent] Restored slot {slot!r}.\n" + self._pending_text[-1]
        if dead_slot:
            # _after_turn reads game_over from the turn, and a restored-but-silent turn looks alive.
            self.state.game_over = True
            msg = (f"Slot {slot!r} was saved after the game had ended, so you are back at the "
                   "end-of-game prompt and cannot play from here. Type RESTART to start again.")
            self._warnings.append(msg)
            self._pending_text[-1] += f"\n[ifagent] {msg}"
            self.emit(Info(msg, "warn"))
            self.emit(StateChanged(self.state))

    def _state_snapshot(self) -> dict:
        return self.state.snapshot()

    # ------------------------------------------------------------------ summary
    def summary(self) -> dict:
        s, p = self.state, self.provider.stats
        return {
            "game": self.game_name, "model": self.provider.cfg.name, "model_id": self.provider.cfg.model,
            "server": self.provider.cfg.server, "backend": self.backend.name,
            "finish": self._stop_reason or "stopped", "won": s.won,
            "score": s.score, "max_score": s.max_score, "best_score": s.max_score_seen,
            "rooms": len(s.automap.rooms), "agent_moves": self.agent_moves, "player_moves": self.player_moves,
            "max_moves": self.cfg.max_moves,
            "game_moves": s.moves, "deaths": s.deaths, "invalid_commands": s.invalid_commands,
            "model_calls": p.calls, "protocol": p.protocol, "protocol_failures": p.protocol_failures,
            "tokens_in": p.tokens_in, "tokens_out": p.tokens_out, "cache_read": p.cache_read,
            "cache_write": p.cache_write, "cost_usd": round(p.cost, 4), "model_seconds": round(p.seconds, 1),
            "tokens_per_second": round(p.tokens_per_second, 1), "saves": self.saves.saves_made,
            "restores": self.state.restores, "wall_seconds": round(time.monotonic() - self._t0, 1),
            "log_dir": str(self.log.dir) if self.log.enabled else None,
        }
