"""#681 — a crop line that cuts a pour's slot leaves nothing across it."""
from __future__ import annotations

import math
import random
from pathlib import Path

import pytest
from silkrein.core.analysis.pdn_parse import _parse_pcb
from silkrein.em.openems.export import export_to_csxcad
from silkrein.em.openems.export_geometry import _clip_pcb_to_region, _crop_stitch_points
from silkrein.em.openems.polygon_clip import clip_to_rect, holds, ring_area_mm2

SOLAR = Path(__file__).resolve().parents[2] / "solar_charger" / "solar_charger.kicad_pcb"
#: 20 x 10 with a slot 1 wide from its right side to x = 5, and the same shape as a hole
#: that ends at x = 15, joined to the left side by a slit as KiCad writes it.
SLOT = [(0, 0), (20, 0), (20, 4), (5, 4), (5, 5), (20, 5), (20, 10), (0, 10)]
HOLE = [(0, 0), (20, 0), (20, 10), (0, 10), (0, 4), (5, 4), (5, 5), (15, 5), (15, 4), (5, 4),
        (0, 4)]


def _on_line(pieces, x):
    """The stretches of the pieces' outlines on ``x``, as sorted ``(low, high)``."""
    return sorted(tuple(sorted((a[1], b[1]))) for p in pieces
                  for a, b in zip(p, [*p[1:], p[0]], strict=True)
                  if a[0] == b[0] == x and a[1] != b[1])


@pytest.mark.parametrize("ring", [SLOT, HOLE, SLOT[::-1], HOLE[::-1]])
@pytest.mark.parametrize("keep", ["left", "right"])
def test_a_cut_slot_is_open(ring, keep):
    pieces = clip_to_rect(ring, (-1, -1, 10, 11) if keep == "left" else (10, -1, 21, 11))
    assert _on_line(pieces, 10) == [(0, 4), (5, 10)]
    slot = ring in (SLOT, SLOT[::-1])
    # the hole's two halves on the left still meet along the slit
    assert len(pieces) == (2 if slot == (keep == "right") else 1)
    # 100 less the 5 mm of the slot on this side, 10 where it goes on to the edge
    assert sum(map(ring_area_mm2, pieces)) == (90 if slot and keep == "right" else 95)


def test_a_ring_cut_once_is_one_piece_as_before():
    assert clip_to_rect(SLOT, (-1, -1, 21, 11)) == [SLOT]
    assert clip_to_rect([(0, 0), (8, 0), (8, 6), (0, 6)], (-1, 2, 5, 9)) == [
        [(5, 2), (5, 6), (0, 6), (0, 2)]]
    assert clip_to_rect(SLOT, (30, 0, 40, 10)) == []


def test_copper_that_only_touches_the_line_is_not_kept():
    # two teeth end on x = 10, a third goes on to x = 12
    comb = [(20, 0), (20, 10), (10, 10), (10, 8), (18, 8), (18, 6), (12, 6), (12, 5), (18, 5),
            (18, 2), (10, 2), (10, 0)]
    assert clip_to_rect(comb, (0, -1, 10, 11)) == []
    (tooth_and_all,) = clip_to_rect(comb, (10, -1, 21, 11))
    assert ring_area_mm2(tooth_and_all) == ring_area_mm2(comb)


def _in(x, y, ring):
    return sum((y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0)
               for (x0, y0), (x1, y1) in zip(ring, [*ring[1:], ring[0]], strict=True)) % 2 == 1


def test_real_fills_keep_their_copper_and_gain_none():
    """Random crops of every fill of a routed board: just inside each piece's edge on a crop
    line there is copper of the fill."""
    rnd, rings = random.Random(681), [
        r for z in _parse_pcb(SOLAR)["zones"] for ps in z.fills.values() for r in ps]
    cut = 0
    for ring in rings:
        xs, ys = zip(*ring, strict=True)
        for _ in range(3):
            x0, x1 = sorted(rnd.uniform(min(xs), max(xs)) for _ in "ab")
            y0, y1 = sorted(rnd.uniform(min(ys), max(ys)) for _ in "ab")
            pieces = clip_to_rect(ring, (x0, y0, x1, y1))
            cut += len(pieces) > 1
            halves = [clip_to_rect(ring, r) for r in (
                (-1e3, -1e3, x1, 1e3), (x1, -1e3, 1e3, 1e3))]
            assert sum(ring_area_mm2(p) for h in halves for p in h) == pytest.approx(
                ring_area_mm2(ring), abs=1e-6)
            for p in pieces:
                for a, b in zip(p, [*p[1:], p[0]], strict=True):
                    if a[0] == b[0] == x1 and math.dist(a, b) > 1e-3:
                        assert _in(x1 - 1e-7, (a[1] + b[1]) / 2, ring), (a, b)
    assert cut > 10


@pytest.mark.parametrize("turn", [0, 1])
def test_copper_that_only_touches_the_line_is_gone(turn):
    """The lower arm of an L reaches in; the upper part has its edge on the line."""
    ell = [(0, 0), (20, 0), (20, 12), (10, 12), (10, 4), (0, 4)]
    if turn:
        ell = ell[::-1]
    [arm] = clip_to_rect(ell, (-1, -1, 10, 13))
    assert ring_area_mm2(arm) == 40 and max(y for _, y in arm) == 4
    assert clip_to_rect([(10, 0), (20, 0), (20, 9), (10, 9)], (0, -1, 10, 10)) == []


