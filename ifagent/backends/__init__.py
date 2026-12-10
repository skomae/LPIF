"""Pick an interpreter backend for a story file."""

from __future__ import annotations

import shutil
from pathlib import Path

from .base import Facts, GameBackend, TurnResult
from .remglk_backend import PRESETS as REMGLK_PRESETS, RemGlkBackend
from .subprocess_backend import PRESETS as DUMB_PRESETS, SubprocessBackend
from ..engines import RUNNERS, best_runner, detect_format, explain, runners_for

ZCODE = {".z1", ".z2", ".z3", ".z4", ".z5", ".z6", ".z7", ".z8", ".zblorb", ".zlb", ".dat"}
GLULX = {".ulx", ".gblorb", ".glb", ".blb"}

__all__ = ["Facts", "GameBackend", "TurnResult", "open_game", "BACKENDS", "ENGINE_FORMATS"]

BACKENDS = ("auto", "jericho", "dumb", "remglk")
ENGINE_FORMATS = ("zcode", "glulx", "tads", "hugo", "alan", "scott", "adrift")


def _have_jericho() -> bool:
    try:
        import jericho  # noqa: F401
        return True
    except Exception:
        return False


def open_game(story: str, backend: str = "auto", interpreter: str | None = None, seed: int = 0) -> GameBackend:
    """Open a story file, picking an engine from its header.

    backend: auto | jericho | dumb | remglk. `auto` sniffs the format and takes the best
             available interpreter (see ifagent.engines); the others force a mechanism.
    interpreter: a command line with {story} and {seed}, or a preset name. Overrides the
             registry, which is how you point at a RemGlk build or a non-PATH binary.
    """
    path = Path(story)
    if not path.is_file():
        raise FileNotFoundError(f"No story file at {story}")

    fmt = detect_format(path)

    if backend == "auto":
        runner = best_runner(fmt)
        if runner is None:
            raise RuntimeError(explain(fmt))
        if runner.backend == "jericho":
            return _jericho(path, seed)
        return _build(runner.backend, path, _resolve_binary(interpreter or runner.command), seed)

    if backend == "jericho":
        if fmt in ("glulx", "tads", "hugo", "alan", "adrift"):
            raise RuntimeError(
                f"{path.name} is {fmt}, which jericho (Z-machine) cannot run. "
                "Drop --backend jericho, or run: ifagent engines")
        return _jericho(path, seed)

    if backend in ("dumb", "remglk"):
        cmd = interpreter
        if not cmd:
            options = [r for r in runners_for(fmt) if r.backend == backend and r.command]
            runner = next((r for r in options if r.available()), None)
            if runner is None:
                have = ", ".join(r.name for r in options) or "none known"
                raise RuntimeError(f"No {backend} interpreter available for {fmt} ({have}).\n" + explain(fmt))
            cmd = runner.command
        else:
            cmd = _command_for(cmd)
        return _build(backend, path, _resolve_binary(cmd), seed)

    raise ValueError(f"Unknown backend {backend!r}; choose one of {', '.join(BACKENDS)}")


def _command_for(name_or_command: str) -> str:
    """`--interpreter dfrotz` means the preset, not a binary called dfrotz with no arguments."""
    if " " in name_or_command or "{" in name_or_command:
        return name_or_command
    for table in (DUMB_PRESETS, REMGLK_PRESETS):
        if name_or_command in table:
            return table[name_or_command]
    runner = next((r for r in RUNNERS if r.name == name_or_command and r.command), None)
    return runner.command if runner else name_or_command


def _jericho(path: Path, seed: int) -> GameBackend:
    if not _have_jericho():
        raise RuntimeError(
            "jericho is not installed, so Z-machine games cannot use the structured backend.\n"
            "  pip install 'ifagent[jericho]'   (or use --backend dumb with dfrotz)")
    from .jericho_backend import JerichoBackend
    return JerichoBackend(str(path), seed=seed)


def _build(backend: str, path: Path, command: str, seed: int) -> GameBackend:
    if backend == "remglk":
        return RemGlkBackend(str(path), command=command, seed=seed)
    return SubprocessBackend(str(path), command=command, seed=seed)


def _resolve_binary(cmd: str | None) -> str:
    """Make sure the interpreter exists; Debian puts them in /usr/games, which is often not on PATH."""
    if not cmd:
        raise RuntimeError("No interpreter command to run. Run: ifagent engines")
    exe, _, rest = cmd.partition(" ")
    found = shutil.which(exe) or shutil.which(exe, path="/usr/games:/usr/local/games")
    if found is None:
        hint = next((r.install for r in RUNNERS if r.binary == exe), "")
        raise RuntimeError(f"Interpreter {exe!r} not found (needed for: {cmd})"
                           + (f"\n  install: {hint}" if hint else "")
                           + "\n  or run: ifagent engines")
    return f"{found} {rest}".strip()
