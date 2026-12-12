"""What a save slot has to carry, and who is allowed to count a restore."""

from ifagent.backends.base import Facts, TurnResult
from ifagent.saves import SaveBank
from ifagent.state import NOTEBOOK_ITEM, NOTEBOOK_MAX, NOTES_LIMIT, GameState


def state_with_game(inventory: list[str], score: int = 10, moves: int = 7) -> GameState:
    s = GameState(game="testgame")
    s.room, s.score, s.moves = "Tool Shed", score, moves
    s.inventory, s.inventory_from_game = list(inventory), True
    s.notes, s.subgoal = "key fits the door", "unlock it"
    return s


def test_snapshot_carries_inventory_not_just_score_and_moves():
    s = state_with_game(["brass key"])
    snap = s.snapshot()
    assert snap["inventory"] == ["brass key"]
    assert snap["score"] == 10 and snap["moves"] == 7


def test_restore_from_undoes_what_happened_after_the_save():
    s = state_with_game(["brass key"])
    snap = s.snapshot()

    # after the save: dropped the key, died, scored a point
    s.inventory = []
    s.deaths += 1
    s.score = 11
    s.moves = 19
    s.won, s.game_over = True, True

    s.restore_from(snap)
    assert s.inventory == ["brass key"]
    assert (s.score, s.moves) == (10, 7)
    assert s.deaths == 1          # deaths are lifetime, a restore does not un-die you
    assert not s.won and not s.game_over


def test_old_saves_without_inventory_do_not_resurrect_a_stale_list():
    s = state_with_game(["brass key"])
    s.restore_from({"score": 1, "moves": 2})       # shape from before this change
    assert s.inventory == [] and s.inventory_from_game is False


def test_inventory_read_from_the_game_beats_the_parsed_list():
    s = state_with_game([])
    s.inventory, s.inventory_from_game = ["stale"], False
    s.forget_inventory()
    assert s.inventory == [] and s.render().count("INVENTORY: (unknown") == 1


def test_render_reports_restores_next_to_score_and_moves():
    s = state_with_game(["brass key"])
    s.restores = 3
    line = s.render().splitlines()[3]
    assert "SCORE: 10" in line and "MOVES: 7" in line and "RESTORES: 3" in line


def test_looking_a_slot_up_is_not_a_restore():
    bank = SaveBank(mode="unlimited")
    bank.save("a", snapshot=("snap", {}), room="Tool Shed", score=1, moves=2)
    bank.get("a")
    bank.get("a")
    assert bank.restores_made == 0


def test_long_notes_are_cut_so_they_cannot_crowd_out_the_game():
    s = state_with_game(["lantern"])
    s.notes = "clue: " * 800          # 4800 characters of the model's own prose
    rendered = s.render()
    assert len(rendered) < NOTES_LIMIT + 900, "the state block must stay bounded"
    assert "rewrite them shorter" in rendered, "the model has to be told, or it will just re-append"


def test_notes_below_the_limit_are_left_alone():
    s = state_with_game(["lantern"])
    s.notes = "the key fits the door\nlamp oil is in the cellar"
    rendered = s.render()
    assert "the key fits the door" in rendered
    assert "rewrite them shorter" not in rendered


def test_a_snapshot_knows_whether_the_game_had_ended():
    s = state_with_game([])
    s.game_over = True
    snap = s.snapshot()
    s.game_over = False
    s.restore_from(snap)
    assert s.game_over is True, "a restore into a death screen must not look like a live game"


def test_an_old_save_without_the_flag_still_restores_as_playable():
    s = state_with_game([])
    s.game_over = True
    s.restore_from({"score": 1, "moves": 2, "room": "Shed"})
    assert s.game_over is False


def test_the_ending_question_is_quoted_not_guessed():
    from ifagent.backends.base import menu_prompt

    death = ("*** Thanks for playing! ***\n\n"
             "Would you like to RESTART, RESTORE a saved game or QUIT?")
    assert menu_prompt(death) == "Would you like to RESTART, RESTORE a saved game or QUIT?"
    assert menu_prompt("You can't go that way.") is None


def a_notebook(*items):
    s = state_with_game(["lantern"])
    s.set_notebook(list(items))
    return s


def test_the_notebook_is_a_short_numbered_list_not_a_log():
    s = a_notebook("brass key is in the shed", "the well kills you")
    rendered = s.render()
    assert "NOTEBOOK (2/8" in rendered
    assert " 1. brass key is in the shed" in rendered
    assert " 2. the well kills you" in rendered


