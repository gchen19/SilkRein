"""SR-2210 — a FOREIGN wire run lengthwise through a label's text is
``label_over_foreign_wire`` (SOFT), not a COSMETIC ``sub_threshold_graze``.

``pair_classify._wire_x_label`` gates a foreign wire × label pair on the shared
bbox AREA. A wire box is ~0.1 mm thick, so a wire running along the text shares
~0.1 mm x its length with the label box (0.15-0.25 mm² for a 1.5-2.5 mm run) —
under the gate however many glyphs it strikes. Below the gate the rule now asks
SR-2177's struck-through question (``label_struck_by_own_wire.text_run``: parallel,
centre line inside the kicad-cli ink band, along >= 0.5 mm and >= 25 % of the
text) of the foreign wire, in the ink frame only.

Golden canaries (kicad-cli SVG ink oracle, measured at b32e516e): bq25622 SDA
(SCL wire, 2.28 of 3.21 mm of ink), bq25622 VPULL (GND wire, 1.91 of 5.50 mm,
vertical), tps59124 TRIP2 (GND wire, 2.54 of 4.96 mm). Since SR-2420 bq25622's SCL
wire takes an on-grid twin at y = 118.11, 0.23 mm above SDA's ink (118.34-119.61),
so only VPULL is left there. lt8640 VIN's GND wire was
the stub of the GND glyph already LETHAL ``power_glyph_on_label`` on it and was
left to that finding; since SR-2857 the glyph is turned off the label and its stub
under the text (1.97 of 3.24 mm) is the finding.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import uuid as _uuid
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.boundary_score import (
    DEFAULT_COSMETIC_AREA_THRESHOLD_MM2,
    Tier,
    ViolationKind,
    score_schematic,
)
from kicad_mcp.authoring.sch.label_geometry import (
    LABEL_CONNECTION_PAD_MM,
    bboxes_for_label_rotations,
)
from kicad_mcp.authoring.sch.label_struck_by_own_wire import (
    detect_label_struck_by_own_wire,
)
from kicad_mcp.authoring.sch.obstacle_pool import (
    Kind,
    Mutability,
    Obstacle,
    ObstaclePool,
    make_wire_obstacle,
)
from kicad_mcp.authoring.sch.pair_classify import PairContext, classify_pair
from kicad_mcp.authoring.sch.wire_across_flag import detect_wires_across_flags
from kicad_mcp.authoring.sch_gd.verification import golden as gh

_FOREIGN = ViolationKind.LABEL_OVER_FOREIGN_WIRE
_GRAZE = ViolationKind.SUB_THRESHOLD_GRAZE


def _label(at, rot, text="SDA", uuid="l1", kind=Kind.LABEL, justify="left"):
    table = bboxes_for_label_rotations(
        text, at, 1.27,
        connection_pad_mm=LABEL_CONNECTION_PAD_MM if kind is Kind.LABEL else 0.0,
        justify=justify)
    return Obstacle(uuid=uuid, kind=kind, name=text, anchor=at,
                    bbox=table[rot], rotation_deg=rot,
                    mutability=Mutability.ANCHOR_LOCKED,
                    bbox_at_rotation=table, justify=justify)


def _wire(n, a, b):
    return make_wire_obstacle(uuid=f"w{n}", net_name="", start=a, end=b)


def _area(a, b) -> float:
    ax0, ay0, ax1, ay1 = a.bbox
    bx0, by0, bx1, by1 = b.bbox
    return max(0.0, min(ax1, bx1) - max(ax0, bx0)) * max(0.0, min(ay1, by1) - max(ay0, by0))


def _verdict(lab, wire, nets, *, ink=True, pool=None):
    ctx = PairContext(cosmetic_area_threshold_mm2=DEFAULT_COSMETIC_AREA_THRESHOLD_MM2,
                      pool=pool, wire_nets_by_uuid=nets, detect_ink_overlaps=ink,
                      detect_overlay_short=True)
    area = _area(wire, lab)
    assert 0.0 < area < DEFAULT_COSMETIC_AREA_THRESHOLD_MM2   # the hole: under the gate
    return classify_pair(wire, lab, area, ctx)


# --- synthetic pool -----------------------------------------------------------

def test_collinear_foreign_wire_through_the_text_is_soft():
    """bq25622's SDA: ``(at 181.61 119.38 0)``, the SCL wire runs 182.88 -> 189.23 on
    the anchor line — through the glyphs from the second letter on."""
    lab = _label((181.61, 119.38), 0)
    w = _wire(1, (182.88, 119.38), (189.23, 119.38))
    v = _verdict(lab, w, {"w1": frozenset({"SCL"})})
    assert v is not None and (v[0], v[1]) == (Tier.SOFT, _FOREIGN)
    assert "foreign wire of SCL" in v[2]


def test_vertical_label_is_checked_on_its_own_axis():
    """bq25622's VPULL: a 90° label, the GND wire runs along x = 189.23 under it."""
    lab = _label((189.23, 110.49), 90, text="VPULL")
    w = _wire(1, (189.23, 104.14), (189.23, 106.68))
    v = _verdict(lab, w, {"w1": frozenset({"GND"})})
    assert v is not None and (v[0], v[1]) == (Tier.SOFT, _FOREIGN)


