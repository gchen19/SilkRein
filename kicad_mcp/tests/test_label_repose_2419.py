"""SR-2419 — a plain label printed into a body whose SR-2409 flip was refused is re-posed.

lt3045's ``PGFB`` is the routine-corpus case: a vertical label at R3's pin tip
with 4.03 mm² of text inside the resistor; flipped, it lands on the ``VIN``
label (a HARD naming it), so SR-2409 put the flip back. ``label_repose`` turns it
horizontal at the same tip, where the pool is clear, and the scorer agrees.
"""
from __future__ import annotations

import json
import re

import pytest

from kicad_mcp.authoring.sch.obstacle_pool import (
    Kind,
    ObstaclePool,
    make_body_obstacle,
    make_pin_stub_obstacle,
    make_pin_text_obstacle,
    make_pin_tip_obstacle,
    make_wire_obstacle,
)
from kicad_mcp.authoring.sch_gd import label_repose as lr
from kicad_mcp.authoring.sch_gd.verification import golden as gh

_IN_BODY = "label_inside_body"


# --- candidates -----------------------------------------------------------------

class _Lab:
    def __init__(self, net, at, rotation, justify=""):
        self.net, self.at, self.rotation, self.justify = net, at, rotation, justify


def test_text_direction_follows_justify_not_rotation():
    assert lr._text_dir(0, "") == (1, 0)
    assert lr._text_dir(180, "") == (1, 0)          # rot 180 + justify left reads +x
    assert lr._text_dir(180, "right") == (-1, 0)
    assert lr._text_dir(90, "") == (0, -1)
    assert lr._text_dir(270, "right") == (0, 1)


def test_candidates_turn_at_the_tip_first_then_slide_outward():
    lab = _Lab("TIMING", (118.11, 118.11), 180.0)   # left-side pin, text runs into the body
    cands = lr._candidates(lab, (-1, 0))
    at_tip = [c for c in cands if c[3] == 0.0]
    assert [c[1] for c in at_tip] == [90, 90, 270, 270]      # turned, no slide
    assert all(c[0] == (118.11, 118.11) for c in at_tip)
    slid = [c for c in cands if c[3] > 0.0]
    assert slid[0] == ((116.84, 118.11), 180, "right", 1.27)  # first stop reads outward
    assert max(c[3] for c in slid) == pytest.approx(lr.SLIDE_MAX_MM)
    assert all(c[0][0] < 118.11 and c[0][1] == 118.11 for c in slid)


# --- the pool pre-check ---------------------------------------------------------------

def _pool_with_body_and_wire():
    pool = ObstaclePool()
    pool.add(make_body_obstacle("sym/0", "Timer:NE555P", (120.0, 110.0, 135.0, 125.0)))
    # A foreign wire running vertically 3 mm left of the pin tip.
    pool.add(make_wire_obstacle("wire/0", "", (115.0, 100.0), (115.0, 130.0)))
    return pool


def test_pool_clear_rejects_a_footprint_on_a_body_and_a_stub_across_a_wire():
    pool = _pool_with_body_and_wire()
    lab = _Lab("TIMING", (118.11, 118.11), 180.0)
    # Reading into the body at the tip: blocked by the body.
    assert not lr._pool_clear(pool, "label/x", lab, (118.11, 118.11), 180, "", frozenset())
    # Turned at the tip, growing up: nothing there.
    assert lr._pool_clear(pool, "label/x", lab, (118.11, 118.11), 90, "", frozenset())
    # Slid 5.08 mm out: the stub from the tip would cross the foreign wire at x=115.
    assert not lr._pool_clear(pool, "label/x", lab, (113.03, 118.11), 180, "right",
                              frozenset())


def _pool_with_an_ic_pin(foreign_text_under_the_stub=False):
    """An IC's left-side pin: tip at (118.11, 118.11), 2.54 mm long. Its text box
    is the parser's — name inside the body, number over the pin — padded 0.63 mm
    past the tip, as every pin's is on a parsed sheet."""
    pool = ObstaclePool()
    pool.add(make_body_obstacle("sym/0", "Timer:NE555P", (120.65, 110.0, 135.0, 125.0)))
    pool.add(make_pin_tip_obstacle("tip/0", "U1", "6", (118.11, 118.11)))
    pool.add(make_pin_stub_obstacle("stub/0", "U1", "6", (118.11, 118.11), (120.65, 118.11)))
    pool.add(make_pin_text_obstacle("ptext/0", "THR", (117.48, 117.47, 126.0, 118.74),
                                    (121.9, 118.11)))
    if foreign_text_under_the_stub:
        # Another part's pin text 2 mm out along the row: not at the tip.
        pool.add(make_pin_text_obstacle("ptext/1", "K", (115.2, 117.47, 116.6, 118.74),
                                        (115.9, 118.11)))
    return pool


