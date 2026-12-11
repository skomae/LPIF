"""Textual terminal UI: game on the left, the AI's thinking in the middle, shared state on the right."""

from __future__ import annotations

import os

# Rich and Textual pick 8-colour, 256-colour or 24-bit from the environment, and inside a multiplexer
# that does not forward COLORTERM (zellij does not) they settle on palette indices. A warm near-black
# then arrives as "index 16", which is whatever that terminal draws for black — grey on most themes,
# and the whole app reads grey instead of the black it asks for. The palette below is literal hex, so
# ask for 24-bit and let it arrive as written. An explicit TEXTUAL_COLOR_SYSTEM, NO_COLOR or a dumb
# terminal is respected.
if not (os.environ.get("TEXTUAL_COLOR_SYSTEM") or os.environ.get("NO_COLOR")
        or os.environ.get("TERM", "") in {"", "dumb"}):
    os.environ["TEXTUAL_COLOR_SYSTEM"] = "truecolor"

from rich.console import Group
from rich.markup import escape
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.css.query import NoMatches
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Footer, Header, Input, RichLog, Static

from .session import (AgentAction, AgentText, AgentThinking, Finished, GameText, Info, ModeChanged, MoveLimit,
                      Session, StateChanged, TurnStarted, UsageUpdate)
from .state import NOTEBOOK_MAX

HELP = """\
[b]Typing[/b]
  text            advice for the AI (in manual mode: a game command)
  > open door     type a command into the game yourself (any mode)
  :goal TEXT      give the AI a new goal
  :mode auto|step|manual|pause
  :notes TEXT     replace the AI's notes
  :more [N]       another N moves after the move limit (default: the same budget again)
  :quit           stop and exit
[b]Step mode[/b] (the AI proposes, you decide)
  Enter / y       run the proposed move
  e COMMAND       run your edited command instead
  n [why]         reject it (the AI sees why)
[b]Keys[/b]  F2 auto · F3 step · F4 manual · F5 pause/resume · F1 help · Ctrl+Q quit"""

LEVEL_STYLE = {"info": "#a9c4cf", "warn": "#e2b45c", "error": "#d97878", "good": "#8fb87a"}

# Inline Rich styles, so they agree with the CSS palette instead of dragging in terminal cyan.
ACCENT = "#d9a05b"
DIM = "#9a8f7d"
ROOM = "#e6c079"


