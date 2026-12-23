"""#659 — plated through-hole pads in the openEMS export: lands, barrels, clearances.

The drawing is read from the recorder the quick estimate runs the same stages into, so
only the last tests need CSXCAD.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from silkrein.em.openems import antenna_estimate as est
from silkrein.em.openems import export_stages as stages
from silkrein.em.openems import mesh as mesh_mod
from silkrein.em.openems.export_geometry import (
    PRIO_THT_BARREL,
    PRIO_THT_CARVE,
    PRIO_THT_LAND,
    _crop_stitch_points,
)
from silkrein.em.openems.tht_pads import draw_tht_pads, plan_tht_pads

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


def _pour(layer, net=2, *, filled=False, box=(0, 0, 20, 12), hole=None):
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
            f'(connect_pads (clearance 0.3)) (polygon {ring}) {fill})')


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
    lands, barrels, carves = _split(prims, b.layer_z)
    assert (len(lands), len(barrels), len(carves)) == (2, 9, 1)
    assert got["hidden"] == 16 and got["pads"] == 9


def test_two_pads_at_one_place_are_drawn_once(tmp_path):
    got, prims, b = _draw(_board(tmp_path, _pad(), _pad(), _pour("B.Cu")))
    lands, barrels, carves = _split(prims, b.layer_z)
    assert (len(lands), len(barrels), len(carves)) == (2, 1, 1) and got["pads"] == 2


def test_crop_stitching_sees_every_pad_of_a_number(tmp_path):
    inputs = stages._export_inputs(
        _board(tmp_path, TWICE, _pour("F.Cu"), _pour("B.Cu")), region_mm=None, margin_mm=0.0,
        pour_geometry="auto", warnings=[])
    sites = [p["at"] for p in _crop_stitch_points(
        inputs.pcb, (4.0, 4.0, 14.0, 6.0), ["GND"], inputs.layer_z, pitch_mm=0.5)]
    assert sites and all(math.dist(s, at) > 0.5 for s in sites for at in ((4, 4), (10, 6)))


# --- ports -------------------------------------------------------------------------

LINE = '(segment (start 4 6) (end 10 6) (width 0.8) (layer "F.Cu") (net 1))'


def test_an_automatic_port_stands_beside_the_pin_and_not_in_it(tmp_path):
    from silkrein.em.openems.run_nets import auto_ports
    pcb = _board(tmp_path, _pad(), LINE, _pour("B.Cu"))
    def at(anchor):
        return [p["at"] for p in auto_ports(pcb, "SIG", anchor=anchor) if p["at"][1] == 6.0]
    assert at("open_ends") == [[4.0, 6.0], [10.0, 6.0]]         # no pad is drawn then
    [first, second] = at("both")
    assert first == [4.0, 6.0] and 8.4 < second[0] < 8.8 and second[1] == 6.0


def test_a_port_given_inside_a_pin_is_refused(tmp_path):
    from silkrein.em.openems.tht_pads import port_in_pad
    _, _, b = _draw(_board(tmp_path, _pad(), LINE, _pour("B.Cu")))
    z = {"z_bottom": b.layer_z["B.Cu"][1], "z_top": b.layer_z["F.Cu"][0]}
    why = port_in_pad({"at": (10.0, 6.0), **z}, b.tht.sites)
    assert "J1.1" in why and "shorts" in why
    assert port_in_pad({"at": (8.0, 6.0), **z}, b.tht.sites) is None
    assert port_in_pad({"at": (10.0, 6.0), "gap_mm": 0.2, **z}, b.tht.sites) is None


# --- against the copper it lies in ------------------------------------------------

TRACK = '(segment (start 5 6) (end 15 6) (width 3) (layer "F.Cu") (net 1))'


def test_a_land_inside_its_own_track_keeps_its_edges_and_is_not_drawn(tmp_path):
    pcb = _board(tmp_path, _pad(), TRACK)
    got, prims, b = _draw(pcb)
    lands, barrels, _ = _split(prims, b.layer_z)
    assert (got["hidden"], len(lands), len(barrels)) == (1, 1, 1)
    assert {9.2, 10.8} <= {round(x, 6) for x in b.edges_x}
    # the cover is a sheet when copper is lossy, and the land is not: draw it
    assert _draw(pcb, sheet=True)[0]["hidden"] == 0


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


def _unused(tmp_path, pcb, port, **kw):
    """The primitives the engine says own no cell; its operator only, no timesteps."""
    import re

    from silkrein.em.openems.health import _redirect_fds_to, engine_call
    from silkrein.em.openems.run_ports import _prepare_sim
    prep = _prepare_sim(
        pcb, [port], signal_layer="F.Cu", ref_layer="B.Cu", driven_port=0, f_max_hz=4e9,
        lambda_frac=50, air_margin_mm=8.0, boundary="MUR", end_criteria=1e-4,
        nr_timesteps=100, mesh_override=None, mesh_keep=None, min_gap_mm=None,
        max_cells=12_000_000, region_mm=None, draw_pads=True, stitch_crop_nets=None,
        honor_copper_keepouts=True, pin_via_lines=True, **kw)
    assert prep["ok"], prep
    log = tmp_path / "setup.log"
    with _redirect_fds_to(log):
        engine_call(prep["fdtd"], tmp_path / "sim", log_path=log, setup_only=True)
    return prep["model"], re.findall(r"Unused primitive .*", log.read_text(errors="replace"))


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


@pytest.mark.openems
@pytest.mark.parametrize("lossy", [False, True])
@pytest.mark.parametrize("filled", [False, True])
@pytest.mark.parametrize("items", [
    [_mounting_hole((14, 6))],
    [_pad("circle", at=(14, 6), size=(3, 3), drill="1.0"), VIA_IN],
    [_pad(at=(14, 6), size=(3, 3), drill="1.0"),
     '(segment (start 14 6) (end 14.6 6.4) (width 0.3) (layer "F.Cu") (net 1))'],
    [SMD], [_pad(at=(14, 6)), _pad(at=(14, 6))],
], ids=["mounting_hole", "via_in_land", "jog_in_land", "thermal_pad", "twice"])
def test_the_engine_has_nothing_to_drop(tmp_path, items, filled, lossy):
    """At the antenna gate's settings a dropped primitive refuses the board."""
    pytest.importorskip("openEMS")
    (tmp_path / "sim").mkdir()
    line = '(segment (start 4 6) (end 14 6) (width 0.8) (layer "F.Cu") (net 1))'
    ground = _pour("B.Cu", hole=(10.4, 2.4, 17.6, 9.6)) if filled else _pour("B.Cu")
    kw = {"copper_conductivity_s_per_m": 5.8e7} if lossy else {}
    _, unused = _unused(tmp_path, _board(tmp_path, line, *items, ground, _pour("F.Cu")),
                        {"at": [7.0, 6.0], "width_mm": 0.8, "axis": "y"}, resolution_mm=0.5, **kw)
    assert unused == []
