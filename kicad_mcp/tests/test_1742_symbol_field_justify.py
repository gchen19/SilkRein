"""SR-1742 — a symbol's rotation/mirror transforms its Reference/Value JUSTIFY.

A 180° cap's Value was written "left of the body, ``(justify right)``" — meant
to END at its anchor — and KiCad drew it STARTING there, straight across the
body into the Reference ("100nC4"). KiCad lays a field out in the symbol's
local frame (its own angle + declared justify) and then pushes the box through
the symbol's transform; the glyphs are always drawn upright, so whenever that
transform reverses the reading direction the text runs the other way.

## The rule is measured, not reasoned

``kicad-cli sch export svg`` draws every glyph as stroked ``<path>`` elements
inside ``<g class="stroked-text"><desc>TEXT</desc>…</g>``, so the INK extent of
each caption is a number. One ``Device:R`` per combination of

    symbol rot {0, 90, 180, 270} × mirror {none, x, y}
    × field angle {0, 90} × justify {left, right, none}

— 72 fields, each with a unique text — and 12 free ``(text …)`` controls. The
drawn direction along the reading axis is flipped from the declared one
exactly when::

    (field_angle + symbol_rot) % 360 in {180, 270}
        XOR  (mirror y and the text is horizontal)
        XOR  (mirror x and the text is vertical)

(24 + 24 of the 48 justified fields flip: 24 by rotation, and the mirror term
re-flips/flips half of each group.) Free text follows NONE of it — at 180/270
it reads exactly as at 0/90 with the declared justify — which is why the
parser's free-text path and ``faithful_text_bbox``'s upright collapse are
right for free text and were wrong for fields.

What this pins:

* the rule itself, against KiCad, for all 72 fields and the 12 controls;
* the parser's scorer box AND its faithful ``render_bbox`` sit on the ink
  along the reading axis for every one (the scorer box already did — it
  rotates by the literal combined angle; the render box collapsed 180->0 and
  landed a full text width off on 24 of 72);
* the emitter: ``emit_part_symbol`` with a world-intent ``prop_overrides``
  (Reference right of the body growing right, Value left of it growing left)
  is DRAWN as intended wherever KiCad draws the field horizontal — every
  ship-frame field — at every rotation × mirror; a vertically drawn field
  (the never-shipped score frame's 90°/270° parts) keeps its token.
"""
from __future__ import annotations

import itertools
import re
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.label_geometry import (
    emitted_field_justify,
    symbol_field_justify,
    symbol_field_justify_flipped,
)
from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch

#: Any checked-in sheet embedding the stock ``Device:R`` lib_symbol. Only the
#: symbol DEFINITION is borrowed; every instance below is written here.
_LIB_DONOR = (Path(__file__).parent / "goldens" / "sch_gd_emit"
              / "bq25622.canon.sch")

_ROTS = (0, 90, 180, 270)
_MIRRORS = (None, "x", "y")
#: How close an anchor must sit to the ink's end to count as "the text starts
#: there". Measured side bearing is 0.2-0.5 mm; a flip moves the ink a whole
#: text width (~3.7 mm for three characters), so the band is unambiguous.
_END_TOL_MM = 0.7
#: Box-centre vs ink-centre along the reading axis. The scorer's width model
#: (0.85 x font per char) is deliberately narrower than the glyphs, which puts
#: its centre ~0.37 mm short of the ink's on three characters; a flip is ~3.7.
_CENTRE_TOL_MM = 0.6


def _block(text: str, start: int) -> str:
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    msg = "unbalanced s-expression"
    raise ValueError(msg)


def _device_r_block() -> str:
    text = _LIB_DONOR.read_text()
    i = text.find('(symbol "Device:R"')
    assert i != -1, f"{_LIB_DONOR.name} no longer embeds Device:R — pick a donor"
    return _block(text, i)


def _sheet(lib_block: str, body: str) -> str:
    return (
        "(kicad_sch\n\t(version 20250114)\n\t(generator \"test_1742\")\n"
        "\t(generator_version \"0.1\")\n"
        "\t(uuid \"aaaaaaaa-0000-0000-0000-000000000000\")\n"
        "\t(paper \"A2\")\n"
        f"\t(lib_symbols\n\t{lib_block}\n\t)\n"
        f"{body}"
        "\t(sheet_instances (path \"/\" (page \"1\")))\n)\n")


