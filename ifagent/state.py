"""The shared game state: what the player sees in the side panel and what the agent gets every turn."""

from __future__ import annotations

import re
import hashlib
from dataclasses import dataclass, field

from . import vocab
from .backends.base import Facts, TurnResult

DIRECTIONS = {
    "n": "north", "s": "south", "e": "east", "w": "west",
    "ne": "northeast", "nw": "northwest", "se": "southeast", "sw": "southwest",
    "u": "up", "d": "down", "in": "in", "out": "out",
}
for _full in list(DIRECTIONS.values()):
    DIRECTIONS[_full] = _full
OPPOSITE = {
    "north": "south", "south": "north", "east": "west", "west": "east",
    "northeast": "southwest", "southwest": "northeast", "northwest": "southeast",
    "southeast": "northwest", "up": "down", "down": "up", "in": "out", "out": "in",
}
# A back-edge we inferred but never walked; the room name carries this marker until it is walked.
INFERRED = " (?)"
TRAIL_MAX = 12            # rooms of walk history kept
TRAIL_SHOWN = 6           # and the last few shown on the map's first line


def direction_of(command: str) -> str | None:
    """'go north' / 'n' / 'walk n' -> 'north'. None if the command is not a plain movement."""
    words = command.lower().strip().rstrip(".").split()
    if words and words[0] in ("go", "walk", "run", "climb", "move") and len(words) > 1:
        words = words[1:]
    if len(words) == 1 and words[0] in DIRECTIONS:
        return DIRECTIONS[words[0]]
    return None


@dataclass
class AutoMap:
    """Rooms seen and the exits that were walked, built from (room, direction, room) observations."""

    rooms: dict[str, dict[str, str]] = field(default_factory=dict)   # room -> {direction: room}
    order: list[str] = field(default_factory=list)                  # first-visit order
    # Directions that came back to a room *with the same name*. A forest maze, a ring of identical
    # cells, "the twisty little passages, all alike" — the name cannot tell them apart, and dropping
    # these edges (as this did) told the model the room had no exits at all.
    loops: dict[str, set[str]] = field(default_factory=dict)
    # The rooms actually walked through, newest last. The map says what connects to what; this says
    # how the agent got here, which is what it needs to walk back.
    trail: list[str] = field(default_factory=list)

    def visit(self, room: str | None) -> bool:
        """Record a room; return True if it is new."""
        if not room or room in self.rooms:
            return False
        self.rooms[room] = {}
        self.order.append(room)
        return True

    def link(self, src: str | None, command: str, dst: str | None) -> None:
        d = direction_of(command)
        if not src or d is None or not dst:
            return
        self._walked(src, dst)
        if src == dst:
            # Walked a direction and the room has the same name: a ring, or a maze of like-named
            # cells. Remember which ways, so the model knows walking round is not progress.
            self.visit(src)
            self.loops.setdefault(src, set()).add(d)
            return
        self.visit(src)
        self.visit(dst)
        self.rooms[src][d] = dst
        # A direction that once came back to the same room and now leads somewhere is an exit, not
        # a ring: the map said both ("out→Roadside; ↻ out") after the player got the door open.
        if self.loops.get(src):
            self.loops[src].discard(d)
            if not self.loops[src]:
                del self.loops[src]
        back = OPPOSITE.get(d)
        if back and back not in self.rooms[dst]:
            self.rooms[dst][back] = src + INFERRED   # likely, not yet walked

    def _walked(self, src: str, dst: str) -> None:
        if not self.trail:
            self.trail.append(src)
        if self.trail[-1] != dst:
            self.trail.append(dst)
        del self.trail[:-TRAIL_MAX]

    def render(self, highlight: str | None = None, limit: int = 14) -> str:
        """One line per room, capped so a big map cannot crowd out the game itself.

        The room you are in comes first and spells its exits out in full ("north → Hall"), because
        that is the line the next command is typed from; every other room keeps the short letters.
        The rest are listed newest first, so the cap drops the places least likely to matter.
        """
        if not self.order:
            return ""
        here = highlight if highlight in self.rooms else None
        lines: list[str] = []
        if len(self.trail) > 1:
            recent = self.trail[-TRAIL_SHOWN:]
            cut = " …" if len(self.trail) > len(recent) else ""
            lines.append("  walked: " + " → ".join(recent) + cut)
        ordered = ([here] if here else []) + [r for r in reversed(self.order) if r != here]
        for room in ordered[:limit]:
            lines.append(self._room_line(room, here))
        missing = len(self.order) - min(len(ordered), limit)
        if missing > 0:
            lines.append(f"  (+{missing} earlier rooms)")
        legend = []
        if any(dest.endswith(INFERRED) for exits in self.rooms.values() for dest in exits.values()):
            legend.append("→Room? = the likely way back, not walked")
        if self.loops:
            legend.append("↻ = walked that way and came back to the same room name: a maze or a ring,"
                          " not a dead end")
        if legend:
            lines.append("  (" + "; ".join(legend) + ")")
        return "\n".join(lines)

    def _room_line(self, room: str, here: str | None) -> str:
        spelled = room == here
        exits = []
        for d, dest in sorted(self.rooms[room].items()):
            arrow = " → " if spelled else "→"
            name = DIRECTIONS.get(d, d) if spelled else d
            if dest.endswith(INFERRED):
                exits.append(f"{name}{arrow}{dest[:-len(INFERRED)]}?")
            else:
                exits.append(f"{name}{arrow}{dest}")
        bits = []
        if exits:
            bits.append(", ".join(exits))
        # Older saves kept a direction as both an exit and a ring; the walked exit wins.
        loop = self.loops.get(room, set()) - set(self.rooms[room])
        if loop:
            # A maze can loop in every direction at once; listing eight letters costs a line of
            # the agent's context to say "it all looks the same" — so say that instead.
            shown = ", ".join(sorted(loop)) if len(loop) < 4 else f"most directions ({len(loop)})"
            bits.append("↻ " + shown)
        return ("* " if spelled else "  ") + f"{room}: " + ("; ".join(bits) or "no exits walked yet")


