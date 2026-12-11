"""The interface every interpreter backend implements, plus shared text helpers."""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class TurnResult:
    """What the game printed in response to one command, plus anything the backend could read."""

    text: str
    status: str | None = None          # raw status line ("West of House   Score: 0  Moves: 1")
    room: str | None = None
    score: int | None = None
    moves: int | None = None
    died: bool = False
    won: bool = False
    game_over: bool = False            # the game ended (death or victory) and wants RESTART/RESTORE/QUIT
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class Facts:
    """Structured state a backend can report directly from the interpreter (anything may be None)."""

    room: str | None = None
    score: int | None = None
    max_score: int | None = None
    moves: int | None = None
    inventory: list[str] | None = None
    objects_here: list[str] | None = None
    valid_actions: list[str] | None = None


class GameBackend(ABC):
    """One running game. Methods are synchronous; the session calls them from a worker thread."""

    name: str = "base"
    #: Things this backend can do beyond plain text: "score", "inventory", "objects", "valid_actions"
    capabilities: frozenset[str] = frozenset()

    @abstractmethod
    def start(self) -> TurnResult:
        """Start (or restart) the game and return the opening text."""

    @abstractmethod
    def send(self, command: str) -> TurnResult:
        """Send one command and return the response."""

    def facts(self, want_valid_actions: bool = False) -> Facts:
        """Structured state, when the interpreter can tell us. Default: nothing."""
        return Facts()

    @abstractmethod
    def save_state(self) -> Any:
        """Return an opaque snapshot of the current game state."""

    @abstractmethod
    def restore_state(self, snapshot: Any, probe: bool = True) -> TurnResult:
        """Go back to a snapshot from save_state(). Returns a short description (often a LOOK).

        `probe=False` means "do not type anything" — for a snapshot taken while the game was
        waiting on an answer, where a LOOK is not a command it accepts.
        """

    def close(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class ReplayMixin:
    """Save/restore for interpreters we can't snapshot: restart with the same seed and replay commands.

    Works for any deterministic game (seeded random number generator). Subclasses call
    self._record(cmd) for every command they send and implement _restart() and _send_raw().
    """

    _history: list[str]

    def _record(self, command: str) -> None:
        self._history.append(command)

    def save_state(self) -> Any:
        return list(self._history)

    def restore_state(self, snapshot: Any, probe: bool = True) -> TurnResult:
        commands = list(snapshot)
        self._restart()  # type: ignore[attr-defined]
        self._history = []
        result = None
        for cmd in commands:
            result = self._send_raw(cmd)  # type: ignore[attr-defined]
            self._history.append(cmd)
        look = self._send_raw("look")  # type: ignore[attr-defined]
        self._history.append("look")
        return look if look is not None else result


# --------------------------------------------------------------------------- text helpers

_STATUS_PATTERNS = [
    # Inform / most games: "Room name      Score: 3  Moves: 12"  (Jericho drops the spaces)
    re.compile(r"^(?P<room>.*?)\s*Score:\s*(?P<score>-?\d+)\s*(?:Moves|Turns):\s*(?P<moves>\d+)\s*$", re.I),
    # Infocom style: "West of House    Score: 0/3" or "0/3"
    re.compile(r"^(?P<room>.*?)\s*(?:Score:\s*)?(?P<score>-?\d+)\s*/\s*(?P<moves>\d+)\s*$", re.I),
    # Time games: "Room    Time: 9:05 am"
    re.compile(r"^(?P<room>.*?)\s*Time:\s*\d+:\d+\s*(?:am|pm)?\s*$", re.I),
]


def parse_status_line(status: str | None) -> tuple[str | None, int | None, int | None]:
    """Pull (room, score, moves) out of a status line. Unknown parts are None."""
    if not status:
        return None, None, None
    s = " ".join(status.split())
    if not s:
        return None, None, None
    for pat in _STATUS_PATTERNS:
        m = pat.match(s)
        if m:
            room = (m.group("room") or "").strip() or None
            gd = m.groupdict()
            score = int(gd["score"]) if gd.get("score") else None
            moves = int(gd["moves"]) if gd.get("moves") else None
            return room, score, moves
    return s, None, None


_DEATH = re.compile(r"\*\*\*+\s*(you have died|you are dead|you died)[^*]*\*\*\*+", re.I)
_WIN = re.compile(r"\*\*\*+\s*(you have won|you win|the end)[^*]*\*\*\*+", re.I)
_GAME_OVER = re.compile(
    r"(would you like to (restart|restore)|do you want to (restart|restore)|"
    r"\b(restart|restore)\b.*\b(restore|restart|quit)\b.*\?|in that game you scored)",
    re.I,
)
_ROOM_HEADING = re.compile(r"^(?P<name>[A-Z][\w'’\-, ]{1,48}?)(?:\s*\((?:on|in) [^)]*\))?$")


_MODAL_PATTERNS = (
    # The Inform help menu: "N = next subject P = previous RETURN = read subject Q = resume game".
    (re.compile(r"(N\s*=\s*next subject|Q\s*=\s*resume game|information is available on the "
                r"following subjects)", re.I), "q",
     "the interpreter's help screen (N next / P previous / Q resume)"),
    # Any generic pager.
    (re.compile(r"(--\s*more\s*--|\[MORE\]|press (?:any key|space|return) to continue|"
                r"\(type q to (?:quit|continue)\))", re.I), "q", "a pager"),
)


def modal_screen(text: str) -> tuple[str, str] | None:
    """A screen that is not the game and swallows commands, with the key that dismisses it.

    Typing HELP in an Inform game opens the *interpreter's* help, a menu that wants a single key and
    silently eats any command typed at it. In the live Lost Pig run, HELP returned an empty string and
    the next three commands vanished, which reads to a model as a broken game. Returning the resume
    key lets the session press it and say what happened.
    """
    body = text or ""
    if len(body) > 4000:                     # a wall of menu text, not a game turn
        body = body[:4000]
    for pattern, key, why in _MODAL_PATTERNS:
        if pattern.search(body):
            return key, why
    return None


def menu_prompt(text: str) -> str | None:
    """The question the game is waiting on, if it is waiting on one.

    A death ends with a menu ("Would you like to RESTART, RESTORE a saved game or QUIT?"). An agent
    that is told *the game ended* still has to guess the wording; quoting the question removes the
    guess, and with it the ten turns spent typing "no", "1", "options", "exit".
    """
    for line in reversed([l.strip() for l in text.splitlines() if l.strip()]):
        if line.endswith("?") and re.search(r"\b(restart|restore|quit|score)\b", line, re.I):
            return line[:200]
    return None


def detect_ending(text: str) -> tuple[bool, bool, bool]:
    """Return (died, won, game_over) from game output."""
    died = bool(_DEATH.search(text))
    won = bool(_WIN.search(text))
    over = died or won or bool(_GAME_OVER.search(text))
    return died, won, over


def guess_room_heading(text: str) -> str | None:
    """Best-effort room name when there is no status line: a short title-like line followed by prose."""
    lines = [l.rstrip() for l in text.splitlines()]
    for i, line in enumerate(lines[:-1]):
        s = line.strip()
        nxt = lines[i + 1].strip()
        if not s or not nxt or s.endswith((".", "!", "?", ":", "]")) or s.startswith(">"):
            continue
        if _ROOM_HEADING.match(s) and len(nxt) > len(s):
            return s
    return None


def clean_output(text: str) -> str:
    """Normalize line endings, strip the trailing prompt and surrounding blank lines."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n>\s*$", "\n", text)
    text = re.sub(r"^>\s*$", "", text, flags=re.M)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip("\n")
