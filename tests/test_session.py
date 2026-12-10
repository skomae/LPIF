import asyncio

import pytest

from ifagent.backends import open_game
from ifagent.config import resolve_model
from ifagent.providers.scripted import ScriptedProvider
from ifagent.session import AgentAction, Finished, Session, SessionConfig

from .conftest import WALKTHROUGH

pytest.importorskip("jericho")


def make(testgame, commands, tmp_path, **cfg):
    backend = open_game(testgame, "jericho")
    provider = ScriptedProvider(resolve_model("sonnet"), commands)
    session = Session(backend, provider, SessionConfig(log_dir=str(tmp_path), **cfg), "testgame")
    events = []
    session.subscribe(events.append)
    return session, provider, events


async def test_scripted_walkthrough_wins(testgame, tmp_path):
    session, provider, events = make(testgame, WALKTHROUGH, tmp_path)
    fin = await session.run()
    assert fin.reason == "won"
    assert fin.summary["score"] == 3 and fin.summary["won"]
    assert fin.summary["rooms"] == 4 or fin.summary["rooms"] == 3
    # the agent saw the game output and the state every turn
    assert "GAME OUTPUT" in provider.observations[0] and "STATE:" in provider.observations[0]
    assert "> take leaflet" in provider.observations[2]
    assert (tmp_path / fin.summary["log_dir"].split("/")[-1] / "transcript.jsonl").exists()


async def test_earned_saves_and_restore_after_death(testgame, tmp_path):
    cmds = ["n", "SAVE shed", "SAVE again", "e", "jump", "RESTORE shed", "take key"]
    session, provider, events = make(testgame, cmds, tmp_path, max_moves=5)
    fin = await session.run()
    obs = "\n".join(provider.observations)
    assert "Saved to slot 'shed'" in obs
    assert "no save tokens" in obs            # the second save had no token left
    assert "Restored slot 'shed'" in obs
    assert fin.summary["deaths"] == 1
    assert session.state.score == 1            # took the key after restoring
    assert session.state.restores == 1 and fin.summary["restores"] == 1


async def test_restore_puts_the_inventory_back_as_it_was_at_the_save(testgame, tmp_path):
    # Take something, check what we hold, save, put it down, then go back: the STATE must
    # not still claim the post-save (empty) inventory, which made the agent act on a stale list.
    cmds = ["open mailbox", "take leaflet", "inventory", "SAVE a", "drop leaflet", "RESTORE a", "look"]
    session, provider, _ = make(testgame, cmds, tmp_path, max_moves=7)
    await session.run()
    assert session.state.inventory == ["a leaflet"]
    assert "RESTORES: 1" in session.state.render()


async def test_blocked_meta_commands(testgame, tmp_path):
    session, provider, _ = make(testgame, ["undo", "save", "look"], tmp_path, max_moves=1)
    await session.run()
    joined = "\n".join(provider.observations)
    assert "'UNDO' is handled outside the game" in joined
    assert "'SAVE' is handled outside the game" in joined


async def test_step_mode_approve_edit_reject_and_player_input(testgame, tmp_path):
    session, provider, events = make(testgame, ["open mailbox", "jump", "n", "look"], tmp_path, mode="step", max_moves=10)

    async def driver():
        async def wait_pending():
            while not session.awaiting_approval:
                await asyncio.sleep(0.01)
        await wait_pending()
        session.approve()                       # open mailbox
        await wait_pending()
        session.reject("no jumping please")     # jump
        await wait_pending()
        session.say("the key is in the shed")
        session.approve("north")                # n -> edited to north
        await wait_pending()
        session.set_mode("manual")              # leaving step mode approves 'look'
        session.player_command("take leaflet")
        await asyncio.sleep(0.2)
        session.stop()

    fin, _ = await asyncio.gather(session.run(), driver())
    joined = "\n".join(provider.observations)
    assert "did not let you do 'jump'" in joined and "no jumping please" in joined
    assert "changed your command 'n' to 'north'" in joined
    assert "Player says: the key is in the shed" in joined
    assert session.state.room == "Tool Shed"
    assert "take leaflet" in session.state.commands
    assert fin.reason == "stopped by player"


async def test_goal_change_reaches_agent(testgame, tmp_path):
    session, provider, _ = make(testgame, ["look", "look"], tmp_path, max_moves=2)
    session.set_goal("Find the idol")
    await session.run()
    assert provider.system_notes == ["The player has set a new goal: Find the idol"]
    assert "GOAL: Find the idol" in provider.observations[0]
