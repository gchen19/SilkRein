"""SR-1288 — a mirrored symbol's caption was boxed a full text-width off its ink.

KiCad flips a mirrored symbol's field-text *reading direction*, and it derives
that from the parent symbol's ``(mirror x|y)`` — it writes **no**
``(justify … mirror)`` token while doing so. Measured over this repo:

    $ git ls-files '*.kicad_sch' | xargs grep -l '(mirror '      -> 25 symbols
    $ git ls-files '*.kicad_sch' | xargs grep -h 'justify.*mirror' -> 0

Zero, in the hand-authored references *and* in the files KiCad itself saved. So
the ``mirror`` flag ``_text_justify`` parses was dead on every real input, the
FREE_TEXT box for a mirrored caption landed a full text-width away from its own
glyphs — defending blank canvas while the drawn ink went undefended — and a
wire could run straight through a rendered caption with the scorer seeing
nothing.

This is the property-text twin of SR-399, which taught the same parser to honour
``(mirror …)`` for **pins**. Mirror was fixed for pins and left unfixed for the
text.

## The rule is measured, not reasoned

``kicad-cli sch export svg`` emits an invisible ``<text x= y= textLength=>``
alongside the stroked glyph paths, so KiCad's own placement of every caption is
readable as a number. Sweeping ``(mirror ∈ {none, x, y}) × (reading axis ∈
{horizontal, vertical})`` on one symbol with everything else held fixed:

    horizontal:  none == x,  and y differs by exactly -text_w
    vertical:    none == y,  and x differs by exactly -text_w

``(mirror y)`` flips X, ``(mirror x)`` flips Y, and the reading direction flips
exactly when the mirrored axis IS the reading axis. A -text_w shift is precisely
the left<->right justification swap that ``oriented_text_bbox(mirror=…)``
applies.

The fixtures below are generated from a checked-in reference by rewriting one
symbol's mirror flag and its property rotation, so they exercise the rule
against real KiCad-authored geometry rather than a hand-built toy.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch.obstacle_pool_parser import (
    _symbol_mirror,
    build_pool_from_sch,
)

CORPUS = Path(__file__).parent / "datasets" / "hand_authored_references"
#: A checked-in reference carrying a `(mirror y)` connector whose Reference and
#: Value both declare `(justify left)` — the exact shape the defect needs.
DONOR = CORPUS / "flasher_astable" / "hand_wired.kicad_sch"
_REF_ANCHOR = (107.49, 97.79)      # J1's Reference property anchor in DONOR


def _variant(mirror: str | None, prop_rot: int) -> str:
    """DONOR with J1's mirror flag and property rotation rewritten.

    Everything else — page, lib_symbols, the other 10 symbols — is untouched,
    so each variant is a valid schematic differing from its siblings in exactly
    the one axis under test.
    """
    text = DONOR.read_text()
    i = text.find('(property "Reference" "J1"')
    assert i != -1, "donor no longer carries J1 — pick another mirrored fixture"
    start = text.rfind("(symbol", 0, i)
    end = text.find('(property "Footprint"', i)
    blk = text[start:end]
    assert "(mirror y)" in blk, "donor's J1 is no longer (mirror y)"
    assert blk.count("(justify left)") == 2, "donor's J1 captions changed"

    blk = (blk.replace("\t\t(mirror y)\n", "", 1) if mirror is None
           else blk.replace("(mirror y)", f"(mirror {mirror})", 1))
    blk = blk.replace("(at 107.49 97.79 0)", f"(at 107.49 97.79 {prop_rot})", 1)
    blk = blk.replace("(at 107.49 102.87 0)", f"(at 107.49 102.87 {prop_rot})", 1)
    return text[:start] + blk + text[end:]


def _model_box(sch: Path, name: str):
    for ob in build_pool_from_sch(sch).iter_obstacles():
        if ob.kind is Kind.FREE_TEXT and ob.name == name:
            return ob.bbox
    msg = f"no FREE_TEXT obstacle named {name!r}"
    raise AssertionError(msg)


def _kicad_ink(svg: Path, text: str, near: tuple[float, float]):
    """KiCad's OWN placement of ``text``, from its SVG export.

    ``kicad-cli sch export svg`` writes an invisible ``<text x= y= textLength=
    text-anchor="middle">`` next to the stroked glyph paths. That element is
    ground truth for where the ink is — no eyeballing a PNG.
    """
    doc = svg.read_text()
    best = None
    for m in re.finditer(r"<text\s+([^>]*?)>([^<]*)</text>", doc, re.DOTALL):
        if m.group(2) != text:
            continue
        d = dict(re.findall(r'([a-zA-Z-]+)="([^"]*)"', m.group(1)))
        x, y = float(d["x"]), float(d["y"])
        length = float(d.get("textLength", 0.0))
        dist = math.hypot(x - near[0], y - near[1])
        if best is None or dist < best[0]:
            best = (dist, x, length, d.get("text-anchor"))
    assert best is not None, f"{text!r} not in {svg.name}"
    _, x, length, anchor = best
    assert anchor == "middle", f"unexpected SVG anchor {anchor!r}"
    return x - length / 2.0, x + length / 2.0


@pytest.fixture(scope="module")
def variants(tmp_path_factory):
    """The six variants, rendered by KiCad. Skips (never silently passes) when
    kicad-cli is absent, so a box without KiCad cannot read green here."""
    import shutil
    import subprocess

    from kicad_mcp.cli import find_kicad_cli
    cli = find_kicad_cli()
    if cli is None:
        pytest.skip("kicad-cli not found — the ink oracle is unavailable")

    out = tmp_path_factory.mktemp("mirror1288")
    made = {}
    for mirror in (None, "x", "y"):
        for rot in (0, 90):
            name = f"v_{mirror or 'none'}_{rot}"
            sch = out / f"{name}.kicad_sch"
            sch.write_text(_variant(mirror, rot))
            r = subprocess.run(
                [str(cli), "sch", "export", "svg", "--no-background-color",
                 "-o", str(out), str(sch)],
                capture_output=True, text=True, timeout=180, check=False)
            svg = out / f"{name}.svg"
            if r.returncode != 0 or not svg.exists():
                pytest.skip(f"kicad-cli could not render {name}: {r.stderr[:200]}")
            made[(mirror, rot)] = (sch, svg)
    assert shutil  # keep the import meaningful if the skip path changes
    return made


# --- the defect, against KiCad's own ink ------------------------------------

@pytest.mark.parametrize("mirror", [None, "x", "y"])
def test_the_caption_box_lands_on_the_ink_kicad_actually_drew(variants, mirror):
    """THE issue, per mirror state. The modelled FREE_TEXT box must overlap the
    glyphs KiCad renders — before the fix the ``(mirror y)`` box did not even
    touch its own ink, sitting a full text-width to the wrong side."""
    sch, svg = variants[(mirror, 0)]
    x0, _y0, x1, _y1 = _model_box(sch, "[Reference] J1")
    ink0, ink1 = _kicad_ink(svg, "J1", _REF_ANCHOR)

    overlap = min(x1, ink1) - max(x0, ink0)
    assert overlap > 0.5 * (ink1 - ink0), (
        f"mirror={mirror}: modelled box x=[{x0:.3f},{x1:.3f}] covers only "
        f"{overlap:.3f} mm of KiCad's ink x=[{ink0:.3f},{ink1:.3f}] — the box "
        f"is defending blank canvas")


def test_mirror_y_flips_a_horizontal_caption_and_mirror_x_does_not(variants):
    """The measured rule, horizontal half: ``(mirror y)`` flips X, so a
    horizontal caption's reading direction reverses; ``(mirror x)`` flips Y and
    leaves it alone. Asserting both halves is what stops the fix from being
    'apply mirror whenever the symbol has one'."""
    box = {m: _model_box(variants[(m, 0)][0], "[Reference] J1")
           for m in (None, "x", "y")}
    assert box["x"] == box[None], (
        "(mirror x) must not move a HORIZONTAL caption — it flips Y, and the "
        "reading axis is X")
    assert box["y"] != box[None], "(mirror y) must flip a horizontal caption"
    # and it flips to the other side of the anchor, not merely somewhere else
    ax = _REF_ANCHOR[0]
    assert box[None][0] >= ax - 0.4 and box["y"][2] <= ax + 0.4, (
        f"expected the flip to put the box on the -X side of x={ax}: "
        f"none={box[None]} y={box['y']}")


def test_mirror_x_flips_a_vertical_caption_and_mirror_y_does_not(variants):
    """The vertical half of the same rule, which is the one a 'just apply the
    mirror' fix gets backwards."""
    box = {m: _model_box(variants[(m, 90)][0], "[Reference] J1")
           for m in (None, "x", "y")}
    assert box["y"] == box[None], (
        "(mirror y) must not move a VERTICAL caption — it flips X, and the "
        "reading axis is Y")
    assert box["x"] != box[None], "(mirror x) must flip a vertical caption"


