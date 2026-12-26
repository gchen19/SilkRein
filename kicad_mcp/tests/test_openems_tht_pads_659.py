"""#659 — plated through-hole pads in the openEMS export: lands, barrels, clearances.

The drawing is read from the recorder the quick estimate runs the same stages into, so
only the last tests need CSXCAD.
"""
from __future__ import annotations

import math
import time
from pathlib import Path

import numpy as np
import pytest
from silkrein.em.openems import antenna_estimate as est
from silkrein.em.openems import export_stages as stages
from silkrein.em.openems import mesh as mesh_mod
from silkrein.em.openems.clearance_cuts import draw_cuts
from silkrein.em.openems.export_geometry import (
    PRIO_THT_BARREL,
    PRIO_THT_CARVE,
    PRIO_THT_LAND,
    _crop_stitch_points,
)
from silkrein.em.openems.primitive_cover import Prim, _on_grid, covered, disc, inside, needed
from silkrein.em.openems.tht_pads import Shape, draw_tht_pads, plan_tht_pads

ROOT = Path(__file__).resolve().parents[2]
TAG = (ROOT / "experiments" / "asset_tag_ble_2026-07-25" / "boards" / "tag_pcb_antenna"
       / "tag_pcb_antenna.kicad_pcb")
SOLAR = ROOT / "solar_charger" / "solar_charger.kicad_pcb"
AT = (10.0, 6.0)
PLATING = 0.025
#: A board of pads alone is refused as having no copper.
SOME_TRACK = '(segment (start 9.5 11) (end 10.5 11) (width 0.2) (layer "F.Cu") (net 1))\n'


def _pad(shape="rect", *, at=AT, size=(1.6, 1.0), drill="0.6", kind="thru_hole", angle=0,
         layers='"*.Cu"', net='(net 1 "SIG")', number="1", offset="", local=(0, 0),
         more=""):
    return (f'(footprint "t:P" (layer "F.Cu") (at {at[0]} {at[1]}) '
            f'(property "Reference" "J1" (at 0 0) (layer "F.SilkS")) '
            f'(pad "{number}" {kind} {shape} (at {local[0]} {local[1]} {angle}) '
            f'(size {size[0]} {size[1]}) (drill {drill} {offset}) (layers {layers}) {more} {net}))')


def _pour(layer, net=2, *, filled=False, box=(0, 0, 20, 12), hole=None, priority=0,
          clearance=0.3):
    """A zone; ``filled`` saves a fill as big as its outline, ``hole`` one with a box cut out
    (as KiCad writes it: one ring with a slit)."""
    def pts(*xy):
        return "(pts " + " ".join(f"(xy {x} {y})" for x, y in xy) + ")"
    x0, y0, x1, y1 = box
    ring = pts((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    fill = f'(filled_polygon (layer "{layer}") {ring})' if filled else ""
    if hole:
        a, b, c, d = hole
        fill = f'(filled_polygon (layer "{layer}") ' + pts(
            (x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, b), (a, b), (a, d), (c, d), (c, b),
            (x0, b)) + ")"
    name = {1: "SIG", 2: "GND"}[net]
    return (f'(zone (net {net}) (net_name "{name}") (layer "{layer}") '
            f'(priority {priority}) (connect_pads (clearance {clearance})) '
            f'(polygon {ring}) {fill})')


def _board(tmp_path, *items, inner=()):
    names = ["F.Cu", *inner, "B.Cu"]
    ids = {"F.Cu": 0, "In1.Cu": 1, "In2.Cu": 2, "B.Cu": 31}
    stack = []
    for i, n in enumerate(names):
        stack.append(f'(layer "{n}" (type "copper") (thickness 0.035))')
        if i < len(names) - 1:
            stack.append(f'(layer "dielectric {i + 1}" (type "core") (thickness 0.4) '
                         '(material "FR4") (epsilon_r 4.4) (loss_tangent 0.02))')
    text = ('(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6)) (layers '
            + " ".join(f'({ids[n]} "{n}" signal)' for n in names)
            + ' (44 "Edge.Cuts" user)) (setup (stackup ' + " ".join(stack)
            + ')) (net 0 "") (net 1 "SIG") (net 2 "GND") '
            '(gr_rect (start 0 0) (end 20 12) (stroke (width 0.05) (type solid)) (fill no) '
            '(layer "Edge.Cuts")) ' + SOME_TRACK + "\n".join(items) + ")")
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(text)
    return pcb


def _draw(pcb, *, region=None, draw_pads=True, sheet=False, honor=True, tracks=False):
    """The stage alone, on a recorder: ``(result, primitives, builder)``."""
    inputs = stages._export_inputs(pcb, region_mm=region, margin_mm=0.0,
                                   pour_geometry="auto", warnings=[])
    rec = est._Recorder()
    b = stages._CsxBuilder(
        csx=rec, np=np, layer_z=inputs.layer_z, net_names=inputs.pcb["net_names"],
        zones=inputs.pcb["zones"], fill_mode=inputs.fill_mode, region_mm=region,
        metal_prio=stages._PRIO_VIA if honor else stages._PRIO_METAL,
        lossy_copper=sheet, copper_conductivity_s_per_m=None, layer_t_mm={},
        net_fallback_clearance_mm=inputs.net_fallback_clearance_mm)
    b.diel_props = [(zb, zt, rec.AddMaterial("sub", eps)) for eps, zb, zt in inputs.dielectrics]
    b.tht = plan_tht_pads(b, inputs.pcb, draw_pads)
    if tracks:
        stages._draw_tracks(b, inputs.pcb["tracks"])
    draw_cuts(b)
    return draw_tht_pads(b), rec.prims, b


def _box(prim):
    if prim["shape"] == "cylinder":
        (x, y), r = prim["at"], prim["r"]
        return (x - r, y - r, x + r, y + r)
    xs, ys = zip(*prim["pts"], strict=True)
    return (min(xs), min(ys), max(xs), max(ys))


def _split(prims, layer_z):
    """``(lands, barrels, carves)``."""
    tall = [p for p in prims if p["z"][1] - p["z"][0] > 0.1]
    flat = [p for p in prims if p not in tall]
    assert all(p["z"] in [pytest.approx(z) for z in layer_z.values()] for p in flat)
    return ([p for p in flat if p["metal"]], [p for p in tall if p["metal"]],
            [p for p in flat if not p["metal"]])


# --- lands ----------------------------------------------------------------------

@pytest.mark.parametrize(("pad", "shape", "half"), [
    ({}, "poly", (0.8, 0.5)),
    ({"angle": 90}, "poly", (0.5, 0.8)),
    ({"angle": 180, "shape": "roundrect"}, "poly", (0.8, 0.5)),
    ({"shape": "roundrect", "more": "(roundrect_rratio 0.5)"}, "poly", (0.8, 0.5)),
    ({"angle": 270, "shape": "oval"}, "poly", (0.5, 0.8)),
    ({"shape": "oval", "size": (1.2, 1.2)}, "cylinder", (0.6, 0.6)),
    ({"shape": "circle", "size": (1.2, 1.2)}, "cylinder", (0.6, 0.6)),
    ({"shape": "circle", "size": (1.2, 1.2), "angle": 30}, "cylinder", (0.6, 0.6)),
])
def test_a_pad_has_its_land_on_every_layer_and_one_barrel(tmp_path, pad, shape, half):
    got, prims, b = _draw(_board(tmp_path, _pad(**pad), inner=("In1.Cu", "In2.Cu")))
    lands, barrels, carves = _split(prims, b.layer_z)
    assert [p["shape"] for p in lands] == [shape] * 4 and not carves
    for p in lands:
        assert _box(p) == pytest.approx((AT[0] - half[0], AT[1] - half[1],
                                         AT[0] + half[0], AT[1] + half[1]))
    [barrel] = barrels
    assert barrel["r"] == pytest.approx(0.3 + PLATING) and barrel["at"] == pytest.approx(AT)
    z = [v for pair in b.layer_z.values() for v in pair]
    assert barrel["z"] == pytest.approx((min(z), max(z)))
    # under tracks, SMD pads and vias, over everything that cuts a pour
    assert {p["priority"] for p in lands} == {PRIO_THT_LAND}
    assert (stages._PRIO_ANTIPAD < PRIO_THT_LAND < barrel["priority"] == PRIO_THT_BARREL
            < stages._PRIO_VIA)
    assert (got["pads"], got["lands"], got["barrels"]) == (
        1, 4, [pytest.approx((*AT, 0.325))])


def test_a_drill_offset_moves_the_land_and_not_the_hole(tmp_path):
    _, prims, b = _draw(_board(tmp_path, _pad(offset="(offset 0.3 0)", angle=90)))
    lands, [barrel], _ = _split(prims, b.layer_z)
    assert barrel["at"] == pytest.approx(AT)
    x0, y0, x1, y1 = _box(lands[0])
    assert (x0, x1) == pytest.approx((9.5, 10.5))
    assert abs((y0 + y1) / 2 - AT[1]) == pytest.approx(0.3)


@pytest.mark.parametrize(("angle", "half"), [(0, (0.325, 0.875)), (90, (0.875, 0.325)),
                                             (270, (0.875, 0.325))])
def test_an_oval_drill_is_a_slot(tmp_path, angle, half):
    got, prims, b = _draw(_board(tmp_path, _pad("oval", size=(1.0, 2.1), angle=angle,
                                                drill="oval 0.6 1.7")))
    _, [slot], _ = _split(prims, b.layer_z)
    assert _box(slot) == pytest.approx((AT[0] - half[0], AT[1] - half[1],
                                        AT[0] + half[0], AT[1] + half[1]))
    # a stadium: its area, and a simple ring
    x, y = np.array(slot["pts"]).T
    area = abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))) / 2
    assert area == pytest.approx(math.pi * 0.325 ** 2 + 0.65 * 1.1, rel=0.01)
    [row] = got["barrels"]
    assert row[:3] == pytest.approx((*AT, 0.325))
    assert row[3:] == pytest.approx((half[0] - 0.325, half[1] - 0.325))