def _same_thing(typed: str, name: str) -> bool:
    """Whether the words the player typed can mean the thing the table calls `name`."""
    a, b = vocab.normalise(typed), vocab.normalise(name)
    if not a or not b:
        return False
    if a == b:
        return True
    return bool(re.search(rf"\b{re.escape(a)}\b", b) or re.search(rf"\b{re.escape(b)}\b", a))


# What counts as having looked at something. "look" alone is not a target: it re-reads the room.
_EXAMINE = re.compile(r"^(?:examine|x|read|open|search|inspect|look\s+at|look\s+in|smell|listen\s+to)"
                      r"\s+(.+)$", re.I)

_MAX_SCORE = re.compile(r"out of (?:a possible|a maximum of|a total of)\s+(\d+)", re.I)

# Notes are the model's long-term memory and are re-sent every turn; this is the point past
# which they stop being memory and start being context spent on prose.
NOTES_LIMIT = 2600        # the freeform journal: enough for a page of thinking
NOTEBOOK_MAX = 8          # short items, not prose — a human's margin notes
NOTEBOOK_ITEM = 120       # characters per item

# The digest: one short line per turn for the turns whose raw text has dropped out of the window.
# Bounded, because it is re-sent every turn and the game's own text is what should cost context.
DIGEST_LINES = 30         # turn lines kept; older ones fold into one span line
DIGEST_LINE_CHARS = 110   # per line, so one long command cannot eat a whole turn's budget
DIGEST_CHARS = 2400       # and a total: about 800 tokens, whichever cap bites first
_INV_CMDS = {"i", "inv", "inventory", "take inventory"}
_INV_LINE = re.compile(r"^\s*(?:an?|the|some|\d+)\s+.+", re.I)


@dataclass
class Ending:
    """One way the game ended. Games with several win states are told apart by their last words."""
    n: int
    won: bool
    line: str
    room: str | None = None
    score: int | None = None
    key: str = ""


@dataclass
class TurnLine:
    """One turn in the digest: turn number, command, room, what changed — or a fold of several.

    A fold is a turn line with no text: it stands for a span of older turns whose detail was
    dropped, keeping the only part worth context — how much happened, and when.
    """
    first: int
    last: int = 0            # 0 means this line covers exactly `first`
    text: str = ""           # "" means a folded span
    new_rooms: int = 0       # counted so a fold can be folded again without parsing its text

    @property
    def end(self) -> int:
        return self.last or self.first


