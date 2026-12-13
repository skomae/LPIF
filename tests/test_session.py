import asyncio
import json as _json
from pathlib import Path

import pytest

from ifagent.backends import TurnResult, open_game
from ifagent.config import resolve_model
from ifagent.providers import Acted, Failed, Provider
from ifagent.providers.scripted import ScriptedProvider
from ifagent.session import AgentAction, Finished, Info, MoveLimit, Session, SessionConfig

from .conftest import WALKTHROUGH

pytest.importorskip("jericho")


async def _wait_for(cond, timeout=3.0):
    """Poll a session-level condition; the loop under test only advances at await points."""
    end = asyncio.get_running_loop().time() + timeout
    while not cond():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError(f"timed out waiting for {cond!r}")
        await asyncio.sleep(0.01)


def make(testgame, commands, tmp_path, **cfg):
    backend = open_game(testgame, "jericho")
    provider = ScriptedProvider(resolve_model("sonnet"), commands)
    session = Session(backend, provider, SessionConfig(log_dir=str(tmp_path), **cfg), "testgame")
    events = []
    session.subscribe(events.append)
    return session, provider, events


async def test_scripted_walkthrough_wins(testgame, tmp_path):
    session, provider, events = make(testgame, WALKTHROUGH, tmp_path)
    fin = await session.run()
    assert fin.reason == "won"
    assert fin.summary["score"] == 3 and fin.summary["won"]
    assert fin.summary["rooms"] == 4 or fin.summary["rooms"] == 3
    # the agent saw the game output and the state every turn
    assert "GAME OUTPUT" in provider.observations[0] and "STATE:" in provider.observations[0]
    assert "> take leaflet" in provider.observations[2]
    assert (tmp_path / fin.summary["log_dir"].split("/")[-1] / "transcript.jsonl").exists()


async def test_earned_saves_and_restore_after_death(testgame, tmp_path):
    cmds = ["n", "SAVE shed", "SAVE again", "e", "jump", "RESTORE shed", "take key"]
    session, provider, events = make(testgame, cmds, tmp_path, max_moves=5)
    fin = await session.run()
    obs = "\n".join(provider.observations)
    assert "Saved to slot 'shed'" in obs
    assert "no save tokens" in obs            # the second save had no token left
    assert "Restored slot 'shed'" in obs
    assert fin.summary["deaths"] == 1
    assert session.state.score == 1            # took the key after restoring
    assert session.state.restores == 1 and fin.summary["restores"] == 1


async def test_restore_puts_the_inventory_back_as_it_was_at_the_save(testgame, tmp_path):
    # Take something, check what we hold, save, put it down, then go back: the STATE must
    # not still claim the post-save (empty) inventory, which made the agent act on a stale list.
    cmds = ["open mailbox", "take leaflet", "inventory", "SAVE a", "drop leaflet", "RESTORE a", "look"]
    session, provider, _ = make(testgame, cmds, tmp_path, max_moves=7)
    await session.run()
    assert session.state.inventory == ["a leaflet"]
    assert "RESTORES: 1" in session.state.render()


async def test_blocked_meta_commands(testgame, tmp_path):
    session, provider, _ = make(testgame, ["undo", "save", "look"], tmp_path, max_moves=1)
    await session.run()
    joined = "\n".join(provider.observations)
    assert "'UNDO' is handled outside the game" in joined
    assert "'SAVE' is handled outside the game" in joined