class IFAgentApp(App):
    # A black field with a warm, dark chrome and one amber accent, written as literals: the theme
    # variables ($boost/$panel/$text-muted) resolved to a grey-violet that left the game text and the
    # dim thinking text fighting each other, and the status bar reading as purple. The backgrounds are
    # true black rather than a warm near-black — the near-black was close enough to the terminal's own
    # grey to be read as grey, which is the one thing a late-night reading surface must not be.
    CSS = """
    Screen { background: #000000; color: #e9e0cf; }
    Header { background: #0f0d0b; color: #d9a05b; }
    Footer { background: #0f0d0b; color: #8f8474; }
    Footer > .footer--key { background: #17130f; color: #d9a05b; }
    Footer > .footer--description { color: #8f8474; }

    /* Scrollbars are styled on the scrolling widget, not on Screen — left on the theme they
       stayed terminal-blue and read as a bright seam between the panes. */
    #game, #thinking, #state, VerticalScroll, #panes {
        scrollbar-background: #000000;
        scrollbar-color: #4a3f33;
        scrollbar-color-hover: #d9a05b;
        scrollbar-color-active: #d9a05b;
        background: #000000;
    }

    #panes { height: 1fr; }
    #game-col { width: 2fr; min-width: 0; }
    #think-col { width: 1.2fr; min-width: 0; }
    #state-col { width: 1fr; min-width: 0; }

    .pane-title { height: 1; background: #0f0d0b; color: #d9a05b; padding: 0 1; text-style: bold; }
    #game { border: none; padding: 0 1; background: #000000; color: #e9e0cf; }
    #thinking { padding: 0 1; color: #a89a86; height: 1fr; }
    #live { padding: 0 1; color: #c3b5a0; height: auto; max-height: 10; }
    #state { padding: 0 1; color: #ded4c2; }

    #status { height: 1; background: #0f0d0b; color: #cfc2ac; padding: 0 1; }
    #status.pending { background: #3a2c1a; color: #f4dca6; text-style: bold; }
    #input { dock: bottom; background: #000000; color: #e9e0cf; border: none; }
    #input:focus { border: none; }

    /* A phone terminal cannot hold three columns: they used to overflow their gutters, because
       each pane carried a min-width that added up to more than the screen. Stack instead. */
    Screen.narrow #panes { layout: vertical; }
    Screen.narrow #game-col { width: 100%; height: 1fr; }
    Screen.narrow #think-col { width: 100%; height: 5; }
    Screen.narrow #state-col { width: 100%; height: 1fr; }
    Screen.narrow .pane-title { background: #17130f; }
    """
    BINDINGS = [
        Binding("f1", "help", "Help"),
        Binding("f2", "mode('auto')", "Auto"),
        Binding("f3", "mode('step')", "Step"),
        Binding("f4", "mode('manual')", "Manual"),
        Binding("f5", "toggle_pause", "Pause"),
        Binding("ctrl+l", "clear_thinking", "Clear thoughts"),
        Binding("ctrl+q", "quit", "Quit", priority=True),
    ]

    def __init__(self, session: Session):
        super().__init__()
        self.session = session
        self._mode_before_pause = "auto"
        self._live = ""          # the thinking paragraph still being streamed
        session.subscribe(self.on_session_event)

    # ------------------------------------------------------------------ layout
    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Horizontal(id="panes"):
            with Vertical(id="game-col"):
                yield Static("GAME", classes="pane-title")
                yield RichLog(id="game", wrap=True, markup=True, auto_scroll=True, min_width=0)
            with Vertical(id="think-col"):
                yield Static("AI THINKING", classes="pane-title")
                yield RichLog(id="thinking", wrap=True, auto_scroll=True, min_width=0)
                yield Static(id="live")
            with Vertical(id="state-col"):
                yield Static("STATE (the AI sees this too)", classes="pane-title")
                with VerticalScroll():
                    yield Static(id="state")
        yield Static(id="status")
        yield Input(id="input", placeholder="Advice for the AI, '> command' for the game, :help")
        yield Footer()

    def on_mount(self) -> None:
        cfg = self.session.provider.cfg
        self.title = f"ifagent · {self.session.game_name}"
        self.sub_title = f"{cfg.name} ({cfg.server}:{cfg.model}) · saves: {self.session.saves.mode}"
        self._apply_width(self.size.width)
        self.query_one("#input", Input).focus()
        self._refresh_state()
        self._refresh_status()
        self.run_worker(self.session.run(), exclusive=True, name="session")

    def on_resize(self, event) -> None:
        self._apply_width(event.size.width)

    NARROW_WIDTH = 92

    def _apply_width(self, width: int) -> None:
        """One column on a phone, three above it. The panes used to keep their minimum widths and
        push characters over the gutters instead of shrinking."""
        try:
            self.screen.set_class(width < self.NARROW_WIDTH, "narrow")
        except Exception:      # during shutdown the screen may already be gone
            pass

    # ------------------------------------------------------------------ session events
    def on_session_event(self, ev) -> None:
        try:
            self._handle_event(ev)
        except NoMatches:   # the app is shutting down; widgets are gone
            pass

    def _handle_event(self, ev) -> None:
        game = self.query_one("#game", RichLog)
        think = self.query_one("#thinking", RichLog)
        if isinstance(ev, AgentThinking | AgentText):
            self._stream_thought(ev.text, think)
            return
        self._flush_thought(think)
        if isinstance(ev, TurnStarted):
            think.write(Text(f"── turn {ev.turn} ──", style="dim"))
        elif isinstance(ev, GameText):
            if ev.command:
                who = "" if ev.by == "agent" else f" [{DIM}]({ev.by})[/]"
                game.write(Text.from_markup(f"[bold {ACCENT}]> {escape(ev.command)}[/]{who}"))
            game.write(Text(ev.text))
            game.write("")
        elif isinstance(ev, AgentAction):
            a = ev.action
            what = a.command if a.kind == "command" else f"{a.kind.upper()} {a.slot}"
            think.write(Text.assemble(("▶ ", f"bold {ACCENT}"), (what, f"bold {ACCENT}"),
                                      (f"   {a.intent}" if a.intent else "", "italic")))
            think.write("")
            if ev.pending:
                self.notify(f"Proposed: {what}. Enter = run · e CMD = edit · n WHY = reject", timeout=4)
        elif isinstance(ev, Info):
            style = LEVEL_STYLE.get(ev.level, ACCENT)
            game.write(Text.from_markup(f"[{style}]• {escape(ev.text)}[/]"))
        elif isinstance(ev, Finished):
            s = ev.summary
            game.write(Text.from_markup(
                f"\n[bold]Finished: {escape(ev.reason)}[/] · score {s['score']}"
                f"{'/' + str(s['max_score']) if s.get('max_score') else ''} · rooms {s['rooms']} · "
                f"moves {s['agent_moves']} · restores {s.get('restores', 0)} · ${s['cost_usd']:.4f}"
                + (f"\n[{DIM}]Log: {escape(s['log_dir'])}[/]" if s.get("log_dir") else "")
                + f"\n[{DIM}]Ctrl+Q to quit.[/]"))
        elif isinstance(ev, MoveLimit):
            game.write(Text.from_markup(
                f"\n[bold {LEVEL_STYLE['warn']}]Move limit ({ev.limit}) reached.[/] "
                f"[{DIM}]Nothing is lost — same game, same map, same notes. Type [/]"
                f"[bold {ACCENT}]:more[/][{DIM}] to let it play another {ev.step} moves, "
                f"or [/][bold {ACCENT}]:quit[/][{DIM}] to stop here.[/]"))
        elif isinstance(ev, ModeChanged):
            self.query_one("#input", Input).placeholder = (
                "Game command (manual mode) · :mode auto to hand back" if ev.mode == "manual"
                else "Advice for the AI, '> command' for the game, :help")
        if isinstance(ev, (StateChanged, GameText, Info)):
            self._refresh_state()
        self._refresh_status()

    def _stream_thought(self, piece: str, think: RichLog) -> None:
        self._live += piece
        if "\n" in self._live:
            done, self._live = self._live.rsplit("\n", 1)
            for line in done.split("\n"):
                think.write(Text(line))
        self.query_one("#live", Static).update(Text(self._live))

    def _flush_thought(self, think: RichLog) -> None:
        if self._live:
            think.write(Text(self._live))
            self._live = ""
            self.query_one("#live", Static).update("")

    def _refresh_state(self) -> None:
        s = self.session.state
        score = "?" if s.score is None else str(s.score)
        if s.max_score:
            score += f"/{s.max_score}"
        head = Text.from_markup(
            f"[b]Goal[/b] {escape(s.goal)}\n"
            f"[b]Subgoal[/b] {escape(s.subgoal or '—')}\n\n"
            f"[b]Room[/b] [{ROOM}]{escape(s.room or '?')}[/]\n"
            f"[b]Score[/b] {score}   [b]Moves[/b] {s.moves}   [b]Deaths[/b] {s.deaths}   [b]Restores[/b] {s.restores}\n")
        inv = Text.from_markup("[b]Inventory[/b]\n" + (
            "\n".join(f"  • {escape(i)}" for i in s.inventory) if s.inventory
            else ("  (empty)" if s.inventory_from_game else "  (unknown until the AI checks)")) + "\n")
        book = Text.from_markup(
            f"[b]Notebook[/b] ({len(s.notebook)}/{NOTEBOOK_MAX})\n"
            + ("\n".join(f"  {n}. {escape(i)}" for n, i in enumerate(s.notebook, 1)) if s.notebook
               else "  (empty)") + "\n")
        here = Text.from_markup("[b]Here[/b] " + escape(", ".join(s.objects_here)) + "\n") if s.objects_here else Text("")
        rooms = s.automap.render(s.room) or "  (nothing yet)"
        mp = Text.from_markup(f"\n[b]Map[/b] ({len(s.automap.rooms)} rooms)\n") + Text(rooms + "\n")
        notes = Text.from_markup("\n[b]AI notes[/b]\n") + Text((s.notes.strip() or "(empty)") + "\n")
        saves = Text.from_markup("\n[b]Saves[/b]\n") + Text(self.session.saves.describe().removeprefix("SAVES: "))
        self.query_one("#state", Static).update(Group(head, inv, book, here, mp, notes, saves))

    def _refresh_status(self) -> None:
        st = self.session.provider.stats
        mode = self.session.mode.upper()
        pending = self.session.awaiting_approval
        more = self.session.waiting_for_moves
        bits = [f"[b]{mode}[/b]", f"moves {self.session.agent_moves}/{self.session.cfg.max_moves}",
                f"calls {st.calls}", f"tokens {st.tokens_in:,}→{st.tokens_out:,}"]
        if st.cache_read:
            bits.append(f"cached {st.cache_read:,}")
        bits.append(f"${st.cost:.3f}" if st.cost else (f"{st.tokens_per_second:.1f} tok/s" if st.seconds else "$0"))
        if st.protocol:
            bits.append(f"format {st.protocol}")
        if pending:
            bits.append("[b]waiting for you: Enter = run · e CMD = edit · n WHY = reject[/b]")
        elif more:
            bits.append(f"[b]move limit — :more for another {self.session.move_step}, :quit to stop[/b]")
        status = self.query_one("#status", Static)
        status.update(" · ".join(bits))
        status.set_class(pending or more, "pending")

    # ------------------------------------------------------------------ input
    def on_input_submitted(self, event: Input.Submitted) -> None:
        text = event.value.strip()
        event.input.value = ""
        s = self.session
        if s.awaiting_approval:
            low = text.lower()
            if text == "" or low in ("y", "yes", "ok"):
                s.approve()
                return
            if low.startswith("e ") or low.startswith(":edit "):
                s.approve(text.split(" ", 1)[1].strip())
                return
            if low in ("n", "no") or low.startswith(("n ", "no ")):
                s.reject(text.split(" ", 1)[1].strip() if " " in text else "")
                return
        if not text:
            return
        if text.startswith(">"):
            s.player_command(text[1:].strip())
        elif text.startswith(":"):
            self._colon_command(text[1:])
        elif s.mode == "manual":
            s.player_command(text)
        else:
            s.say(text)

    def _colon_command(self, line: str) -> None:
        cmd, _, arg = line.strip().partition(" ")
        cmd, arg = cmd.lower(), arg.strip()
        s = self.session
        if cmd == "goal" and arg:
            s.set_goal(arg)
        elif cmd == "mode" and arg in ("auto", "step", "manual", "pause"):
            self.action_mode(arg)
        elif cmd == "say" and arg:
            # In manual mode a bare line is a game command, so advice needs a way in.
            s.say(arg)
        elif cmd == "notes":
            s.state.notes = arg
            s.say(f"I replaced your notes with: {arg}" if arg else "I cleared your notes.")
            self._refresh_state()
        elif cmd == "more":
            if s.finished is not None:
                self.notify("The run has finished — :more applies while it is waiting at the move limit.",
                            severity="warning")
            else:
                step = int(arg) if arg.isdigit() else s.move_step
                granted = s.extend_moves(step)
                self.notify(f"Another {step} moves — budget now {granted}.", timeout=4)
        elif cmd in ("quit", "q", "exit"):
            self.action_quit()
        elif cmd == "help":
            self.action_help()
        else:
            self.notify(f"Unknown command :{cmd}. Type :help.", severity="warning")

    # ------------------------------------------------------------------ actions
    def action_mode(self, mode: str) -> None:
        self.session.set_mode(mode)
        self.notify(f"Mode: {mode}")

    def action_toggle_pause(self) -> None:
        if self.session.mode == "pause":
            self.action_mode(self._mode_before_pause)
        else:
            self._mode_before_pause = self.session.mode
            self.action_mode("pause")

    def action_clear_thinking(self) -> None:
        self.query_one("#thinking", RichLog).clear()

    def action_help(self) -> None:
        self.query_one("#game", RichLog).write(Text.from_markup(HELP))

    async def action_quit(self) -> None:
        self.session.stop("quit")
        await self.session.provider.aclose()
        self.exit()