def test_the_notebook_cannot_grow_past_its_page():
    s = state_with_game([])
    kept, dropped = s.set_notebook([f"item {i}" for i in range(1, 12)])
    assert len(kept) == NOTEBOOK_MAX
    assert len(dropped) == 11 - NOTEBOOK_MAX, "the model must be told what it lost, or it repeats it"


def test_a_notebook_item_is_one_line_and_never_a_paragraph():
    s = state_with_game([])
    kept, _ = s.set_notebook(["  the   key\nis in the   shed  ", "x" * 400])
    assert kept[0] == "the key is in the shed", "newlines and runs of spaces collapse to one line"
    assert len(kept[1]) == NOTEBOOK_ITEM
    assert kept[1].endswith("…")


def test_the_same_reminder_twice_is_kept_once():
    s = state_with_game([])
    kept, _ = s.set_notebook(["take the key", "take the key ", "  take  the key"])
    assert kept == ["take the key"]


def test_the_notebook_survives_a_save_and_a_restore():
    s = a_notebook("brass key is in the shed")
    snap = s.snapshot()
    s.set_notebook([])
    s.restore_from(snap)
    assert s.notebook == ["brass key is in the shed"]


def test_adding_an_item_leaves_the_others_alone():
    s = state_with_game([])
    s.set_notebook(["brass key in the shed", "well kills you"])
    added, refused = s.notebook_add(["shopkeeper wants the leaflet"])
    assert added == ["shopkeeper wants the leaflet"] and not refused
    assert s.notebook == ["brass key in the shed", "well kills you", "shopkeeper wants the leaflet"]


def test_a_full_notebook_refuses_new_items_rather_than_eating_old_ones():
    s = state_with_game([])
    s.set_notebook([f"item {i}" for i in range(1, NOTEBOOK_MAX + 1)])
    before = list(s.notebook)
    added, refused = s.notebook_add(["one more"])
    assert added == [] and refused == ["one more"]
    assert s.notebook == before, "an old line is never overwritten by a fresh one without being asked"


def test_adding_the_same_line_twice_is_a_no_op():
    s = state_with_game([])
    s.set_notebook(["brass key in the shed"])
    added, _ = s.notebook_add(["brass key in the shed"])
    assert added == [] and s.notebook == ["brass key in the shed"]


def test_items_can_be_dropped_by_their_number():
    s = state_with_game([])
    s.set_notebook(["one", "two", "three"])
    removed, unmatched = s.notebook_drop([2])
    assert removed == ["two"] and unmatched == []
    assert s.notebook == ["one", "three"]


def test_items_can_be_dropped_by_a_word_from_the_line():
    s = state_with_game([])
    s.set_notebook(["brass key in the shed", "well kills you"])
    removed, unmatched = s.notebook_drop(["WELL"])
    assert removed and "well" in removed[0].lower()
    assert s.notebook == ["brass key in the shed"]
    assert unmatched == []


def test_dropping_something_that_is_not_there_says_so():
    s = state_with_game([])
    s.set_notebook(["one"])
    removed, unmatched = s.notebook_drop([7, "elephant"])
    assert removed == [] and unmatched == [7, "elephant"]
    assert s.notebook == ["one"]


def test_numbers_are_taken_as_shown_in_the_block():
    # "2" in STATE is the second line, not the third: the block is 1-based.
    s = state_with_game([])
    s.set_notebook(["first", "second"])
    s.notebook_drop(["1"])
    assert s.notebook == ["second"]


def test_going_back_to_a_save_keeps_what_the_agent_learned_after_it():
    # A restore rewinds the world, not the player's memory: the whole point of going back is to
    # arrive knowing what went wrong.
    s = a_notebook("brass key in the shed")
    snap = s.snapshot()
    s.notes = "the key opens the shed, not the cellar"
    s.notebook_add(["the well kills you", "shed is north of the garden"])
    s.restore_from(snap, keep_memory=True)
    assert s.notebook == ["brass key in the shed", "the well kills you",
                          "shed is north of the garden"]
    assert s.notes == "the key opens the shed, not the cellar", "notes are memory too"