def test_the_barrel_is_never_wider_than_the_land(tmp_path):
    _, prims, b = _draw(_board(tmp_path, _pad("circle", size=(0.6, 0.6), drill="0.6")))
    _, [barrel], _ = _split(prims, b.layer_z)
    assert barrel["r"] == pytest.approx(0.3)


def test_four_tabs_of_one_number_are_four_pads(tmp_path):
    one = _pad(number="SH")
    more = "".join(_pad(number="SH", local=(dx, 0))[len(one) - len(one[one.index("(pad"):]):-1]
                   for dx in (3, 6, 9))
    pcb = _board(tmp_path, one[:-1] + more + ")")
    got, prims, b = _draw(pcb)
    assert got["pads"] == 4 and len(_split(prims, b.layer_z)[1]) == 4
    assert stages._export_inputs(pcb, region_mm=None, margin_mm=0.0, pour_geometry="auto",
                                 warnings=[]).omitted == []


@pytest.mark.parametrize(("pad", "omitted"), [
    ({"angle": 45}, "rotated_pad"),
    ({"shape": "circle", "size": (2.0, 2.0), "drill": "oval 0.6 1.2", "angle": 45},
     "rotated_pad"),
    ({"net": ""}, "unnetted_pad"),
])
def test_what_is_not_drawn_is_named(tmp_path, pad, omitted):
    pcb = _board(tmp_path, _pad(**pad))
    got, prims, _ = _draw(pcb)
    assert not prims and got["pads"] == 0
    [row] = stages._export_inputs(pcb, region_mm=None, margin_mm=0.0, pour_geometry="auto",
                                  warnings=[]).omitted
    assert row.kind == omitted and row.layers == ("B.Cu", "F.Cu")


def test_a_non_plated_land_has_no_barrel(tmp_path):
    got, prims, b = _draw(_board(tmp_path, _pad("circle", kind="np_thru_hole",
                                                size=(2.0, 2.0), drill="1.0")))
    lands, barrels, _ = _split(prims, b.layer_z)
    assert len(lands) == 2 and not barrels and got["barrels"] == []


def test_a_crop_keeps_a_pad_by_its_hole_and_no_pads_means_none(tmp_path):
    pcb = _board(tmp_path, _pad())
    assert _draw(pcb, region=(9.0, 5.0, 11.0, 12.0))[0]["pads"] == 1
    assert _draw(pcb, region=(10.2, 5.0, 12.0, 12.0))[0]["pads"] == 0
    assert _draw(pcb, draw_pads=False)[1] == []


# --- clearances -----------------------------------------------------------------

def test_a_foreign_pour_drawn_as_its_outline_is_cleared(tmp_path):
    pcb = _board(tmp_path, _pad(), _pour("B.Cu"), _pour("F.Cu", net=1))
    got, prims, b = _draw(pcb)
    _, _, [gap] = _split(prims, b.layer_z)
    assert gap["z"] == pytest.approx(b.layer_z["B.Cu"])      # the pad's own pour is not cut
    assert _box(gap) == pytest.approx((8.9, 5.2, 11.1, 6.8))
    assert gap["priority"] == PRIO_THT_CARVE and got["carves"] == 1


def test_a_saved_fill_has_the_gap_already(tmp_path):
    got, prims, b = _draw(_board(tmp_path, _pad(), _pour("B.Cu", hole=(8.9, 5.2, 11.1, 6.8))))
    assert b.fill_mode and got["carves"] == 0 and b.n_carve_hints == 1
    assert _split(prims, b.layer_z)[2] == []


def test_a_pad_that_only_touches_a_pour_with_its_end_is_cleared_there(tmp_path):
    got, _, _ = _draw(_board(tmp_path, _pad(), _pour("B.Cu", box=(10.5, 0, 20, 12))))
    assert got["carves"] == 1


def test_a_barrel_through_a_layer_it_has_no_land_on_is_cleared(tmp_path):
    """An F.Cu + B.Cu pad would short every inner plane it passes."""
    pcb = _board(tmp_path, _pad(layers='"F&B.Cu"'), _pour("In1.Cu"), _pour("In2.Cu", net=1),
                 inner=("In1.Cu", "In2.Cu"))
    got, prims, b = _draw(pcb)
    lands, [barrel], [gap] = _split(prims, b.layer_z)
    assert {p["z"] for p in lands} == {b.layer_z["F.Cu"], b.layer_z["B.Cu"]}
    assert gap["z"] == pytest.approx(b.layer_z["In1.Cu"])
    assert gap["r"] == pytest.approx(barrel["r"] + 0.3) and got["pads"] == 1


# --- the review's cases -----------------------------------------------------------

def _solid(rings, x, y):
    """Is the point in the copper of ``rings``? Even-odd, a ring at a time."""
    hit = np.zeros(x.shape, bool)
    for ring in rings:
        inside = np.zeros(x.shape, bool)
        for (ax, ay), (bx, by) in zip(ring, [*ring[1:], ring[0]], strict=True):
            if ay != by:
                inside ^= ((ay > y) != (by > y)) & (x < ax + (y - ay) * (bx - ax) / (by - ay))
        hit |= inside
    return hit


