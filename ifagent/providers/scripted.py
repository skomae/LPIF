"""A provider that plays from a fixed list of commands. For tests, demos and checking a setup offline."""

from __future__ import annotations

import asyncio
from typing import AsyncIterator

from ..config import ModelConfig
from .base import Acted, Event, Failed, Provider, Thinking, Usage
from .protocol import Action


class ScriptedProvider(Provider):
    def __init__(self, cfg: ModelConfig, commands: list[str], delay: float = 0.0):
        super().__init__(cfg)
        self.commands = list(commands)
        self.delay = delay
        self.observations: list[str] = []
        self.system_notes: list[str] = []
        self.digests: list[list[tuple[int, str]]] = []   # what the session offered as memory

    async def step(self, observation: str, system_note: str | None = None,
                   digest: list[tuple[int, str]] | None = None,
                   turn: int | None = None) -> AsyncIterator[Event]:
        self.observations.append(observation)
        self.digests.append(list(digest or []))
        if system_note:
            self.system_notes.append(system_note)
        if self.delay:
            await asyncio.sleep(self.delay)
        if not self.commands:
            yield Failed("The script has no more commands.", fatal=True)
            return
        cmd = self.commands.pop(0)
        yield Thinking(f"Following the script: {cmd}\n")
        self.stats.calls += 1
        yield Usage()
        if cmd.upper().startswith(("SAVE ", "RESTORE ")):
            kind, slot = cmd.split(None, 1)
            yield Acted(Action(kind.lower(), slot=slot, intent="scripted"))
        else:
            yield Acted(Action("command", command=cmd, intent="scripted"))