@dataclass
class GameState:
    """Everything known about the game right now. One object, shown to the player and the agent."""

    game: str = ""
    goal: str = ""
    subgoal: str = ""
    notes: str = ""
    # A working notebook: short numbered items, the way a player scribbles "the key is in the shed"
    # or "go back to the locked door". Cheaper than the notes blob and easier to scan, because it is
    # a list rather than a paragraph.
    notebook: list[str] = field(default_factory=list)
    room: str | None = None
    score: int | None = None
    max_score: int | None = None
    moves: int = 0                    # moves the game reports, or our own count of commands sent
    turns: int = 0                    # agent model calls
    inventory: list[str] = field(default_factory=list)
    inventory_from_game: bool = False  # True when the interpreter told us, not parsed from text
    inventory_stale: bool = False      # a command may have changed it and we could not tell
    objects_here: list[str] = field(default_factory=list)
    # Per room, the names that have actually been examined. The interpreter's table says what is in
    # the room; this says what has been read, which is the difference the agent kept missing.
    examined: dict[str, set[str]] = field(default_factory=dict)
    object_aliases: dict[str, str] = field(default_factory=dict)   # table name -> the game's words
    valid_actions: list[str] = field(default_factory=list)
    last_output: str = ""
    automap: AutoMap = field(default_factory=AutoMap)
    # One line per turn, for turns that have aged out of the raw window: what was typed, where it
    # landed, what changed. Kept here (not in the provider) so a save carries it like the map.
    digest: list[TurnLine] = field(default_factory=list)
    digest_cap: int = DIGEST_LINES          # configurable ceiling; not part of a save
    endings: list[Ending] = field(default_factory=list)
    _ending_keys: set[str] = field(default_factory=set)
    deaths: int = 0
    restores: int = 0                 # times the player went back to a save
    won: bool = False
    game_over: bool = False
    commands: list[str] = field(default_factory=list)
    invalid_commands: int = 0
    max_score_seen: int = 0

    def apply(self, command: str | None, result: TurnResult, facts: Facts | None = None) -> dict:
        """Update from one game turn. Returns what changed: {"new_room", "score_delta", "died", ...}."""
        prev_room, prev_score = self.room, self.score or 0
        facts = facts or Facts()
        room = facts.room or result.room or self.room
        score = facts.score if facts.score is not None else result.score
        moves = facts.moves if facts.moves is not None else result.moves

        if command is not None:
            self.commands.append(command)
            self.note_examined(command, room)
            if _looks_invalid(result.text):
                self.invalid_commands += 1
        self.last_output = result.text
        self.room = room
        if score is not None:
            self.score = score
            self.max_score_seen = max(self.max_score_seen, score)
        if facts.max_score is not None:
            self.max_score = facts.max_score
        else:
            m = _MAX_SCORE.search(result.text)
            if m:
                self.max_score = int(m.group(1))
        self.moves = moves if moves is not None else self.moves + (1 if command is not None else 0)

        if command is not None and command.lower().strip() in _INV_CMDS:
            # The player asked the game, so the game's *words* are the answer. The interpreter's
            # table is authoritative about names the parser accepts but spells them badly
            # ("electricrch" for "an electric torch"), so it is only a fallback here.
            parsed = _parse_inventory(result.text)
            self.inventory = parsed or (facts.inventory or [])
            self.inventory_from_game, self.inventory_stale = True, False
        elif facts.inventory is not None:
            self._reconcile_inventory(facts.inventory)
            self.inventory_from_game, self.inventory_stale = True, False
        elif command is not None:
            self.track_inventory(command, result.text)
        if facts.objects_here is not None:
            self.objects_here = facts.objects_here
            # The table is not prose ("fountabowl"); the game's own text is. Correlate the two so
            # the reader sees the words it just read and the matcher still knows the parser's name.
            # Accumulate: an inventory reply names no scenery, so recomputing from it alone would
            # throw away the aliases learned from the room description a turn earlier.
            self.object_aliases.update(vocab.aliases(
                [n for n in self.objects_here if vocab.presentable(n)], result.text or ""))
        if facts.valid_actions is not None:
            self.valid_actions = facts.valid_actions

        new_room = self.automap.visit(room)
        if command is not None:
            self.automap.link(prev_room, command, room)
        if result.died:
            self.deaths += 1
        self.won = self.won or result.won
        # Sticky: one turn that does not re-detect the ending used to clear the flag, so a session
        # sitting at a death menu believed it was playing and never warned again.
        self.game_over = self.game_over or result.game_over
        return {
            "new_room": new_room,
            "room_changed": room != prev_room,
            "score_delta": (self.score or 0) - prev_score,
            "died": result.died,
            "won": result.won,
            "game_over": result.game_over,
        }

    def track_inventory(self, command: str, text: str) -> None:
        """Keep INVENTORY honest when the interpreter cannot read the game's memory.

        Jericho in its rich build hands us the real inventory every turn. Without it (the lite
        build, other engines, the browser) the list was only ever refreshed when the model typed
        INVENTORY, so a run that took a key twice went on believing it carried nothing. Here we
        follow the game's own replies instead: "Taken." adds what the command named, "Dropped."
        removes it, and a command that might have changed the inventory without saying so leaves the
        list *stale* — still shown, but flagged, because a wrong inventory is worse than an
        acknowledged unknown.
        """
        cmd = (command or "").strip()
        if not cmd:
            return
        verb = cmd.split()[0].lower()
        obj = _object_of(cmd)
        if _INV_EMPTY.search(text):
            self.inventory, self.inventory_from_game, self.inventory_stale = [], False, False
            return
        if verb in _TAKE_VERBS:
            self.inventory_from_game = False      # from here on the list is our recollection
            if _INV_TAKEN.search(text):
                if obj:
                    self._remember_carrying(obj)
                self.inventory_stale = False
            elif not _INV_REFUSED.search(text):
                self.inventory_stale = True
            return
        if verb in _RELEASE_VERBS:
            self.inventory_from_game = False
            if _INV_DROPPED.search(text):
                if obj:
                    self._forget_carrying(obj)
                self.inventory_stale = False
            elif not _INV_REFUSED.search(text):
                self.inventory_stale = True
            return
        if verb in _CONSUME_VERBS:
            self.inventory_from_game = False
            # Eating, burning, pouring, breaking: the object may simply stop existing.
            if obj:
                self._forget_carrying(obj)
                self.inventory_stale = False
            else:
                self.inventory_stale = True

    def _reconcile_inventory(self, names: list[str]) -> None:
        """Adopt the table's names without un-learning the ones the game spelled properly.

        The table is right about what the parser accepts and wrong about how to spell it, and it is
        re-read every turn — so a clean "an electric torch" from the game's own INVENTORY answer was
        being replaced by "electricrch" on the very next move. When a table name looks like something
        we already hold, we keep ours.
        """
        kept = []
        for name in names:
            hit = vocab.closest(name, self.inventory, cutoff=0.8)
            kept.append(hit[0] if hit else name)
        self.inventory = kept

    def _remember_carrying(self, obj: str) -> None:
        name = obj.strip()
        if not name:
            return
        # "bowl" and "fountain bowl" are the same thing; the table says which the parser knows.
        hit = vocab.closest(name, self.objects_here + self.inventory, cutoff=0.8)
        if hit and vocab.normalise(hit[0]) != vocab.normalise(name):
            name = hit[0]
        low = name.lower()
        if any(low in item.lower() or item.lower() in low for item in self.inventory):
            return
        self.inventory.append(name)

    def _forget_carrying(self, obj: str) -> None:
        low = obj.strip().lower()
        if not low:
            return
        keep = [i for i in self.inventory if not (low in i.lower() or i.lower() in low)]
        if len(keep) == len(self.inventory) and keep:
            # Named nothing we hold — maybe an adjective we did not record ("gold key" vs "key").
            keep = [i for i in self.inventory if not set(low.split()) & set(i.lower().split())]
        self.inventory = keep

    def note_ending(self, text: str, won: bool) -> Ending | None:
        """Record the ending the game just gave us. None when we have seen this exact one before.

        Two runs that both end "*** You have won ***" with the same closing scene are one ending; a
        different win state says something different at the end. That sentence — not the score, not
        the room — is what distinguishes them, so it is what we key on.
        """
        line = _ending_line(text)
        key = hashlib.sha1(f"{int(bool(won))}|{_ending_tail(text)}".encode()).hexdigest()[:12]
        if key in self._ending_keys:
            return None
        self._ending_keys.add(key)
        ending = Ending(len(self.endings) + 1, bool(won), line, self.room, self.score, key)
        self.endings.append(ending)
        return ending

    def forget_inventory(self) -> None:
        """Drop the stale list. Used when the game state changed underneath us (restore)."""
        self.inventory, self.inventory_from_game = [], False
        self.inventory_stale = False

    # ------------------------------------------------------------------ digest
    def note_turn(self, turn: int, command: str | None, room: str | None, changes: dict,
                  gained: list[str] | None = None, lost: list[str] | None = None,
                  by: str = "agent") -> None:
        """Keep one compact line for this turn: what was typed, where it landed, what changed.

        This is what replaces a turn's raw text once it leaves the window, so it is built from the
        facts STATE is built from — not from the game's prose, which is the thing being dropped.
        Deterministic and free: no second model call to summarise.
        """
        marks: list[str] = []
        if changes.get("new_room"):
            marks.append("new room")
        if changes.get("score_delta"):
            delta = changes["score_delta"]
            marks.append(f"{'+' if delta > 0 else ''}{delta} → {self.score}")
        if gained:
            marks.append("got " + ", ".join(gained))
        if lost:
            marks.append("lost " + ", ".join(lost))
        if changes.get("died"):
            marks.append("DIED")
        if changes.get("won"):
            marks.append("WON")
        elif changes.get("game_over"):
            marks.append("game over")
        typed = " ".join((command or "(nothing typed)").split())
        typed = typed[:44] + ("…" if len(typed) > 44 else "")
        line = f"T{turn} {typed}" + (f" → {room}" if room else "")
        if by == "player":
            line += " [player]"
        if marks:
            line += " (" + "; ".join(marks) + ")"
        self.digest.append(TurnLine(turn, turn, line[:DIGEST_LINE_CHARS],
                                    1 if changes.get("new_room") else 0))
        self._digest_trim()

    def _digest_trim(self, cap: int | None = None) -> None:
        """Fold the oldest turns into one span line, so the digest has a ceiling, not a slope.

        Sixteen turns of walking round a maze cost sixteen lines to say "no progress"; folding the
        oldest of them into one line keeps the shape of the history (how much happened, before
        what) for the price of a line. Two caps, because either one alone leaks: a line count says
        nothing about a page of long commands, and a character count says nothing about width.
        """
        cap = max(4, int(cap or self.digest_cap or DIGEST_LINES))
        while len(self.digest) > cap or self._digest_chars() > DIGEST_CHARS:
            over = max(0, len(self.digest) - cap)
            chunk = self.digest[:max(2, over + 1)]
            self.digest[:len(chunk)] = [TurnLine(chunk[0].first, chunk[-1].end, "",
                                                 sum(c.new_rooms for c in chunk))]

    def _digest_chars(self) -> int:
        return sum(len(e.text) if e.text else 48 for e in self.digest)

    def digest_lines(self) -> list[tuple[int, str]]:
        """(first turn, one rendered line) for everything the digest still covers, oldest first."""
        out: list[tuple[int, str]] = []
        for entry in self.digest:
            if entry.text:
                out.append((entry.first, "  " + entry.text))
            else:
                span = entry.end - entry.first + 1
                rooms = f", {entry.new_rooms} new rooms" if entry.new_rooms else ""
                out.append((entry.first, f"  T{entry.first}-T{entry.end}: {span} turns{rooms}"
                                         " — detail dropped"))
        return out

    def snapshot(self) -> dict:
        """Everything a save slot must carry. The interpreter holds the world; this holds
        what we inferred, so a restore does not resurrect the state we had after the save.
        Deaths are left out on purpose: they are a lifetime count, not a thing you can undo."""
        return {
            "score": self.score, "moves": self.moves, "room": self.room,
            "inventory": list(self.inventory), "inventory_from_game": self.inventory_from_game,
            "inventory_stale": self.inventory_stale,
            "notes": self.notes, "subgoal": self.subgoal,
            "notebook": list(self.notebook),
            # Whether the game had already ended when this was taken. Without it a restore into a
            # death screen looks like a healthy restore, which is how a session can loop forever.
            "game_over": self.game_over,
            # The map is knowledge, not world state: a fresh session adopting this save should
            # inherit what the last one mapped, rings included.
            "map": {"rooms": {r: dict(e) for r, e in self.automap.rooms.items()},
                    "order": list(self.automap.order),
                    "trail": list(self.automap.trail),
                    "loops": {r: sorted(d) for r, d in self.automap.loops.items()}},
            # So is the digest: it is what the conversation had already been told, and a new
            # session picking this save up should not start with a blank history.
            "digest": [dict(first=e.first, last=e.last, text=e.text, new_rooms=e.new_rooms)
                       for e in self.digest],
            "endings": [dict(n=e.n, won=e.won, line=e.line, room=e.room, score=e.score, key=e.key)
                        for e in self.endings],
        }

    def restore_from(self, snap: dict, keep_memory: bool = False) -> None:
        self.score = snap.get("score", self.score)
        self.moves = snap.get("moves", self.moves)
        self.room = snap.get("room", self.room)
        self.inventory = list(snap.get("inventory") or [])
        self.inventory_from_game = bool(snap.get("inventory_from_game", False))
        self.inventory_stale = bool(snap.get("inventory_stale", False))
        # Memory — notes, subgoal, notebook — is the player's, not the game's. A restore rewinds
        # the world; it must not unlearn what the agent worked out since, or every restore costs it
        # the very knowledge that made the replay worth doing. A *fresh* session restoring a save
        # does adopt the saved memory: it has none of its own yet.
        if not keep_memory:
            self.endings = [Ending(**e) for e in snap.get("endings") or []]
            self._ending_keys = {e.key for e in self.endings if e.key}
            self.notes = snap.get("notes", self.notes)
            self.subgoal = snap.get("subgoal", self.subgoal)
            if "notebook" in snap:
                self.set_notebook(list(snap.get("notebook") or []))
            if "map" in snap:
                m = snap["map"]
                self.automap = AutoMap(
                    rooms={r: dict(exits) for r, exits in (m.get("rooms") or {}).items()},
                    order=list(m.get("order") or []),
                    trail=list(m.get("trail") or []),
                    loops={r: set(dirs) for r, dirs in (m.get("loops") or {}).items()})
            if "digest" in snap:
                self.digest = [TurnLine(first=int(d.get("first") or 0), last=int(d.get("last") or 0),
                                        text=str(d.get("text") or ""),
                                        new_rooms=int(d.get("new_rooms") or 0))
                               for d in snap.get("digest") or []]
        self.won = bool(snap.get("won", False))
        # A slot taken at the end-of-game prompt restores to that prompt. Saying so is the
        # difference between "you are back in the game" and a session that cannot move.
        self.game_over = bool(snap.get("game_over", False))

    def render(self, for_agent: bool = True) -> str:
        """Compact text form. The same text goes to the agent and the side panel."""
        score = "?" if self.score is None else str(self.score)
        if self.max_score:
            score += f" / {self.max_score}"
        parts = [
            f"GOAL: {self.goal or '(none)'}",
            f"CURRENT SUBGOAL: {self.subgoal or '(none)'}",
            f"ROOM: {self.room or '(unknown)'}",
            f"SCORE: {score}    MOVES: {self.moves}    DEATHS: {self.deaths}    RESTORES: {self.restores}",
        ]
        if self.endings:
            shown = self.endings[-3:]
            more = f" (last {len(shown)} of {len(self.endings)})" if len(self.endings) > 3 else ""
            listed = "; ".join(
                f'E{e.n} {"win" if e.won else "loss"}: "{e.line}"' for e in shown)
            parts.append(f"ENDINGS SEEN: {len(self.endings)} distinct{more} — {listed}")
        if self.inventory:
            if self.inventory_from_game:
                parts.append("INVENTORY (from the game): " +
                             ", ".join(self.display_name(i) for i in self.inventory))
            else:
                # Not the game's answer, only what we remember it said. Saying so is the difference
                # between a hint the model can trust and a fact it will act on blindly.
                why = "; something may have changed it since" if self.inventory_stale else ""
                parts.append(f"INVENTORY (your reminder, not the game's answer — type INVENTORY to "
                             f"confirm{why}): " +
                             ", ".join(self.display_name(i) for i in self.inventory))
        else:
            parts.append("INVENTORY: " + ("empty (from the game)" if self.inventory_from_game
                                          else "(unknown — type INVENTORY to confirm)"))
        if self.valid_actions and for_agent:
            parts.append("SOME VALID ACTIONS HERE: " + "; ".join(self.valid_actions[:30]))
        parts.append(f"MAP ({len(self.automap.rooms)} rooms; * = you are here):\n" + (self.automap.render(self.room) or "  (nothing yet)"))
        if self.game_over:
            # In the block the agent is told to trust, not only in a NOTE that arrives once.
            parts.append("GAME OVER: yes — this game has ended. It only accepts RESTART "
                         "(or RESTORE/QUIT) until you answer its question.")
        parts.append("YOUR NOTES:\n" + self.render_notes())
        if self.notebook:
            lines = "\n".join(f" {i}. {item}" for i, item in enumerate(self.notebook, 1))
            parts.append(f"NOTEBOOK ({len(self.notebook)}/{NOTEBOOK_MAX}, numbered — rewrite the "
                         f"list to change it):\n" + lines)
        # The count of what has not been examined is a fact about this room, from the interpreter's
        # own table — not an instruction. Naming the things is what turns "explore" into a move.
        unseen = self.unexamined_here()
        if unseen:
            extra = len(self.unexamined_here(limit=99)) - len(unseen)
            listed = ", ".join(unseen) + (f" (+{extra} more)" if extra > 0 else "")
            parts.append(f"NOT LOOKED AT HERE: {listed}  (in this room; you have not examined them)")
        if self.commands:
            parts.append("LAST COMMANDS: " + " | ".join(self.commands[-8:]))
        return "\n".join(parts)

    def note_examined(self, command: str | None, room: str | None = None) -> None:
        """Remember that this room's thing was actually looked at, by any of the words for it."""
        if not command:
            return
        m = _EXAMINE.match(command.strip())
        if not m:
            return
        target = m.group(1).strip().rstrip(".")
        names = {vocab.normalise(target)}
        for table_name in self.objects_here:
            if not vocab.presentable(table_name):
                continue
            # "examine key" must count as looking at the brass key: players name part of a thing,
            # and a similarity score punishes the short word ("key" vs "brass key" scores 0.5).
            shown = self.display_name(table_name)
            if _same_thing(target, shown) or _same_thing(target, table_name):
                names.add(vocab.normalise(table_name))
                names.add(vocab.normalise(shown))
        self.examined.setdefault(room or self.room or "", set()).update(names)

    def unexamined_here(self, limit: int = 3) -> list[str]:
        """What the game says is in this room that has not been looked at, in the game's words."""
        done = self.examined.get(self.room or "", set())
        out: list[str] = []
        for table_name in self.objects_here:
            if not vocab.presentable(table_name):
                continue
            shown = self.display_name(table_name)
            if vocab.normalise(table_name) in done or vocab.normalise(shown) in done:
                continue
            if shown not in out:
                out.append(shown)
        return out[:limit]

    def display_name(self, name: str) -> str:
        """The game's own words for a table name, when we have found them; else the name itself.

        "(players_coin)" becomes "player's coin"; "fountabowl" becomes "fountain bowl". Used only for
        what a reader sees — matching still uses the parser's name.
        """
        if name in self.object_aliases:
            return self.object_aliases[name]
        # Only the interpreter's parenthesised leftovers need cleaning ("(players_coin)"); a game's
        # own "(on fire)" or "(being worn)" is information and stays.
        if name.strip().startswith("("):
            return name.strip().strip("()").replace("_", " ").strip() or name
        return name

    def set_notebook(self, items: list[str]) -> tuple[list[str], list[str]]:
        """Clean the model's notebook. Returns (kept, dropped).

        Each item is a short line, never a paragraph: the list is re-sent every turn, and an agent
        that pastes prose into it spends its context on its own notes. Full replacement, so the
        model prunes as it goes — a human does the same when the page runs out.
        """
        kept, dropped = [], []
        for raw in items or []:
            item = _clean_item(raw)
            if not item:
                continue
            if item in kept:
                continue                      # the same reminder twice helps nobody
            if len(kept) >= NOTEBOOK_MAX:
                dropped.append(item)
                continue
            kept.append(item)
        self.notebook = kept
        return kept, dropped

    def notebook_echoes_state(self) -> list[str]:
        """Notebook lines that only repeat what STATE already prints every turn.

        In a live run the notebook filled with a map ("Outside-NE-Hole-E-FountaRoom; FR tunnels...")
        and with the room's object list — all of it re-sent by the app already, and worse, stale as
        soon as the player moves. The notebook is worth space only for what STATE cannot say.
        """
        echoes = []
        for item in self.notebook:
            low = item.lower()
            if "→" in item or "->" in item or re.search(r"\b(map|exits?)\b", low):
                echoes.append(item)
                continue
            bare = re.sub(r"^(?:(?:the|a|an)\s+)?(?:map|room|here|you are)\s*[:\-]\s*", "", low).strip()
            if self.room and bare.startswith(self.room.lower()):
                echoes.append(item)
                continue
            if self.inventory and low in {i.lower() for i in self.inventory}:
                echoes.append(item)
        return echoes

    def notebook_add(self, items: list[str]) -> tuple[list[str], list[str]]:
        """Append items without re-sending the page. Returns (added, refused).

        Refusing when full, rather than evicting the oldest, is deliberate: the oldest line is
        usually the reason the agent bothered to write any of them, and silently losing it to a
        fresh trivial note is how a notebook becomes untrustworthy.
        """
        added, refused = [], []
        for raw in items or []:
            item = _clean_item(raw)
            if not item or item in self.notebook or item in added:
                continue
            if len(self.notebook) + len(added) >= NOTEBOOK_MAX:
                refused.append(item)
                continue
            added.append(item)
        self.notebook.extend(added)
        return added, refused

    def notebook_drop(self, refs: list[int | str]) -> tuple[list[str], list[int | str]]:
        """Remove items by their 1-based number in STATE, or by a word from the line.

        Returns (removed, unmatched). Referencing an item the way it is displayed is what makes
        "drop 2" safe: the numbers come straight from the rendered block.
        """
        removed, unmatched = [], []
        for ref in refs or []:
            index = None
            if isinstance(ref, int):
                index = ref - 1
            elif isinstance(ref, str) and ref.strip().isdigit():
                index = int(ref.strip()) - 1
            if index is not None:
                if 0 <= index < len(self.notebook):
                    removed.append(self.notebook.pop(index))
                else:
                    unmatched.append(ref)
                continue
            needle = str(ref).strip().lower()
            hit = next((i for i, item in enumerate(self.notebook) if needle and needle in item.lower()), None)
            if hit is None:
                unmatched.append(ref)
            else:
                removed.append(self.notebook.pop(hit))
        return removed, unmatched

    def render_notes(self, limit: int = NOTES_LIMIT) -> str:
        """The model's own memory, kept to a size that cannot crowd out the game itself.

        Notes are rewritten wholesale each turn, so an agent that keeps appending will otherwise
        spend its context on its own prose by the middle of a long game.
        """
        text = (self.notes or "").strip()
        if not text:
            return "(empty)"
        if len(text) <= limit:
            return text
        return (f"{text[:limit].rstrip()}\n"
                f"…(your notes were cut at {limit} characters — rewrite them shorter, "
                f"keeping only what you still need)")


