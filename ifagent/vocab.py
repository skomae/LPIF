"""Matching what the player types against the names in the interpreter's object table.

The table is authoritative — it is what the parser will accept — but it is not prose. Names arrive
abbreviated ("fountabowl" for the thing the game calls a "fountain bowl"), sometimes broken
("(missingOutside)"), sometimes with the article baked in ("(players_coin)"). Dumping that list into
the agent's STATE was noise it could not use, and noise it started copying into its notebook.

So the table stays behind the scenes and is used for two things it is actually good at:

* deciding that "bowl", "fountain bowl" and "fountabowl" are one object, so the inventory does not
  fill with three spellings of the same thing;
* recognising a table name inside the game's own prose, so what we show a model is the words it just
  read ("fountain bowl") while what we match on is the name the parser knows.
"""

import re
from difflib import SequenceMatcher
from typing import Iterable

# Names we would never show: jericho leaves these when its abbreviation table cannot resolve a word.
_JUNK = re.compile(r"[()\x00]|^missing", re.I)


def normalise(name: str) -> str:
    """A name reduced to the part that identifies the thing.

    Articles and parentheses go: "(providing light and closed)" is what the torch is doing, not what
    it is called, and keeping it stopped "an electric torch" matching the table's "electricrch".
    """
    text = " ".join(str(name or "").lower().split())
    bare = re.sub(r"\([^)]*\)", " ", text)
    # "(players_coin)" is *entirely* parenthesised: dropping the brackets' contents would leave
    # nothing to match on, so keep the words and lose only the brackets.
    text = bare if bare.strip() else text.replace("(", " ").replace(")", " ")
    text = re.sub(r"^(?:the|a|an|some|your|my|his|her|its)\s+", "", text)
    return re.sub(r"[^a-z0-9' ]", "", text).strip()


def presentable(name: str) -> bool:
    """Whether a table name can be shown without looking like a bug in the app."""
    return bool(name) and not _JUNK.search(name) and len(normalise(name)) >= 3


def score(a: str, b: str) -> float:
    """How much two names look like the same thing. Containment beats letters in common."""
    x, y = normalise(a), normalise(b)
    if not x or not y:
        return 0.0
    if x == y:
        return 1.0
    if x in y or y in x:
        short, long_ = sorted((x, y), key=len)
        return 0.7 + 0.3 * (len(short) / len(long_))
    return SequenceMatcher(None, x.replace(" ", ""), y.replace(" ", "")).ratio()


def closest(word: str, names: Iterable[str], cutoff: float = 0.75) -> tuple[str, float] | None:
    """The name in `names` that most looks like `word`, if any is close enough."""
    best: tuple[str, float] | None = None
    for name in names:
        if not name:
            continue
        s = score(word, name)
        if best is None or s > best[1]:
            best = (name, s)
    if best and best[1] >= cutoff:
        return best
    return None


def alias(name: str, prose: str) -> str | None:
    """The phrase in the game's prose that a table name abbreviates, if there is one.

    "fountabowl" is the table's spelling of "fountain bowl": scanning short runs of words in the room
    text for the letters of the name recovers the words the player actually read.
    """
    target = re.sub(r"[^a-z]", "", normalise(name))
    if len(target) < 5 or not prose:
        return None
    words = re.findall(r"[A-Za-z']+", prose)
    best: tuple[str, float] | None = None
    for start in range(len(words)):
        for size in (1, 2, 3):
            chunk = words[start:start + size]
            if len(chunk) < size:
                break
            cand = re.sub(r"[^a-z]", "", "".join(chunk).lower())
            if not cand:
                continue
            s = SequenceMatcher(None, cand, target).ratio()
            if best is None or s > best[1]:
                best = (" ".join(chunk), s)
    # Compare the raw spelling: "(players_coin)" and "player's coin" normalise alike but only the
    # second is what the player read.
    if best and best[1] >= 0.85 and best[0].strip().lower() != str(name).strip().lower():
        return best[0]
    return None


def aliases(names: Iterable[str], prose: str) -> dict[str, str]:
    """Table name -> the words the game used for it, for the names that have such words."""
    out = {}
    for name in names:
        found = alias(name, prose)
        if found:
            out[name] = found
    return out
