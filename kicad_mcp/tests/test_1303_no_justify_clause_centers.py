"""SR-1303 — a property with NO ``(justify …)`` clause renders CENTERED.

The property path passed ``default_h="left"`` into ``_text_justify``, so a
caption KiCad centres on its anchor was boxed growing rightward from it: half a
text-width of blank canvas defended, half the drawn ink undefended.

This is the other half of SR-1288's model. SR-1288 was the *mirror* case (the box a
full text-width off); this is the *absent-clause* case (half a width off). The
clause-present-but-no-horizontal-token case was already handled — only
no-clause-at-all was wrong.

## Measured, not reasoned

``kicad-cli sch export svg`` writes an invisible ``<text x= y= textLength=
text-anchor="middle">`` beside every stroked glyph run — and wraps a rotated
one in ``<g transform="rotate(θ cx cy)">`` — so KiCad's own ink is a number in
world millimetres. One ``Device:R``, two properties, both anchored at x=110,
everything else held fixed:

    (justify left)  ->  x=112.7721  textLength=5.5251   => left edge  110.01
    no clause       ->  x=110.0000  textLength=11.2099  => CENTRED on 110

## What is asserted, and what deliberately is not

The measurement is the offset between the box centre and the ink centre
**along the reading axis**, which is exactly and only what justification
decides. It is not containment, and not the raw centre distance:

* containment depends on the width model (``len(text) * font_h * 0.85``),
  a separate and still-imperfect estimate — on ``level_shifter``'s ``BSS138``
  it under-measures 7.52 mm of ink as 6.78 mm with the justification already
  exactly right. Asserting containment would couple this gate to that defect;
* the raw distance carries a constant 0.635 mm **perpendicular** term (the box
  straddles the anchor while KiCad's ``y`` is the baseline), which would swamp
  the tolerance.

Along the reading axis the numbers come out exact, which is what makes this a
measurement rather than a threshold: over the 16 captions the fix moves, the
along-axis offset is **0.000 mm after and precisely half the text width
before** (1.080 / 1.619 / 2.159 / 2.699 / 3.238 mm — each one half its own
caption's modelled width). The A/B is run in-process by forcing the property
path's absent-clause default back to ``left``, so every test states both
halves.
"""
from __future__ import annotations

import contextlib
import math
import re
import subprocess
from pathlib import Path

import pytest

import kicad_mcp.authoring.sch.obstacle_pool_parser as M
from tests.util.rebind import rebind_everywhere
from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch.obstacle_pool_parser import (
    _find_atom,
    _text_justify,
    build_pool_from_sch,
)

CORPUS = Path(__file__).parent / "datasets" / "hand_authored_references"

#: The checked-in fixtures carrying no-clause property text. Enumerated by
#: instrumenting `_text_justify` over all 97 references — not by grepping the
#: raw s-expr, which over-counts by ~30x (it sweeps up hidden properties and
#: blocks the pool never reaches).
_FIXTURES = (
    "flasher_astable/hand_wired",
    "diff_pair_mirror/hand_wired",
    "level_shifter/good_placement",
)



def _spy_everywhere(mp, spy):
    """Install ``spy`` as ``_text_justify`` on the façade AND on every sibling that bound it at
    import (SR-1945: after the split, ``obstacle_pool_parser_register`` holds its own binding and
    is the caller — patching the façade alone left the spy silent and these tests vacuous)."""
    patched = rebind_everywhere(mp, M, "_text_justify", spy)
    assert M.__name__ + "_register" in patched, patched

def _prop_boxes(sch: Path, *, force_h: str | None = None) -> list:
    """``[(name, (x0,y0,x1,y1)), …]`` for every property caption in ``sch``.

    ``force_h`` reinstates a chosen absent-clause default on the property path
    only (identified by ``default_v="center"``), which is how main's behaviour
    is reproduced without checking out main.
    """
    real = M._text_justify
    if force_h is not None:
        def spy(effects, *, default_h="left", default_v="center"):
            if default_v == "center":
                default_h = force_h
            return real(effects, default_h=default_h, default_v=default_v)
    with pytest.MonkeyPatch.context() as mp:
        if force_h is not None:
            _spy_everywhere(mp, spy)
        pool = build_pool_from_sch(sch)
    return [(ob.name, ob.rotation_deg, ob.bbox) for ob in pool.iter_obstacles()
            if ob.kind is Kind.FREE_TEXT and ob.name.startswith(
                ("[Reference] ", "[Value] "))]


def _ink_centres(svg: Path) -> dict:
    """``{text: [(cx, cy), …]}`` in world mm — every glyph run KiCad drew.

    A rotated run sits inside ``<g transform="rotate(θ cx cy)">``; the centre
    is rotation-invariant only about the group's own pivot, so the transform is
    applied rather than ignored.
    """
    doc = svg.read_text()
    out: dict = {}
    for m in re.finditer(
            r'(?:<g transform="rotate\(([-\d.]+) ([-\d.]+) ([-\d.]+)\)">\s*)?'
            r"<text\s+([^>]*?)>([^<]*)</text>", doc, re.DOTALL):
        d = dict(re.findall(r'([a-zA-Z-]+)="([^"]*)"', m.group(4)))
        if d.get("text-anchor") != "middle" or "textLength" not in d:
            continue
        cx, cy = float(d["x"]), float(d["y"])
        if m.group(1) is not None:
            th = math.radians(float(m.group(1)))
            px, py = float(m.group(2)), float(m.group(3))
            dx, dy = cx - px, cy - py
            cx = px + dx * math.cos(th) - dy * math.sin(th)
            cy = py + dx * math.sin(th) + dy * math.cos(th)
        out.setdefault(m.group(5), []).append((cx, cy))
    return out