_INVALID = re.compile(
    r"(i don'?t (know|understand)|that'?s not a verb|you can'?t see any such|"
    r"i only understood you as far as|not something you need to refer to|"
    r"you used the word .* in a way that i don'?t understand|i beg your pardon|what do you want to)",
    re.I,
)


def _looks_invalid(text: str) -> bool:
    return bool(_INVALID.search(text[:300]))


def _clean_item(raw: object) -> str:
    """One notebook line: whitespace collapsed, truncated, never empty."""
    item = " ".join(str(raw).split())
    if len(item) > NOTEBOOK_ITEM:
        item = item[: NOTEBOOK_ITEM - 1].rstrip() + "…"
    return item


# Public name: the session needs the same judgement when it decides whether to tell the model that
# the command was rejected by the game's vocabulary rather than by its own reasoning.
looks_invalid = _looks_invalid


# Verbs that move things into and out of the player's hands, and the words games use to confirm it.
_TAKE_VERBS = {"take", "get", "grab", "pick", "buy", "steal", "wear", "wield", "remove"}
_RELEASE_VERBS = {"drop", "put", "place", "give", "throw", "discard", "insert"}
_CONSUME_VERBS = {"eat", "drink", "consume", "break", "burn", "light", "cut", "fill", "empty", "pour",
                  "smash", "destroy", "throw"}