def test_no_land_reaches_into_a_foreign_fill():
    """The box of an oval land did, on 25 pad-layers of this board."""
    _, prims, b = _draw(SOLAR)
    pcb = stages._export_inputs(SOLAR, region_mm=None, margin_mm=0.0, pour_geometry="auto",
                                warnings=[]).pcb
    assert b.fill_mode
    names = {z: ly for ly, z in b.layer_z.items()}
    seen = shorted = 0
    for land in _split(prims, b.layer_z)[0]:
        x0, y0, x1, y1 = _box(land)
        x, y = np.meshgrid(np.linspace(x0, x1, 60), np.linspace(y0, y1, 60))
        mine = (_solid([land["pts"]], x, y) if land["shape"] == "poly"
                else np.hypot(x - land["at"][0], y - land["at"][1]) <= land["r"])
        for z in pcb["zones"]:
            if land["name"] != "metal_" + stages._sanitize(b.net_names[z.net_id]):
                seen += 1
                shorted += bool((mine & _solid(z.fills.get(names[land["z"]], []), x, y)).any())
    assert seen > 100 and shorted == 0


TWICE = (_pad(number="SH", at=(4, 4))[:-1]
         + ' (pad "SH" thru_hole rect (at 6 2) (size 1.6 1.0) (drill 0.6) (layers "*.Cu") '
           '(net 1 "SIG")))')


@pytest.mark.parametrize("pads", [_pad(), TWICE], ids=["pin", "repeated"])
def test_a_fill_without_a_hole_for_the_pin_is_stale(tmp_path, pads):
    """``*.Cu`` is every layer, and a number used twice is two pads."""
    from silkrein.analysis.analysis.pdn import _parse_pcb, detect_stale_fills
    pcb = _board(tmp_path, pads, _pour("B.Cu", filled=True))
    assert {r["kind"] for r in detect_stale_fills(_parse_pcb(pcb))} == {"pad"}
    got, _, b = _draw(pcb)
    assert not b.fill_mode and got["carves"] == len(b.tht.sites)


def test_a_layer_without_a_saved_fill_is_cleared_beside_one_with(tmp_path):
    """Two zones, one never filled: that one is drawn as its outline."""
    got, prims, b = _draw(_board(tmp_path, _pad(), _pour("F.Cu"),
                                 _pour("B.Cu", hole=(8.9, 5.2, 11.1, 6.8))))
    [gap] = _split(prims, b.layer_z)[2]
    assert b.fill_mode and got["carves"] == 1
    assert gap["z"] == pytest.approx(b.layer_z["F.Cu"])


def test_a_pour_between_the_corners_is_cleared(tmp_path):
    got, prims, b = _draw(_board(tmp_path, _pad(size=(4.0, 4.0)),
                                 _pour("B.Cu", box=(0, 6.6, 20, 7.0))))
    [gap] = _split(prims, b.layer_z)[2]
    assert got["carves"] == 1 and _box(gap) == pytest.approx((7.7, 6.6, 12.3, 7.0))


def test_a_cut_leaves_the_pads_own_pour_alone(tmp_path):
    """Its own pour ends where the foreign one begins, under one corner of the pad."""
    own, other = _pour("B.Cu", net=1, box=(0, 0, 10.5, 12)), _pour("B.Cu", box=(10.6, 0, 20, 12))
    _, prims, b = _draw(_board(tmp_path, _pad(), own, other))
    [gap] = _split(prims, b.layer_z)[2]
    assert _box(gap) == pytest.approx((10.6, 5.2, 11.1, 6.8))


def test_a_cut_does_not_take_the_pads_own_track(tmp_path):
    """Without keepouts honoured a track is drawn below the carves, and this one leaves
    through the pad's clearance without being in the pour itself."""
    pcb = _board(tmp_path, _pad(), _pour("F.Cu", box=(10.7, 5.3, 20, 12)),
                 '(segment (start 10.6 6) (end 10.6 1) (width 0.4) (layer "F.Cu") (net 1))',
                 '(segment (start 10 6) (end 5 6) (width 0.4) (layer "F.Cu") (net 1))')
    _, prims, _ = _draw(pcb, honor=False, tracks=True)
    [gap] = [_box(p) for p in prims if not p["metal"]]
    drawn = [p for p in prims if p["name"] == "metal_SIG" and _box(p)[1] < 7
             and p["priority"] not in {PRIO_THT_LAND, PRIO_THT_BARREL}]
    met = {round(_box(p)[1], 3): _box(p)[2] > gap[0] and _box(p)[3] > gap[1] for p in drawn}
    assert met == {1.0: True, 5.8: False}
    for p in drawn:
        assert p["priority"] == (
            stages._PRIO_VIA if _box(p)[1] < 2 else stages._PRIO_METAL)


@pytest.mark.parametrize(("more", "layers"), [
    ("", {"F.Cu", "In1.Cu", "In2.Cu", "B.Cu"}),
    ("(remove_unused_layers no)", {"F.Cu", "In1.Cu", "In2.Cu", "B.Cu"}),
    ("(remove_unused_layers yes)", {"In2.Cu"}),
    ("(remove_unused_layers yes) (keep_end_layers yes)", {"F.Cu", "In2.Cu", "B.Cu"}),
    ("(remove_unused_layers) (keep_end_layers)", {"F.Cu", "In2.Cu", "B.Cu"}),
])
def test_removed_unused_lands_are_not_drawn(tmp_path, more, layers):
    pcb = _board(tmp_path, _pad(more=more), _pour("In1.Cu"), _pour("In2.Cu", net=1),
                 inner=("In1.Cu", "In2.Cu"))
    _, prims, b = _draw(pcb)
    lands, [barrel], [gap] = _split(prims, b.layer_z)
    assert {p["z"] for p in lands} == {b.layer_z[ly] for ly in layers}
    assert gap["z"] == pytest.approx(b.layer_z["In1.Cu"])
    if "In1.Cu" not in layers:                   # the plane comes up to the hole
        assert gap["r"] == pytest.approx(barrel["r"] + 0.3)


def _mounting_hole(at, net='(net 1 "SIG")'):
    """KiCad's ``MountingHole_3.2mm_M3_Pad_Via``: eight vias in the ring, all pad 1."""
    ring = "".join(
        f'(pad "1" thru_hole circle (at {2.4 * math.cos(k * math.pi / 4):.6f} '
        f'{2.4 * math.sin(k * math.pi / 4):.6f}) (size 0.8 0.8) (drill 0.5) '
        f'(layers "*.Cu" "*.Mask") {net})' for k in range(8))
    return (f'(footprint "t:H" (layer "F.Cu") (at {at[0]} {at[1]}) '
            '(property "Reference" "H1" (at 0 0) (layer "F.SilkS")) '
            f'(pad "1" thru_hole circle (at 0 0) (size 6.4 6.4) (drill 3.2) '
            f'(layers "*.Cu" "*.Mask") {net}) {ring})')


@pytest.mark.parametrize("sheet", [False, True])
def test_the_vias_in_a_mounting_hole_are_its_land(tmp_path, sheet):
    got, prims, b = _draw(_board(tmp_path, _mounting_hole((12, 6)), _pour("B.Cu")), sheet=sheet)
    lands, barrels, _ = _split(prims, b.layer_z)
    assert (len(lands), len(barrels), got["carves"]) == (2, 9, 1)
    assert got["hidden"] == 16 and got["pads"] == 9


def test_two_pads_at_one_place_are_drawn_once(tmp_path):
    got, prims, b = _draw(_board(tmp_path, _pad(), _pad(), _pour("B.Cu")))
    lands, barrels, _ = _split(prims, b.layer_z)
    assert (len(lands), len(barrels), got["carves"]) == (2, 1, 1) and got["pads"] == 2


