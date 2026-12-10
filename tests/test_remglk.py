import sys
from pathlib import Path

from ifagent.backends.remglk_backend import RemGlkBackend

FAKE = Path(__file__).parent / "fixtures" / "fake_remglk.py"


def make():
    return RemGlkBackend("unused.ulx", command=f"{sys.executable} {FAKE} {{story}}")


def test_remglk_protocol_roundtrip():
    with make() as g:
        r = g.start()
        assert "A long hall" in r.text
        assert r.room == "Hall" and r.moves == 0
        r = g.send("n")
        assert "quiet study" in r.text and r.room == "Study" and r.moves == 1
        snap = g.save_state()
        g.send("s")
        r = g.restore_state(snap)            # replay: restart, "n", then "look"
        assert r.room == "Study"
        r = g.send("die")
        assert r.died and r.game_over


def test_apply_update_append_and_flat_runs():
    g = make()
    g.apply_update({"type": "update", "gen": 1, "windows": [{"id": 1, "type": "buffer"}],
                    "content": [{"id": 1, "text": [{"content": ["normal", "Hello "]},
                                                   {"append": True, "content": [{"style": "emphasized", "text": "world"}]}]}],
                    "input": [{"id": 1, "type": "line", "gen": 1}]})
    text, status = g.apply_update({"type": "update", "gen": 2, "content": [{"id": 1, "text": [{"content": ["normal", "a"]}, {"append": True, "content": ["normal", "b"]}]}]})
    assert text == "ab"
    assert g.input_req["id"] == 1