def test_a_new_session_restoring_a_save_adopts_its_notebook():
    s = a_notebook("brass key in the shed")
    snap = s.snapshot()
    fresh = state_with_game([])
    fresh.set_notebook([])
    fresh.restore_from(snap)                       # nothing of its own yet
    assert fresh.notebook == ["brass key in the shed"]


def test_taking_something_shows_up_without_typing_inventory():
    # The live i-0 run: three "Taken." and the STATE still said the inventory was unknown.
    s = state_with_game([])
    s.apply("take purse", TurnResult(text="Taken."), Facts())
    s.apply("take key", TurnResult(text="Taken."), Facts())
    assert s.inventory == ["purse", "key"]
    assert not s.inventory_stale
    line = next(l for l in s.render().splitlines() if l.startswith("INVENTORY"))
    assert "purse, key" in line
    assert "reminder" in line and "type INVENTORY to confirm" in line, \
        "the list is our memory of the game, not the game's answer"


def test_dropping_something_takes_it_out_again():
    s = state_with_game([])
    s.apply("take key", TurnResult(text="Taken."), Facts())
    s.apply("drop key", TurnResult(text="Dropped."), Facts())
    assert s.inventory == []


def test_an_item_that_cannot_be_taken_is_not_added():
    s = state_with_game([])
    s.apply("take house", TurnResult(text="That's hardly portable."), Facts())
    assert s.inventory == []
    assert not s.inventory_stale


def test_a_command_that_might_have_changed_it_is_flagged_rather_than_guessed():
    s = state_with_game([])
    s.apply("take key", TurnResult(text="Taken."), Facts())
    s.apply("put key in box", TurnResult(text="The key slides out of sight."), Facts())
    assert s.inventory_stale, "we no longer know, and saying so is better than being wrong"
    line = next(l for l in s.render().splitlines() if l.startswith("INVENTORY"))
    assert "may have changed it since" in line and "type INVENTORY to confirm" in line


def test_the_interpreter_wins_when_it_can_see_the_inventory():
    s = state_with_game([])
    f = Facts()
    f.inventory = ["lamp"]
    s.apply("look", TurnResult(text="Garden."), f)
    assert s.inventory == ["lamp"] and s.inventory_from_game and not s.inventory_stale


def test_typing_inventory_clears_the_stale_flag():
    s = state_with_game([])
    s.apply("put key in box", TurnResult(text="Ok."), Facts())
    assert s.inventory_stale
    s.apply("inventory", TurnResult(text="You are carrying a lamp."), Facts())
    assert not s.inventory_stale


def test_the_stale_flag_survives_a_save_and_a_restore():
    s = state_with_game([])
    s.apply("take key", TurnResult(text="Taken."), Facts())
    s.apply("put key in box", TurnResult(text="Ok."), Facts())
    snap = s.snapshot()
    fresh = state_with_game([])
    fresh.restore_from(snap)
    assert fresh.inventory_stale


# Real replies, taken from the bundled games by typing INVENTORY in each one. Comma-splitting gets
# 19% of these items; the boundary rule gets all of them, so they stay here as the regression corpus.
INVENTORY_REPLIES = [
    ("You are carrying:\n  some soiled clothing (being worn)\n  a gold watch (being worn)\n\n"
     "The phone rings.",
     ["some soiled clothing (being worn)", "a gold watch (being worn)"]),
    ("You are carrying:\n  a spell book\n  a silver coin\n  a magic burin",
     ["a spell book", "a silver coin", "a magic burin"]),
    ("You are carrying:\n  a chocolate biscuit\n  an electric torch (providing light and closed)\n"
     "  a crumpled piece of paper",
     ["a chocolate biscuit", "an electric torch (providing light and closed)",
      "a crumpled piece of paper"]),
    ("Grunk have:\n  torch (on fire)\n  pants (Grunk wearing them)",
     ["torch (on fire)", "pants (Grunk wearing them)"]),
    ("You are wearing your wedding ring, your trenchcoat and your clothes; in addition, you have in "
     "your hand your umbrella.\n\nThe pockets of your trenchcoat are empty.",
     ["your wedding ring", "your trenchcoat", "your clothes", "your umbrella"]),
    ("You are carrying a quill pen.", ["a quill pen"]),
    ("You're carrying nothing. You're wearing your T-shirt and a pair of cut-offs.", []),
    ("You are carrying nothing.", []),
]


