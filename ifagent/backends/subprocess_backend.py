"""Any interpreter with a plain-text ("dumb terminal") mode, driven through stdin/stdout.

Works with dfrotz (Z-machine), glulxe built with CheapGlk, TADS `frob -i plain`, `hugo` builds
with a dumb interface, and so on. We read until the interpreter prints its prompt and goes quiet.
Save/restore replays the command history from a restart with the same random seed.
"""

from __future__ import annotations

import os
import queue
import re
import shlex
import subprocess
import threading
import time

from .base import GameBackend, ReplayMixin, TurnResult, clean_output, detect_ending, guess_room_heading

# Ready-made command lines. {story} and {seed} are filled in.
PRESETS: dict[str, str] = {
    "dfrotz": "dfrotz -m -q -p -w 100 -s {seed} {story}",
    # Must be a CheapGlk build: an ncurses glulxe prints nothing over a pipe.
    "glulxe-cheapglk": "glulxe-cheapglk {story}",
    "glulxe": "glulxe {story}",
    "frob": "frob -i plain -s {seed} {story}",
    "scottfree": "scottfree {story}",
    "alan": "alan {story}",
}


class SubprocessBackend(ReplayMixin, GameBackend):
    name = "subprocess"
    capabilities = frozenset({"save"})

    def __init__(self, story_path: str, command: str = PRESETS["dfrotz"], seed: int = 0,
                 prompt: str = r"(^|\n)>\s*$", settle: float = 0.08, timeout: float = 15.0):
        self.story = story_path
        self.seed = seed
        self.argv = [a.format(story=story_path, seed=seed) for a in shlex.split(command)]
        self.prompt = re.compile(prompt)
        self.settle = settle
        self.timeout = timeout
        self.proc: subprocess.Popen | None = None
        self._q: queue.Queue[str | None] = queue.Queue()
        self._history = []

    # ------------------------------------------------------------------ process plumbing
    def _spawn(self) -> None:
        self.close()
        self._q = queue.Queue()
        self.proc = subprocess.Popen(
            self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            bufsize=0, env={**os.environ, "TERM": "dumb"},
        )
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

    def _read_until_prompt(self) -> tuple[str, bool]:
        buf = ""
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            wait = self.settle if self.prompt.search(buf) else max(0.0, deadline - time.monotonic())
            try:
                chunk = self._q.get(timeout=wait)
            except queue.Empty:
                if self.prompt.search(buf):
                    return buf, False
                continue
            if chunk is None:
                return buf, True
            buf += chunk
        return buf, False

    def _send_raw(self, command: str) -> TurnResult:
        if self.proc is None or self.proc.poll() is not None:
            return TurnResult(text="[The interpreter has exited.]", game_over=True)
        assert self.proc.stdin is not None
        try:
            self.proc.stdin.write((command + "\n").encode())
            self.proc.stdin.flush()
        except BrokenPipeError:
            return TurnResult(text="[The interpreter has exited.]", game_over=True)
        raw, eof = self._read_until_prompt()
        return self._result(raw, eof)

    def _result(self, raw: str, eof: bool = False) -> TurnResult:
        text = clean_output(raw)
        died, won, over = detect_ending(text)
        return TurnResult(text=text, room=guess_room_heading(text), died=died, won=won,
                          game_over=over or eof)

    def _restart(self) -> TurnResult:
        self._spawn()
        raw, eof = self._read_until_prompt()
        return self._result(raw, eof)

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
