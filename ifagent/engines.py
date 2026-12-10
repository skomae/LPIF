"""Which IF engine a story belongs to, and which interpreter can run it.

Story files lie about their format far more often than you would think: `.dat` is both a
Z-machine extension and a Scott Adams one, `.blorb` can hold either Z-code or Glulx, and
Baf's-era archives are full of mislabelled files. So sniffing the header comes first and
the extension is only a fallback.

Each format lists runners in preference order. A runner is available when its binary is on
PATH (or, for jericho, when the module imports). `explain(fmt)` produces the install hint a
user needs when nothing is available.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

# --------------------------------------------------------------------------- formats


@dataclass(frozen=True)
class Format:
    key: str
    label: str
    extensions: tuple[str, ...]


FORMATS: dict[str, Format] = {
    "zcode": Format("zcode", "Z-machine (Infocom, Inform 6)", (".z1", ".z2", ".z3", ".z4", ".z5", ".z6", ".z7", ".z8", ".zlb")),
    "glulx": Format("glulx", "Glulx (Inform 7, Inform 6)", (".ulx", ".gblorb", ".glb", ".blb")),
    "tads": Format("tads", "TADS 2 / TADS 3", (".gam", ".t3")),
    "hugo": Format("hugo", "Hugo", (".hex", ".hug")),
    "alan": Format("alan", "Alan", (".acd", ".a3c")),
    "scott": Format("scott", "Scott Adams / ScottFree", (".dat", ".sao", ".saga")),
    "adrift": Format("adrift", "ADRIFT 4 / 5", (".taf",)),
}

# Extensions that are ambiguous on their own.
_AMBIGUOUS = {".dat"}

# --------------------------------------------------------------------------- runners


@dataclass(frozen=True)
class Runner:
    """One way to run a format."""

    fmt: str
    name: str
    backend: str                      # jericho | dumb | remglk
    command: str | None = None        # template for dumb/remglk; None for jericho
    binary: str | None = None         # executable to look for, None = python module
    install: str = ""
    notes: str = ""

    def available(self) -> bool:
        if self.binary is None:
            try:
                import jericho  # noqa: F401
                return True
            except Exception:
                return False
        return shutil.which(self.binary) is not None


RUNNERS: tuple[Runner, ...] = (
    # Z-machine. jericho gives structured state (inventory, objects, valid actions).
    Runner("zcode", "jericho", "jericho", binary=None,
           install="pip install 'ifagent[jericho]'",
           notes="full state: score, inventory, objects, valid actions"),
    Runner("zcode", "dfrotz", "dumb", "dfrotz -m -q -p -w 100 -s {seed} {story}", binary="dfrotz",
           install="brew install frotz   # or: apt install frotz",
           notes="plain text only; save/restore replays the command history"),
    # Glulx.
    Runner("glulx", "glulxe-cheapglk", "dumb", "glulxe-cheapglk {story}", binary="glulxe-cheapglk",
           install="build glulxe against CheapGlk: make in cheapglk, then "
                   "make GLKINCLUDEDIR=../cheapglk GLKLIBDIR=../cheapglk GLKMAKEFILE=Make.cheapglk in glulxe",
           notes="plain text over pipes, which is what this backend needs"),
    Runner("glulx", "glulxe", "dumb", "glulxe {story}", binary="glulxe",
           install="brew install glulxe   # only useful if it is a CheapGlk build",
           notes="a ncurses build (e.g. Homebrew's) prints nothing over a pipe; "
                 "prefer glulxe-cheapglk"),
    Runner("glulx", "remglk", "remglk", "glulxe -rngseed {seed} {story}", binary="glulxe-remglk",
           install="build glulxe against RemGlk (github.com/erkyrath/remglk)",
           notes="JSON protocol: real status line, styles, window sizes"),
    # TADS.
    Runner("tads", "frob", "dumb", "frob -i plain -s {seed} {story}", binary="frob",
           install="build frobtads (github.com/realnc/frobtads) — needs ncurses + curl headers, "
                   "and -DCMAKE_POLICY_VERSION_MINIMUM=3.5 on modern CMake",
           notes="runs both TADS 2 (.gam) and TADS 3 (.t3)"),
    # Hugo. The IF interpreter is also called `hugo`; Homebrew's `hugo` is the static site
    # generator, so this one is looked up on PATH and rejected if it answers like a website tool.
    Runner("hugo", "hugo", "dumb", "hugo {story}", binary="hugo",
           install="build the Hugo interpreter from generalcoffee.com/hugo",
           notes="NOT the Homebrew `hugo` static-site generator; that one will not run games"),
    # Alan.
    Runner("alan", "alan", "dumb", "alan {story}", binary="alan",
           install="build the Alan interpreter (alanif.se)",
           notes="Alan 3 interpreter"),
    # Scott Adams.
    Runner("scott", "scottfree", "dumb", "scottfree {story}", binary="scottfree",
           install="build scottfree (ifarchive: /if-archive/interpreters/)",
           notes="very old format: two-word parser, no save from here"),
)

# ADRIFT has no workable Unix runner: frankenadrift needs Windows/wine. Listed so the
# error message can say so instead of "unknown format".
ADRIFT_NOTE = ("ADRIFT needs the Windows runner (frankenadrift) under wine; there is no "
               "native Unix interpreter, so this build cannot play .taf games.")

# --------------------------------------------------------------------------- detection

_MAGICS: tuple[tuple[bytes, str], ...] = (
    (b"Glul", "glulx"),
    (b"TADS2 bin", "tads"),
    (b"T3-image", "tads"),
    (b"FORM", "blorb"),        # resolved further by looking for the executable chunk
)


def detect_format(path: str | Path) -> str:
    """Return a FORMATS key, or 'unknown'."""
    p = Path(path)
    try:
        head = p.read_bytes()[:128]
    except OSError:
        return "unknown"

    if head.startswith(b"FORM") and b"IFRS" in head[:16]:
        # A blorb: the RIdx chunk names the executable type (ZCOD or GLUL).
        try:
            blob = p.read_bytes()
        except OSError:
            blob = head
        if b"ZCOD" in blob:
            return "zcode"
        if b"GLUL" in blob:
            return "glulx"
        return "zcode" if p.suffix.lower() in (".zlb",) else "glulx"

    for magic, fmt in _MAGICS:
        if magic == b"FORM":
            continue
        if head.startswith(magic):
            return fmt

    # Z-machine: version byte 1-8 *and* a file length that matches the header, which
    # keeps Scott Adams .dat files (whose first byte is also small) out of this branch.
    if len(head) >= 64 and 1 <= head[0] <= 8:
        version = head[0]
        mult = 2 if version <= 3 else 4 if version <= 5 else 8
        declared = int.from_bytes(head[26:28], "big") * mult
        try:
            size = p.stat().st_size
        except OSError:
            size = declared
        if declared and declared <= size + 8:
            return "zcode"

    ext = p.suffix.lower()
    for fmt in FORMATS.values():
        if ext in fmt.extensions:
            return fmt.key
    return "unknown"


# --------------------------------------------------------------------------- lookup


def runners_for(fmt: str) -> list[Runner]:
    return [r for r in RUNNERS if r.fmt == fmt]


def best_runner(fmt: str) -> Runner | None:
    """First available runner for a format, in preference order."""
    for r in runners_for(fmt):
        if r.available():
            return r
    return None


def explain(fmt: str) -> str:
    """A human-usable reason why nothing can run this format."""
    if fmt == "adrift":
        return ADRIFT_NOTE
    if fmt == "unknown":
        return ("Unrecognised story file. Known formats: "
                + ", ".join(f"{f.label} ({' '.join(f.extensions)})" for f in FORMATS.values() if f.key != "adrift"))
    options = runners_for(fmt)
    if not options:
        return f"No interpreter is known for {fmt}."
    lines = [f"No interpreter available for {FORMATS[fmt].label}. Install one of:"]
    for r in options:
        lines.append(f"  {r.name:12} {r.install}")
    return "\n".join(lines)


def matrix() -> list[dict[str, object]]:
    """Everything `ifagent engines` needs to print: one row per format+runner."""
    rows: list[dict[str, object]] = []
    for fmt, spec in FORMATS.items():
        options = runners_for(fmt)
        if not options:
            # A format we recognise but cannot run: say so rather than omitting it.
            rows.append({
                "format": fmt, "label": spec.label, "extensions": " ".join(spec.extensions),
                "runner": "—", "backend": "—", "available": False,
                "install": ADRIFT_NOTE if fmt == "adrift" else "", "notes": "",
            })
        for r in options:
            rows.append({
                "format": fmt, "label": spec.label, "extensions": " ".join(spec.extensions),
                "runner": r.name, "backend": r.backend,
                "available": r.available(), "install": r.install, "notes": r.notes,
            })
    return rows
