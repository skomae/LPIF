"""Save slots and the "earned saves" economy.

Modes:
  earned     (default) saving costs a save token. The agent starts with one and earns more by
             making progress: +1 whenever the score goes up, +1 for every N new rooms found.
             Restoring a slot is free. This stops save-scumming before every move.
  unlimited  save and restore whenever it likes.
  off        no saving at all; the agent plays for real.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

SAVE_MODES = ("earned", "unlimited", "off")


@dataclass
class Slot:
    name: str
    snapshot: Any
    room: str | None
    score: int | None
    moves: int
    label: str = ""            # what the player called it, e.g. "before the well"


@dataclass
class SaveBank:
    mode: str = "earned"
    tokens: int = 1
    max_tokens: int = 3
    max_slots: int = 3
    rooms_per_token: int = 5
    slots: dict[str, Slot] = field(default_factory=dict)
    saves_made: int = 0
    restores_made: int = 0
    _rooms_since_token: int = 0

    def __post_init__(self) -> None:
        if self.mode not in SAVE_MODES:
            raise ValueError(f"save mode must be one of {SAVE_MODES}")

    @property
    def enabled(self) -> bool:
        return self.mode != "off"

    def on_progress(self, score_delta: int, new_room: bool) -> str | None:
        """Called after every move. Returns a message when a token is earned."""
        if self.mode != "earned":
            return None
        earned = []
        if score_delta > 0:
            earned.append("your score went up")
        if new_room:
            self._rooms_since_token += 1
            if self._rooms_since_token >= self.rooms_per_token:
                self._rooms_since_token = 0
                earned.append(f"you found {self.rooms_per_token} new rooms")
        msg = None
        for why in earned:
            if self.tokens < self.max_tokens:
                self.tokens += 1
                msg = f"You earned a save token because {why} (now {self.tokens})."
        return msg

    def can_save(self, slot: str) -> tuple[bool, str]:
        if self.mode == "off":
            return False, "Saving is turned off for this game."
        if self.mode == "earned" and self.tokens <= 0:
            return False, ("You have no save tokens. Earn one by raising the score or exploring "
                           f"{self.rooms_per_token} new rooms.")
        if slot not in self.slots and len(self.slots) >= self.max_slots:
            return False, f"All {self.max_slots} slots are used ({', '.join(self.slots)}); overwrite one of them."
        return True, ""

    def save(self, slot: str, snapshot: Any, room: str | None, score: int | None, moves: int,
             label: str = "") -> str:
        ok, why = self.can_save(slot)
        if not ok:
            raise PermissionError(why)
        if self.mode == "earned":
            self.tokens -= 1
        self.slots[slot] = Slot(slot, snapshot, room, score, moves, label.strip())
        self.saves_made += 1
        named = f' "{label.strip()}"' if label.strip() else ""
        return f"Saved to slot {slot!r}{named}." + (f" Save tokens left: {self.tokens}." if self.mode == "earned" else "")

    def get(self, slot: str) -> Slot:
        """Look a slot up. Counting the restore is the session's job: it alone knows
        whether the interpreter actually went back, and a lookup can happen twice."""
        if self.mode == "off":
            raise PermissionError("Saving is turned off for this game.")
        if slot not in self.slots:
            have = ", ".join(self.slots) or "none"
            raise KeyError(f"No save in slot {slot!r}. Slots: {have}.")
        return self.slots[slot]

    def describe(self) -> str:
        if self.mode == "off":
            return "SAVES: off (play carefully; there is no going back)."
        slots = "; ".join(
            f"{s.name}" + (f' "{s.label}"' if s.label else "") +
            f": {s.room or '?'}, score {s.score if s.score is not None else '?'}, move {s.moves}"
            for s in self.slots.values()) or "none"
        if self.mode == "unlimited":
            return f"SAVES: unlimited. Slots: {slots}"
        return (f"SAVES: {self.tokens} save token(s) (max {self.max_tokens}); saving costs 1, restoring is free. "
                f"Earn tokens by raising the score or finding {self.rooms_per_token} new rooms. Slots: {slots}")