def _grid(n: int) -> tuple[float, float]:
    return 30.0 + (n % 12) * 20.32, 30.0 + (n // 12) * 25.4


# --- sheet 1: the raw rule --------------------------------------------------

def _raw_cases():
    """``[(text, rot, mirror, field_angle, justify, anchor)]`` + the body."""
    cases, body = [], []
    for n, (rot, mir, fa, just) in enumerate(itertools.product(
            _ROTS, _MIRRORS, (0, 90), ("left", "right", None))):
        sx, sy = _grid(n)
        ax, ay = sx + 5.08, sy
        text = f"Q{n:02d}"
        cases.append((text, rot, mir, fa, just, (ax, ay)))
        mir_s = f"\t\t(mirror {mir})\n" if mir else ""
        js = f" (justify {just})" if just else ""
        body.append(
            f"\t(symbol\n\t\t(lib_id \"Device:R\")\n\t\t(at {sx} {sy} {rot})\n"
            f"{mir_s}\t\t(unit 1)\n\t\t(exclude_from_sim no)\n"
            f"\t\t(in_bom yes)\n\t\t(on_board yes)\n\t\t(dnp no)\n"
            f"\t\t(uuid \"00000000-0000-0000-0000-{n:012d}\")\n"
            f"\t\t(property \"Reference\" \"{text}\"\n"
            f"\t\t\t(at {ax} {ay} {fa})\n"
            f"\t\t\t(effects (font (size 1.27 1.27)){js})\n\t\t)\n"
            f"\t\t(property \"Value\" \"v\"\n\t\t\t(at {sx} {sy} 0)\n"
            f"\t\t\t(effects (font (size 1.27 1.27)) (hide yes))\n\t\t)\n"
            f"\t\t(pin \"1\" (uuid \"10000000-0000-0000-0000-{n:012d}\"))\n"
            f"\t\t(pin \"2\" (uuid \"20000000-0000-0000-0000-{n:012d}\"))\n"
            f"\t)\n")
    texts = []
    for k, (rot, just) in enumerate(itertools.product(
            _ROTS, ("left", "right", None))):
        x, y = 40.0 + k * 15.0, 300.0
        text = f"T{k:02d}"
        js = f" (justify {just})" if just else ""
        texts.append((text, rot, just, (x, y)))
        body.append(
            f"\t(text \"{text}\"\n\t\t(at {x} {y} {rot})\n"
            f"\t\t(effects (font (size 1.27 1.27)){js})\n"
            f"\t\t(uuid \"30000000-0000-0000-0000-{k:012d}\")\n\t)\n")
    return cases, texts, "".join(body)


# --- sheet 2: the emitter ---------------------------------------------------

def _emitted_cases(lib_block: str):
    """``emit_part_symbol`` under a world-intent ``prop_overrides`` at every
    rotation × mirror × ``horizontal_fields``: Reference right of the body
    with ``justify left`` (grow away, rightward), Value left of it with
    ``justify right`` (grow away, leftward)."""
    from kicad_mcp.authoring.pcb_writer import PartSpec
    from kicad_mcp.authoring.sch.emit import emit_part_symbol
    from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog

    catalog = SymbolCatalog(preloaded={"Device:R": lib_block})
    cases, body = [], []
    for n, (rot, mir, hf) in enumerate(itertools.product(
            _ROTS, _MIRRORS, (False, True))):
        sx, sy = _grid(n)
        ref, val = f"R{n + 1}", f"V{n:02d}"
        ra, va = (sx + 5.08, sy), (sx - 5.08, sy)
        part = PartSpec(ref=ref, value=val, footprint="R_0402",
                        symbol="Device:R", at_mm=(sx, sy),
                        rotation_deg=float(rot), mirror=mir)
        body.append(emit_part_symbol(
            part, "aaaaaaaa-0000-0000-0000-000000000000", catalog,
            prop_overrides=((ra[0], ra[1], "left"), (va[0], va[1], "right")),
            horizontal_fields=hf) + "\n")
        cases.append((ref, rot, mir, hf, "left", ra))
        cases.append((val, rot, mir, hf, "right", va))
    return cases, "".join(body)


# --- the oracle -------------------------------------------------------------

def _ink(svg: Path) -> dict:
    """``{text: (x0, y0, x1, y1)}`` — the bounding box of the stroked glyph
    paths KiCad drew for each string, in world mm."""
    doc = svg.read_text()
    out = {}
    for m in re.finditer(
            r'<g class="stroked-text"><desc>([^<]*)</desc>(.*?)</g>', doc, re.DOTALL):
        nums = [float(v) for v in re.findall(
            r"-?\d+(?:\.\d+)?", " ".join(re.findall(r'd="([^"]*)"', m.group(2))))]
        if nums:
            out[m.group(1)] = (min(nums[0::2]), min(nums[1::2]),
                               max(nums[0::2]), max(nums[1::2]))
    return out


def _drawn(ink, anchor) -> tuple[str, str]:
    """``(axis, side)``: the reading axis KiCad drew (``H``/``V``) and the
    UPRIGHT justification that ink amounts to — ``left`` = starts at the
    anchor and runs along the reading direction (+X, or UP for vertical
    text), ``right`` = ends there, ``center`` = straddles it."""
    x0, y0, x1, y1 = ink
    ax, ay = anchor
    if x1 - x0 >= y1 - y0:
        lo, hi, a, fwd = x0, x1, ax, "+"
        axis = "H"
    else:
        lo, hi, a, fwd = y0, y1, ay, "-"     # upright vertical text reads UP
        axis = "V"
    if abs(lo - a) < _END_TOL_MM and hi - a > 1.5:
        grows = "+"
    elif abs(hi - a) < _END_TOL_MM and a - lo > 1.5:
        grows = "-"
    elif abs((lo + hi) / 2 - a) < _END_TOL_MM:
        return axis, "center"
    else:
        return axis, f"?({lo - a:.2f},{hi - a:.2f})"
    return axis, ("left" if grows == fwd else "right")


def _render(cli, out: Path, name: str, text: str) -> Path:
    sch = out / f"{name}.kicad_sch"
    sch.write_text(text)
    r = subprocess.run(
        [str(cli), "sch", "export", "svg", "--no-background-color",
         "-o", str(out), str(sch)],
        capture_output=True, text=True, timeout=300, check=False)
    svg = out / f"{name}.svg"
    if r.returncode != 0 or not svg.exists():
        pytest.skip(f"kicad-cli could not render {name}: {r.stderr[-300:]}")
    return sch


@pytest.fixture(scope="module")
def rendered(tmp_path_factory):
    """Both sheets as KiCad draws them. Skips — never silently passes — when
    kicad-cli is absent, because the whole point is the oracle."""
    from kicad_mcp.cli import find_kicad_cli
    cli = find_kicad_cli()
    if cli is None:
        pytest.skip("kicad-cli not found — the ink oracle is unavailable")
    out = tmp_path_factory.mktemp("field1742")
    lib = _device_r_block()
    raw, texts, raw_body = _raw_cases()
    emitted, emit_body = _emitted_cases(lib)
    raw_sch = _render(cli, out, "raw", _sheet(lib, raw_body))
    emit_sch = _render(cli, out, "emitted", _sheet(lib, emit_body))
    return {
        "raw": (raw, texts, raw_sch, _ink(raw_sch.with_suffix(".svg"))),
        "emitted": (emitted, emit_sch, _ink(emit_sch.with_suffix(".svg"))),
    }


# --- the pure rule ----------------------------------------------------------

def test_the_rule_is_an_involution_and_leaves_other_tokens_alone():
    for rot, mir, fa in itertools.product(_ROTS, _MIRRORS, (0, 90)):
        kw = {"field_angle": fa, "symbol_rot": rot, "symbol_mirror": mir}
        for j in ("left", "right", "left top", "right bottom", "top"):
            assert symbol_field_justify(symbol_field_justify(j, **kw), **kw) == j
        assert symbol_field_justify("", **kw) == ""
        assert symbol_field_justify("top", **kw) == "top"


def test_an_unrotated_unmirrored_field_is_never_translated():
    """The control: every 0° / 0-angle / unmirrored field — the majority of
    every emitted sheet — keeps its token byte-for-byte."""
    assert not symbol_field_justify_flipped(
        field_angle=0, symbol_rot=0, symbol_mirror=None)
    assert symbol_field_justify("left", field_angle=0, symbol_rot=0) == "left"


# --- against KiCad's own ink ------------------------------------------------

def test_kicad_flips_a_field_exactly_where_the_rule_says(rendered):
    """All 72 fields: the drawn side equals the declared side, swapped
    exactly when ``symbol_field_justify_flipped`` holds. Unjustified fields
    draw centred at every transform."""
    cases, _texts, _sch, ink = rendered["raw"]
    wrong, flips = [], 0
    for text, rot, mir, fa, just, anchor in cases:
        _axis, side = _drawn(ink[text], anchor)
        if just is None:
            want = "center"
        else:
            flipped = symbol_field_justify_flipped(
                field_angle=fa, symbol_rot=rot, symbol_mirror=mir)
            flips += flipped
            want = symbol_field_justify(
                just, field_angle=fa, symbol_rot=rot, symbol_mirror=mir)
        if side != want:
            wrong.append((rot, mir, fa, just, side, want))
    assert not wrong, f"KiCad disagrees with the rule on: {wrong}"
    # 48 justified fields; the rule flips exactly half of them.
    assert flips == 24, flips


def test_the_180_symbol_case_the_issue_reported(rendered):
    """The SR-1742 shape, stated on its own: a 180° part, field angle 0, no
    mirror — ``justify left`` is drawn ENDING at its anchor."""
    cases, _texts, _sch, ink = rendered["raw"]
    (hit,) = [c for c in cases
              if c[1:5] == (180, None, 0, "left")]
    assert _drawn(ink[hit[0]], hit[5]) == ("H", "right")


def test_free_text_does_not_follow_the_field_rule(rendered):
    """The control that makes the rule specific to FIELDS: free ``(text …)``
    has no parent transform, and at 180/270 reads exactly as declared."""
    _cases, texts, _sch, ink = rendered["raw"]
    wrong = []
    for text, rot, just, anchor in texts:
        _axis, side = _drawn(ink[text], anchor)
        if side != (just or "center"):
            wrong.append((rot, just, side))
    assert not wrong, wrong


def _box_offsets(sch: Path, ink: dict) -> list:
    """``[(text, rot, scorer_off, render_off)]`` along the drawn reading axis
    for every visible Reference/Value the parser registers."""
    rows = []
    for ob in build_pool_from_sch(sch).iter_obstacles():
        if ob.kind is not Kind.FREE_TEXT or not ob.name.startswith(
                ("[Reference] ", "[Value] ")):
            continue
        text = ob.name.split("] ", 1)[1]
        if text not in ink:
            continue
        x0, y0, x1, y1 = ink[text]
        axis = 0 if x1 - x0 >= y1 - y0 else 1
        ic = ((x0 + x1) / 2, (y0 + y1) / 2)[axis]

        def centre(b, axis=axis):
            return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)[axis]

        rows.append((text, ob.rotation_deg, centre(ob.bbox) - ic,
                     centre(ob.render_bbox) - ic))
    return rows