def test_a_new_stub_may_start_inside_its_own_pins_text_box():
    """The pin text's pool box reaches 0.63 mm past the tip. Before the fix every
    new stub off an IC pin started inside it and was refused, so on the corpus the
    slide only ran at a passive's pin (ltm4644's ``VOUT4`` at K2 stayed in the body)."""
    lab = _Lab("TIMING", (118.11, 118.11), 180.0)
    slid = ((115.57, 118.11), 180, "right")          # 2.54 mm out, reading outward
    assert lr._pool_clear(_pool_with_an_ic_pin(), "label/x", lab, *slid, frozenset())
    # Text that is NOT the tip's own still stops the stub.
    assert not lr._pool_clear(_pool_with_an_ic_pin(foreign_text_under_the_stub=True),
                              "label/x", lab, *slid, frozenset())


# --- the shipped sheet --------------------------------------------------------------------

def _emit(fx, monkeypatch=None, flag=True, combo=None):
    if monkeypatch is not None:
        monkeypatch.setattr(lr, "REPOSE_LABELS_IN_BODY", flag)
    if combo is None:
        combo = json.loads(gh._combo_path(fx).read_text())["combo"]
    return gh.emit_fixed(fx, combo)


_PGFB = re.compile(r'\(label "PGFB"\n\t\t\(at ([\d.]+) ([\d.]+) (\d+)\)\n'
                   r'\t\t\(effects \(font \(size 1\.27 1\.27\)\) \(justify (\w+)\)\)')


def _score(tmp_path, fx, text):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    p = tmp_path / f"{fx}.kicad_sch"
    p.write_text(text)
    return score_schematic(p, spec=parse_spec(gh.load_spec(fx), strict=False))


def test_lt3045_pgfb_leaves_the_resistor(tmp_path, monkeypatch):
    """PINNED-OFF case since SR-2839: L3's crossing-trunk -> label gate now refuses
    the PGFB conversion (its pin label landed under R1's GND glyph, a LETHAL
    ``power_glyph_on_label``), so the shipped lt3045 keeps PGFB wired and has no
    label inside R3 to re-pose. The build here turns that one gate term off
    (``glue_stages_labels._glyph_on_label`` -> 0), which restores the pre-SR-2839
    sheet byte for byte, so this still exercises SR-2419's re-pose on its own case.
    SR-3437: and since the side comb the recorded combo hangs R3 and R4 on the
    PGFB pin, so the build is also pinned to the combo recorded before it."""
    from kicad_mcp.authoring.sch_gd import glue_stages_labels as gsl
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import clear
    monkeypatch.setattr(gsl, "_glyph_on_label", lambda _p: 0)
    uncombed = {"open_lanes": "0"}
    clear()
    off = _emit("lt3045", monkeypatch, flag=False, combo=uncombed)
    clear()
    on = _emit("lt3045", monkeypatch, flag=True, combo=uncombed)
    clear()     # the pinned-off build must not reach a later test through the memo
    assert off != on
    sc_off, sc_on = _score(tmp_path, "lt3045", off), _score(tmp_path, "lt3045", on)
    inb = lambda sc: [v.description for v in sc.hard if v.kind.value == _IN_BODY]  # noqa: E731
    assert any("PGFB" in d for d in inb(sc_off))        # the flip pass left it inside R3
    assert not any("PGFB" in d for d in inb(sc_on))     # the re-pose took it out
    # Turned at the same tip, not slid: the anchor is unchanged, the rotation is
    # horizontal, and no stub was drawn.
    (x0, y0, r0, _j0), = [m for m in _PGFB.findall(off) if m[2] == "270"]
    (_x1, _y1, r1, _j1), = [m for m in _PGFB.findall(on) if (m[0], m[1]) == (x0, y0)]
    assert (r0, r1) == ("270", "0")
    assert on.count("(wire") == off.count("(wire")
    # The production lex did not rise, and HARD fell.
    assert sc_on.lex_tuple() <= sc_off.lex_tuple()
    assert sc_on.lex_tuple()[1] < sc_off.lex_tuple()[1]