def test_perpendicular_short_crossing_stays_a_graze():
    """A foreign wire crossing the text the short way covers no length of the
    reading axis — still the area gate's graze."""
    lab = _label((181.61, 119.38), 0)
    w = _wire(1, (183.0, 117.0), (183.0, 121.0))
    v = _verdict(lab, w, {"w1": frozenset({"SCL"})})
    assert v is not None and v[1] is _GRAZE


def test_parallel_foreign_wire_one_grid_step_off_stays_a_graze():
    lab = _label((181.61, 119.38), 0)
    w = _wire(1, (182.88, 118.11), (189.23, 118.11))
    v = classify_pair(w, lab, max(_area(w, lab), 1e-6), PairContext(
        cosmetic_area_threshold_mm2=DEFAULT_COSMETIC_AREA_THRESHOLD_MM2,
        wire_nets_by_uuid={"w1": frozenset({"SCL"})}, detect_ink_overlaps=True))
    assert v is None or v[1] is _GRAZE


def test_short_run_under_the_fraction_stays_a_graze():
    """0.6 mm of a 5.4 mm text span is past the 0.5 mm floor but under 25 %."""
    lab = _label((101.6, 110.49), 0, text="TRIP2")
    w = _wire(1, (106.4, 110.49), (110.0, 110.49))
    v = _verdict(lab, w, {"w1": frozenset({"GND"})})
    assert v is not None and v[1] is _GRAZE


def test_own_net_wire_is_never_this_kind():
    """The own/foreign split is ``_wire_x_label``'s: an own wire returns before the
    rule, and is SR-2177's ``label_struck_by_own_wire`` (eyeball lens) instead."""
    lab = _label((181.61, 119.38), 0)
    w = _wire(1, (182.88, 119.38), (189.23, 119.38))
    nets = {"w1": frozenset({"SDA"})}
    assert _verdict(lab, w, nets) is None
    pool = ObstaclePool()
    pool.add(lab)
    pool.add(w)
    assert [v.kind for v in detect_label_struck_by_own_wire(pool, nets)] == [
        ViolationKind.LABEL_STRUCK_BY_OWN_WIRE]
    # ... and the foreign wire is never SR-2177's: one wire, one kind.
    assert detect_label_struck_by_own_wire(pool, {"w1": frozenset({"SCL"})}) == []


def test_ink_frame_only():
    """An ink measurement: OFF where ``detect_ink_overlaps`` is (the in-memory refine
    frames and the selector / emit frames), so selection and emission are untouched."""
    lab = _label((181.61, 119.38), 0)
    w = _wire(1, (182.88, 119.38), (189.23, 119.38))
    v = _verdict(lab, w, {"w1": frozenset({"SCL"})}, ink=False)
    assert v is not None and v[1] is _GRAZE


def test_flag_reporter_leaves_a_run_through_text_to_this_kind():
    """A foreign wire along a global label's flag: SR-2036's ``wire_across_label_flag``
    would also see it entering the flag, so in the ink frame it defers (one wire,
    one finding); with ink off it still reports."""
    lab = _label((100.0, 100.0), 0, text="AIN1", kind=Kind.GLOBAL_LABEL)
    w = _wire(1, (101.0, 100.0), (110.0, 100.0))
    nets = {"w1": frozenset({"AIN2"})}
    v = _verdict(lab, w, nets)
    assert v is not None and (v[0], v[1]) == (Tier.SOFT, _FOREIGN)
    pool = ObstaclePool()
    pool.add(lab)
    pool.add(w)
    assert detect_wires_across_flags(pool) == []
    assert [x.kind for x in detect_wires_across_flags(pool, detect_ink_overlaps=False)] == [
        ViolationKind.WIRE_ACROSS_LABEL_FLAG]