async def test_step_mode_approve_edit_reject_and_player_input(testgame, tmp_path):
    session, provider, events = make(testgame, ["open mailbox", "jump", "n", "look"], tmp_path, mode="step", max_moves=10)

    async def driver():
        async def wait_pending():
            while not session.awaiting_approval:
                await asyncio.sleep(0.01)
        await wait_pending()
        session.approve()                       # open mailbox
        await wait_pending()
        session.reject("no jumping please")     # jump
        await wait_pending()
        session.say("the key is in the shed")
        session.approve("north")                # n -> edited to north
        await wait_pending()
        session.set_mode("manual")              # leaving step mode approves 'look'
        session.player_command("take leaflet")
        await asyncio.sleep(0.2)
        session.stop()

    fin, _ = await asyncio.gather(session.run(), driver())
    joined = "\n".join(provider.observations)
    assert "did not let you do 'jump'" in joined and "no jumping please" in joined
    assert "changed your command 'n' to 'north'" in joined
    assert "Player says: the key is in the shed" in joined
    assert session.state.room == "Tool Shed"
    assert "take leaflet" in session.state.commands
    assert fin.reason == "stopped by player"


async def test_goal_change_reaches_agent(testgame, tmp_path):
    session, provider, _ = make(testgame, ["look", "look"], tmp_path, max_moves=2)
    session.set_goal("Find the idol")
    await session.run()
    assert provider.system_notes == ["The player has set a new goal: Find the idol"]
    assert "GOAL: Find the idol" in provider.observations[0]


async def test_a_save_taken_after_the_game_ends_is_refused(testgame, tmp_path):
    # A live session saved the death screen itself to a slot called "restart", then restored into
    # it eleven times: every command came back "Please give one of the answers above."
    cmds = ["n", "e", "jump", "SAVE dead", "look"]
    session, provider, _ = make(testgame, cmds, tmp_path, max_moves=5)
    await session.run()
    obs = "\n".join(provider.observations)
    assert session.state.game_over
    assert "Could not save" in obs and "death screen" in obs
    with pytest.raises(KeyError):
        session.saves.get("dead")


async def test_restoring_a_slot_taken_at_the_end_says_it_is_a_dead_end(testgame, tmp_path):
    session, provider, _ = make(testgame, ["n", "e", "jump"], tmp_path, max_moves=3, save_mode="unlimited")
    await session.run()
    assert session.state.game_over, "the fixture death has to end the game for this test to mean anything"

    # Forge what an older build could produce: a slot saved while the game was over.
    snap = session.backend.save_state()
    session.saves.save("deadend", (snap, session.state.snapshot()), session.state.room, None, session.state.moves)
    assert session.saves.get("deadend").snapshot[1]["game_over"] is True

    await session._restore("deadend")
    text = session._pending_text[-1]
    assert "cannot play from here" in text and "RESTART" in text
    assert session.state.game_over, "the app must not believe it is playing again"


async def test_repeating_guesses_at_a_prompt_raises_a_warning(testgame, tmp_path):
    # The loop guard keyed on room+command+text never fired, because every guess is a new command.
    session, _, _ = make(testgame, [], tmp_path)
    for guess in ("no", "yes", "1", "options"):
        session._check_loops(guess, "Please give one of the answers above.")
    assert any("same answer whatever you type" in w for w in session._warnings), session._warnings
    # Only once: the agent does not need the same complaint on every turn.
    before = len(session._warnings)
    session._check_loops("exit", "Please give one of the answers above.")
    assert len(session._warnings) == before


async def test_an_unknown_verb_is_explained_rather_than_called_a_broken_game(testgame, tmp_path):
    # "That's not a verb I recognise" is this game's dialect, not a fault. Without being told, a
    # model reads a run of refusals as a broken interpreter and starts typing RESTART.
    session, provider, _ = make(testgame, ["florb the key", "look"], tmp_path, max_moves=2)
    await session.run()
    said = provider.observations[1]
    assert "The game did not accept 'florb the key'" in said
    assert "not in this game's vocabulary" not in said, \
        "the app cannot know which part of the command the game disliked"
    assert "HELP" in said and "Rephrase" in said
    assert "rejected commands in a row" not in said, "one refusal is not a pattern yet"


async def test_two_refusals_in_a_row_point_at_the_games_own_help(testgame, tmp_path):
    session, provider, _ = make(testgame, ["florb", "xyzzy", "look"], tmp_path, max_moves=3)
    await session.run()
    obs = provider.observations
    assert "2 commands refused in a row" in obs[2], "the second refusal has to escalate"
    assert session._unknown_streak == 0, "a command it understood breaks the streak"


