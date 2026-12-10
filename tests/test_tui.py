import asyncio

import pytest

from ifagent.backends import open_game
from ifagent.config import resolve_model
from ifagent.providers.scripted import ScriptedProvider
from ifagent.session import Session, SessionConfig
from ifagent.tui import IFAgentApp

pytest.importorskip("jericho")


async def test_tui_step_mode_and_player_input(testgame, tmp_path):
    backend = open_game(testgame, "jericho")
    provider = ScriptedProvider(resolve_model("sonnet"), ["open mailbox", "jump", "n", "look"])
    session = Session(backend, provider, SessionConfig(mode="step", log_dir=str(tmp_path)), "testgame")
    app = IFAgentApp(session)
    async with app.run_test(size=(160, 45)) as pilot:
        async def until(cond):
            for _ in range(200):
                if cond():
                    return
                await pilot.pause(0.02)
            raise AssertionError("timed out")
        async def type_line(text):
            await pilot.press(*["space" if c == " " else c for c in text], "enter")
        await until(lambda: session.awaiting_approval)
        await pilot.press("enter")                         # approve: open mailbox
        await until(lambda: session.awaiting_approval and provider.commands[:1] == ["n"])
        await type_line("n not now")           # reject: jump
        await until(lambda: session.awaiting_approval and provider.commands[:1] == ["look"])
        await type_line("e north")             # edit: n -> north
        await until(lambda: session.state.room == "Tool Shed")
        await type_line("> take key")           # player command
        await until(lambda: "take key" in session.state.commands)
        await type_line(":goal find the idol")
        await until(lambda: session.state.goal == "find the idol")
        app.save_screenshot(str(tmp_path / "tui.svg"))
        svg = (tmp_path / "tui.svg").read_text()
        assert "Tool&#160;Shed" in svg or "Tool Shed" in svg
        assert "find&#160;the&#160;idol" in svg or "find the idol" in svg
    assert "did not let you do 'jump'" in "\n".join(provider.observations)