def test_an_unmirrored_caption_is_untouched(variants):
    """The control. Without it every assertion above would pass for a parser
    that simply moved every caption."""
    for rot in (0, 90):
        sch, svg = variants[(None, rot)]
        x0, _, x1, _ = _model_box(sch, "[Reference] J1")
        assert x0 < x1
    sch, svg = variants[(None, 0)]
    ink0, ink1 = _kicad_ink(svg, "J1", _REF_ANCHOR)
    x0, _, x1, _ = _model_box(sch, "[Reference] J1")
    assert x0 <= ink0 + 0.3 and x1 >= ink1 - 0.3


# --- the flag is dead on real input, which is why this was invisible ---------

def test_no_checked_in_schematic_writes_a_justify_mirror_token():
    """Why the pre-existing ``mirror`` plumbing never fired. If this ever fails,
    KiCad has started writing the token and the XOR in the parser is what keeps
    the flip from being applied twice."""
    tokens = 0
    mirrored_symbols = 0
    for sch in CORPUS.rglob("*.kicad_sch"):
        text = sch.read_text()
        mirrored_symbols += len(re.findall(r"\(mirror [xy]\)", text))
        tokens += len(re.findall(r"\(justify[^)]*mirror", text))
    assert mirrored_symbols > 0, "corpus lost its mirrored symbols"
    assert tokens == 0, (
        f"{tokens} (justify … mirror) tokens now exist — re-check that the "
        f"parser's XOR still does the right thing rather than double-flipping")


def test_the_symbol_mirror_reader_is_wired_to_the_property_path():
    """A structural guard: the fix is 'pass the flag the file already carries
    into the text path'. `_symbol_mirror` existed and was used for PINS (SR-399)
    while the caption path never received it, and that asymmetry is exactly the
    bug — so pin it."""
    import inspect

    from kicad_mcp.authoring.sch import obstacle_pool_parser as P
    sig = inspect.signature(P._register_symbol_property_text)
    assert "symbol_mirror" in sig.parameters, (
        "the property-text path must take the parent symbol's mirror flag")
    # The call lives in ``_register_symbol``. Read THAT function wherever it lives — SR-1945
    # split the parser behind a façade, and ``getsource(P)`` then read only the re-exports.
    src = inspect.getsource(P._register_symbol)
    assert "symbol_mirror=_raw_mirror" in src, (
        "must pass the RAW mirror: the working `mirror` is deliberately cleared "
        "for single-unit parts (SR-399, pin geometry), but KiCad mirrors field "
        "TEXT regardless of unit count")
    assert callable(_symbol_mirror)
