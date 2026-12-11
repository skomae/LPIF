"""The repetition guard's table of cases — the same table as web/test/loops.test.mjs."""

from ifagent import loops


def turns(cmd, text, n):
    return [{"cmd": cmd, "text": text} for _ in range(n)]


A = "You are standing in a field. A red minivan roars past."
A2 = "You are standing in a field."


def test_containment_sees_through_a_random_sentence():
    # The old key compared the whole response exactly, so this never matched.
    assert loops.similarity(A, A2) > 0.85
    assert loops.similarity(A, A2) > loops.similarity(A, "It is too dark to see.")
    assert loops.similarity("", "anything") == 0


def test_three_turns_of_the_same_command_and_answer_is_a_warning():
    note = loops.repeat_note(turns("wait", "Time passes.", 3))
    assert note is not None
    assert note["level"] == 1
    assert note["count"] == 3
    assert "'wait' 3 turns" in note["text"]
    assert "Time passes" in note["text"]


def test_a_random_sentence_between_turns_still_counts():
    recent = [{"cmd": "look", "text": A2}, {"cmd": "look", "text": A}, {"cmd": "look", "text": A2}]
    note = loops.repeat_note(recent)
    assert note is not None and note["level"] == 1


def test_abab_is_a_loop_too():
    recent = [
        {"cmd": "north", "text": "A clearing. A path leads south."},
        {"cmd": "south", "text": "A field. A path leads north."},
        {"cmd": "north", "text": "A clearing. A path leads south."},
        {"cmd": "south", "text": "A field. A path leads north."},
    ]
    note = loops.repeat_note(recent)
    assert note is not None and note["cycle"] is True and note["count"] == 4
    assert "back and forth" in note["text"]


def test_six_insists_and_ten_instructs():
    assert loops.LEVEL_AT["insist"] == 6
    five = loops.repeat_note(turns("wait", "Time passes.", 5))
    six = loops.repeat_note(turns("wait", "Time passes.", 6))
    ten = loops.repeat_note(turns("wait", "Time passes.", 10))
    assert five is not None and five["level"] == 1
    assert six is not None and six["level"] == 2
    assert ten is not None and ten["level"] == 3 and ten["count"] == 10
    assert "Stop typing 'wait'" in ten["text"]
    assert "wasted turn" in ten["text"]


def test_a_cycle_held_for_ten_turns_instructs():
    recent = [{"cmd": "north" if i % 2 == 0 else "south",
               "text": "A clearing. A path leads south." if i % 2 == 0 else "A field. A path leads north."}
              for i in range(10)]
    note = loops.repeat_note(recent)
    assert note is not None and note["level"] == 3 and note["count"] == 10


def test_a_real_change_is_not_a_loop():
    recent = [
        {"cmd": "look", "text": "A field."},
        {"cmd": "look", "text": "You see a stone wall and a gate."},
        {"cmd": "look", "text": "The gate is locked."},
    ]
    assert loops.repeat_note(recent) is None
    assert loops.repeat_note(turns("wait", "Time passes.", 2)) is None


def test_three_different_commands_with_one_answer_is_an_answer_lock():
    recent = [{"cmd": cmd, "text": "Please answer the question."} for cmd in ("yes", "no", "maybe")]
    note = loops.answer_lock_note(recent)
    assert note is not None and "same answer whatever you type" in note["text"]
    assert loops.answer_lock_note([
        {"cmd": "yes", "text": "You are in a field."},
        {"cmd": "no", "text": "The gate is locked."},
        {"cmd": "maybe", "text": "A bird sings."},
    ]) is None
    assert loops.answer_lock_note(turns("wait", "Time passes.", 3)) is None
