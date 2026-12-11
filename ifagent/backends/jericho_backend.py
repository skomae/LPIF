"""Z-machine games (.z1-.z8) in-process through Jericho.

For the ~50 games Jericho knows (Zork I-III, Enchanter, Advent, ...) it reads score, room,
inventory and objects straight from game memory. For any other Z-machine game it still runs
the game and we parse the status line it captures.
"""

from __future__ import annotations

import re
import warnings
from typing import Any

from .base import Facts, GameBackend, TurnResult, clean_output, detect_ending, parse_status_line

# Jericho appends the upper window (status line) after the prompt, padded with spaces.
_STATUS_TAIL = re.compile(r"\n?>?\s{20,}(?P<status>[^\n]*)$")


class JerichoBackend(GameBackend):
    name = "jericho"

    def __init__(self, story_path: str, seed: int = 0):
        try:
            from jericho import FrotzEnv
        except ImportError as e:  # pragma: no cover - depends on install
            raise RuntimeError("Jericho is not installed: pip install 'ifagent[jericho]'") from e
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            self.env = FrotzEnv(story_path, seed=seed)
        self.rich = bool(getattr(self.env, "bindings", None))
        caps = {"save"}
        if self.rich:
            caps |= {"score", "inventory", "objects", "valid_actions"}
        self.capabilities = frozenset(caps)
        self._last_status: str | None = None

    # ------------------------------------------------------------------ core
    def _split(self, raw: str) -> tuple[str, str | None]:
        m = _STATUS_TAIL.search(raw)
        if m:
            return raw[: m.start()], m.group("status").strip() or None
        return raw, None

    def _result(self, raw: str, done: bool = False) -> TurnResult:
        text, status = self._split(raw)
        if status:
            self._last_status = status
        text = clean_output(text)
        room, score, moves = parse_status_line(status or self._last_status)
        if self.rich:
            score, moves = self._safe(self.env.get_score, score), self._safe(self.env.get_moves, moves)
            loc = self._safe(self.env.get_player_location, None)
            room = getattr(loc, "name", None) or room
        died, won, over = detect_ending(text)
        if self.rich:
            won = won or bool(self._safe(self.env.victory, False))
            over = over or bool(self._safe(self.env.game_over, False)) or done
        return TurnResult(text=text, status=status or self._last_status, room=room, score=score,
                          moves=moves, died=died, won=won, game_over=over)

    @staticmethod
    def _safe(fn, default):
        try:
            return fn()
        except Exception:
            return default

    def start(self) -> TurnResult:
        raw, _info = self.env.reset()
        self._last_status = None
        return self._result(raw)

    def send(self, command: str) -> TurnResult:
        raw, _reward, done, _info = self.env.step(command)
        return self._result(raw, done)

    def facts(self, want_valid_actions: bool = False) -> Facts:
        f = Facts()
        room, score, moves = parse_status_line(self._last_status)
        f.room, f.score, f.moves = room, score, moves
        if not self.rich:
            return f
        loc = self._safe(self.env.get_player_location, None)
        f.room = getattr(loc, "name", None) or f.room
        f.score = self._safe(self.env.get_score, f.score)
        f.moves = self._safe(self.env.get_moves, f.moves)
        f.max_score = self._safe(self.env.get_max_score, None)
        inv = self._safe(self.env.get_inventory, None)
        if inv is not None:
            f.inventory = [o.name for o in inv]
        if loc is not None:
            here = []
            objs = self._safe(self.env.get_world_objects, []) or []
            player = self._safe(self.env.get_player_object, None)
            for o in objs:
                if o.parent == loc.num and (player is None or o.num != player.num):
                    here.append(o.name)
            f.objects_here = here
        if want_valid_actions:
            f.valid_actions = self._safe(self.env.get_valid_actions, None)
        return f

    def save_state(self) -> Any:
        return (self.env.get_state(), self._last_status)

    def restore_state(self, snapshot: Any, probe: bool = True) -> TurnResult:
        state, status = snapshot
        self.env.set_state(state)
        self._last_status = status
        if not probe:
            return TurnResult(text="", status=status)
        return self.send("look")

    def close(self) -> None:
        try:
            self.env.close()
        except Exception:
            pass