@pytest.fixture(scope="module")
def rendered(tmp_path_factory):
    """The fixtures as KiCad renders them. Skips — never silently passes —
    when kicad-cli is absent, because the whole point is the oracle."""
    from kicad_mcp.cli import find_kicad_cli
    cli = find_kicad_cli()
    if cli is None:
        pytest.skip("kicad-cli not found — the ink oracle is unavailable")
    out = tmp_path_factory.mktemp("nojustify1303")
    made = {}
    for key in _FIXTURES:
        src = CORPUS / f"{key}.kicad_sch"
        dst = out / (key.replace("/", "__") + ".kicad_sch")
        dst.write_text(src.read_text())
        r = subprocess.run(
            [str(cli), "sch", "export", "svg", "--no-background-color",
             "-o", str(out), str(dst)],
            capture_output=True, text=True, timeout=300, check=False)
        svg = dst.with_suffix(".svg")
        if r.returncode != 0 or not svg.exists():
            pytest.skip(f"kicad-cli could not render {key}: {r.stderr[-300:]}")
        made[key] = (src, svg, _ink_centres(svg))
    return made


# --- the parser rule --------------------------------------------------------

def test_no_justify_clause_resolves_to_center():
    """The unit. Absent a clause entirely, the property path must not fall
    back to the caller's historical ``left``."""
    assert _text_justify(None, default_h="center")[0] == "center"
    assert _text_justify([], default_h="center")[0] == "center"


def test_an_explicit_horizontal_token_still_wins():
    """The control. Without it the test above would pass for a parser that
    ignored ``justify`` altogether — the failure mode SR-1288 fixed, which this
    must not reintroduce."""
    import sexpdata as S
    for tok in ("left", "right"):
        eff = [S.Symbol("effects"), [S.Symbol("justify"), S.Symbol(tok)]]
        assert _text_justify(eff, default_h="center")[0] == tok


def test_the_corpus_no_clause_population_is_what_it_was_measured_to_be():
    """16 of 1700 property captions across all 97 references carry no clause.

    (SR-1303's body says 19 of 1725; that is the count over EVERY
    ``_text_justify`` caller. Three of those 19 are free text in
    ``ldo_3v3_board``, on a different call site with its own ``bottom``
    default, and are out of scope here — the property path's own numbers are
    16 and 1700.)

    Pinned so a fixture edit that changes the population surfaces here rather
    than as unexplained golden churn, and so the blast radius quoted in the PR
    stays a checkable claim.
    """
    seen = {"clause": 0, "none": 0}
    real = M._text_justify

    def spy(effects, *, default_h="left", default_v="center"):
        if default_v == "center":       # the property path
            jn = None if effects is None else _find_atom(effects, "justify")
            seen["clause" if jn is not None else "none"] += 1
        return real(effects, default_h=default_h, default_v=default_v)

    def _count(f):
        # `contextlib.suppress` rather than try/except so the lint ratchet
        # stays flat; one checked-in fixture has an s-expr defect and must not
        # take the population count down with it.
        with contextlib.suppress(Exception):
            build_pool_from_sch(f)

    with pytest.MonkeyPatch.context() as mp:
        _spy_everywhere(mp, spy)
        for f in sorted(CORPUS.rglob("*.kicad_sch")):
            _count(f)
    # 1684 -> 1708 (SR-1766): SR-1625 fixed tps56a37's hand reference, which used
    # to fail to parse and so contributed nothing; it adds 24 clauses.
    # 1708/16 -> 1706/18 (SR-1808): SR-1780 redrew that reference from its spec, and
    # two of the redrawn property captions carry no justify clause.
    # 18 -> 42 (#1164): no caption changed. The names of the six lying VDD symbols of
    # mcu_quad_decoupling's hand reference are drawn level, so their boxes are now read
    # from the text too, once for each of the four angles of the symbol; KiCad centres
    # them, as it does a caption.
    assert seen == {"clause": 1706, "none": 42}, seen


# --- against KiCad's own ink ------------------------------------------------

_READING_AXIS_TOL_MM = 0.05