def test_real_inventory_replies_are_read_item_by_item():
    from ifagent.state import _parse_inventory
    for text, want in INVENTORY_REPLIES:
        assert _parse_inventory(text) == want, text


def test_a_comma_inside_an_item_is_not_a_separator():
    from ifagent.state import _parse_inventory
    # "in addition," is prose, not an item boundary; parentheses protect the torch's description.
    got = _parse_inventory("You are carrying a torch (off, and battered), a rope and a knife.")
    assert got == ["a torch (off, and battered)", "a rope", "a knife"]


def test_asking_inventory_gives_an_answer_not_another_unknown():
    # Typed INVENTORY, the game answered "nothing", and STATE still said "unknown — type INVENTORY
    # to confirm", which is exactly the loop that teaches a model to keep asking.
    s = state_with_game([])
    s.apply("inventory", TurnResult(text="You're carrying nothing."), Facts())
    assert s.inventory == [] and s.inventory_from_game
    assert "empty (from the game)" in s.render()
    s.apply("look", TurnResult(text="Tool Shed."), Facts())
    assert s.inventory_from_game, "a look cannot change what you carry"


def test_endings_are_told_apart_by_their_last_scene_not_their_marker():
    # Two wins share "*** You have won ***"; the scene after it is what makes them different.
    menu = "\n\nWould you like to RESTART, RESTORE a saved game or QUIT?"
    s = state_with_game([])
    first = s.note_ending("*** You have won ***\nYou escape with the map." + menu, True)
    assert first is not None and first.won and first.n == 1
    assert s.note_ending("*** You have won ***\nYou escape with the map." + menu, True) is None, \
        "the same ending is not new"
    second = s.note_ending("*** You have won ***\nYou drift away in the balloon." + menu, True)
    assert second is not None and second.n == 2
    death = s.note_ending("*** You have died ***\nThe well swallows you." + menu, False)
    assert death is not None and not death.won
    line = next(l for l in s.render().splitlines() if l.startswith("ENDINGS"))
    assert "3 distinct" in line and "balloon" in line


def test_endings_survive_a_save_and_a_restore():
    s = state_with_game([])
    s.note_ending("*** You have died ***\nThe well swallows you.", False)
    fresh = state_with_game([])
    fresh.restore_from(s.snapshot())
    assert len(fresh.endings) == 1
    assert fresh.note_ending("*** You have died ***\nThe well swallows you.", False) is None, \
        "a restored ending is still an ending we have seen"


def test_the_object_table_is_not_shown_but_is_used_to_name_things():
    s = state_with_game([])
    s.apply("look", TurnResult(text="A fountain bowl sits on the floor of the cave."),
            Facts(objects_here=["fountabowl", "(missingCave)", "pig"]))
    rendered = s.render()
    assert "OBJECTS HERE" not in rendered, "the raw table is noise the model started copying"
    assert "fountabowl" not in rendered
    assert s.object_aliases["fountabowl"] == "fountain bowl"
    # and the alias is what a reader sees
    s.inventory, s.inventory_from_game = ["fountabowl"], True
    assert "fountain bowl" in s.render()


def test_taking_a_thing_records_the_games_own_name_for_it():
    s = state_with_game([])
    s.apply("look", TurnResult(text="A fountain bowl sits on the floor."),
            Facts(objects_here=["fountabowl"]))
    s.apply("take bowl", TurnResult(text="Taken."), Facts(objects_here=["fountabowl"]))
    assert s.inventory == ["fountabowl"], "one object, the name the parser knows"


def test_vocab_matches_what_a_person_would_call_it():
    from ifagent import vocab
    assert vocab.alias("fountabowl", "A fountain bowl sits on the floor.") == "fountain bowl"
    assert vocab.alias("(players_coin)", "The player's coin glints.") == "player's coin"
    assert not vocab.presentable("(missingOutside)")
    assert vocab.closest("lantern", ["lamp", "brass lantern"])[0] == "brass lantern"
    assert vocab.closest("pig", ["pig"]) == ("pig", 1.0)


def test_a_ring_of_rooms_is_not_a_dead_end():
    """In a forest maze every cell prints the same name. Dropping those edges said "no exits"."""
    s = state_with_game([])
    s.automap.visit("In Forest")
    for d in ("north", "south", "west"):
        s.automap.link("In Forest", d, "In Forest")
    s.automap.link("In Forest", "east", "At End Of Road")
    line = next(l.strip() for l in s.render().splitlines() if l.strip().startswith("In Forest"))
    assert "east→At End Of Road" in line
    assert "↻ north, south, west" in line, line
    assert "a maze or a ring" in s.render()