_INV_TAKEN = re.compile(r"\b(taken?|you (?:take|pick up|get|now have|are now carrying)|"
                        r"ok(?:ay)?,? you (?:take|pick|now have))\b", re.I)
_INV_DROPPED = re.compile(r"\b(dropped?|you (?:drop|put|place|give|throw|discard)|"
                          r"you are (?:no longer|not) carrying)\b", re.I)
_INV_EMPTY = re.compile(r"(empty[- ]handed|carrying nothing|not carrying anything|have nothing)", re.I)
_INV_CLAUSE = re.compile(r"^(in addition,?\s*)?(you are carrying|you have|you're carrying|you are wearing|"
                         r"you're wearing|grunk have|carrying)(\s+in (?:your|my) hand)?\s*:?\s*", re.I)
_INV_DETERMINERS = {"a", "an", "the", "some", "your", "my", "his", "her", "its", "two", "three",
                    "four", "five", "several", "many", "pair", "set"}
_INV_REFUSED = re.compile(r"(can'?t|cannot|won'?t fit|(?:not|hardly) portable|too heavy|"
                          r"already (?:have|carrying)|don'?t have|not holding|nothing to)", re.I)


def _object_of(command: str) -> str | None:
    """The thing a command acts on: "take the brass key from the purse" -> "brass key"."""
    words = command.split()
    if len(words) < 2:
        return None
    if words[0].lower() == "pick" and len(words) > 2 and words[1].lower() == "up":
        words = words[2:]
    else:
        words = words[1:]
    stop = {"in", "into", "on", "onto", "from", "with", "to", "at", "for", "under", "behind", "off"}
    kept: list[str] = []
    for word in words:
        if word.lower() in stop:
            break
        kept.append(word)
    while kept and kept[0].lower() in {"the", "a", "an", "my", "your", "his", "her", "its"}:
        kept.pop(0)
    return " ".join(kept).strip().rstrip(".,") or None