def test_crop_stitching_sees_every_pad_of_a_number(tmp_path):
    inputs = stages._export_inputs(
        _board(tmp_path, TWICE, _pour("F.Cu"), _pour("B.Cu")), region_mm=None, margin_mm=0.0,
        pour_geometry="auto", warnings=[])
    sites = [p["at"] for p in _crop_stitch_points(
        inputs.pcb, (4.0, 4.0, 14.0, 6.0), ["GND"], inputs.layer_z, pitch_mm=0.5)]
    assert sites and all(math.dist(s, at) > 0.5 for s in sites for at in ((4, 4), (10, 6)))


def _area(ring):
    x, y = np.array(ring).T
    return abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))) / 2


@pytest.mark.parametrize(("pad", "area", "gone"), [
    # a corner cut off, one left square; the other corners rounded
    ({"shape": "roundrect", "size": (2, 2), "more": "(roundrect_rratio 0) (chamfer_ratio 0.25) "
      "(chamfer top_left)"}, 4 - 0.125, (-0.9, -0.9)),
    ({"shape": "roundrect", "size": (2, 2), "angle": 90, "more": "(roundrect_rratio 0) "
      "(chamfer_ratio 0.25) (chamfer top_left)"}, 4 - 0.125, (-0.9, 0.9)),
    ({"shape": "roundrect", "size": (2, 2), "more": "(roundrect_rratio 0.2) (chamfer_ratio 0.25)"
      " (chamfer top_right bottom_left)"}, 4 - 0.25 - 0.5 * (4 - math.pi) * 0.16, (0.9, -0.9)),
    # rect_delta 0.8 0: the left side is 0.8 longer than the right
    ({"shape": "trapezoid", "size": (2, 2), "more": "(rect_delta 0.8 0)"}, 4, (0.9, -0.9)),
])
def test_a_cut_corner_and_a_slope_are_drawn(tmp_path, pad, area, gone):
    _, prims, b = _draw(_board(tmp_path, _pad(**pad)))
    lands = _split(prims, b.layer_z)[0]
    assert len(lands) == 2
    for p in lands:
        assert _area(p["pts"]) == pytest.approx(area, rel=0.002)
        x, y = np.array([AT[0] + gone[0]]), np.array([AT[1] + gone[1]])
        assert not _solid([p["pts"]], x, y)[0]


@pytest.mark.parametrize("flip", [1, -1])
def test_a_clearance_is_one_piece_round_a_convex_land(flip):
    square = [(0, 0), (2, 0), (2, 1), (0, 1)][::flip]
    [grown] = Shape(0, 0, 0, 0, polys=(square,)).grown(0.25)
    assert grown.box() == (-0.25, -0.25, 2.25, 1.25)
    # a rounded end stays as far away all round, within what its chords leave
    [round_] = Shape(0, 0, 0, 0, polys=(disc((0, 0), 1.0)[::flip],)).grown(0.3)
    assert all(1.299 < math.hypot(*p) < 1.304 for p in round_.outlines()[0])
    hollow = [(0, 0), (3, 0), (3, 3), (2, 3), (2, 1), (0, 1)][::flip]
    needle = [(0, 0), (4, 0.3), (4, -0.3)][::flip]
    assert [len(Shape(0, 0, 0, 0, polys=(p,)).grown(0.2)) for p in (hollow, needle)] == [6, 3]
    star = [(math.cos(4 * math.pi * k / 5), math.sin(4 * math.pi * k / 5)) for k in range(5)]
    assert len(Shape(0, 0, 0, 0, polys=(star[::flip],)).grown(0.2)) == 5      # turns twice


def test_a_pad_stack_has_the_land_of_each_layer(tmp_path):
    stack = ('(padstack (mode front_inner_back) (layer "Inner" (shape circle) (size 1 1)) '
             '(layer "B.Cu" (shape rect) (size 1.4 0.9)))')
    _, prims, b = _draw(_board(tmp_path, _pad("circle", size=(2.4, 2.4), more=stack),
                               inner=("In1.Cu", "In2.Cu")))
    half = {ly: (_box(p)[2] - AT[0], _box(p)[3] - AT[1]) for p in _split(prims, b.layer_z)[0]
            for ly, z in b.layer_z.items() if p["z"] == z}
    assert half == {"F.Cu": pytest.approx((1.2, 1.2)), "In1.Cu": pytest.approx((0.5, 0.5)),
                    "In2.Cu": pytest.approx((0.5, 0.5)), "B.Cu": pytest.approx((0.7, 0.45))}


@pytest.mark.parametrize("dx", [0, 0.25])
def test_a_custom_land_inside_a_stack_is_its_own_copper(tmp_path, dx):
    bar = (f"(shape custom) (size 1.4 1.4) (offset {dx} 0) (options "
           "(anchor circle)) (primitives (gr_poly (pts "
           "(xy -1.2 -0.4) (xy 1.2 -0.4) (xy 1.2 0.4) (xy -1.2 0.4)) (width 0) (fill yes)))")
    stack = f'(padstack (mode front_inner_back) (layer "Inner" {bar}) (layer "B.Cu" (shape circle)'
    pad = _pad("circle", size=(1.4, 1.4), more=stack + " (size 1.4 1.4)))", angle=90)
    _, prims, b = _draw(_board(tmp_path, pad, inner=("In1.Cu",)))
    rings = [p["pts"] for p in _split(prims, b.layer_z)[0] if p["z"] == b.layer_z["In1.Cu"]
             and p["shape"] == "poly"]
    at = lambda dx, dy: _solid(rings, np.array([AT[0] + dx]), np.array([AT[1] + dy]))[0]  # noqa: E731
    # the bar and the disc, turned and offset together
    assert at(0, 1.1 - dx) and at(0, -1.1 - dx) and at(0.65, -dx) and not at(0, 1.25 - dx)
    assert not at(0.6, 0.6 - dx) and not at(1.1, -dx)        # not a square of the anchor's size


@pytest.mark.parametrize("inner", ["rect", "circle"])
def test_a_stack_with_a_square_land_is_not_drawn_at_45_degrees(tmp_path, inner):
    stack = (f'(padstack (mode front_inner_back) (layer "Inner" (shape {inner}) (size 1.8 1.8)) '
             '(layer "B.Cu" (shape circle) (size 1.8 1.8)))')
    pcb = _board(tmp_path, _pad("circle", size=(1.8, 1.8), angle=45, more=stack),
                 inner=("In1.Cu",))
    assert _draw(pcb)[0]["pads"] == (inner == "circle")
    left_out = stages._export_inputs(pcb, region_mm=None, margin_mm=0.0, pour_geometry="auto",
                                     warnings=[]).omitted
    assert [row.kind for row in left_out] == ([] if inner == "circle" else ["rotated_pad"])


@pytest.mark.parametrize(("item", "ends", "kept"), [
    # KiCad 10.0.9's FlashLayer: hole 0.5 + track 0.15; land 1.0 or hole 0.5 + via 0.3
    ("track", True, {0.6: True, 0.7: False}), ("track", False, {0.6: True, 0.7: False}),
    ("via", True, {1.25: True, 1.4: False}), ("via", False, {0.75: True, 0.85: False}),
])
def test_what_keeps_an_unused_land(tmp_path, item, ends, kept):
    unused = f"(remove_unused_layers yes) (keep_end_layers {'yes' if ends else 'no'})"
    for d, there in kept.items():
        y = AT[1] + d
        near = {"track": f'(segment (start 6 {y}) (end 14 {y}) (width 0.3) (layer "In1.Cu") ',
                "via": f'(via (at {AT[0]} {y}) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") '}
        pad = _pad("circle", size=(2, 2), drill="1.0", more=unused)
        _, _, b = _draw(_board(tmp_path, pad, near[item] + "(net 1))", inner=("In1.Cu",)))
        assert ("In1.Cu" in {ly for ly, _n, _s in b.tht.lands}) is there, d


