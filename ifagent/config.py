"""Model presets: load models.toml files and turn a --model string into a ModelConfig."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PACKAGE_MODELS = Path(__file__).with_name("models.toml")
USER_MODELS = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "ifagent" / "models.toml"

SERVER_TYPES = {"claude", "ollama", "openai", "script"}


@dataclass
class ModelConfig:
    """Everything a provider needs to talk to one model."""

    name: str                      # what the user typed / preset name, used in logs and bench tables
    server_type: str               # claude | ollama | openai
    server: str                    # server preset name
    model: str                     # model id sent to the server
    base_url: str | None = None
    api_key_env: str | None = None
    protocol: str = "auto"         # auto | tools | json | text
    memory: str = "window"         # window | full
    context: int = 16384
    effort: str | None = None
    think: bool | None = None
    temperature: float | None = None
    seed: int | None = None
    max_output: int = 16000
    timeout: float = 600.0
    price_in: float = 0.0
    price_out: float = 0.0
    price_cache_read: float = 0.0
    price_cache_write: float = 0.0
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def api_key(self) -> str | None:
        return os.environ.get(self.api_key_env) if self.api_key_env else None

    def cost(self, tokens_in: int, tokens_out: int, cache_read: int = 0, cache_write: int = 0) -> float:
        return (
            tokens_in * self.price_in
            + tokens_out * self.price_out
            + cache_read * self.price_cache_read
            + cache_write * self.price_cache_write
        ) / 1_000_000


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_presets(extra_files: list[Path] | None = None) -> dict:
    """Package defaults, then ~/.config/ifagent/models.toml, then ./models.toml, then extra files."""
    data: dict = {}
    for path in [PACKAGE_MODELS, USER_MODELS, Path.cwd() / "models.toml", *(extra_files or [])]:
        if path.is_file():
            with path.open("rb") as f:
                data = _merge(data, tomllib.load(f))
    data.setdefault("servers", {})
    data.setdefault("models", {})
    return data


_MODEL_FIELDS = {
    "protocol", "memory", "context", "effort", "think", "temperature", "seed", "max_output",
    "timeout", "price_in", "price_out", "price_cache_read", "price_cache_write",
}


def resolve_model(spec: str | None, presets: dict | None = None, **overrides: Any) -> ModelConfig:
    """Turn "sonnet", "ollama:qwen3:14b" or "claude:claude-opus-5-5" into a ModelConfig.

    Keyword overrides (from the command line) win over preset values; None values are ignored.
    """
    presets = presets or load_presets()
    spec = spec or presets.get("default", "sonnet")
    servers: dict = presets["servers"]
    models: dict = presets["models"]

    settings: dict[str, Any]
    if spec in models:
        settings = dict(models[spec])
        server_name = settings.pop("server")
        model_id = settings.pop("model")
    elif ":" in spec and spec.split(":", 1)[0] in servers:
        server_name, model_id = spec.split(":", 1)
        # A preset for this exact server/model pair still applies (e.g. prices, protocol).
        settings = {}
        for preset in models.values():
            if preset.get("server") == server_name and preset.get("model") == model_id:
                settings = {k: v for k, v in preset.items() if k not in ("server", "model")}
                break
    else:
        known = ", ".join(sorted(models)) or "none"
        raise ValueError(
            f"Unknown model {spec!r}. Use a preset ({known}) or SERVER:MODEL "
            f"with SERVER one of: {', '.join(sorted(servers))}"
        )

    if server_name not in servers:
        raise ValueError(f"Model {spec!r} refers to unknown server {server_name!r}")
    server = dict(servers[server_name])
    server_type = server.pop("type", "openai")
    if server_type not in SERVER_TYPES:
        raise ValueError(f"Server {server_name!r} has unknown type {server_type!r}")

    cfg = ModelConfig(
        name=spec,
        server_type=server_type,
        server=server_name,
        model=model_id,
        base_url=server.pop("base_url", None),
        api_key_env=server.pop("api_key_env", None),
        memory="full" if server_type == "claude" else "window",
        context=1_000_000 if server_type == "claude" else 16384,
    )
    # Server-level defaults (e.g. context for all Ollama models), then model settings, then overrides.
    for source in (server, settings, overrides):
        for k, v in source.items():
            if v is None:
                continue
            if k in _MODEL_FIELDS:
                setattr(cfg, k, v)
            else:
                cfg.extra[k] = v
    if cfg.protocol not in ("auto", "tools", "json", "text"):
        raise ValueError(f"protocol must be auto, tools, json or text (got {cfg.protocol!r})")
    if cfg.memory not in ("window", "full"):
        raise ValueError(f"memory must be window or full (got {cfg.memory!r})")
    return cfg