async def test_a_notebook_too_long_is_reported_back(testgame, tmp_path):
    session, _, _ = make(testgame, [], tmp_path)
    kept, dropped = session.state.set_notebook([f"note {i}" for i in range(10)])
    assert len(kept) == 8 and len(dropped) == 2


async def test_restarting_clears_the_flag_however_the_restart_happened(testgame, tmp_path):
    # The live i-0 run: the model died, typed RESTART, the game started over — and every observation
    # after that still said "GAME OVER", because the agent's restart path never cleared the flag and
    # the flag is sticky. The model then restarted again and again, ruining the game it had.
    session, provider, _ = make(testgame, ["n", "e", "jump", "RESTART", "look"], tmp_path, max_moves=5)
    await session.run()
    obs = provider.observations
    assert "GAME OVER" in obs[3], "the death has to be recognised in the first place"
    assert "GAME OVER" not in obs[4], "a restart must clear it, or the app claims a dead game for ever"
    assert session.state.game_over is False
    assert session.state.room == "Garden", "and the new game is actually running"


async def test_the_player_restart_clears_the_same_flag(testgame, tmp_path):
    session, provider, _ = make(testgame, ["n", "e", "jump"], tmp_path, max_moves=3)
    await session.run()
    assert session.state.game_over
    await session._run_player_command("restart")
    await asyncio.sleep(0.2)
    assert session.state.game_over is False
    assert session.state.room, "the new game is running"


async def test_the_model_can_add_and_drop_items_without_resending_the_page(testgame, tmp_path):
    import json as _json

    from ifagent.providers.base import Provider
    from ifagent.session import Session as S

    class P(Provider):
        def __init__(self, cfg, replies):
            super().__init__(cfg)
            self.replies = list(replies)
            self.observations = []

        async def step(self, observation, system_note=None, digest=None, turn=None):
            from ifagent.providers import Acted, Failed, Thinking
            from ifagent.providers.protocol import action_from_json
            self.observations.append(observation)
            if not self.replies:
                yield Failed("done", fatal=True)
                return
            yield Thinking("…\n")
            action, _ = action_from_json(self.replies.pop(0))
            yield Acted(action)

    backend = open_game(testgame, "jericho")
    replies = [
        _json.dumps({"thought": "remember", "action": "command", "command": "look", "intent": "x",
                     "notebookAdd": ["brass key in the shed", "well kills you"]}),
        _json.dumps({"thought": "one more", "action": "command", "command": "look", "intent": "x",
                     "notebookAdd": ["shed is north"]}),
        _json.dumps({"thought": "solved", "action": "command", "command": "look", "intent": "x",
                     "notebookDrop": ["2"]}),
        _json.dumps({"thought": "no such line", "action": "command", "command": "look", "intent": "x",
                     "notebookDrop": ["elephant"]}),
    ]
    provider = P(resolve_model("sonnet"), replies)
    session = S(backend, provider, SessionConfig(log_dir=str(tmp_path), max_moves=4, cooldown=0), "testgame")
    session.subscribe(lambda e: None)
    await session.run()

    assert session.state.notebook == ["brass key in the shed", "shed is north"], \
        "adds append and the drop removed only item 2"
    assert any("Nothing in the notebook matched" in w for w in session._warnings), session._warnings


async def test_a_restore_and_a_restart_leave_the_notebook_alone(testgame, tmp_path):
    session, provider, _ = make(testgame, ["look", "n", "SAVE a", "take key", "RESTORE a", "RESTART"],
                                tmp_path, max_moves=6, save_mode="unlimited")
    session.state.set_notebook(["brass key in the shed"])
    await session.run()
    assert "brass key in the shed" in session.state.notebook, "a restore must not unlearn the notes"
    assert session.state.restores == 1