_MENU_CUT = re.compile(r"(would you like to|do you want to|\(?type restart|restart, restore)", re.I)


def _ending_tail(text: str) -> str:
    """Everything the game said, minus the restart menu, as one lowercased string.

    Two wins that share "*** You have won ***" but differ in the scene that follows are different
    endings, so the whole tail is compared — not the marked line, which is often boilerplate.
    """
    body = text or ""
    cut = _MENU_CUT.search(body)
    if cut:
        body = body[:cut.start()]
    return " ".join(body.split()).lower()[-400:]


def _ending_line(text: str) -> str:
    """One line for the list: the game's marked closing line, plus the sentence after it."""
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    marked = [i for i, line in enumerate(lines) if "***" in line]
    if marked:
        i = marked[-1]
        line = lines[i].replace("*", "").strip()
        extra = next((l for l in lines[i + 1:] if "***" not in l and not _MENU_CUT.search(l)), "")
        return (f"{line} — {extra}" if extra else line)[:120]
    return (max(lines[-3:] or [""], key=len))[:120]


def _parse_inventory(text: str) -> list[str]:
    """Read an inventory reply into items.

    Splitting on commas is not safe, and measuring says so: over the twenty bundled games the
    replies that list several items almost never use commas for it — they use a colon and one
    indented line per item (905, Balances, Curses, Lost Pig). Scored against hand-labelled replies,
    comma-splitting recovered 19% of the items; the rule below recovers all of them.

    The rule is a boundary test, not a punctuation test: a new item begins at a line start, or after
    a comma/and when the next word is a determiner ("a", "your", "three"). Parentheses are never
    split (a torch can be "(providing light and closed)"), a sentence end closes the list, and
    "; in addition, you have in your hand X" is a second clause of the same list.
    """
    if _INV_EMPTY.search(text):
        return []
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return []
    if lines[0].rstrip().endswith(":"):
        items = []
        for line in lines[1:]:
            if not line.startswith((" ", "\t")):
                break
            items.append(line.strip())
        if items:
            return items
    body = re.split(r"(?<=[.!?])\s+(?=[A-Z(\[])", lines[0].strip())[0]
    clauses = [_INV_CLAUSE.sub("", c.strip()) for c in body.split(";") if c.strip()]
    body = " , ".join(c for c in clauses if c)
    parts: list[str] = []
    buf = ""
    depth = 0
    for i, ch in enumerate(body):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        buf += ch
        if depth:
            continue
        and_at = body[i:i + 5].lower() == " and "
        if ch != "," and not and_at:
            continue
        rest = body[i + 5:] if and_at else body[i + 1:]
        word = re.match(r"\s*([A-Za-z']+)", rest)
        if word and word.group(1).lower() in _INV_DETERMINERS:
            parts.append(buf.rstrip(", "))
            buf = ""
    parts.append(buf)
    out = []
    for part in parts:
        item = re.sub(r"^(?:and|or)\s+", "", part.strip(" .;,"))
        if item and item.lower() != "nothing":
            out.append(item)
    return out


def _clean_item(raw: object) -> str:
    """One notebook line: whitespace collapsed, truncated, never empty."""
    item = " ".join(str(raw).split())
    if len(item) > NOTEBOOK_ITEM:
        item = item[: NOTEBOOK_ITEM - 1].rstrip() + "…"
    return item


# Public name: the session needs the same judgement when it decides whether to tell the model that
# the command was rejected by the game's vocabulary rather than by its own reasoning.