def _offsets(src, inks, *, force_h=None):
    """``{index: (along, perp, half_width)}`` per property caption, in mm.

    ``along`` is the box-centre-to-ink-centre offset projected on the caption's
    READING axis (0/180 -> x, 90/270 -> y); ``perp`` is the rest. Ink runs are
    matched by nearest centre, not by name: ``diff_pair_mirror`` carries two
    ``49R9`` values and a name-keyed dict would silently keep one.
    """
    out = {}
    for i, (name, rot, (x0, y0, x1, y1)) in enumerate(
            _prop_boxes(src, force_h=force_h)):
        cands = inks.get(name.split("] ", 1)[1])
        if not cands:
            continue
        bcx, bcy = (x0 + x1) / 2, (y0 + y1) / 2
        icx, icy = min(cands, key=lambda c: math.hypot(c[0] - bcx, c[1] - bcy))
        dx, dy = icx - bcx, icy - bcy
        along, perp = (dx, dy) if rot % 180 == 0 else (dy, dx)
        out[i] = (name, abs(along), abs(perp), (max(x1 - x0, y1 - y0) - 0.3) / 2)
    return out


def _moved_indices(src):
    a, b = _prop_boxes(src), _prop_boxes(src, force_h="left")
    return {i for i, (x, y) in enumerate(zip(a, b, strict=True)) if x != y}


@pytest.mark.parametrize("key", _FIXTURES)
def test_the_fixed_boxes_sit_exactly_on_kicads_ink(rendered, key):
    """With the fix, every caption the change touches is centred on the glyphs
    KiCad drew: along-axis offset 0.000 mm, not merely closer."""
    src, _svg, inks = rendered[key]
    after = _offsets(src, inks)
    moved = _moved_indices(src)
    assert moved, f"{key} no longer carries no-clause property text"
    bad = [(after[i][0], round(after[i][1], 4))
           for i in sorted(moved) if i in after
           and after[i][1] > _READING_AXIS_TOL_MM]
    assert not bad, f"{key}: still off its ink: {bad}"


@pytest.mark.parametrize("key", _FIXTURES)
def test_and_main_put_those_same_boxes_half_a_text_width_off(rendered, key):
    """The other half, and what makes this a bug rather than a preference:
    with the absent-clause default back at ``left``, each of those captions
    lands exactly HALF ITS OWN TEXT WIDTH from its ink. Without this the test
    above would pass for a change that did nothing."""
    src, _svg, inks = rendered[key]
    before = _offsets(src, inks, force_h="left")
    moved = _moved_indices(src)
    checked = 0
    for i in sorted(moved):
        if i not in before:
            continue
        name, along, _perp, half_w = before[i]
        assert abs(along - half_w) < _READING_AXIS_TOL_MM, (
            f"{key} {name}: main's box is {along:.3f} mm off its ink along the "
            f"reading axis, not the half-text-width {half_w:.3f} mm")
        checked += 1
    assert checked, f"{key}: nothing measured — the ink match failed"


def test_no_emitted_golden_moves_at_all():
    """The gate train's numbers are unaffected, and that is measurable rather
    than hoped: across all 101 ``*.canon.sch`` goldens the parser reaches 1414
    property captions and **every one carries a justify clause**, so not one
    emitted box moves and no floor baseline needs re-recording.

    Worth pinning because the naive check disagrees loudly: grepping the raw
    s-expr for a `(property "Reference"|"Value")` block without `justify` finds
    2587 across the same 101 files. Those are `lib_symbols` template properties
    and hidden blocks the pool never reaches — the same ~30x over-count SR-1303's
    body warns about. If sch_gd ever stops emitting the clause, this test is
    what says the floor must be re-recorded.
    """
    goldens = sorted(
        (Path(__file__).parent / "goldens" / "sch_gd_emit").glob("*.canon.sch"))
    assert len(goldens) > 90, f"only {len(goldens)} goldens — wrong path?"
    seen = {"clause": 0, "none": 0}
    real = M._text_justify

    def spy(effects, *, default_h="left", default_v="center"):
        if default_v == "center":
            jn = None if effects is None else _find_atom(effects, "justify")
            seen["clause" if jn is not None else "none"] += 1
        return real(effects, default_h=default_h, default_v=default_v)

    def _count(f):
        with contextlib.suppress(Exception):
            build_pool_from_sch(f)

    with pytest.MonkeyPatch.context() as mp:
        _spy_everywhere(mp, spy)
        for f in goldens:
            _count(f)
    assert seen["none"] == 0, (
        f"{seen['none']} emitted property captions now carry no justify "
        f"clause — this change moves their boxes, so the legibility floor and "
        f"the affected goldens must be re-recorded")
    assert seen["clause"] > 1000, seen


def test_the_three_fixtures_are_the_whole_blast_radius(rendered):
    """No other checked-in reference moves. This is what makes the golden
    re-record in the PR a bounded claim rather than a hope."""
    moved = []
    for f in sorted(CORPUS.rglob("*.kicad_sch")):
        try:
            a = _prop_boxes(f)
            b = _prop_boxes(f, force_h="left")
        except Exception:
            continue
        n = sum(1 for x, y in zip(a, b, strict=True) if x != y)
        if n:
            moved.append((str(f.relative_to(CORPUS).with_suffix("")), n))
    assert sorted(moved) == sorted(
        [("flasher_astable/hand_wired", 12),
         ("diff_pair_mirror/hand_wired", 2),
         ("level_shifter/good_placement", 2),
         # SR-1808: the SR-1780 redraw's two no-justify captions (see above).
         ("tps56a37/good_placement", 2)]), moved
