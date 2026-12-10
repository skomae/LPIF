"""Plain terminal output for --headless runs and benchmarks."""

from __future__ import annotations

from rich.console import Console
from rich.markup import escape

from .session import (AgentAction, AgentText, AgentThinking, Finished, GameText, Info, ModeChanged,
                      StateChanged, TurnStarted, UsageUpdate)

LEVEL_STYLE = {"info": "cyan", "warn": "yellow", "error": "bold red", "good": "green"}


class HeadlessPrinter:
    def __init__(self, console: Console | None = None, show_thinking: bool = True, quiet: bool = False):
        self.c = console or Console(highlight=False)
        self.show_thinking = show_thinking
        self.quiet = quiet
        self._streaming = False

    def _end_stream(self) -> None:
        if self._streaming:
            self.c.print()
            self._streaming = False

    def __call__(self, ev) -> None:
        if self.quiet and not isinstance(ev, Finished):
            return
        if isinstance(ev, AgentThinking | AgentText):
            if self.show_thinking:
                style = "dim italic" if isinstance(ev, AgentThinking) else "dim"
                self.c.print(f"[{style}]{escape(ev.text)}[/]", end="")
                self._streaming = True
            return
        self._end_stream()
        if isinstance(ev, TurnStarted):
            if self.show_thinking:
                self.c.print(f"[dim]── turn {ev.turn} ──[/]")
        elif isinstance(ev, GameText):
            if ev.command:
                who = "" if ev.by == "agent" else f" [dim]({ev.by})[/]"
                self.c.print(f"[bold yellow]> {escape(ev.command)}[/]{who}")
            self.c.print(escape(ev.text))
            self.c.print()
        elif isinstance(ev, AgentAction):
            a = ev.action
            if a.kind != "command":
                self.c.print(f"[magenta]{a.kind.upper()} {escape(a.slot)}[/]  [dim]{escape(a.intent)}[/]")
            elif a.intent:
                self.c.print(f"[dim]→ {escape(a.intent)}[/]")
        elif isinstance(ev, Info):
            self.c.print(f"[{LEVEL_STYLE.get(ev.level, 'cyan')}]• {escape(ev.text)}[/]")
        elif isinstance(ev, Finished):
            s = ev.summary
            score = f"{s['score']}" + (f"/{s['max_score']}" if s.get("max_score") else "")
            self.c.print(f"\n[bold]Finished: {escape(ev.reason)}[/]  score {score}, rooms {s['rooms']}, "
                         f"moves {s['agent_moves']}, deaths {s['deaths']}, restores {s.get('restores', 0)}, "
                         f"model calls {s['model_calls']}, "
                         f"tokens {s['tokens_in']}→{s['tokens_out']}, ${s['cost_usd']:.4f}")
            if s.get("log_dir"):
                self.c.print(f"[dim]Log: {s['log_dir']}[/]")
        elif isinstance(ev, (StateChanged, UsageUpdate, ModeChanged)):
            pass
