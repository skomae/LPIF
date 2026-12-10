"""Run logs: every game line, thought, action and token count as JSONL, so runs can be replayed."""

from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any


def slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", s).strip("-")[:40] or "x"


class RunLog:
    def __init__(self, root: str | Path, game: str, model: str, enabled: bool = True):
        self.enabled = enabled
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.dir = Path(root) / f"{stamp}-{slug(Path(game).stem)}-{slug(model)}"
        self._f = None
        self._t0 = time.monotonic()
        if enabled:
            n = 1
            base = self.dir
            while self.dir.exists():
                n += 1
                self.dir = Path(f"{base}-{n}")
            self.dir.mkdir(parents=True)
            self._f = (self.dir / "transcript.jsonl").open("a", encoding="utf-8")

    def write(self, kind: str, **data: Any) -> None:
        if not self._f:
            return
        rec = {"t": round(time.monotonic() - self._t0, 3), "kind": kind, **data}
        self._f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        self._f.flush()

    def write_json(self, name: str, data: Any) -> None:
        if self.enabled:
            (self.dir / name).write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str))

    def close(self) -> None:
        if self._f:
            self._f.close()
            self._f = None
