"""Pick an interpreter backend for a story file."""

from __future__ import annotations

import shutil
from pathlib import Path

from .base import Facts, GameBackend, TurnResult
from .subprocess_backend import PRESETS as DUMB_PRESETS, SubprocessBackend
from .remglk_backend import PRESETS as REMGLK_PRESETS, RemGlkBackend

ZCODE = {".z1", ".z2", ".z3", ".z4", ".z5", ".z6", ".z7", ".z8", ".zblorb", ".zlb", ".dat"}
GLULX = {".ulx", ".gblorb", ".glb", ".blb"}

__all__ = ["Facts", "GameBackend", "TurnResult", "open_game", "BACKENDS"]

BACKENDS = ("auto", "jericho", "dumb", "remglk")


def _have_jericho() -> bool:
    try:
        import jericho  # noqa: F401
        return True
    except Exception:
        return False


def open_game(story: str, backend: str = "auto", interpreter: str | None = None, seed: int = 0) -> GameBackend:
    """Open a story file.

    backend: auto | jericho | dumb | remglk
    interpreter: for dumb/remglk, a command line with {story} and {seed}, or a preset name
                 (dumb: dfrotz, glulxe-cheapglk, frob; remglk: glulxe-remglk, bocfel-remglk).
    """
    path = Path(story)
    if not path.is_file():
        raise FileNotFoundError(f"No story file at {story}")
    ext = path.suffix.lower()

    if backend == "auto":
        if ext in ZCODE and _have_jericho():
            backend = "jericho"
        elif ext in GLULX:
            backend = "remglk"
        else:
            backend = "dumb"

    if backend == "jericho":
        from .jericho_backend import JerichoBackend
        return JerichoBackend(str(path), seed=seed)
    if backend == "remglk":
        cmd = REMGLK_PRESETS.get(interpreter or "glulxe-remglk", interpreter)
        cmd = _resolve_binary(cmd)
        return RemGlkBackend(str(path), command=cmd, seed=seed)
    if backend == "dumb":
        default = "dfrotz" if ext in ZCODE else "glulxe-cheapglk" if ext in GLULX else "dfrotz"
        cmd = DUMB_PRESETS.get(interpreter or default, interpreter)
        cmd = _resolve_binary(cmd)
        return SubprocessBackend(str(path), command=cmd, seed=seed)
    raise ValueError(f"Unknown backend {backend!r}; choose one of {', '.join(BACKENDS)}")


def _resolve_binary(cmd: str) -> str:
    """Make sure the interpreter exists; Debian puts them in /usr/games, which is often not on PATH."""
    exe, _, rest = cmd.partition(" ")
    found = shutil.which(exe) or shutil.which(exe, path="/usr/games:/usr/local/games")
    if found is None:
        raise RuntimeError(f"Interpreter {exe!r} not found (needed for: {cmd})")
    return f"{found} {rest}".strip()