def test_the_map_and_its_rings_survive_a_save():
    s = state_with_game([])
    s.automap.link("In Forest", "north", "In Forest")
    s.automap.link("In Forest", "east", "At End Of Road")
    fresh = state_with_game([])
    fresh.automap = __import__("ifagent.state", fromlist=["AutoMap"]).AutoMap()
    fresh.restore_from(s.snapshot())
    assert fresh.automap.loops["In Forest"] == {"north"}
    assert fresh.automap.rooms["In Forest"]["east"] == "At End Of Road"


def test_a_room_that_loops_in_every_direction_says_so_in_short():
    s = state_with_game([])
    for d in ("north", "south", "east", "west", "up", "down"):
        s.automap.link("In Forest", d, "In Forest")
    line = next(l for l in s.render().splitlines() if "In Forest" in l)
    assert "↻ most directions (6)" in line, line


def test_state_names_what_is_here_and_has_not_been_looked_at():
    s = state_with_game([])
    s.room = "Tool Shed"
    s.apply(None, TurnResult(text="A tool shed. A brass key is here."),
            Facts(objects_here=["brass key", "grate", "(missingThing)"]))

    line = next(l for l in s.render().splitlines() if l.startswith("NOT LOOKED AT HERE"))
    assert "brass key" in line and "grate" in line
    assert "missing" not in line, "the interpreter's junk names must not reach the agent"

    s.apply("examine key", TurnResult(text="Brass, and worn."), Facts(objects_here=["brass key", "grate"]))
    line = next(l for l in s.render().splitlines() if l.startswith("NOT LOOKED AT HERE"))
    assert "brass key" not in line and "grate" in line, line


def test_looking_at_something_in_one_room_does_not_count_in_another():
    s = state_with_game([])
    s.room = "Tool Shed"
    s.apply("examine grate", TurnResult(text="Rusty."), Facts(objects_here=["grate"]))
    s.room = "Cellar"
    s.apply(None, TurnResult(text="A cellar."), Facts(objects_here=["grate"]))
    line = next(l for l in s.render().splitlines() if l.startswith("NOT LOOKED AT HERE"))
    assert "grate" in line, "a grate in the cellar is not the grate in the shed"


def test_the_reminder_names_a_few_things_and_counts_the_rest():
    s = state_with_game([])
    s.room = "Hall"
    names = ["brass key", "grate", "lamp", "rope", "mirror"]
    s.apply(None, TurnResult(text="A hall."), Facts(objects_here=names))
    line = next(l for l in s.render().splitlines() if l.startswith("NOT LOOKED AT HERE"))
    assert "(+2 more)" in line, line
    assert line.count(",") == 2, line


# ----------------------------------------------------------------- the digest: a log, not the state
def test_an_aged_out_turn_becomes_one_line_of_command_room_and_change():
    s = state_with_game([])
    s.note_turn(3, "n", "Tool Shed", {"new_room": True, "score_delta": 0})
    s.note_turn(4, "take key", "Tool Shed", {"score_delta": 1, "new_room": False},
                gained=["brass key"])
    lines = [text.strip() for _, text in s.digest_lines()]
    assert lines[0] == "T3 n → Tool Shed (new room)", lines
    assert "take key" in lines[1] and "+1 → 10" in lines[1] and "got brass key" in lines[1], lines


def test_the_digest_reports_a_death_and_the_end_of_the_game():
    s = state_with_game([])
    s.note_turn(7, "jump", "Cliff", {"died": True, "game_over": True})
    assert "DIED" in s.digest_lines()[0][1] and "game over" in s.digest_lines()[0][1]


def test_a_players_own_command_is_marked_as_theirs():
    s = state_with_game([])
    s.note_turn(5, "look", "Hall", {}, by="player")
    assert "[player]" in s.digest_lines()[0][1]


def test_the_digest_is_capped_by_folding_the_oldest_turns_into_one_line():
    s = state_with_game([])
    s.digest_cap = 8
    for turn in range(1, 41):
        s.note_turn(turn, f"n{turn}", f"Room{turn}", {"new_room": True})
    assert len(s.digest) <= 8, len(s.digest)
    first, text = s.digest_lines()[0]
    assert first == 1, "the fold still starts where the history starts"
    assert "turns" in text and "detail dropped" in text, text
    # what is left is the recent end, still spelled out
    assert any(f"T40 n40" in line for _, line in s.digest_lines())