async def test_the_player_can_name_a_save_and_the_agent_sees_the_name(testgame, tmp_path):
    session, provider, _ = make(testgame, ["look"], tmp_path, max_moves=1, save_mode="unlimited")
    await session.run()
    await session._run_player_command('save a "before the well"')
    assert session.saves.slots["a"].label == "before the well"
    assert '"before the well"' in session.saves.describe(), "the slot list the agent reads carries it"
    assert '"before the well"' in "".join(session._pending_text), "and so does the save message"



async def test_an_ending_is_recorded_and_collecting_does_not_stop_the_run(testgame, tmp_path):
    session, provider, _ = make(testgame, ["n", "e", "jump", "look"], tmp_path, max_moves=4,
                                collect_endings=True, stop_when_won=False)
    await session.run()
    assert session.state.endings, "the death is an ending, and it is remembered"
    died = session.state.endings[-1]
    assert not died.won and died.line
    said = "\n".join(provider.observations)
    assert "looking for *other* endings" in said, "in hunting mode the model is told to try again"
    assert "ENDINGS SEEN" in provider.observations[-1]


def test_a_win_ends_the_run_unless_we_are_hunting_endings(testgame, tmp_path):
    session, _, _ = make(testgame, [], tmp_path)
    session.state.won = True
    assert session._limit_reached() is not None, "the default still stops at the first win"
    session.cfg.stop_when_won = False
    assert session._limit_reached() is None, "hunting endings keeps the run alive"


class _ModalBackend:
    """Wraps the fixture backend so HELP opens a menu, exactly as an Inform game does."""

    def __init__(self, inner):
        self.inner = inner
        self.name = inner.name
        self.opened = False

    def __getattr__(self, item):
        return getattr(self.inner, item)

    def send(self, cmd):
        if cmd.strip().lower() == "help":
            self.opened = True
            return TurnResult(text=("N = next subjectP = previous  RETURN = read subject  "
                                    "Q = resume gameInformation is available on the following subjects:"))
        if cmd.strip().lower() == "q" and self.opened:
            result = self.inner.send("look")
            return TurnResult(text="Tool Shed\nDusty shelves line the walls.", room=result.room,
                              moves=result.moves, score=result.score)
        return self.inner.send(cmd)


async def test_help_opens_a_menu_and_the_session_closes_it(testgame, tmp_path):
    backend = _ModalBackend(open_game(testgame, "jericho"))
    provider = ScriptedProvider(resolve_model("sonnet"), ["help", "look"])
    session = Session(backend, provider, SessionConfig(log_dir=str(tmp_path), max_moves=2, cooldown=0), "testgame")
    session.subscribe(lambda e: None)
    await session.run()
    said = "\n".join(provider.observations)
    assert "interpreter's help screen" in said, "the model is told what it was looking at"
    assert "Dusty shelves" in provider.observations[1], "and the game resumed, so the turn was not wasted"
    assert "Do not use HELP" in said


async def test_a_refusal_names_the_closest_thing_the_game_knows(testgame, tmp_path):
    session, provider, _ = make(testgame, [], tmp_path)
    session.state.objects_here = ["fountabowl", "(missingCave)", "pig"]
    session.state.object_aliases = {"fountabowl": "fountain bowl"}
    session._check_vocabulary("take bowl", "That's not a verb I recognise.")
    hint = session._warnings[-1]
    assert "'fountain bowl'" in hint, "quote the game's own words, not the table's spelling"
    assert "fountabowl" not in hint


