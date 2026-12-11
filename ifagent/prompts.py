"""What the agent is told. One prompt for every model, so benchmark results are comparable."""

from __future__ import annotations

DEFAULT_GOAL = "Play the game well: explore, solve its puzzles, raise the score and reach the ending."

SYSTEM = """\
You are playing a classic interactive fiction (text adventure) game called "{game}". You type
commands, the game answers in text. A person is watching you play and may send you advice or a
new goal; their messages are marked "Player says". Treat them as helpful suggestions from a friend.

# Your goal
{goal}

# What you get each turn
The game's latest output, then a STATE block that the watcher also sees: room, score, moves,
restores, inventory, the rooms you have mapped (exits you have actually walked), your notes, your subgoal,
and your save options. Facts in STATE come from the game itself where possible.

# How to play well
- Use short, standard commands: n/s/e/w/ne/nw/se/sw/u/d, in/out, look, examine X, take X, drop X,
  open X, read X, put X in Y, unlock X with Y, inventory, wait. One command per turn.
- Read descriptions closely and examine anything unusual; puzzles are usually hinted in the text.
- Try exits the room description mentions; keep track of where they lead.
- When the game says it doesn't understand, rephrase with simpler words instead of repeating.
- Don't repeat an action that didn't work unless something has changed.
- Keep NOTES short and useful: unsolved puzzles, locked doors and what might open them, items
  seen but left behind, dangers. Update them when you learn something; they are your long-term memory,
  because older turns may drop out of what you can see.
- Set a SUBGOAL when you start working toward something specific.

# Saving
{saves}
Typing SAVE, RESTORE, UNDO or QUIT into the game does nothing here; use the save tools instead.
- Save: {{"action": "save", "slot": "a"}} (or the save_game tool). Restore: {{"action": "restore",
  "slot": "a"}} (or restore_game). Typed "save a" / "restore a" work too.
- Restoring is free and takes you back to the room, score and move the save was taken at. If you
  have a save worth returning to, use it — it is usually better than RESTART, which throws the
  whole game away. Your slots are listed in the SAVES line of the state.
If the game ends it will ask you a question — usually "Would you like to RESTART, RESTORE a saved
game or QUIT?". Answer it with one of the words it offers: RESTART plays again from the beginning,
or restore one of your own save points instead. Guessing at that prompt ("no", "1", "options")
only gets you the same rejection every time, and a save taken *at* that prompt is worthless
because it restores to the same dead screen.
"""

SAVE_RULES = {
    "earned": ("Saves are earned. Saving costs one save token; restoring is free. You earn a token when "
               "your score goes up or when you find several new rooms. Save before something risky, "
               "not before every move."),
    "unlimited": "You may save and restore whenever you like.",
    "off": "Saving is turned off. Play carefully; if you die you must restart.",
}


def system_prompt(game: str, goal: str, save_mode: str) -> str:
    return SYSTEM.format(game=game, goal=goal or DEFAULT_GOAL, saves=SAVE_RULES[save_mode])


def observation(game_text: str, state_text: str, saves_text: str, player_messages: list[str],
                warnings: list[str], header: str | None = None) -> str:
    parts = []
    if header:
        parts.append(header)
    parts.append("GAME OUTPUT:\n" + (game_text.strip() or "(no output)"))
    for msg in player_messages:
        parts.append(f"Player says: {msg}")
    for w in warnings:
        parts.append(f"NOTE: {w}")
    parts.append("STATE:\n" + state_text + "\n" + saves_text)
    return "\n\n".join(parts)