def test_a_hole_with_a_corner_on_the_line_stays_a_hole():
    """KiCad's slit comes in at the corner, so three edges meet the line in that point."""
    keyholed = [(12, 9), (12, 0), (0, 0), (0, 4), (7, 4), (9, 5), (8, 7), (7, 4), (0, 4), (0, 9)]
    for ring in (keyholed, keyholed[::-1]):
        [piece] = clip_to_rect(ring, (7, 4, 12, 9))
        assert ring_area_mm2(piece) == 25 - 2.5


def test_a_point_on_an_edge_or_a_corner_is_held():
    box = [(0, 0), (4, 0), (4, 3), (0, 3)]
    assert all(holds(box, x, y) for x in (0, 2, 4) for y in (0, 1, 3))
    assert not any(holds(box, *p) for p in ((4.001, 1), (2, 3.001), (-0.001, 0), (5, 3)))


# --- the board ------------------------------------------------------------------

def _pts(ring):
    return "(pts " + " ".join(f"(xy {x} {y})" for x, y in ring) + ")"


def _pcb(tmp_path, *items):
    """20 x 12: a track of net 1 along y = 6 from x = 4, in a pour of net 2 on F.Cu."""
    copper = '(type "copper") (thickness 0.035)'
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 0.8)) '
        '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user)) (setup (stackup '
        f'(layer "F.Cu" {copper}) (layer "dielectric 1" (type "core") (thickness 0.8) '
        '(material "FR4") (epsilon_r 4.4) (loss_tangent 0.02)) '
        f'(layer "B.Cu" {copper}))) (net 0 "") (net 1 "SIG") (net 2 "GND") '
        '(gr_rect (start 0 0) (end 20 12) (stroke (width 0.05) (type solid)) (fill no) '
        '(layer "Edge.Cuts")) ' + " ".join(items) + ")")
    return pcb


def _zone(layer, outline, *islands):
    fills = " ".join(f'(filled_polygon (layer "{layer}") {_pts(i)})' for i in islands)
    return (f'(zone (net 2) (net_name "GND") (layer "{layer}") (connect_pads (clearance 0.3)) '
            f"(polygon {_pts(outline)}) {fills})")


U = [(0, 0), (20, 0), (20, 4), (5, 4), (5, 8), (20, 8), (20, 12), (0, 12)]


def test_a_zone_in_two_pieces_keeps_each_island_once(tmp_path):
    low, high = ([(1, y), (19, y), (19, y + 2), (1, y + 2)] for y in (1, 9))
    pcb = _parse_pcb(_pcb(tmp_path, _zone("F.Cu", U, low, high)))
    said = []
    zones = _clip_pcb_to_region(pcb, (10, -1, 21, 13), said)["zones"]
    assert [ring_area_mm2(z.outline) for z in zones] == [40, 40]
    for z in zones:
        [island] = z.fills["F.Cu"]
        assert {y < 6 for _, y in island} == {y < 6 for _, y in z.outline}
        assert ring_area_mm2(island) == 18
    assert "pours 1 kept (1 clipped, 0 dropped)" in said[0]
    # none of the copper in the region: voided there, not solid
    [zone] = _clip_pcb_to_region(pcb, (0, 5, 4, 7), said)["zones"]
    assert zone.fills == {"F.Cu": []}


def test_a_graphic_in_two_pieces(tmp_path):
    art = f'(gr_poly {_pts(U)} (stroke (width 0) (type solid)) (fill yes) (layer "F.Cu"))'
    pcb, said = _parse_pcb(_pcb(tmp_path, art)), []
    got = _clip_pcb_to_region(pcb, (10, -1, 21, 13), said)["graphic_polys"]
    assert [ring_area_mm2(g.outline) for g in got] == [40, 40]
    assert "graphic copper 1 kept (1 clipped, 0 dropped)" in said[0]


def test_the_crop_leaves_no_sliver_of_a_pour(tmp_path):
    """What it shaves off beside a clearance has no cell and read as lost copper."""
    whole = [(0, 0), (20, 0), (20, 12), (0, 12)]
    comb = [(0, 0), (10.02, 0), (10.02, 5), (9, 5), (9, 6), (10.02, 6), (10.02, 12), (0, 12)]
    pcb = _parse_pcb(_pcb(tmp_path, _zone("F.Cu", whole, comb)))
    assert _clip_pcb_to_region(pcb, (10, -1, 21, 13), [])["zones"][0].fills == {"F.Cu": []}
    [left] = _clip_pcb_to_region(pcb, (0, -1, 9.5, 13), [])["zones"][0].fills["F.Cu"]
    assert ring_area_mm2(left) == 9.5 * 12 - 0.5
    # a thin island the crop does not touch is the board's own copper
    thin = [(12, 1), (18, 1), (18, 1.04), (12, 1.04)]
    pcb = _parse_pcb(_pcb(tmp_path, _zone("F.Cu", whole, thin)))
    assert _clip_pcb_to_region(pcb, (10, -1, 21, 13), [])["zones"][0].fills == {"F.Cu": [thin]}