def test_a_sheet_with_nothing_to_repose_is_untouched(monkeypatch):
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import clear
    clear()
    off = _emit("led_single_sink", monkeypatch, flag=False)
    clear()
    assert _emit("led_single_sink", monkeypatch, flag=True) == off


def test_the_precheck_pool_shares_the_geometrys_frame(monkeypatch):
    """The pool a candidate is checked against is read from a serialized copy of
    the build. The final emit centres the page (solar_charger_full moves by
    (-91, +6) mm), and a pool read from a centred file cleared every candidate
    by accident: the label anchors it holds must be the geometry's own."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch import obstacle_pool_parser as opp
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    seen = []
    real = opp.build_pool_from_sch

    def spy(path, *a, **k):
        pool = real(path, *a, **k)
        seen.append(pool)
        return pool
    monkeypatch.setattr(opp, "build_pool_from_sch", spy)
    spec = gh.load_spec("lt3045")
    combo = json.loads(gh._combo_path("lt3045").read_text())["combo"]
    res = cached_run_once(spec, combo)
    orig = {(round(lab.at[0], 3), round(lab.at[1], 3)) for lab in res.geometry.labels}
    # Shift the whole build off the page centre, on the 1.27 mm grid, so page
    # centring would translate the serialized file.
    dx, dy = 30 * 1.27, -24 * 1.27
    for lab in res.geometry.labels:
        lab.at = (lab.at[0] + dx, lab.at[1] + dy)
    for w in res.geometry.wires:
        w.a, w.b = (w.a[0] + dx, w.a[1] + dy), (w.b[0] + dx, w.b[1] + dy)
    for ps in res.geometry.power_symbols:
        ps.at = (ps.at[0] + dx, ps.at[1] + dy)
    for ref, (xy, rot) in list(res.geometry.part_poses.items()):
        res.geometry.part_poses[ref] = ((xy[0] + dx, xy[1] + dy), rot)
    for part in res.parts.values():
        part.at_mm = (part.at_mm[0] + dx, part.at_mm[1] + dy)
    want = {(round(lab.at[0], 3), round(lab.at[1], 3)) for lab in res.geometry.labels}
    n0 = len(seen)
    lr.repose_in_body_labels(res.geometry, res.parts, res.catalog,
                             parse_spec(spec, strict=False),
                             driven_power_nets=getattr(res, "driven_power_nets", frozenset()))
    assert len(seen) > n0, "the pass built no pool"
    anchors = {(round(o.anchor[0], 3), round(o.anchor[1], 3))
               for o in seen[n0].iter_kind(Kind.LABEL)}
    assert anchors == want            # the geometry's frame …
    assert not (anchors & orig)       # … not the centred one


_VOUT4 = re.compile(r'\(label "VOUT4"\n\t\t\(at ([\d.]+) ([\d.]+) (\d+)\)')


def test_ltm4644_vout4_slides_off_the_module_on_a_new_stub(tmp_path, monkeypatch):
    """ltm4644's K2 pin: ``VOUT4`` at the tip has 0.58 mm² of text in the module's
    outline and its flip is refused. The slide (1.27 mm out on a new stub, turned)
    is clear, and was refused only because the stub starts inside K2's own pin
    text box. The other three ``VOUT`` labels have no clear pose and stay."""
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import clear
    clear()
    off = _emit("ltm4644", monkeypatch, flag=False)
    clear()
    on = _emit("ltm4644", monkeypatch, flag=True)
    sc_off, sc_on = _score(tmp_path, "ltm4644", off), _score(tmp_path, "ltm4644", on)
    inb = lambda sc: [v.description for v in sc.hard if v.kind.value == _IN_BODY]  # noqa: E731
    assert len(inb(sc_off)) == 4 and len(inb(sc_on)) == 3
    assert on.count("(wire") == off.count("(wire") + 1          # the one new stub
    moved = set(_VOUT4.findall(on)) - set(_VOUT4.findall(off))
    assert len(moved) == 1 and next(iter(moved))[2] == "90"     # turned off the pin row
    assert sc_on.lex_tuple() <= sc_off.lex_tuple()
    assert (sc_on.lex_tuple()[0], sc_on.lex_tuple()[1]) == (0, sc_off.lex_tuple()[1] - 1)