@pytest.mark.parametrize(("drill", "end", "kept"), [
    ("1.0", (10.6, 6), True), ("1.0", (10.7, 6), False),       # its round end meets the hole
    ("oval 1.6 0.6", (10.9, 6), True), ("oval 1.6 0.6", (10, 6.5), False),
    ("oval 1.6 0.6", (10.4, 6.4), True),
])
def test_a_track_meets_the_hole_with_its_round_end(tmp_path, drill, end, kept):
    pad = _pad("oval", size=(2.4, 2.4), drill=drill, more="(remove_unused_layers yes)")
    track = (f'(segment (start {end[0]} {end[1]}) (end 15 {end[1] * 2 - 6}) (width 0.3) '
             '(layer "In1.Cu") (net 1))')
    _, _, b = _draw(_board(tmp_path, pad, track, inner=("In1.Cu",)))
    assert ("In1.Cu" in {ly for ly, _n, _s in b.tht.lands}) is kept


@pytest.mark.parametrize(("ends", "on"), [
    ('"F.Cu" "In2.Cu"', {"F.Cu", "In1.Cu", "In2.Cu"}), ('"In2.Cu" "B.Cu"', {"In2.Cu", "B.Cu"})])
def test_a_blind_via_keeps_the_lands_it_passes(tmp_path, ends, on):
    pad = _pad("circle", size=(2, 2), drill="1.0", more="(remove_unused_layers yes)")
    via = f'(via blind (at 10.6 6) (size 0.6) (drill 0.3) (layers {ends}) (net 1))'
    _, _, b = _draw(_board(tmp_path, pad, via, inner=("In1.Cu", "In2.Cu")))
    assert {ly for ly, _n, s in b.tht.lands} == on


@pytest.mark.parametrize(("arm", "clearance"), [(0.4064, 0.2), (0.508, 0.25), (0.46, 0.2)])
def test_a_clearance_is_whole_at_the_end_of_an_arm(tmp_path, arm, clearance):
    """Its two sides leave a hair of pour that runs up to the arm: 16 mil at 0.2 mm."""
    a = arm / 2
    pts = [(-0.7, -0.3), (0.7, -0.3), (0.7, 0.3), (a, 0.3), (a, 1.8), (-a, 1.8), (-a, 0.3),
           (-0.7, 0.3)]
    pad = _pad("custom", size=(1.4, 1.4), drill="0.8").replace('(net 1 "SIG")', (
        '(options (clearance outline) (anchor circle)) (primitives (gr_poly (pts '
        + " ".join(f"(xy {x} {y})" for x, y in pts) + ') (width 0) (fill yes))) (net 1 "SIG")'))
    prims = _draw(_board(tmp_path, pad, _pour("F.Cu", clearance=clearance)))[1]
    y = np.linspace(7.8, 7.8 + clearance, 9)[1:-1]
    cuts = [p["pts"] for p in prims if p["priority"] in (PRIO_THT_CARVE, PRIO_THT_CARVE - 1)]
    assert _solid(cuts, np.full(y.shape, AT[0]), y).all()


def test_a_pin_field_over_a_pour_is_quick(tmp_path):
    """Each question goes to the pads near it: 25 s for these hundred pins, once."""
    pins = [_pad("circle", at=(2 + 1.5 * i, 2 + 0.9 * k), size=(0.85, 0.85), drill="0.5").replace(
        '"J1"', f'"J{i}_{k}"') for i in range(10) for k in range(10)]
    b = _draw(_board(tmp_path, *pins))[2]
    ring = [(2, 2), (15.5, 2), (15.5, 10.1), (2, 10.1)]
    start = time.monotonic()
    assert not any(b.tht.hides("F.Cu", stages._PRIO_METAL, *zip(*ring, strict=True))
                   for _ in range(5))
    assert time.monotonic() - start < 5


def test_a_foreign_fill_inside_the_land_means_there_is_none(tmp_path):
    """The saved fill is KiCad's own answer; a pad of the net on the hole says otherwise."""
    pads = [_pad("circle", size=(2, 2), drill="1.0", more="(remove_unused_layers yes)"),
            _pad("circle", at=(10.45, 6), size=(0.4, 0.4), drill="0.2").replace('"J1"', '"J2"')]
    for hole, there in ((0.66, False), (1.2, True)):
        x, y = AT
        plane = _pour("In1.Cu", net=2, filled=True, hole=(x - hole, y - hole, x + hole, y + hole))
        _, _, b = _draw(_board(tmp_path, *pads, plane, inner=("In1.Cu",)))
        assert b.fill_mode
        assert any(ly == "In1.Cu" and s.hw == 1.0 for ly, _n, s in b.tht.lands) is there


def test_a_pour_that_only_grazes_a_pad_does_not_keep_its_land(tmp_path):
    """Two planes split beside the pin: KiCad fills round the hole, whoever is near."""
    gnd = '(net 2 "GND")'
    pcb = _board(tmp_path, _pad("circle", size=(1.7, 1.7), net=gnd, more="(remove_unused_layers "
                                "yes) (keep_end_layers yes)"),
                 _pour("In1.Cu", net=2, box=(0, 0, 9.3, 12)),
                 _pour("In1.Cu", net=1, box=(9.6, 0, 20, 12)), inner=("In1.Cu", "In2.Cu"))
    _, prims, b = _draw(pcb)
    assert {p["z"] for p in _split(prims, b.layer_z)[0]} == {b.layer_z["F.Cu"], b.layer_z["B.Cu"]}


@pytest.mark.parametrize("filled", [False, True])
def test_a_zone_under_the_pads_own_pour_does_not_cut_it(tmp_path, filled):
    """The pour of higher priority is the copper there; the other is only an outline."""
    own = _pour("B.Cu", net=1, priority=1, box=(7, 3, 13, 9), filled=filled)
    got, _, b = _draw(_board(tmp_path, _pad(), own, _pour("B.Cu")))
    assert got["carves"] == 0 and b.fill_mode is filled
    low = _pour("B.Cu", net=1, box=(7, 3, 13, 9))
    assert _draw(_board(tmp_path, _pad(), low, _pour("B.Cu", priority=1)))[0]["carves"] == 1


def test_a_zone_beside_the_pads_own_pour_is_cut_whatever_its_priority(tmp_path):
    """A plane split under the land: it reaches over the gap into the other plane."""
    own, other = (_pour("B.Cu", net=n, priority=p, box=box) for n, p, box in (
        (1, 1, (0, 0, 10.4, 12)), (2, 0, (10.6, 0, 20, 12))))
    got, prims, _ = _draw(_board(tmp_path, _pad(size=(1.8, 1.8)), own, other))
    [cut] = [p for p in prims if p["priority"] == PRIO_THT_CARVE]
    assert got["carves"] == 1 and _box(cut)[0] == pytest.approx(10.6)


@pytest.mark.parametrize("back", [1.5, 2.8])
def test_a_stitch_keeps_off_the_largest_land_of_a_stack(tmp_path, back):
    stack = (f'(padstack (mode front_inner_back) (layer "Inner" (shape circle) (size 1.5 1.5)) '
             f'(layer "B.Cu" (shape circle) (size {back} {back})))')
    pad = _pad("circle", at=(12, 6), size=(1.5, 1.5), drill="0.9", more=stack)
    inputs = stages._export_inputs(_board(tmp_path, pad, _pour("F.Cu"), _pour("B.Cu")),
                                   region_mm=None, margin_mm=0.0, pour_geometry="auto", warnings=[])
    sites = [p["at"] for p in _crop_stitch_points(
        inputs.pcb, (3, 3.3, 13.7, 8.7), ["GND"], inputs.layer_z, pitch_mm=2.7)]
    assert any(x == 13.4 and abs(y - 6) < 0.5 for x, y in sites) is (back == 1.5)


