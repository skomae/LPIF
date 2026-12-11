"""Measure how well an inventory reply is read into items.

The naive alternative — split on commas and "and" — looks obvious and is wrong: over the twenty
bundled games, a reply that lists several items almost never uses commas to do it. Most use a
colon and one indented line per item; Anchorhead uses commas *and* a semicolon clause; several
print a sentence of prose after the list.

Ground truth here is typed by hand from the replies printed by the games themselves, because
jericho's own get_inventory() back-translates object names through the game's abbreviation table
and returns things like "electricrch" and "crumpled piecf paper".

Run:  python tools/measure-inventory.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ifagent.state import _parse_inventory  # noqa: E402

# (game, reply as printed, items a person would read out of it)
CASES: list[tuple[str, str, list[str]]] = [
    ("905", "You are carrying:\n  some soiled clothing (being worn)\n  a gold watch (being worn)\n\n"
            "The phone rings.",
     ["some soiled clothing (being worn)", "a gold watch (being worn)"]),
    ("Balances", "You are carrying:\n  a spell book\n  a silver coin\n  a magic burin",
     ["a spell book", "a silver coin", "a magic burin"]),
    ("Curses", "You are carrying:\n  a chocolate biscuit\n  an electric torch (providing light and closed)\n"
               "  a crumpled piece of paper",
     ["a chocolate biscuit", "an electric torch (providing light and closed)",
      "a crumpled piece of paper"]),
    ("Lost Pig", "Grunk have:\n  torch (on fire)\n  pants (Grunk wearing them)",
     ["torch (on fire)", "pants (Grunk wearing them)"]),
    ("Anchorhead", "You are wearing your wedding ring, your trenchcoat and your clothes; in addition, "
                   "you have in your hand your umbrella.\n\nThe pockets of your trenchcoat are empty.",
     ["your wedding ring", "your trenchcoat", "your clothes", "your umbrella"]),
    ("Dreamhold", "You are carrying a quill pen.\n\n[You're carrying something unusual -- well, it's hard "
                  "to say if it's unusual or not, just yet.]",
     ["a quill pen"]),
    ("I-0", "You're carrying nothing. You're wearing your T-shirt and a pair of cut-offs.", []),
    ("Advent", "You are carrying nothing.", []),
]


def naive(text: str) -> list[str]:
    """What the app used to do: every comma and every "and" is a boundary."""
    body = re.split(r"\n\n", text.strip())[0]
    body = re.sub(r"^(you are carrying|you have|you're carrying)\s*:?\s*", "", body, flags=re.I)
    return [p.strip(" .;\n") for p in re.split(r",|\band\b", body) if p.strip(" .;\n")]


def norm(item: str) -> str:
    item = item.lower().strip(" .,;\n\t")
    item = re.sub(r"\s*\([^)]*\)", "", item)          # "(being worn)" is a tag, not part of the name
    item = re.sub(r"^(a|an|the|some)\s+", "", item)
    return re.sub(r"\s+", " ", item).strip()


def score(pred: list[str], truth: list[str]) -> tuple[float, float]:
    p = [norm(x) for x in pred if norm(x)]
    t = [norm(x) for x in truth if norm(x)]
    if not t and not p:
        return 1.0, 1.0
    if not t or not p:
        return 0.0, 0.0
    hits = sum(1 for x in t if x in p)
    return sum(1 for x in p if x in t) / len(p), hits / len(t)


def main() -> int:
    print(f"{'game':12} {'items':>5}  {'naive p/r':>12}  {'shipped p/r':>12}")
    totals = {"naive": [0.0, 0.0], "shipped": [0.0, 0.0]}
    failures = 0
    for name, text, truth in CASES:
        np_, nr = score(naive(text), truth)
        sp, sr = score(_parse_inventory(text), truth)
        totals["naive"][0] += np_
        totals["naive"][1] += nr
        totals["shipped"][0] += sp
        totals["shipped"][1] += sr
        broken = _parse_inventory(text) != truth
        failures += broken
        print(f"{name:12} {len(truth):>5}  {np_:>5.2f}/{nr:<5.2f}  {sp:>5.2f}/{sr:<5.2f}"
              + ("   <-- differs from a person" if broken else ""))
        if broken:
            print(f"   got  : {_parse_inventory(text)}")
            print(f"   truth: {truth}")
    n = len(CASES)
    print("\nmean precision / recall")
    for key, (p, r) in totals.items():
        print(f"  {key:8} {p / n:.3f} / {r / n:.3f}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
