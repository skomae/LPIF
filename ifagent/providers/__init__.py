"""Create a provider for a ModelConfig."""

from __future__ import annotations

from ..config import ModelConfig
from .base import Acted, Event, Failed, Notice, Provider, Text, Thinking, Usage
from .protocol import Action

__all__ = ["make_provider", "Provider", "Action", "Acted", "Event", "Failed", "Notice", "Text", "Thinking", "Usage"]


def make_provider(cfg: ModelConfig) -> Provider:
    if cfg.server_type == "claude":
        from .claude import ClaudeProvider
        return ClaudeProvider(cfg)
    if cfg.server_type == "ollama":
        from .ollama import OllamaProvider
        return OllamaProvider(cfg)
    if cfg.server_type == "openai":
        from .openai_compat import OpenAICompatProvider
        return OpenAICompatProvider(cfg)
    if cfg.server_type == "script":
        from pathlib import Path

        from .scripted import ScriptedProvider
        lines = Path(cfg.model).read_text().splitlines()
        return ScriptedProvider(cfg, [l.strip() for l in lines if l.strip() and not l.startswith("#")])
    raise ValueError(f"Unknown server type {cfg.server_type!r}")