def test_a_stitch_keeps_off_a_land_beside_its_hole(tmp_path):
    pad = _pad("oval", at=(12, 6), size=(1.8, 1.1), drill="0.75", offset="(offset 0.4 0)")
    inputs = stages._export_inputs(_board(tmp_path, pad, _pour("F.Cu"), _pour("B.Cu")),
                                   region_mm=None, margin_mm=0.0, pour_geometry="auto", warnings=[])
    sites = [p["at"] for p in _crop_stitch_points(
        inputs.pcb, (3, 3.3, 13.5, 8.7), ["GND"], inputs.layer_z, pitch_mm=2.7)]
    assert (13.2, 3.6) in sites and not any(x == 13.2 and abs(y - 6) < 0.5 for x, y in sites)


# --- ports -------------------------------------------------------------------------

LINE = '(segment (start 4 6) (end 10 6) (width 0.8) (layer "F.Cu") (net 1))'


def test_an_automatic_port_stands_beside_the_pin_and_not_in_it(tmp_path):
    from silkrein.em.openems.run_nets import auto_ports
    pcb = _board(tmp_path, _pad(), LINE, _pour("B.Cu"))
    def at(anchor):
        return [p["at"] for p in auto_ports(pcb, "SIG", anchor=anchor) if p["at"][1] == 6.0]
    assert at("open_ends") == [[4.0, 6.0], [10.0, 6.0]]         # no pad is drawn then
    [first, second] = at("both")
    assert first == [4.0, 6.0] and 8.8 < second[0] < 8.9 and second[1] == 6.0


def test_a_port_given_inside_a_pin_is_refused(tmp_path):
    from silkrein.em.openems.tht_ports import port_in_pad
    _, _, b = _draw(_board(tmp_path, _pad(), LINE, _pour("B.Cu")))
    z = {"z_bottom": b.layer_z["B.Cu"][1], "z_top": b.layer_z["F.Cu"][0]}
    why = port_in_pad({"at": (10.0, 6.0), **z}, b.tht.sites)
    assert "J1.1" in why and "shorts" in why
    assert port_in_pad({"at": (8.0, 6.0), **z}, b.tht.sites) is None
    assert port_in_pad({"at": (10.0, 6.0), "gap_mm": 0.2, **z}, b.tht.sites) is None


def test_a_port_on_the_land_is_fine_where_the_plane_has_none(tmp_path):
    from silkrein.em.openems.tht_ports import port_in_pad
    pad = _pad("circle", size=(4.4, 4.4), drill="2.2",
               more="(remove_unused_layers yes) (keep_end_layers yes)")
    _, _, b = _draw(_board(tmp_path, pad, _pour("In1.Cu"), inner=("In1.Cu",)))
    z = {"z_bottom": b.layer_z["In1.Cu"][1], "z_top": b.layer_z["F.Cu"][0]}
    assert port_in_pad({"at": (8.2, 6.0), **z}, b.tht.sites) is None
    assert port_in_pad({"at": (9.5, 6.0), **z}, b.tht.sites)
    assert port_in_pad({"at": (8.2, 6.0), **z, "z_bottom": 0.035}, b.tht.sites)   # to B.Cu


def _ports(tmp_path, *items, clearance=0.3):
    from silkrein.em.openems.run_nets import auto_ports
    pcb = tmp_path / "p.kicad_pcb"
    # the helper's own stub of track is on this net too, and has two ends of its own
    pcb.write_text(_board(tmp_path, *items, _pour("B.Cu", clearance=clearance)).read_text()
                   .replace(SOME_TRACK, ""))
    return auto_ports(pcb, "SIG", anchor="both")


def test_a_moved_port_is_past_the_planes_own_clearance_and_round_the_bend(tmp_path):
    [_, wide] = _ports(tmp_path, _pad(), LINE, clearance=1.0)
    assert 8.1 < wide["at"][0] < 8.25 and wide["moved_from"] == [10.0, 6.0]
    jog = ['(segment (start 4 6.5) (end 9.5 6.5) (width 0.4) (layer "F.Cu") (net 1))',
           '(segment (start 9.5 6.5) (end 10 6) (width 0.3) (layer "F.Cu") (net 1))']
    [_, bent] = _ports(tmp_path, _pad(), *jog)
    assert bent["at"][1] == 6.5 and 8.8 < bent["at"][0] < 8.95
    assert (bent["width_mm"], bent["axis"]) == (0.4, "y")


def test_ports_do_not_pass_each_other(tmp_path):
    link = '(segment (start 8 6) (end 10.54 6) (width 0.4) (layer "F.Cu") (net 1))'
    pins = [_pad("circle", at=(x, 6), size=(1.7, 1.7), drill="1.0") for x in (8, 10.54)]
    ports = _ports(tmp_path, pins[0], pins[1].replace('"J1"', '"J2"'), link, clearance=0.5)
    assert [p["at"][0] for p in ports] == [8.0, 10.54]        # left there, to be refused
    # with room for one, the first moves and the second is refused: not two in 0.15 mm
    first, second = _ports(tmp_path, pins[0], pins[1].replace('"J1"', '"J2"'), link)
    assert 9.1 < first["at"][0] < 9.3 and second["at"][0] == 10.54


def test_the_quick_estimate_refuses_a_port_in_a_pin(tmp_path):
    pcb = _board(tmp_path, _pad(), LINE, _pour("B.Cu"))
    port = {"at": [10.0, 6.0], "width_mm": 0.8, "axis": "y"}
    with pytest.raises(est.EstimateRefused, match="pad J1"):
        est.board_model(pcb, port, f0_hz=2.4e9)
    est.board_model(pcb, {**port, "at": [7.0, 6.0]}, f0_hz=2.4e9)


def test_a_pin_on_the_arm_is_not_ground_to_the_quick_estimate(tmp_path):
    arm = '(segment (start 2 6) (end 18 6) (width 0.8) (layer "F.Cu") (net 1))'
    port = {"at": [2.6, 6.0], "width_mm": 0.8, "axis": "y"}
    def length(*items):
        pcb = _board(tmp_path, arm, _pour("B.Cu", box=(0, 0, 4, 12)), *items)
        model = est.board_model(pcb, port, f0_hz=2.4e9)
        assert not est._is_routed(model)
        return est.closed_form_resonance(model, 2.4e9)["length_mm"]
    # a header beside it, 21 pads: 42 lands and no more tracks than before
    header = [_pad("circle", at=(1 + 0.9 * k, 10), size=(0.8, 0.8), drill="0.4",
                   net='(net 2 "GND")').replace('"J1"', f'"J{k + 2}"') for k in range(21)]
    assert length(_pad(at=(17, 6)), *header) == pytest.approx(length(), abs=0.3)


# --- what lies under what ---------------------------------------------------------