async def test_the_move_limit_waits_for_another_budget_instead_of_ending(testgame, tmp_path):
    # Two live runs (i-0 and Advent) played 400 good moves and were thrown away mid-puzzle with
    # "move limit (400)". With extend_moves on the session parks at the limit instead, and one
    # grant of :more buys another budget of the same size, in the same game, with the same memory.
    session, provider, events = make(testgame, ["look", "look", "look", "look", "look"],
                                     tmp_path, max_moves=2, extend_moves=True)

    async def driver():
        await _wait_for(lambda: session.waiting_for_moves)
        assert session.cfg.max_moves == 2 and session.finished is None, "it waits, it does not finish"
        session.extend_moves()                       # the size of the budget it started with
        await _wait_for(lambda: session.agent_moves >= 3)
        session.stop("enough")

    fin, _ = await asyncio.gather(session.run(), driver())
    assert fin.reason == "enough"
    assert session.cfg.max_moves == 4 and fin.summary["max_moves"] == 4
    assert fin.summary["agent_moves"] >= 3, "the run played past the old limit"
    notice = [e for e in events if isinstance(e, MoveLimit)]
    assert notice and notice[0].limit == 2 and notice[0].step == 2
    assert any(getattr(e, "text", "").startswith("Move limit raised to 4") for e in events)


async def test_without_extend_moves_the_limit_still_ends_the_run(testgame, tmp_path):
    # Headless and bench runs have nobody to ask, and their move budgets have to stay comparable.
    session, _, events = make(testgame, ["look", "look", "look"], tmp_path, max_moves=2)
    fin = await session.run()
    assert fin.reason == "move limit (2)"
    assert not any(isinstance(e, MoveLimit) for e in events)


async def test_a_player_command_is_not_stuck_behind_the_move_limit(testgame, tmp_path):
    # The player typing '> inventory' at the limit prompt must reach the game: the limit stops the
    # agent spending moves, not the person at the keyboard.
    session, _, _ = make(testgame, ["look"], tmp_path, max_moves=1, extend_moves=True)

    async def driver():
        await _wait_for(lambda: session.waiting_for_moves)
        session.player_command("inventory")
        await _wait_for(lambda: session.player_moves >= 1)
        session.stop("enough")

    fin, _ = await asyncio.gather(session.run(), driver())
    assert fin.reason == "enough"
    assert "inventory" in session.state.commands
    assert session.agent_moves == 1, "the player's turn must not spend the agent's budget"


def test_extend_moves_defaults_to_the_starting_budget(testgame, tmp_path):
    session, _, _ = make(testgame, [], tmp_path, max_moves=400)
    assert session.move_step == 400
    assert session.extend_moves() == 800
    assert session.extend_moves(100) == 900


# ----------------------------------------------------------------- servers that are out of room

GUARD = ("omlx error 400: oMLX prefill memory guard rejected this prompt: Prefill would require "
         "~85.36 GB peak (current 85.22 GB + KV+SDPA 145.54 MB) but the prefill limit is 84.38 GB "
         "(dynamic ceiling 91.71 GB - safety margin 7.34 GB). Close other apps to free RAM (macOS "
         "and other apps leave oMLX 91.71 GB of the 120.00 GB static cap), raise memory_guard_tier, "
         "or reduce context length.")


class _BusyServer(Provider):
    """A server that refuses with a memory guard a few times, then plays the script normally."""

    def __init__(self, cfg, refusals: int, commands: list[str]):
        super().__init__(cfg)
        self.refusals = refusals
        self.commands = list(commands)
        self.observations: list[str] = []

    async def step(self, observation, system_note=None, digest=None, turn=None):
        from ifagent.providers.protocol import action_from_json
        from ifagent.providers.errors import short_reason

        self.observations.append(observation)
        if self.refusals:
            self.refusals -= 1
            yield Failed(GUARD, kind="server_resource", short=short_reason("omlx", 400, GUARD))
            return
        action, _ = action_from_json(_json.dumps({"thought": "ok", "action": "command",
                                                  "command": self.commands.pop(0), "intent": "go"}))
        yield Acted(action)


def _busy(testgame, tmp_path, refusals, commands, **cfg):
    backend = open_game(testgame, "jericho")
    provider = _BusyServer(resolve_model("sonnet"), refusals, commands)
    session = Session(backend, provider, SessionConfig(log_dir=str(tmp_path), **cfg), "testgame")
    events = []
    session.subscribe(events.append)
    return session, provider, events