@pytest.mark.parametrize("region", [(2, 1, 14, 11), (2, 1, 14, 6), (14, 6, 19, 11)])
def test_unfilled_copper_that_ends_on_the_line_keeps_its_clearance(tmp_path, region):
    """A track that is only at its cut end in the pour, and a via on the line itself."""
    pytest.importorskip("CSXCAD")
    half, whole = ([(x, 0), (20, 0), (20, 12), (x, 12)] for x in (11, 0))
    items = [_zone("F.Cu", half), _zone("B.Cu", whole), '(via (at 14 6) (size 0.6) '
             '(drill 0.3) (layers "F.Cu" "B.Cu") (net 1))']
    if region[0] == 2:
        items.append('(segment (start 4 6) (end 18 6) (width 0.4) (layer "F.Cu") (net 1))')
    got = export_to_csxcad(_pcb(tmp_path, *items), region_mm=region, honor_copper_keepouts=True)
    assert got.summary["pour_geometry"]["mode"] == "outline"
    assert got.summary["track_carves"] == (region[0] == 2)
    assert got.summary["via_antipads"] == 2


def test_a_stitch_barrel_keeps_off_another_nets_via(tmp_path):
    whole = [(0, 0), (20, 0), (20, 12), (0, 12)]
    via = '(via (at {} 2.3) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net {}))'
    layer_z = {"B.Cu": (0.0, 0.035), "F.Cu": (0.835, 0.87)}
    region = (2.0, 2.0, 14.0, 10.0)

    def sites(x, net):
        pcb = _parse_pcb(_pcb(tmp_path, _zone("F.Cu", whole), _zone("B.Cu", whole),
                              via.format(x, net)))
        return {p["at"] for p in _crop_stitch_points(
            _clip_pcb_to_region(pcb, region, []), region, ["GND"], layer_z)}
    every = sites(12.0, 2)
    assert (13.7, 2.3) in every
    assert sites(13.3, 1) == every - {(13.7, 2.3)}
    assert sites(13.3, 2) == every


@pytest.mark.openems
@pytest.mark.parametrize("right", [None, 12.0, 14.1, 14.4, 16.0])
def test_the_engine_keeps_a_cut_track_off_the_pour(tmp_path, right):
    """The track ends in a via at x = 14; the crop goes through the track, the via, the via's
    clearance, and past it all. Read from the engine's own metal, no timesteps."""
    np = pytest.importorskip("numpy")
    pytest.importorskip("CSXCAD")
    from silkrein.em.openems.diagnose import parse_pec_dump, pec_component_labels
    from silkrein.em.openems.health import _redirect_fds_to, engine_call
    from silkrein.em.openems.run_ports import _prepare_sim

    plate = [(0, 0), (20, 0), (20, 12), (0, 12)]

    def holed(x):       # a hole from x to 14.6 round the track or the via
        return [*plate, (0, 5.4), (x, 5.4), (x, 6.6), (14.6, 6.6), (14.6, 5.4), (x, 5.4),
                (0, 5.4)]
    pcb = _pcb(tmp_path, _zone("F.Cu", plate, holed(3.5)), _zone("B.Cu", plate, holed(13.4)),
               '(segment (start 4 6) (end 14 6) (width 0.4) (layer "F.Cu") (net 1))',
               '(via (at 14 6) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1))')
    prep = _prepare_sim(
        pcb, [{"at": [5.0, 6.0], "width_mm": 0.4, "axis": "y"}], signal_layer="F.Cu",
        ref_layer="B.Cu", driven_port=0, f_max_hz=4e9, lambda_frac=50, air_margin_mm=5.0,
        boundary="MUR", end_criteria=1e-4, nr_timesteps=100, mesh_override=None,
        mesh_keep=None, min_gap_mm=None, max_cells=12_000_000, draw_pads=True,
        region_mm=None if right is None else (2.0, 2.0, right, 10.0), stitch_crop_nets=None,
        honor_copper_keepouts=True, pin_via_lines=True, resolution_mm=0.4)
    assert prep["ok"], prep
    assert prep["model"].summary["pour_geometry"]["mode"] == "fill"
    log = tmp_path / "setup.log"
    with _redirect_fds_to(log):
        engine_call(prep["fdtd"], tmp_path / "sim", log_path=log, setup_only=True, debug_PEC=True)
    [dump] = (tmp_path / "sim").glob("*PEC*.vtp")
    metal = parse_pec_dump(dump)
    pts = np.array(metal["points_mm"])
    label = pec_component_labels(len(pts), metal["edges"])
    top = np.flatnonzero(pts[:, 2] >= prep["model"].layer_z_mm["F.Cu"][0] - 1e-6)

    def at(x, y):
        return label[top[np.argmin(np.hypot(pts[top, 0] - x, pts[top, 1] - y))]]
    assert at(7, 6) != at(7, 8)
    assert at(7, 8) == at(7, 4)