def _rect(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


@pytest.mark.parametrize(("covers", "yes"), [
    ([_rect(-1, -1, 3, 3)], True), ([_rect(0, 0, 2, 2)], True), ([], False),
    ([_rect(-1, -1, 1.2, 3), _rect(1.0, -1, 3, 3)], True),           # two, neither alone
    ([_rect(-1, -1, 0.99, 3), _rect(1.01, -1, 3, 3)], True),         # a gap no mesh sees
    ([_rect(-1, -1, 0.9, 3), _rect(1.1, -1, 3, 3)], False),
    ([_rect(-1, -1, 1.8, 3)], False), ([_rect(5, 5, 9, 9)], False),
    # a frame: as one ring with a slit, the way KiCad writes a hole
    ([[(-1, -1), (3, -1), (3, 3), (-1, 3), (-1, 0.5), (0.5, 0.5), (0.5, 1.5), (1.5, 1.5),
       (1.5, 0.5), (-1, 0.5)]], False),
])
def test_a_shape_is_covered_by_the_others_together(covers, yes):
    assert covered(_rect(0, 0, 2, 2), covers) is yes


def test_the_grid_reads_a_ring_as_its_points_do():
    rng = np.random.default_rng(659)
    x, y = np.sort(rng.uniform(-1.2, 1.2, 37)), np.sort(rng.uniform(-1.2, 1.2, 53))
    for n in (3, 4, 9, 200):
        ring = rng.uniform(-1, 1, (n, 2)).round(1 if n == 9 else 6)
        assert (_on_grid(ring, x, y) == inside(ring, *np.meshgrid(x, y))).all()
        assert _on_grid(ring, x[:0], y[:0]).shape == (0, 0)


def test_a_long_thin_shape_is_not_lost_between_the_samples():
    """An 80 mm strap 0.25 mm wide that joins two mounting holes, wide only under them."""
    w = 0.125
    strap = [(-2, -2), (2, -2), (2, -w), (80 + w, -w), (80 + w, 78), (82, 78), (82, 82), (78, 82),
             (78, 78), (80 - w, 78), (80 - w, w), (2, w), (2, 2), (-2, 2)]
    pads = [disc((0, 0), 3.2), disc((80, 80), 3.2)]
    assert not covered(strap, pads)
    assert covered(strap, [*pads, _rect(0, -1, 81, 1), _rect(79, -1, 81, 81)])
    assert not covered(strap, [*pads, _rect(0, -1, 81, 1), _rect(79, -1, 81, 40),
                               _rect(79, 40.1, 81, 81)])


def test_the_engines_word_on_a_covered_clearance_is_no_loss():
    line = "Unused primitive (type: LinPoly) detected in property: {}!\n"
    from silkrein.em.openems.health import SLIVER_PREFIX, parse_engine_log
    log = line.format(f"{SLIVER_PREFIX}0") + line.format("substrate_0")
    [lost] = parse_engine_log(log)["dropped_primitives"]
    assert "substrate_0" in str(lost)


def test_of_shapes_that_cover_one_another_enough_stay():
    a, b, c = (Prim(5, 0, 1, r) for r in (_rect(0, 0, 2, 2), _rect(0, 0, 2, 2),
                                          _rect(0.5, 0.5, 1, 1)))
    assert sorted(needed([a, b, c], [])) == [False, False, True]
    assert needed([a], [Prim(6, 0, 1, _rect(-1, -1, 3, 3))]) == [False]
    assert needed([a], [Prim(5, 0, 1, _rect(-1, -1, 3, 3))]) == [True]   # as high: undecided
    # a sheet is no cover for a slab, nor a slab for a barrel
    assert needed([a], [Prim(6, 0.5, 0.5, _rect(-1, -1, 3, 3))]) == [True]
    assert needed([a], [Prim(6, 0, 0.5, _rect(-1, -1, 3, 3))]) == [True]


# --- against the copper it lies in ------------------------------------------------

TRACK = '(segment (start 5 6) (end 15 6) (width 3) (layer "F.Cu") (net 1))'


def test_a_land_inside_its_own_track_keeps_its_edges_and_is_not_drawn(tmp_path):
    pcb = _board(tmp_path, _pad(), TRACK)
    got, prims, b = _draw(pcb, tracks=True)
    lands, barrels, _ = _split([p for p in prims if p["priority"] != stages._PRIO_VIA], b.layer_z)
    assert (got["hidden"], len(lands), len(barrels)) == (1, 1, 1)
    assert {9.2, 10.8} <= {round(x, 6) for x in b.edges_x}


def test_crop_stitching_keeps_off_a_through_hole_pad(tmp_path):
    """The stitch barrels went by ``pad.layers``, which says ``*.Cu`` for such a pad."""
    ground = [_pour("F.Cu", filled=True), _pour("B.Cu", filled=True)]
    def sites(*items):
        inputs = stages._export_inputs(_board(tmp_path, *ground, *items), region_mm=None,
                                       margin_mm=0.0, pour_geometry="auto", warnings=[])
        return [p["at"] for p in _crop_stitch_points(
            inputs.pcb, (4.0, 2.0, 16.0, 10.0), ["GND"], inputs.layer_z, pitch_mm=2.0)]
    free = sites()
    spot = free[len(free) // 2]
    left = sites(_pad(at=spot))
    assert spot in free and spot not in left and left


# --- what reads the barrels --------------------------------------------------------

class _Mesh:
    def __init__(self, **lines):
        self.lines = {a: list(v) for a, v in lines.items()}

    def GetLines(self, axis):
        return sorted(self.lines[axis])

    def AddLine(self, axis, value):
        self.lines[axis].append(value)


def test_a_slot_is_crossed_anywhere_along_it():
    mesh = _Mesh(x=[0.0, 10.0], y=[0.0, 6.5])
    slot, hole = (10.0, 6.0, 0.3, 0.0, 0.55), (10.0, 6.0, 0.3)
    assert mesh_mod.pin_vias(mesh, [slot], pin=False)["off_mesh"] == 0
    assert mesh_mod.pin_vias(mesh, [hole], pin=False)["off_mesh"] == 1
    past = (10.0, 5.5, 0.3, 0.0, 0.55)
    assert mesh_mod.pin_vias(mesh, [past], pin=True) == {"off_mesh": 0, "pinned": 1}
    assert 5.5 in mesh.lines["y"]


def test_the_quick_model_has_a_post_per_hole_and_two_per_slot(tmp_path):
    items = [_pad(at=(5, 6)), _pad("oval", at=(12, 6), size=(1.0, 2.1), drill="oval 0.6 1.7"),
             _pour("B.Cu", filled=True),
             '(segment (start 5 6) (end 12 6) (width 0.5) (layer "F.Cu") (net 1))']
    port = {"at": [8.0, 6.0], "width_mm": 0.5, "axis": "x"}
    model = est.board_model(_board(tmp_path, *items), port=port, f0_hz=2.4e9)
    at = sorted((round(v["at"][0], 3), round(v["at"][1], 3), round(v["r_mm"], 3))
                for v in model["vias"])
    assert at == [(5.0, 6.0, 0.325), (12.0, 5.45, 0.325), (12.0, 6.55, 0.325)]
    assert len({tuple(v["z_mm"]) for v in model["vias"]}) == 1


def test_copper_fed_through_a_through_hole_pad_is_the_antennas(tmp_path):
    from silkrein.analysis.analysis.pdn import _parse_pcb
    from silkrein.em.openems.omitted_copper import _fed_copper
    far = '(segment (start 10 6) (end 17 6) (width 0.4) (layer "B.Cu") (net 1))'
    near = '(segment (start 4 6) (end 10 6) (width 0.4) (layer "F.Cu") (net 1))'
    port = {"at": [4.0, 6.0], "width_mm": 0.4}
    pcb = _parse_pcb(_board(tmp_path, _pad(), near, far, _pour("B.Cu")))
    assert max(x for ring in _fed_copper(pcb, port) for x, _ in ring) == pytest.approx(17.0)


# --- the boards it was filed for ------------------------------------------------

def test_the_asset_tags_radiator_is_grounded():
    got, prims, b = _draw(TAG)
    lands, [barrel], _ = _split(prims, b.layer_z)
    assert got["pads"] == 1 and [_box(p) for p in lands] == [
        pytest.approx((18.65, 7.95, 19.55, 8.45))] * 2
    assert barrel["at"] == pytest.approx((19.1, 8.2)) and barrel["r"] == pytest.approx(0.175)
    assert barrel["name"] == "metal_GND"


def test_solar_chargers_connectors_are_all_there():
    got, prims, b = _draw(SOLAR)
    _, barrels, _ = _split(prims, b.layer_z)
    assert got["pads"] == len(barrels) == len(got["barrels"]) == 31
    assert sum(p["shape"] == "poly" for p in barrels) == 8      # the USB shield tabs


def test_a_via_and_a_round_pad_of_its_size_are_the_same_metal(tmp_path):
    via = '(via (at 10 6) (size 1.2) (drill 0.6) (layers "F.Cu" "B.Cu") (net 1))'
    pad = _pad("circle", size=(1.2, 1.2))
    def prims(item):
        got = est._record_board(_board(tmp_path, item), 2.4e9, [])[2]
        return sorted((p["at"], p["z"], p["r"])
                      for p in got if p["shape"] == "cylinder")
    assert prims(via) == prims(pad)


def test_the_export_draws_it_and_lists_the_barrel(tmp_path):
    pytest.importorskip("CSXCAD")
    from silkrein.em.openems.export import export_to_csxcad
    pcb = _board(tmp_path, _pad(), _pour("B.Cu", hole=(8.9, 5.2, 11.1, 6.8)))
    model = export_to_csxcad(pcb, draw_pads=True)
    assert model.via_barrels_mm == [pytest.approx((*AT, 0.325))]
    assert model.summary["tht_pads"] == {"pads": 1, "lands": 2, "hidden": 0, "carves": 0,
                                         "barrels": 1}
    assert model.summary["omitted_copper"]["counts"] == {}
    bare = export_to_csxcad(pcb)
    assert bare.via_barrels_mm == [] and bare.summary["tht_pads"]["pads"] == 0


def _unused(tmp_path, pcb, port, min_gap_mm=None, **kw):
    """The primitives the gate reads as lost; the engine's operator only, no timesteps."""
    from silkrein.em.openems.health import _redirect_fds_to, engine_call, parse_engine_log
    from silkrein.em.openems.run_ports import _prepare_sim
    prep = _prepare_sim(
        pcb, [port], signal_layer="F.Cu", ref_layer="B.Cu", driven_port=0, f_max_hz=4e9,
        lambda_frac=50, air_margin_mm=8.0, boundary="MUR", end_criteria=1e-4,
        nr_timesteps=100, mesh_override=None, mesh_keep=None, min_gap_mm=min_gap_mm,
        max_cells=12_000_000, region_mm=None, draw_pads=True, stitch_crop_nets=None,
        honor_copper_keepouts=True, pin_via_lines=True, **kw)
    assert prep["ok"], prep
    log = tmp_path / "setup.log"
    with _redirect_fds_to(log):
        engine_call(prep["fdtd"], tmp_path / "sim", log_path=log, setup_only=True)
    return prep["model"], parse_engine_log(log.read_text(errors="replace"))["dropped_primitives"]


@pytest.mark.openems
def test_the_engine_keeps_every_land_and_barrel(tmp_path):
    pytest.importorskip("openEMS")
    (tmp_path / "sim").mkdir()
    items = [_pad(at=(5, 6)), _pad("circle", at=(9, 6), size=(1.2, 1.2)),
             _pad("oval", at=(14, 6), size=(1.0, 2.1), drill="oval 0.6 1.7"),
             '(segment (start 5 6) (end 14 6) (width 0.5) (layer "F.Cu") (net 1))',
             _pour("B.Cu", filled=True)]
    model, unused = _unused(tmp_path, _board(tmp_path, *items),
                            {"at": [7.0, 6.0], "width_mm": 0.5, "axis": "x"}, resolution_mm=0.5)
    assert len(model.via_barrels_mm) == 3 and unused == []


VIA_IN = ('(via (at 13.5 6) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1))')
SMD = ('(footprint "t:Q" (layer "F.Cu") (at 14 6) (property "Reference" "U1" (at 0 0) '
       '(layer "F.SilkS")) (pad "9" smd rect (at 0 0) (size 3 3) (layers "F.Cu") '
       '(net 1 "SIG")) (pad "10" thru_hole circle (at 0.8 0) (size 0.6 0.6) (drill 0.3) '
       '(layers "*.Cu") (net 1 "SIG")))')


WIDE = '(segment (start 14 6) (end 18 6) (width 2.2) (layer "F.Cu") (net 1))'
CUSTOM = (_pad("custom", at=(14, 6), size=(1.2, 1.2), drill="0.7").replace('(net 1 "SIG")))', (
    '(options (clearance outline) (anchor circle)) (primitives (gr_poly (pts (xy -0.6 -0.6) '
    '(xy 0.6 -0.6) (xy 0.6 0.6) (xy -0.6 0.6)) (width 0.2) (fill yes)) (gr_circle '
    '(center 0 0) (end 0.4 0) (width 0.1) (fill yes))) (net 1 "SIG")))')))
KEEPOUT = ('(zone (net 0) (net_name "") (layers "F.Cu" "B.Cu") (keepout (tracks allowed) '
           '(vias allowed) (pads allowed) (copperpour not_allowed) (footprints allowed)) '
           '(polygon (pts (xy 10.9 2.9) (xy 17.1 2.9) (xy 17.1 9.1) (xy 10.9 9.1))))')


@pytest.mark.openems
@pytest.mark.parametrize("lossy", [False, True])
@pytest.mark.parametrize("filled", [False, True])
@pytest.mark.parametrize("items", [
    [_mounting_hole((14, 6))],
    [_pad("circle", at=(14, 6), size=(3, 3), drill="1.0"), VIA_IN],
    [_pad(at=(14, 6), size=(3, 3), drill="1.0"),
     '(segment (start 14 6) (end 14.6 6.4) (width 0.3) (layer "F.Cu") (net 1))'],
    [SMD], [_pad(at=(14, 6)), _pad(at=(14, 6))],
    [WIDE, _pad("circle", at=(14, 6), size=(1.8, 1.8), drill="1.0")],
    [_pad("circle", at=(14, 6), size=(0.8, 0.8), drill="0.4"),
     '(via (at 14 6) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net 1))'],
    [_pad("circle", at=(11 + 1.1 * i, 4 + 1.1 * j), size=(0.6, 0.6), drill="0.3").replace(
        '"J1"', f'"J{i}{j}"') for i in range(4) for j in range(4)],
    [_pad(at=(12.6 + 1.6 * i, 6), size=(2.4, 3), drill="0.6", number=str(i)) for i in (0, 1)]
    + [_pad("circle", at=(13.4, 6), size=(0.6, 0.6), drill="0.3", number="V")],
    [CUSTOM], [KEEPOUT, _pad(at=(14, 6), size=(6, 6), drill="3.2")],
], ids=["mounting_hole", "via_in_land", "jog_in_land", "thermal_pad", "twice", "wide_tracks",
        "via_on_the_hole", "thermal_vias", "via_between_lands", "custom", "keepout"])
def test_the_engine_has_nothing_to_drop(tmp_path, items, filled, lossy):
    """At the antenna gate's settings a dropped primitive refuses the board."""
    pytest.importorskip("openEMS")
    (tmp_path / "sim").mkdir()
    width = 2.2 if WIDE in items else 0.8
    line = f'(segment (start 4 6) (end 14 6) (width {width}) (layer "F.Cu") (net 1))'
    ground = _pour("B.Cu", hole=(10.4, 2.4, 17.6, 9.6)) if filled else _pour("B.Cu")
    kw = {"copper_conductivity_s_per_m": 5.8e7} if lossy else {}
    _, unused = _unused(tmp_path, _board(tmp_path, line, *items, ground, _pour("F.Cu")),
                        {"at": [7.0, 6.0], "width_mm": width, "axis": "y"}, resolution_mm=0.5, **kw)
    assert unused == []