async def test_a_memory_guard_is_waited_out_and_never_reaches_the_model(testgame, tmp_path, monkeypatch):
    monkeypatch.setattr("ifagent.session.SERVER_BACKOFF", (0.0, 0.0, 0.0))
    session, provider, events = _busy(testgame, tmp_path, refusals=2, commands=["look"], max_moves=1)
    fin = await session.run()
    assert fin.reason == "move limit (1)", "the run survives two rejections and plays the move"
    assert len(set(provider.observations)) == 1, "the same observation goes back, not a garbled one"
    assert not any("memory guard" in obs or "GB" in obs for obs in provider.observations), \
        "the server's RAM report is not the model's business"
    warned = [e.text for e in events if isinstance(e, Info) and "retrying in" in e.text]
    assert len(warned) == 2 and "memory guard" in warned[0] and "omlx 400" in warned[0]
    assert session._consecutive_failures == 0, "a busy server is not a strike against the model"
    assert not any("memory guard" in t or "GB" in t for t in session._pending_text), \
        "nothing about the server is queued for the next observation"


async def test_a_server_that_never_recovers_stops_with_a_short_classified_reason(testgame, tmp_path, monkeypatch):
    monkeypatch.setattr("ifagent.session.SERVER_BACKOFF", (0.0, 0.0, 0.0))
    session, provider, events = _busy(testgame, tmp_path, refusals=9, commands=["look"], server_retries=3)
    fin = await session.run()
    assert fin.reason == "error: omlx 400 memory guard (server RAM pressure)", fin.reason
    assert len(fin.reason) < 60 and "Prefill would require" not in fin.reason
    assert fin.summary["finish"] == fin.reason
    assert len(provider.observations) == 3, "server_retries is the cap, first attempt included"
    assert session.agent_moves == 0 and session.state.moves == 0, "no turn of the game was spent"
    assert len(set(provider.observations)) == 1
    # The paragraph is kept where it is useful: the transcript, for whoever debugs the run.
    transcript = (tmp_path / Path(fin.summary["log_dir"]).name / "transcript.jsonl").read_text()
    assert "Prefill would require" in transcript
    assert any(isinstance(e, Info) and "stopped after 3 attempt" in e.text for e in events)


def test_server_retries_defaults_to_four():
    assert SessionConfig().server_retries == 4


async def test_ten_identical_turns_tell_the_agent_to_stop_doing_that(testgame, tmp_path):
    # The guard has to reach the model, not just the log: the observation it reads next is where the
    # instruction has to be. Ten turns of the same command and the same answer is the point where a
    # suggestion is no longer enough.
    session, provider, events = make(testgame, ["look"] * 12, tmp_path, max_moves=12)
    await session.run()
    said = "\n".join(provider.observations)
    assert "Stop typing 'look'" in said, "the model must be told, not just the player"
    assert "wasted turn" in said
    warned = [e for e in events if isinstance(e, Info) and "same answer" in getattr(e, "text", "")]
    assert warned, "the log has to show the guard firing"


# ----------------------------------------------------------------- what the model is re-told
async def test_the_state_is_complete_on_every_turn_and_aged_out_turns_become_digest_lines(testgame, tmp_path):
    session, provider, events = make(testgame, ["open mailbox", "take leaflet", "n", "take key"], tmp_path)
    await session.run()
    for obs in provider.observations:
        assert "STATE:" in obs and "MAP (" in obs and "YOUR NOTES:" in obs, "STATE is never trimmed"
    offered = provider.digests[-1]         # every earlier turn, and never the one being asked for
    assert [turn for turn, _ in offered] == list(range(1, len(provider.observations))), offered
    assert "T2 take leaflet" in offered[1][1] and "T3 n" in offered[2][1]


async def test_the_digest_survives_a_save_and_a_restore(testgame, tmp_path):
    session, provider, events = make(testgame, ["n", "SAVE shed", "e", "RESTORE shed"], tmp_path)
    await session.run()
    lines = [text for _, text in session.state.digest_lines()]
    assert len(lines) >= 3, lines
    assert any("RESTORE shed" in line for line in lines), lines
