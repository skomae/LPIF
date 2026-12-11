#!/usr/bin/env python3
"""How much does the hidden object table actually help? Measure it, do not assert it.

For every bundled game: start it, look, and report

    objs      how many objects the interpreter says are here
    showable  how many have a name that could be shown without looking broken
    aliased   how many of those we could turn into the game's own words ("fountabowl" ->
              "fountain bowl") by matching them against the prose the player just read
    inv       how the inventory reads after aliasing, since "(players_coin)" is what prompted this

The table itself is never rendered into the agent's STATE — that is the point of the exercise — so
this only measures what the correlation buys us.

    python3 tools/measure-objects.py [games/*.z5 ...]
"""

from __future__ import annotations

import pathlib
import sys
import warnings

warnings.filterwarnings("ignore")

from ifagent import vocab                                        # noqa: E402
from ifagent.backends import open_game                           # noqa: E402
from ifagent.state import GameState                              # noqa: E402


def one(game: pathlib.Path) -> dict:
    backend = open_game(str(game), "jericho")
    try:
        backend.start()
        result = backend.send("look")
        facts = backend.facts(False)
        state = GameState(game=game.stem)
        state.apply("look", result, facts)
        # What the agent actually ends up carrying: the game's own answer, not the table's spelling.
        state.apply("inventory", backend.send("inventory"), backend.facts(False))
        here = facts.objects_here or []
        showable = [n for n in here if vocab.presentable(n)]
        return {
            "game": game.name,
            "objs": len(here),
            "showable": len(showable),
            "aliased": len(state.object_aliases),
            "junk": len(here) - len(showable),
            "inv": [state.display_name(i) for i in state.inventory],
            "raw_inv": list(facts.inventory or []),
        }
    finally:
        backend.close()


def main(argv: list[str]) -> int:
    games = [pathlib.Path(p) for p in argv] or sorted(pathlib.Path("games").glob("*.z[0-9]"))
    rows, failed = [], 0
    for game in games:
        try:
            rows.append(one(game))
        except Exception as exc:                                  # a broken story is not our bug
            failed += 1
            print(f"{game.name:22} skipped ({type(exc).__name__})", file=sys.stderr)

    print(f"{'game':22} {'objs':>4} {'show':>4} {'alias':>5} {'junk':>4}  inventory")
    for r in rows:
        inv = r["inv"]
        changed = "" if inv == r["raw_inv"] else "  (was: " + ", ".join(r["raw_inv"]) + ")"
        print(f"{r['game']:22} {r['objs']:4} {r['showable']:4} {r['aliased']:5} {r['junk']:4}  "
              f"{', '.join(inv) or '-'}{changed}")

    objs = sum(r["objs"] for r in rows)
    aliased = sum(r["aliased"] for r in rows)
    junk = sum(r["junk"] for r in rows)
    print(f"\n{len(rows)} games, {failed} skipped: {objs} objects here in total, "
          f"{junk} unusable names filtered, {aliased} recovered as the game's own words "
          f"({(aliased / max(1, objs - junk)):.0%} of the usable ones)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
