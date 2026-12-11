

def test_a_slot_remembers_the_name_it_was_given():
    from ifagent.saves import SaveBank
    bank = SaveBank(mode="unlimited")
    msg = bank.save("a", snapshot=("img", {}), room="Tool Shed", score=3, moves=12,
                    label="before the well")
    assert '"before the well"' in msg
    assert bank.slots["a"].label == "before the well"
    assert '"before the well"' in bank.describe()


def test_a_save_command_takes_a_slot_and_a_name():
    from ifagent.session import parse_slot_command
    assert parse_slot_command('save a "before the well"') == ("save", "a", "before the well")
    assert parse_slot_command("save b 'with the key'") == ("save", "b", "with the key")
    assert parse_slot_command("save c before the well") == ("save", "c", "before the well")
    assert parse_slot_command("save a") == ("save", "a", "")
    assert parse_slot_command("restore b") == ("restore", "b", "")
    assert parse_slot_command("save z") is None, "there are only three slots"
    assert parse_slot_command("savegame a") is None