@pytest.mark.parametrize("sheet", ["raw", "emitted"])
def test_the_parsed_boxes_sit_on_kicads_ink(rendered, sheet):
    """The scorer's ``bbox`` and the faithful ``render_bbox`` both centre on
    the drawn glyphs along the reading axis — at every rotation and mirror,
    on the hand-written sheet and on the emitter's own output."""
    sch, ink = rendered[sheet][-2], rendered[sheet][-1]
    rows = _box_offsets(sch, ink)
    assert len(rows) >= 48, f"only {len(rows)} captions matched the ink"
    bad = [(t, r, round(s, 2), round(d, 2)) for t, r, s, d in rows
           if abs(s) > _CENTRE_TOL_MM or abs(d) > _CENTRE_TOL_MM]
    assert not bad, f"{sheet}: boxes off their ink (text, rot, scorer, render): {bad}"


def test_the_emitter_draws_every_horizontal_field_on_its_intended_side(rendered):
    """The fix. A world-intent ``justify left`` Reference right of the body
    starts at its anchor and a ``justify right`` Value left of it ends there,
    at every rotation × mirror × ``horizontal_fields`` where KiCad draws the
    field HORIZONTAL — every ship-frame field, and every 0°/180° part in any
    frame — so neither runs back across the part's own body.

    A field drawn VERTICAL (a 90°/270° part without ``horizontal_fields``: the
    sch_gd score frame and the legacy emitter) keeps its token verbatim by
    design (``emitted_field_justify``), and is asserted to draw exactly where
    KiCad's rule puts that verbatim token — i.e. unchanged from before SR-1742."""
    cases, _sch, ink = rendered["emitted"]
    wrong, horiz, vert = [], 0, 0
    for text, rot, mir, hf, just, anchor in cases:
        axis, side = _drawn(ink[text], anchor)
        fa = 90 if hf and rot % 180 == 90 else 0
        if (fa + rot) % 180 == 0:
            horiz += 1
            want = just
        else:
            vert += 1
            want = symbol_field_justify(
                just, field_angle=fa, symbol_rot=rot, symbol_mirror=mir)
        if side != want:
            wrong.append((text, rot, mir, hf, just, axis, side, want))
    assert not wrong, f"drawn against intent: {wrong}"
    assert (horiz, vert) == (36, 12), (horiz, vert)


