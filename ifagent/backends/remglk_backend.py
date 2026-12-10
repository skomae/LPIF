"""Glulx (and other Glk) games through an interpreter built with RemGlk.

RemGlk speaks the GlkOte JSON protocol on stdin/stdout, so we get the story text and the
status window separately and cleanly. Build e.g. glulxe or bocfel against RemGlk
(https://github.com/erkyrath/remglk) and point --interpreter at it.
"""

from __future__ import annotations

import json
import os
import queue
import shlex
import subprocess
import threading
import time
from typing import Any

from .base import GameBackend, ReplayMixin, TurnResult, clean_output, detect_ending, parse_status_line

PRESETS: dict[str, str] = {
    "glulxe-remglk": "glulxe -rngseed {seed} {story}",
    "bocfel-remglk": "bocfel -z {seed} {story}",
}


def _span_text(content: Any) -> str:
    """Content runs come as [{"style":..,"text":..}, ...] or the older flat ["style", "text", ...]."""
    if not content:
        return ""
    out = []
    if isinstance(content[0], str):
        out = [content[i + 1] for i in range(0, len(content) - 1, 2)]
    else:
        for run in content:
            if isinstance(run, dict):
                out.append(run.get("text", ""))
            elif isinstance(run, str):
                out.append(run)
    return "".join(out)


class RemGlkBackend(ReplayMixin, GameBackend):
    name = "remglk"
    capabilities = frozenset({"save"})

    def __init__(self, story_path: str, command: str = PRESETS["glulxe-remglk"], seed: int = 0,
                 width: int = 100, height: int = 50, timeout: float = 15.0):
        self.argv = [a.format(story=story_path, seed=seed) for a in shlex.split(command)]
        self.width, self.height, self.timeout = width, height, timeout
        self.proc: subprocess.Popen | None = None
        self._q: queue.Queue[str | None] = queue.Queue()
        self._buf = ""
        self._dec = json.JSONDecoder()
        self._history = []
        self._reset_display()

    def _reset_display(self) -> None:
        self.windows: dict[int, dict] = {}
        self.grid_lines: dict[int, dict[int, str]] = {}
        self.gen = 0
        self.input_req: dict | None = None
        self.exited = False

    # ------------------------------------------------------------------ plumbing
    def _spawn(self) -> None:
        self.close()
        self._q = queue.Queue()
        self._buf = ""
        self._reset_display()
        self.proc = subprocess.Popen(self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, bufsize=0, env=dict(os.environ))
        threading.Thread(target=self._pump, args=(self.proc, self._q), daemon=True).start()

    @staticmethod
    def _pump(proc: subprocess.Popen, q: queue.Queue) -> None:
        assert proc.stdout is not None
        while True:
            try:
                chunk = os.read(proc.stdout.fileno(), 65536)
            except OSError:
                chunk = b""
            if not chunk:
                q.put(None)
                return
            q.put(chunk.decode("utf-8", errors="replace"))

    def _write(self, event: dict) -> None:
        assert self.proc is not None and self.proc.stdin is not None
        self.proc.stdin.write((json.dumps(event) + "\n").encode())
        self.proc.stdin.flush()

    def _next_update(self) -> dict | None:
        deadline = time.monotonic() + self.timeout
        while True:
            stripped = self._buf.lstrip()
            if stripped:
                try:
                    obj, end = self._dec.raw_decode(stripped)
                    self._buf = stripped[end:]
                    return obj
                except json.JSONDecodeError:
                    pass
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            try:
                chunk = self._q.get(timeout=remaining)
            except queue.Empty:
                return None
            if chunk is None:
                self.exited = True
                return None
            self._buf += chunk

    # ------------------------------------------------------------------ protocol
    def apply_update(self, upd: dict) -> tuple[str, str | None]:
        """Apply one GlkOte update; return (new story text, status line). Public for testing."""
        if upd.get("type") == "error":
            return f"[interpreter error: {upd.get('message')}]", None
        self.gen = upd.get("gen", self.gen)
        for w in upd.get("windows", []) or []:
            self.windows[w["id"]] = w
        live = {w["id"] for w in upd.get("windows", [])} if upd.get("windows") is not None else None
        if live is not None:
            self.windows = {k: v for k, v in self.windows.items() if k in live}
        text_parts: list[str] = []
        for c in upd.get("content", []) or []:
            wid = c.get("id")
            win = self.windows.get(wid, {})
            if win.get("type") == "grid" or "lines" in c:
                lines = self.grid_lines.setdefault(wid, {})
                if c.get("clear"):
                    lines.clear()
                for line in c.get("lines", []) or []:
                    lines[line.get("line", 0)] = _span_text(line.get("content"))
                continue
            for para in c.get("text", []) or []:
                piece = _span_text(para.get("content")) if isinstance(para, dict) else ""
                if isinstance(para, dict) and para.get("append") and text_parts:
                    text_parts[-1] += piece
                else:
                    text_parts.append(piece)
        inputs = upd.get("input")
        if inputs is not None:
            self.input_req = inputs[0] if inputs else None
        if upd.get("exit"):
            self.exited = True
        return "\n".join(text_parts), self.status_line()

    def status_line(self) -> str | None:
        for wid, lines in self.grid_lines.items():
            if lines:
                return " ".join(lines[k].strip() for k in sorted(lines) if lines[k].strip()) or None
        return None

    def _collect(self) -> TurnResult:
        """Read updates until the game wants a line of input (answering 'press a key' and file prompts)."""
        texts: list[str] = []
        for _ in range(50):
            upd = self._next_update()
            if upd is None:
                break
            text, _status = self.apply_update(upd)
            if text:
                texts.append(text)
            special = upd.get("specialinput")
            if special:  # a file prompt from an in-game SAVE/RESTORE: cancel it
                self._write({"type": "specialresponse", "gen": self.gen,
                             "response": special.get("type", "fileref_prompt"), "value": None})
                continue
            req = self.input_req
            if req and req.get("type") == "char":
                self._write({"type": "char", "gen": self.gen, "window": req["id"], "value": " "})
                continue
            if req and req.get("type") == "line":
                break
            if self.exited:
                break
        text = clean_output("\n".join(texts))
        status = self.status_line()
        room, score, moves = parse_status_line(status)
        died, won, over = detect_ending(text)
        return TurnResult(text=text, status=status, room=room, score=score, moves=moves,
                          died=died, won=won, game_over=over or self.exited)

    def _restart(self) -> TurnResult:
        self._spawn()
        self._write({"type": "init", "gen": 0,
                     "metrics": {"width": self.width, "height": self.height},
                     "support": ["timer", "hyperlinks"]})
        return self._collect()

    def _send_raw(self, command: str) -> TurnResult:
        if self.exited or self.proc is None or self.input_req is None:
            return TurnResult(text="[The game is not waiting for a command.]", game_over=True)
        try:
            self._write({"type": "line", "gen": self.gen, "window": self.input_req["id"], "value": command})
        except BrokenPipeError:
            return TurnResult(text="[The interpreter has exited.]", game_over=True)
        return self._collect()

    # ------------------------------------------------------------------ GameBackend
    def start(self) -> TurnResult:
        self._history = []
        return self._restart()

    def send(self, command: str) -> TurnResult:
        result = self._send_raw(command)
        self._record(command)
        return result

    def close(self) -> None:
        if self.proc is not None:
            try:
                self.proc.kill()
                self.proc.wait(timeout=2)
            except Exception:
                pass
            self.proc = None
