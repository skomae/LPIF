"""Repetition detection for the agent's own turns.

Mirrors ``web/js/loops.js`` — the two front ends must warn the same way, and
``tests/test_loops.py`` / ``web/test/loops.test.mjs`` hold the same table of cases. Change one, change
the other.

Why not the old ``session._check_loops`` key (room + command + the whole response, exactly): a game
that appends a random sentence to the same answer ("A red minivan roars past.") never matched, and
A, B, A, B — pacing between two rooms, the commonest stuck pattern — never repeats a single command
three times. Both are handled here.
"""

from __future__ import annotations

import re

# Turn counts, not levels: three suggests, six insists, ten instructs.
LEVEL_AT = {"warn": 3, "insist": 6, "instruct": 10}


def normalise(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").lower()).strip()


def _trigrams(text: str) -> set[str]:
    return {text[i:i + 3] for i in range(len(text) - 2)}


def similarity(a: str, b: str) -> float:
    """Character-trigram containment: "same answer, one sentence longer" scores ~0.9 (Jaccard: 0.4)."""
    ta, tb = _trigrams(normalise(a)), _trigrams(normalise(b))
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


def _first_line(text: str) -> str:
    for line in str(text or "").splitlines():
        if line.strip():
            return line.strip()
    return ""


def _run_length(turns: list[dict], period: int, similar: float) -> int:
    pairs = 0
    i = len(turns) - 1
    while i >= period:
        a, b = turns[i], turns[i - period]
        if normalise(a["cmd"]) != normalise(b["cmd"]):
            break
        if similarity(a["text"], b["text"]) < similar:
            break
        pairs += 1
        if pairs + period >= 12:
            break
        i -= 1
    return pairs + period if pairs else 0


def note_text(level: int, cmd: str, count: int, quote: str, cycle: bool) -> str:
    if level >= 3:
        return (f"{count} turns of '{cmd}' and the same answer every time. Stop typing '{cmd}'. "
                "Do something else now: examine something in the room, try an exit you have not "
                "used, read your notebook, or answer whatever the game is asking (COMMANDS lists "
                f"what it knows). The next '{cmd}' is a wasted turn.")
    if level == 2:
        return (f"That is {count} turns of '{cmd}' with the same answer. Waiting again will not "
                "change it: look at what is in front of you — objects you have not examined, exits "
                "you have not taken, a prompt you have not answered.")
    what = (f"You have gone back and forth between '{cmd}' for {count} turns" if cycle
            else f"You have typed '{cmd}' {count} turns running")
    return (f"{what} and the game answered the same thing each time: \"{quote}\". Try something "
            "different — re-read the room, check your notebook, or take an exit you have not tried.")


def repeat_note(turns: list[dict], similar: float = 0.85) -> dict | None:
    """The note for the model's observation, or None. ``turns`` = [{cmd, text}], oldest first, agent only."""
    if len(turns) < 3:
        return None
    last, prev = turns[-1], turns[-2]
    straight = _run_length(turns, 1, similar)
    cycle_run = _run_length(turns, 2, similar) if normalise(last["cmd"]) != normalise(prev["cmd"]) else 0
    count = max(straight, cycle_run)
    if count < 3:
        return None
    level = 3 if count >= LEVEL_AT["instruct"] else 2 if count >= LEVEL_AT["insist"] else 1
    cycle = cycle_run > straight
    cmd = f"{prev['cmd']} / {last['cmd']}" if cycle else last["cmd"]
    quote = _first_line(last["text"])[:120]
    return {"level": level, "count": count, "cycle": cycle, "cmd": cmd, "quote": quote,
            "text": note_text(level, cmd, count, quote, cycle)}


def answer_lock_note(turns: list[dict], similar: float = 0.9) -> dict | None:
    """Three *different* commands, one answer: the game is asking a question nobody is answering."""
    if len(turns) < 3:
        return None
    last3 = turns[-3:]
    if len({normalise(t["cmd"]) for t in last3}) < 3:
        return None
    a, b, c = (t["text"] for t in last3)
    if similarity(a, b) < similar or similarity(b, c) < similar:
        return None
    return {"level": 2, "text": "The game gives the same answer whatever you type: \""
            f"{_first_line(c)[:120]}\". Typing another guess will not help — answer the question it "
            "is showing, or type RESTART."}