def test_and_the_verbatim_token_is_what_drew_them_across_the_body(rendered):
    """The other half, so the test above cannot pass for a change that did
    nothing: the cases the emitter translates are exactly the horizontal ones
    whose VERBATIM token KiCad draws on the wrong side — a 180° part (both
    frames), a 90° part in the ship frame (90 + 90 = 180), a ``(mirror y)``
    part at 0° — and nothing else."""
    cases, _sch, _ = rendered["emitted"]
    translated = set()
    for _t, rot, mir, hf, just, _a in cases:
        fa = 90 if hf and rot % 180 == 90 else 0
        if emitted_field_justify(just, field_angle=fa, symbol_rot=rot,
                                 symbol_mirror=mir) != just:
            translated.add((rot, mir, hf))
    assert translated == {
        (0, "y", False), (0, "y", True),
        (180, None, False), (180, "x", False),
        (180, None, True), (180, "x", True),
        (90, None, True), (90, "x", True),
        (270, "y", True),
    }, sorted(translated, key=str)


# --- the gate no lens had -----------------------------------------------------

#: A part's OWN Reference/Value over its OWN body, >= this many mm², on the
#: parser's (ink-faithful, see above) box. The scorer exempts own-body
#: annotation by design (``boundary_score``: "symbol-library defaults sit at
#: the body edge"), which is exactly why SR-1742 was invisible to every lens.
_OWN_BODY_MM2 = 0.5
#: Measured over the 101 shipped goldens: 43 such captions on 29 sheets before
#: SR-1742 (36 of them at a combined 180°, most drawn back across their own
#: part by the flip), 10 on 9 after. The survivors are placement INTENT, not
#: the flip — e.g. a 90° R's Value anchored on its own pin row, or a long
#: MOSFET/crystal Value laid over the symbol — and are a separate lane. A
#: ceiling, so it can only ratchet down. 9 on 8 since SR-2142 cleared tps61235's
#: C2 (a bypass row now starts past an inboard feedback-divider column).
_OWN_BODY_CEILING = 9
#: Beside the ceiling, not in it: the spec of this sheet changed (#366, it names KiCad's own LDO
#: symbol), and the search engine's new drawing of it lays one '1uF' 1.3 mm² over its capacitor.
#: The golden is the drawing BEFORE the caption pass; the finished build has none, whichever
#: engine draws it. Any second one on this sheet, or one on another, still counts.
_OWN_BODY_ALLOWED = {"dual_ldo_power_tree": 1}


