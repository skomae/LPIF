"""Format sniffing and engine selection.

These run without any interpreter installed: the registry is pure data plus a PATH lookup.
"""

import struct

import pytest

from ifagent import engines


def _zcode_file(path, version=5, size=512):
    """A header the sniffer should accept: version byte plus a matching file length."""
    data = bytearray(size)
    data[0] = version
    mult = 2 if version <= 3 else 4 if version <= 5 else 8
    data[26:28] = struct.pack(">H", size // mult)
    path.write_bytes(bytes(data))
    return path


def test_detect_zcode_from_header(tmp_path):
    p = _zcode_file(tmp_path / "no-extension-here")
    assert engines.detect_format(p) == "zcode"


def test_detect_zcode_version_3(tmp_path):
    p = _zcode_file(tmp_path / "old.z3", version=3, size=256)
    assert engines.detect_format(p) == "zcode"


def test_glulx_magic(tmp_path):
    p = tmp_path / "story.gblorb"
    p.write_bytes(b"Glul" + b"\x00" * 120)
    assert engines.detect_format(p) == "glulx"


def test_tads_magics(tmp_path):
    a = tmp_path / "game.gam"
    a.write_bytes(b"TADS2 bin\n\r\n" + b"\x00" * 100)
    assert engines.detect_format(a) == "tads"
    b = tmp_path / "game.t3"
    b.write_bytes(b"T3-image\r\n" + b"\x00" * 100)
    assert engines.detect_format(b) == "tads"


def test_blorb_picks_the_executable_it_contains(tmp_path):
    z = tmp_path / "z.gblorb"
    z.write_bytes(b"FORM" + b"\x00\x00\x01\x00" + b"IFRS" + b"\x00" * 40 + b"ZCOD" + b"\x00" * 40)
    assert engines.detect_format(z) == "zcode"

    g = tmp_path / "g.gblorb"
    g.write_bytes(b"FORM" + b"\x00\x00\x01\x00" + b"IFRS" + b"\x00" * 40 + b"GLUL" + b"\x00" * 40)
    assert engines.detect_format(g) == "glulx"


def test_scott_adams_dat_is_not_mistaken_for_zcode(tmp_path):
    """Both start with a small byte; only Z-code has a header length that matches the file."""
    p = tmp_path / "adventure.dat"
    p.write_bytes(b"\x08" + b"\x00" * 200)   # a small first byte, but no usable header
    assert engines.detect_format(p) == "scott"


def test_taf_and_hex_by_extension(tmp_path):
    taf = tmp_path / "game.taf"
    taf.write_bytes(b"PK\x03\x04" + b"\x00" * 100)
    assert engines.detect_format(taf) == "adrift"

    hexf = tmp_path / "game.hex"
    hexf.write_bytes(b"\xe8\x00" + b"\x00" * 100)
    assert engines.detect_format(hexf) == "hugo"


def test_unknown(tmp_path):
    p = tmp_path / "notes.txt"
    p.write_bytes(b"just some text\n" * 20)
    assert engines.detect_format(p) == "unknown"


def test_runners_are_ordered_by_preference():
    zcode = [r.name for r in engines.runners_for("zcode")]
    assert zcode[0] == "jericho"          # structured state beats plain text
    assert "dfrotz" in zcode


def test_best_runner_skips_unavailable(monkeypatch):
    monkeypatch.setattr(engines, "shutil", type("S", (), {"which": staticmethod(lambda *a, **k: None)}))
    assert engines.best_runner("glulx") is None


def test_explain_names_an_install_command():
    text = engines.explain("tads")
    assert "frobtads" in text
    assert "frob" in text


def test_explain_adrift_is_honest():
    assert "wine" in engines.explain("adrift")


def test_matrix_covers_every_format():
    rows = engines.matrix()
    assert {r["format"] for r in rows} == set(engines.FORMATS)
    assert all("available" in r for r in rows)


def test_open_game_rejects_glulx_with_jericho(tmp_path):
    from ifagent.backends import open_game
    p = tmp_path / "story.ulx"
    p.write_bytes(b"Glul" + b"\x00" * 120)
    with pytest.raises(RuntimeError, match="jericho"):
        open_game(str(p), "jericho")


def test_open_game_error_mentions_how_to_fix(tmp_path, monkeypatch):
    """With nothing installed, auto must say what to install rather than 'not found'."""
    from ifagent.backends import open_game
    monkeypatch.setattr(engines, "shutil", type("S", (), {"which": staticmethod(lambda *a, **k: None)}))
    p = tmp_path / "game.t3"
    p.write_bytes(b"T3-image\r\n" + b"\x00" * 100)
    with pytest.raises(RuntimeError) as err:
        open_game(str(p), "auto")
    assert "frobtads" in str(err.value)


def test_interpreter_preset_names_still_resolve():
    """`--interpreter dfrotz` must mean the full command line, not a bare binary.

    Regression: passing the name straight through ran `dfrotz` with no story file, which
    printed the usage screen and looked like a broken interpreter.
    """
    from ifagent.backends import _command_for

    assert _command_for("dfrotz").startswith("dfrotz -m")
    for name in ("glulxe-cheapglk", "frob", "scottfree", "alan"):
        assert "{story}" in _command_for(name), name
    literal = "frob -i plain {story}"
    assert _command_for(literal) == literal
