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
    provider = ScriptedProvider(resolve_model("sonnet"), ["open mailbox", "jump", "n", "look", "wait", "wait"])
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
        # The player's own words have to reach the agent, or advice is a monologue. In step mode the
        # next observation is built when the turn is approved, so approve after speaking.
        await until(lambda: session.awaiting_approval)
        await type_line("try the well before the shed")
        await pilot.press("enter")
        await until(lambda: "try the well before the shed" in "\n".join(provider.observations))
        await until(lambda: session.awaiting_approval)
        await type_line(":say the key opens the cellar too")
        await pilot.press("enter")
        await until(lambda: "the key opens the cellar too" in "\n".join(provider.observations))
        app.save_screenshot(str(tmp_path / "tui.svg"))
        svg = (tmp_path / "tui.svg").read_text()
        assert "Tool&#160;Shed" in svg or "Tool Shed" in svg
        assert "find&#160;the&#160;idol" in svg or "find the idol" in svg
    assert "did not let you do 'jump'" in "\n".join(provider.observations)


async def test_a_phone_sized_terminal_stacks_the_panes_instead_of_overflowing(testgame, tmp_path):
    # Three columns with min-widths added up to more than a phone screen, so text was pushed over
    # the gutters and the right-hand pane ran off the edge.
    backend = open_game(testgame, "jericho")
    provider = ScriptedProvider(resolve_model("sonnet"), ["look"])
    session = Session(backend, provider, SessionConfig(log_dir=str(tmp_path)), "testgame")
    app = IFAgentApp(session)
    async with app.run_test(size=(46, 30)) as pilot:
        await pilot.pause(0.2)
        width = app.size.width
        assert "narrow" in app.screen.classes, "the narrow layout should switch on below 92 columns"
        for sel in ("#game-col", "#think-col", "#state-col"):
            region = app.query_one(sel).region
            assert region.x >= 0 and region.right <= width, f"{sel} overflows: {region} vs {width}"
            assert region.width == width, f"{sel} should use the full width when stacked: {region}"
        # And it stacks rather than sitting side by side.
        assert app.query_one("#game-col").region.y != app.query_one("#state-col").region.y
        app.save_screenshot(str(tmp_path / "narrow.svg"))
        assert (tmp_path / "narrow.svg").stat().st_size > 1000


async def test_a_wide_terminal_keeps_three_columns_side_by_side(testgame, tmp_path):
    backend = open_game(testgame, "jericho")
    provider = ScriptedProvider(resolve_model("sonnet"), ["look"])
    session = Session(backend, provider, SessionConfig(log_dir=str(tmp_path)), "testgame")
    app = IFAgentApp(session)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause(0.2)
        assert "narrow" not in app.screen.classes
        game = app.query_one("#game-col").region
        think = app.query_one("#think-col").region
        state = app.query_one("#state-col").region
        assert game.y == think.y == state.y
        assert state.right <= 140
        assert game.width > think.width > state.width


def test_the_palette_is_asked_for_in_24_bit_colour():
    """The colours are literal hex; palette indices are what turned black into the terminal's grey.

    Inside zellij there is no COLORTERM, so Rich settled on 256-colour indices and the background
    arrived as "index 16" — grey on the user's terminal instead of the black the app asked for.
    """
    import os
    import subprocess
    import sys

    code = ("import os; import ifagent.tui; from textual import constants; "
            "print(os.environ.get('TEXTUAL_COLOR_SYSTEM'), constants.COLOR_SYSTEM)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         env={**os.environ, "TERM": "xterm-256color", "COLORTERM": ""})
    assert out.stdout.split() == ["truecolor", "truecolor"], out.stderr[-400:]


def test_the_reading_surface_is_black_not_a_near_black():
    from ifagent.tui import IFAgentApp

    css = IFAgentApp.CSS
    assert "Screen { background: #000000;" in css
    assert "#game { border: none; padding: 0 1; background: #000000;" in css
    assert "#14110e" not in css, "a warm near-black reads as the terminal's grey"
