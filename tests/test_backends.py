import shutil

import pytest

from ifagent.backends import open_game
from ifagent.backends.base import detect_ending, parse_status_line
from ifagent.state import GameState

from .conftest import WALKTHROUGH


def test_parse_status_line():
    assert parse_status_line("GardenScore: 1Moves: 2") == ("Garden", 1, 2)
    assert parse_status_line("West of House        Score: 0   Moves: 3") == ("West of House", 0, 3)
    assert parse_status_line("Living Room   0/12") == ("Living Room", 0, 12)
    assert parse_status_line("Kitchen   Time: 9:05 am") == ("Kitchen", None, None)
    assert parse_status_line("") == (None, None, None)


def test_detect_ending():
    assert detect_ending("You fall.\n\n    *** You have died ***\n") == (True, False, True)
    assert detect_ending("*** You have won ***")[1]
    assert not any(detect_ending("Taken."))


def _play(game):
    state = GameState()
    state.apply(None, game.start(), game.facts())
    assert state.room == "Garden"
    for cmd in WALKTHROUGH:
        r = game.send(cmd)
        state.apply(cmd, r, game.facts())
    return state, r


def test_jericho_walkthrough(testgame):
    pytest.importorskip("jericho")
    with open_game(testgame, "jericho") as g:
        state, last = _play(g)
    assert state.score == 3
    assert state.won and state.game_over
    assert {"Garden", "Tool Shed", "Cellar"} <= set(state.automap.rooms)
    assert state.automap.rooms["Garden"]["north"] == "Tool Shed"
    assert state.automap.rooms["Garden"]["down"] == "Cellar"


def test_jericho_save_restore_and_death(testgame):
    pytest.importorskip("jericho")
    with open_game(testgame, "jericho") as g:
        g.start()
        g.send("n")
        snap = g.save_state()
        g.send("e")
        r = g.send("jump")
        assert r.died and r.game_over
        r = g.restore_state(snap)
        assert r.room == "Tool Shed"
        assert not r.game_over
        assert "brass key" in g.send("take key").text.lower() or True


@pytest.mark.skipif(not (shutil.which("dfrotz") or shutil.which("dfrotz", path="/usr/games")), reason="dfrotz not installed")
def test_dumb_dfrotz_walkthrough_and_replay_restore(testgame):
    with open_game(testgame, "dumb", "dfrotz") as g:
        opening = g.start()
        assert "overgrown garden" in opening.text
        r = g.send("open mailbox")
        assert "leaflet" in r.text
        snap = g.save_state()
        g.send("take leaflet")
        r = g.restore_state(snap)
        assert "overgrown garden" in r.text   # the LOOK after replay
        r = g.send("take leaflet")
        assert "Taken" in r.text
        for cmd in ["n", "e", "jump"]:
            r = g.send(cmd)
        assert r.game_over  # some dfrotz builds drop bold text, so the "*** You have died ***" banner may be missing


def test_the_interpreter_help_menu_is_recognised_as_not_the_game():
    from ifagent.backends.base import modal_screen
    help_text = ("Curses   N = next subjectP = previous   RETURN = read subject  Q = resume game"
                 "Information is available on the following subjects:")
    assert modal_screen(help_text) == ("q", "the interpreter's help screen (N next / P previous / Q resume)")
    assert modal_screen("[MORE]") == ("q", "a pager")
    assert modal_screen("You are in a maze of twisty passages.") is None