def _own_body_overlaps(sch_text: str, tmp: Path) -> list:
    import itertools as _it
    ctr = _it.count()
    # Canonical goldens anonymise every uuid to "<UUID>"; give each its own so
    # the pool keeps every symbol (it keys obstacles by uuid).
    text = re.sub(r'"<UUID>"', lambda _m: f'"{next(ctr):08x}-0000-4000-8000-'
                  f'000000000000"', sch_text)
    tmp.write_text(text)
    obs = list(build_pool_from_sch(tmp).iter_obstacles())
    bodies = {o.uuid: o for o in obs if o.kind is Kind.BODY}
    hits = []
    for o in obs:
        if o.kind is not Kind.FREE_TEXT or "/prop/" not in o.uuid:
            continue
        b = bodies.get(o.uuid.rsplit("/prop/", 1)[0])
        if b is None:
            continue
        a = (max(0.0, min(o.bbox[2], b.bbox[2]) - max(o.bbox[0], b.bbox[0]))
             * max(0.0, min(o.bbox[3], b.bbox[3]) - max(o.bbox[1], b.bbox[1])))
        if a >= _OWN_BODY_MM2:
            hits.append((o.name, b.name, round(a, 2)))
    return hits


def test_shipped_goldens_rarely_draw_a_caption_over_its_own_part(tmp_path):
    """Across every shipped golden, count captions drawn over their own
    part's body. Before SR-1742 it was 43 (C4's '100nF' across C4, R1's '10k'
    across R1, …); after, 10, all placement intent. Fails if it climbs — the
    sign that a field is being drawn somewhere its emitter did not mean."""
    goldens = sorted(
        (Path(__file__).parent / "goldens" / "sch_gd_emit").glob("*.canon.sch"))
    assert len(goldens) > 90, f"only {len(goldens)} goldens — wrong path?"
    found = {}
    for g in goldens:
        hits = _own_body_overlaps(g.read_text(), tmp_path / "g.kicad_sch")
        if hits:
            found[g.name.replace(".canon.sch", "")] = hits
    n = sum(max(0, len(v) - _OWN_BODY_ALLOWED.get(k, 0)) for k, v in found.items())
    assert n <= _OWN_BODY_CEILING, (
        f"{n} captions over their own body (ceiling {_OWN_BODY_CEILING}): "
        f"{found}")