# --- golden canaries -------------------------------------------------------------

def _sheet(tmp_path, fx) -> Path:
    t = (gh.GOLDEN_DIR / f"{fx}.canon.sch").read_text()
    root = str(_uuid.uuid4())
    t = t.replace('(uuid "<UUID>")', f'(uuid "{root}")', 1)
    t = t.replace('(path "/<UUID>"', f'(path "/{root}"')
    t = re.sub(r"<UUID>", lambda _m: str(_uuid.uuid4()), t)
    p = tmp_path / f"{fx}.kicad_sch"
    p.write_text(t)
    return p


def _foreign_runs(sc) -> list[tuple[str, str]]:
    return sorted((v.tier.name, v.description.split("'")[1]) for v in sc.all()
                  if v.kind is _FOREIGN and "drawn along a foreign wire" in v.description)


@pytest.mark.parametrize("fx, want", [
    ("bq25622", [("SOFT", "VPULL")]),
    ("tps59124", [("SOFT", "TRIP2")]),
])
def test_golden_canaries(tmp_path, fx, want):
    from kicad_mcp.schematic_inspect import EYEBALL_SCORE_KWARGS
    sch = _sheet(tmp_path, fx)
    assert _foreign_runs(score_schematic(sch)) == want
    assert _foreign_runs(score_schematic(sch, **EYEBALL_SCORE_KWARGS)) == want
    assert _foreign_runs(score_schematic(sch, detect_ink_overlaps=False)) == []


def test_lt8640_vin_keeps_one_finding(tmp_path, monkeypatch):
    """lt8640 VIN with the GND glyph drawn on it: the GND wire through the text is
    that glyph's stub — the glyph's LETHAL ``power_glyph_on_label`` is the finding;
    the wire adds no ``label_over_foreign_wire`` (it stays the graze it was).

    The golden no longer draws it (SR-2857 took the glyph off the label), so the
    sheet is built with that hold's kinds emptied — the sheet main shipped."""
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.layer1_geometry import power_glyph_refine as pgr
    monkeypatch.setattr(pgr, "_SHIP_KINDS", ())
    spec = gh.load_spec("lt8640")
    # #129: pinned to the pick that drew the glyph's stub through VIN; the
    # recorded combo moved and its sheet no longer does.
    combo = {"decap_anchor": True, "lane_arbiter": True, "pin_anchor": True,
             "port_labels": True}
    sch = tmp_path / "lt8640.kicad_sch"
    sch.write_text(gh.shipped_text(spec, _run_once(spec, **combo), combo))
    sc = score_schematic(sch)
    on_vin = [(v.tier, v.kind) for v in sc.all() if "'VIN'" in v.description]
    assert (Tier.LETHAL, ViolationKind.POWER_GLYPH_ON_LABEL) in on_vin
    assert not [k for _t, k in on_vin if k is _FOREIGN]
    assert (Tier.COSMETIC, _GRAZE) in on_vin


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
def test_agrees_with_kicad_svg_ink(tmp_path):
    """The ink oracle: in kicad-cli's SVG, tps59124's TRIP2 glyphs straddle the GND
    wire's line and the wire runs inside their x span. y = 110.49 on the
    ``{derake_body_ride, port_labels}`` sheet (SR-2375 re-recorded it there; it was
    109.22 while SR-2154's ship guard held the fixture at ``{}``). The x values are
    1.27 mm left of where they were until SR-2985: four labels went back to their
    pins, the drawing got narrower and page centring moved the whole sheet."""
    sch = _sheet(tmp_path, "tps59124")
    subprocess.run(["kicad-cli", "sch", "export", "svg", "-o", str(tmp_path), str(sch)],
                   check=True, capture_output=True)
    svg = next(tmp_path.glob("*.svg")).read_text()
    boxes = []
    for m in re.finditer(r'<g class="stroked-text"><desc>TRIP2</desc>(.*?)</g>', svg, re.DOTALL):
        pts = [tuple(map(float, p)) for p in re.findall(r"([-\d.]+) ([-\d.]+)", m.group(1))]
        boxes.append((min(p[0] for p in pts), min(p[1] for p in pts),
                      max(p[0] for p in pts), max(p[1] for p in pts)))
    b = min(boxes, key=lambda b: abs(b[0] - 100.33) + abs(b[3] - 110.49))
    assert b[1] < 110.49 < b[3]
    assert min(b[2], 105.41) - max(b[0], 102.87) >= 2.0
