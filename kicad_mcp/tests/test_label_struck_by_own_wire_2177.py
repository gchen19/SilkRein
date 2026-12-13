"""SR-2177 — a net label whose TEXT is drawn along its own wire or pin line is a HARD
``label_struck_by_own_wire`` in the scorer.

compensation_network's ``{}`` sheet (the pick SR-2156 moved to) carries two:
``VSENSE`` at the free end of its wire with the text pointed back along it, and
``VIN`` at U1's pin tip with the text pointed along the pin line. kicad-cli's SVG
(the ink oracle) draws both wires inside the glyphs. Before SR-2177 neither lens
priced it — the foreign-wire label kinds skip a same-net wire by design and
LABEL × PIN_STUB has no pair rule.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.boundary_score import (
    Tier,
    ViolationKind,
    score_pool,
    score_schematic,
)
from kicad_mcp.authoring.sch.label_geometry import (
    LABEL_CONNECTION_PAD_MM,
    bboxes_for_label_rotations,
)
from kicad_mcp.authoring.sch.label_struck_by_own_wire import (
    STRUCK_MIN_FRACTION,
    STRUCK_MIN_MM,
    detect_label_struck_by_own_wire,
)
from kicad_mcp.authoring.sch.obstacle_pool import (
    Kind,
    Mutability,
    Obstacle,
    ObstaclePool,
    make_body_obstacle,
    make_pin_stub_obstacle,
    make_pin_tip_obstacle,
    make_wire_obstacle,
)
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch_gd.verification import golden as gh

_KIND = ViolationKind.LABEL_STRUCK_BY_OWN_WIRE
_PRE_2209_CN = (Path(__file__).parent / "data" / "label_struck_2177"
                / "compensation_network_pre2209.canon.sch")


def _pool(*obs) -> ObstaclePool:
    pool = ObstaclePool()
    for ob in obs:
        pool.add(ob)
    return pool


def _label(at, rot, justify, text="VSENSE", uuid="l1"):
    """A plain label exactly as the parser registers it."""
    table = bboxes_for_label_rotations(text, at, 1.27,
                                       connection_pad_mm=LABEL_CONNECTION_PAD_MM,
                                       justify=justify)
    return Obstacle(uuid=uuid, kind=Kind.LABEL, name=text, anchor=at,
                    bbox=table[rot], rotation_deg=rot,
                    mutability=Mutability.ANCHOR_LOCKED,
                    bbox_at_rotation=table, justify=justify)


def _wire(n, a, b):
    return make_wire_obstacle(uuid=f"w{n}", net_name="", start=a, end=b)


def _struck(pool, nets):
    return [(v.tier, v.kind, v.location) for v in
            detect_label_struck_by_own_wire(pool, nets)]


# --- the defect -------------------------------------------------------------

def test_text_pointed_back_along_its_own_wire_is_hard():
    """compensation_network's VSENSE: ``(at 113.03 97.79 180) (justify left)`` at the
    free end of its 7.62 mm wire — the text runs +X, back over the wire."""
    pool = _pool(_label((113.03, 97.79), 180, "left"),
                 _wire(1, (113.03, 97.79), (120.65, 97.79)))
    assert _struck(pool, {"w1": frozenset({"VSENSE"})}) == [
        (Tier.HARD, _KIND, (113.03, 97.79))]


def test_text_along_its_own_pin_line_is_hard():
    """compensation_network's VIN: at U1's pin tip, text +X along the 3.81 mm pin."""
    tip, root = (149.86, 100.33), (153.67, 100.33)
    pool = _pool(_label(tip, 180, "left", text="VIN"),
                 make_pin_tip_obstacle(uuid="u/pintip/0", ref="U1", pin_number="3", tip=tip),
                 make_pin_stub_obstacle(uuid="u/pinstub/0", ref="U1", pin_number="3",
                                        tip=tip, root=root))
    vs = detect_label_struck_by_own_wire(pool, {})
    assert [(v.tier, v.kind) for v in vs] == [(Tier.HARD, _KIND)]
    assert "pin line" in vs[0].description
    assert vs[0].items == ("l1", "u/pinstub/0")


def test_two_pin_passive_pin_line_is_inferred():
    """No PIN_STUB is registered for a 2-pin part; the pin line is tip → body edge.
    common_source_amp's ``IN`` at Cin.1 draws its text up the cap's pin."""
    tip = (120.65, 107.95)
    pool = _pool(_label(tip, 180, "left", text="IN"),
                 make_pin_tip_obstacle(uuid="c/pintip/0", ref="Cin", pin_number="1", tip=tip),
                 make_body_obstacle(uuid="c", ref="Device:C",
                                    bbox=(123.19, 105.92, 124.71, 109.98)))
    assert [v.kind for v in detect_label_struck_by_own_wire(pool, {})] == [_KIND]


def test_vertical_label_is_checked_on_its_own_axis():
    """270° justify left: text runs -Y from the anchor (kicad-cli SVG, opamp_difference
    V-); a vertical own wire up from the anchor strikes it."""
    pool = _pool(_label((50.0, 50.0), 270, "left", text="FB"),
                 _wire(1, (50.0, 50.0), (50.0, 40.0)))
    assert len(_struck(pool, {"w1": frozenset({"FB"})})) == 1


# --- what is NOT the defect -------------------------------------------------

def test_text_pointing_away_from_its_wire_is_clean():
    """The legitimate pose: the wire ENDS at the anchor, the text points away (the
    ``label_outward_justify`` pose — compensation_network's old pick)."""
    pool = _pool(_label((113.03, 97.79), 180, "right"),
                 _wire(1, (113.03, 97.79), (120.65, 97.79)))
    assert _struck(pool, {"w1": frozenset({"VSENSE"})}) == []


def test_perpendicular_own_wire_through_the_anchor_is_clean():
    pool = _pool(_label((100.0, 100.0), 0, "left"),
                 _wire(1, (100.0, 90.0), (100.0, 110.0)))
    assert _struck(pool, {"w1": frozenset({"VSENSE"})}) == []


def test_parallel_own_wire_one_grid_step_off_is_clean():
    """Ink spans [-1.04, +0.23] mm across the anchor line at 1.27 mm font: a wire
    1.27 mm above or below it is clear of the glyphs."""
    for dy in (-1.27, 1.27):
        pool = _pool(_label((100.0, 100.0), 0, "left"),
                     _wire(1, (100.0, 100.0 + dy), (110.0, 100.0 + dy)))
        assert _struck(pool, {"w1": frozenset({"VSENSE"})}) == [], dy


def test_wire_reaching_just_past_the_anchor_is_under_tolerance():
    """A run 0.4 mm into the text zone is inside the 0.22 mm leading bearing plus
    float noise — under ``STRUCK_MIN_MM``."""
    assert STRUCK_MIN_MM == 0.5
    pool = _pool(_label((100.0, 100.0), 0, "left"),
                 _wire(1, (90.0, 100.0), (100.4, 100.0)))
    assert _struck(pool, {"w1": frozenset({"VSENSE"})}) == []


def test_a_short_run_under_a_long_label_is_under_the_fraction():
    """0.9 mm of a 6.48 mm zone is 14 %, under ``STRUCK_MIN_FRACTION``."""
    assert STRUCK_MIN_FRACTION == 0.25
    pool = _pool(_label((100.0, 100.0), 0, "left"),
                 _wire(1, (99.0, 100.0), (100.9, 100.0)))
    assert _struck(pool, {"w1": frozenset({"VSENSE"})}) == []


def test_foreign_wire_is_left_to_the_foreign_kinds():
    """The own/foreign split is ``_wire_x_label``'s: a wire whose nets do not carry the
    label's name is never this kind (nothing is priced twice)."""
    pool = _pool(_label((113.03, 97.79), 180, "left"),
                 _wire(1, (113.03, 97.79), (120.65, 97.79)))
    assert _struck(pool, {"w1": frozenset({"GND"})}) == []
    assert _struck(pool, {}) == []


def test_foreign_pin_line_is_not_own():
    """Only the pin whose tip IS the anchor is the label's own pin line."""
    pool = _pool(_label((100.0, 100.0), 0, "left", text="VIN"),
                 make_pin_stub_obstacle(uuid="u/pinstub/0", ref="U1", pin_number="1",
                                        tip=(99.0, 100.0), root=(104.0, 100.0)))
    assert detect_label_struck_by_own_wire(pool, {}) == []


# --- where the rule is on ---------------------------------------------------

def _cn_sheet(tmp_path) -> Path:
    """compensation_network's ``{}`` golden as committed before SR-2209, de-canonicalised
    to a loadable file. SR-2209 flips VSENSE / VIN to read away from their conductors,
    so the live golden no longer carries the defect; this frozen copy is the sheet
    SR-2177 measured."""
    import uuid as _uuid
    t = _PRE_2209_CN.read_text()
    root = str(_uuid.uuid4())
    t = t.replace('(uuid "<UUID>")', f'(uuid "{root}")', 1)
    t = t.replace('(path "/<UUID>"', f'(path "/{root}"')
    t = re.sub(r"<UUID>", lambda _m: str(_uuid.uuid4()), t)
    p = tmp_path / "compensation_network.kicad_sch"
    p.write_text(t)
    return p


def _kinds(sc):
    return sorted(v.description.split("'")[1] for v in sc.all() if v.kind is _KIND)


def test_score_pool_keeps_it_off_by_default(tmp_path):
    pool = build_pool_from_sch(_cn_sheet(tmp_path), drop_hidden_pin_names=True)
    assert _kinds(score_pool(pool)) == []
    assert _kinds(score_pool(pool, detect_label_struck_by_own_wire=True)) == [
        "VIN", "VSENSE"]


def test_eyeball_lens_prices_it_and_the_selection_frames_do_not(tmp_path):
    """REPORTER-ONLY: ON in the eyeball lens (EYEBALL_SCORE_KWARGS and diagnose's ink
    frame), OFF in score_schematic's production default and in the
    ``ink_overlaps=False`` frame every emission-deciding gate pins."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.schematic_inspect import EYEBALL_SCORE_KWARGS
    sch = _cn_sheet(tmp_path)
    eye = score_schematic(sch, **EYEBALL_SCORE_KWARGS)
    assert _kinds(eye) == ["VIN", "VSENSE"]
    assert all(v.tier is Tier.HARD for v in eye.all() if v.kind is _KIND)
    prod = score_schematic(sch)
    assert _kinds(prod) == []
    assert _kinds(score_schematic(sch, detect_label_struck_by_own_wire=True)) == [
        "VIN", "VSENSE"]
    spec = parse_spec(gh.load_spec("compensation_network"), strict=False)
    ink = [v for v in diagnose(sch, spec)["violations"] if v["kind"] == _KIND.value]
    pinned = [v for v in diagnose(sch, spec, ink_overlaps=False)["violations"]
              if v["kind"] == _KIND.value]
    assert (len(ink), len(pinned)) == (2, 0)


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
def test_agrees_with_kicad_svg_ink(tmp_path):
    """The ink oracle: in kicad-cli's SVG, VSENSE's glyphs straddle its wire's line
    and cover its x span; the detector's struck length matches to the bearing."""
    sch = _cn_sheet(tmp_path)
    subprocess.run(["kicad-cli", "sch", "export", "svg", "-o", str(tmp_path), str(sch)],
                   check=True, capture_output=True)
    svg = next(tmp_path.glob("*.svg")).read_text()
    m = re.search(r'<g class="stroked-text"><desc>VSENSE</desc>(.*?)</g>', svg, re.DOTALL)
    assert m is not None
    pts = [tuple(map(float, p)) for p in re.findall(r"([-\d.]+) ([-\d.]+)", m.group(1))]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    assert min(ys) < 97.79 < max(ys)                  # the wire line is inside the glyphs
    assert min(xs) >= 113.03 and max(xs) <= 120.65    # ... along the whole word