def test_a_fold_counts_the_new_rooms_it_swallows():
    s = state_with_game([])
    s.digest_cap = 4
    for turn in range(1, 7):
        s.note_turn(turn, "n", f"Room{turn}", {"new_room": True})
    folds = [e for e in s.digest if not e.text]
    assert folds and folds[0].new_rooms >= 1
    assert "new room" in s.digest_lines()[0][1], s.digest_lines()


def test_the_digest_is_bounded_in_characters_as_well_as_lines():
    s = state_with_game([])
    s.digest_cap = 40
    s.note_turn(1, "take " + "x" * 200, "Hall", {})
    assert len(s.digest_lines()[0][1]) < 130, s.digest_lines()[0]


def test_the_digest_survives_a_save_and_a_restore():
    s = state_with_game([])
    s.note_turn(2, "n", "Tool Shed", {"new_room": True})
    snap = s.snapshot()
    s.note_turn(3, "s", "Garden", {})
    fresh = state_with_game([])
    fresh.restore_from(snap)
    assert [t for t, _ in fresh.digest_lines()] == [2]
    # an in-session restore keeps the conversation it has already had: the log is not rewound
    s.restore_from(snap, keep_memory=True)
    assert [t for t, _ in s.digest_lines()] == [2, 3]


# ----------------------------------------------------------------- the map: now, here, and how you got here
def test_the_room_you_are_in_is_listed_first_with_its_exits_spelled_out():
    s = state_with_game([])
    s.automap.link("Garden", "north", "Tool Shed")
    line = next(l for l in s.render().splitlines() if l.startswith("* Tool Shed"))
    assert "south → Garden" in line, line


def test_the_map_shows_the_trail_you_walked_to_get_here():
    s = state_with_game([])
    for cmd, src, dst in [("n", "Garden", "Hall"), ("e", "Hall", "Kitchen")]:
        s.automap.link(src, cmd, dst)
    assert "walked: Garden → Hall → Kitchen" in s.render()


def test_a_forty_room_map_is_capped_and_says_what_it_left_out():
    s = state_with_game([])
    for i in range(40):
        s.automap.link(f"Room{i}", "north", f"Room{i + 1}")
    s.room = "Room40"
    text = s.render()
    map_lines = text.split("MAP", 1)[1].split("YOUR NOTES", 1)[0].strip().splitlines()
    assert 10 <= len(map_lines) <= 18, map_lines
    assert next(l for l in map_lines if l.startswith("* ")).startswith("* Room40"), map_lines
    assert any("earlier rooms" in line for line in map_lines), map_lines


def test_the_likely_way_back_is_marked_as_not_walked():
    s = state_with_game([])
    s.automap.visit("Garden")
    s.automap.link("Garden", "north", "Tool Shed")
    shed = next(l for l in s.render().splitlines() if "Tool Shed:" in l)
    assert "Garden?" in shed and "→" in shed, shed   # the way back is inferred, not walked


def test_the_trail_survives_a_save_like_the_rooms_do():
    s = state_with_game([])
    s.automap.link("Garden", "north", "Tool Shed")
    fresh = state_with_game([])
    fresh.restore_from(s.snapshot())
    assert fresh.automap.trail == ["Garden", "Tool Shed"]


def test_a_ring_that_later_really_leads_somewhere_is_not_reported_as_both():
    """The real i-0 map said "out→Roadside; ↻ out" once the car door was open."""
    s = state_with_game([])
    s.room = "In your car"
    s.automap.link("In your car", "out", "In your car")     # still buckled in: same room
    assert s.automap.loops["In your car"] == {"out"}
    s.automap.link("In your car", "out", "Roadside")        # door open: it is an exit now
    line = next(l for l in s.render().splitlines() if l.startswith("* In your car"))
    assert "Roadside" in line and "↻" not in line, line
    assert "In your car" not in s.automap.loops


def test_a_room_with_only_a_ring_still_reads_as_a_sentence():
    s = state_with_game([])
    s.room = "In your car"
    s.automap.link("In your car", "out", "In your car")
    line = next(l for l in s.render().splitlines() if l.startswith("* In your car"))
    assert line == "* In your car: ↻ out", line
