"""Provider interface: give it an observation, it streams thinking and returns one Action."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import AsyncIterator, Union

from ..config import ModelConfig
from .protocol import Action


# --------------------------------------------------------------------------- events

@dataclass
class Thinking:
    text: str            # a streamed piece of reasoning


@dataclass
class Text:
    text: str            # a streamed piece of visible reply text (not thinking)


@dataclass
class Usage:
    tokens_in: int = 0
    tokens_out: int = 0
    cache_read: int = 0
    cache_write: int = 0
    seconds: float = 0.0
    cost: float = 0.0


@dataclass
class Notice:
    text: str            # something worth showing: protocol downgrade, retry, fallback model used


@dataclass
class Acted:
    action: Action


@dataclass
class Failed:
    reason: str          # gave up on this step (refusal, repeated protocol failures, server error)
    fatal: bool = False  # True: stop the run (bad API key, model missing, server down)


Event = Union[Thinking, Text, Usage, Notice, Acted, Failed]


@dataclass
class ProviderStats:
    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cache_read: int = 0
    cache_write: int = 0
    seconds: float = 0.0
    cost: float = 0.0
    protocol_failures: int = 0
    protocol: str = ""
    notices: list[str] = field(default_factory=list)

    def add(self, u: Usage) -> None:
        self.tokens_in += u.tokens_in
        self.tokens_out += u.tokens_out
        self.cache_read += u.cache_read
        self.cache_write += u.cache_write
        self.seconds += u.seconds
        self.cost += u.cost

    @property
    def tokens_per_second(self) -> float:
        return self.tokens_out / self.seconds if self.seconds else 0.0


class Provider(ABC):
    """One conversation with one model. Stateful: it keeps the model-native message history."""

    def __init__(self, cfg: ModelConfig):
        self.cfg = cfg
        self.stats = ProviderStats(protocol=cfg.protocol)
        self.system = ""
        self.saves_enabled = True

    def start(self, system: str, saves_enabled: bool = True) -> None:
        self.system = system
        self.saves_enabled = saves_enabled

    @abstractmethod
    def step(self, observation: str, system_note: str | None = None) -> AsyncIterator[Event]:
        """Send the observation (game output + state + player messages); stream events.

        The stream ends with exactly one Acted or Failed. system_note is an operator-level
        message (goal change) that providers may send in a privileged channel.
        """

    async def aclose(self) -> None:
        pass

    @property
    def label(self) -> str:
        return f"{self.cfg.name} ({self.cfg.server}:{self.cfg.model})" if self.cfg.name != f"{self.cfg.server}:{self.cfg.model}" else self.cfg.name
