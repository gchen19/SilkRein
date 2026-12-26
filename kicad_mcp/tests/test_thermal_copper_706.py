"""#706 — which copper a part is credited with, and when there is too little to say.

The board: a SOT-223 (tab numbered like its middle lead) in the middle of a bare 50 x 50 mm
two-layer board, 1.5 W. On ``main`` it read 1420 degC with no word about it, and a pour of a
net the part is not on cooled it exactly as much as one of its own.
"""
from __future__ import annotations

import json
import math

import pytest
from silkrein.analysis.analysis import thermal as T
from silkrein.analysis.analysis import thermal_copper as C

PADS = [("1", -3.15, -2.3, 2, 1.5, "GND"), ("2", 3.15, 0, 2, 3.8, "VOUT"),
        ("3", -3.15, 2.3, 2, 1.5, "VIN"), ("2", -3.15, 0, 2, 1.5, "VOUT")]


def zone(net: str, layer: str, x0, y0, x1, y1, *, filled: bool = True) -> str:
    pts = f"(pts (xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1}))"
    fill = f'(filled_polygon (layer "{layer}") {pts})' if filled else ""
    return (f'(zone (net "{net}") (layer "{layer}") (connect_pads (clearance 0.2)) '
            f"(fill yes) (polygon {pts}) {fill})")


def track(net: str, x0, y0, x1, y1, width=0.25) -> str:
    return (f'(segment (start {x0} {y0}) (end {x1} {y1}) (width {width}) '
            f'(layer "F.Cu") (net "{net}"))')


def board(tmp_path, *items: str, pads=PADS, extra_pads: str = ""):
    text = "".join(f'(pad "{n}" smd rect (at {x} {y}) (size {w} {h}) (layers "F.Cu" "F.Mask") '
                   f'(net "{net}"))' for n, x, y, w, h, net in pads)
    path = tmp_path / "b.kicad_pcb"
    path.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6)) '
        '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user)) '
        f'(footprint "SOT-223" (layer "F.Cu") (at 25 25) (property "Reference" "U1") {text} '
        f'{extra_pads}) (gr_rect (start 0 0) (end 50 50) (layer "Edge.Cuts")) '
        f'{" ".join(items)})')
    return path


def solve(path, **kw):
    out = T.analyze_thermal(path, {"U1": 1.5}, **kw)
    return out["parts"][0], out


# --- about no copper ---------------------------------------------------------


@pytest.mark.parametrize("items", [
    [],
    [zone("OTHER", "F.Cu", 1, 1, 15, 15)],                       # another net, far away
    [zone("OTHER", "B.Cu", 1, 1, 49, 49)],                       # another net, under it
    [zone("VOUT", "F.Cu", 1, 1, 9, 9)],                          # its own net, 20 mm away
    [track("VOUT", 28, 25, 45, 25), track("VIN", 22, 27, 5, 27)],  # tracks alone
], ids=["bare", "other-net-corner", "other-net-back", "own-net-far", "tracks"])
def test_a_part_without_copper_of_its_own_gets_no_temperature(tmp_path, items):
    part, out = solve(board(tmp_path, *items), max_junction_c=5000.0)
    assert part["status"] == "not_assessed"
    assert part["t_junction_c"] is None and part["theta_ja_k_w"] is None
    assert part["within_budget"] is None and out["all_within_budget"] is None
    assert [n["ref"] for n in out["not_checked"]] == ["U1"]
    assert "about no copper" in part["reason"] and part["reason"] in out["warnings"]
    json.dumps(out)


def test_an_unassessed_part_still_heats_the_others_and_sorts_last(tmp_path):
    far = ('(footprint "R" (layer "F.Cu") (at 8 8) (property "Reference" "R1") '
           '(pad "1" smd rect (at 0 0) (size 2 2) (layers "F.Cu") (net "A")))')
    path = board(tmp_path, far, zone("A", "F.Cu", 1, 1, 18, 18))
    alone = T.analyze_thermal(path, {"R1": 0.1})["parts"][0]
    both = T.analyze_thermal(path, {"U1": 1.5, "R1": 0.1})["parts"]
    assert [p["ref"] for p in both] == ["R1", "U1"]
    assert both[0]["t_junction_c"] > alone["t_junction_c"] + 10


# --- which copper counts -----------------------------------------------------


def test_only_copper_of_the_parts_nets_counts(tmp_path):
    own, _ = solve(board(tmp_path, zone("VOUT", "F.Cu", 1, 1, 49, 49)))
    mixed, _ = solve(board(tmp_path, zone("VOUT", "F.Cu", 1, 1, 49, 49),
                           zone("OTHER", "B.Cu", 1, 1, 49, 49)))
    assert own["status"] == "assessed" and 30 < own["theta_ja_k_w"] < 60
    assert mixed["theta_ja_k_w"] == own["theta_ja_k_w"]


def test_copper_near_the_part_beats_as_much_of_it_far_away(tmp_path):
    def theta(*z):
        return solve(board(tmp_path, zone("VOUT", "F.Cu", 18, 18, 33, 33), *z))[0]["theta_ja_k_w"]

    local = theta()
    with_island = theta(zone("VOUT", "F.Cu", 1, 1, 13, 13))
    grown = theta(zone("VOUT", "F.Cu", 16, 15, 35, 35))
    assert grown < local - 5
    assert abs(with_island - local) < 0.4 * (local - grown)


def test_a_filled_pour_is_read_as_filled(tmp_path):
    whole = zone("VOUT", "F.Cu", 1, 1, 49, 49)
    fill = whole[whole.index("(filled_polygon"):-1]
    small = whole.replace(fill, '(filled_polygon (layer "F.Cu") (pts (xy 15 15) (xy 35 15) '
                                "(xy 35 35) (xy 15 35)))")
    full, out = solve(board(tmp_path, whole))
    less, _ = solve(board(tmp_path, small))
    assert less["theta_ja_k_w"] > full["theta_ja_k_w"] + 5
    assert not any("outlines" in w for w in out["warnings"])
    _, unfilled = solve(board(tmp_path, zone("VOUT", "F.Cu", 1, 1, 49, 49, filled=False)))
    assert any("outlines" in w and "F.Cu" in w for w in unfilled["warnings"])


def test_pads_are_copper(tmp_path):
    path = board(tmp_path)
    stack, area, _ = T.extract_stack(path)
    metal = sum(w * h for _n, _x, _y, w, h, _net in PADS)
    assert stack.copper_coverage["F.Cu"] * area == pytest.approx(metal, rel=0.03)
    # a bigger land of its own moves the answer of a part on a small pour
    pour = zone("VOUT", "B.Cu", 1, 1, 49, 49)
    big = [(n, x, y, w * (1.8 if n == "2" else 1), h, net) for n, x, y, w, h, net in PADS]
    assert (solve(board(tmp_path, pour, pads=big))[0]["theta_ja_k_w"]
            < solve(board(tmp_path, pour))[0]["theta_ja_k_w"])


def test_every_aperture_of_a_pad_number_is_the_heat_source(tmp_path):
    """The parser keeps the last aperture of a number; the tab is not the last here."""
    pour = zone("VOUT", "F.Cu", 1, 1, 49, 49)
    a, _ = solve(board(tmp_path, pour))
    b, _ = solve(board(tmp_path, pour, pads=PADS[::-1]))
    assert a["heat_source"] == "exposed_pad" and a["thermal_pad"] == "2"
    assert a["pad_area_mm2"] == pytest.approx(7.6 + 3.0)
    assert b["theta_ja_k_w"] == a["theta_ja_k_w"]


def test_paste_windows_and_via_holes_do_not_grow_the_source(tmp_path):
    pour = zone("VOUT", "F.Cu", 1, 1, 49, 49)
    extra = ('(pad "" smd rect (at 3.15 0) (size 30 30) (layers "F.Paste"))'
             '(pad "" np_thru_hole circle (at 0 8) (size 9 9) (drill 9) (layers "*.Cu"))'
             '(pad "2" thru_hole circle (at 3.15 0) (size 0.6 0.6) (drill 0.3) '
             '(layers "*.Cu") (net "VOUT"))')
    part, _ = solve(board(tmp_path, pour, extra_pads=extra))
    assert part["pad_area_mm2"] == pytest.approx(10.6)


def test_a_part_on_the_back_heats_the_back_layer(tmp_path):
    """The same board seen from the other side gives the same answer."""
    kw = {"top_face_blocked_frac": 0.0}
    front = board(tmp_path, zone("VOUT", "F.Cu", 1, 1, 49, 49))
    want = solve(front, **kw)[0]
    text = front.read_text()
    head, body = text.split('(footprint "SOT-223"')
    front.write_text(head + '(footprint "SOT-223"' + body.replace('"F.Cu"', '"B.Cu"'))
    got = solve(front, **kw)[0]
    assert got["theta_ja_k_w"] == pytest.approx(want["theta_ja_k_w"], rel=1e-6)


def test_a_temperature_past_the_melting_point_of_solder_is_named(tmp_path):
    path = board(tmp_path, zone("GND", "B.Cu", 1, 1, 49, 49))
    part, out = solve(path)
    assert part["status"] == "assessed" and part["t_junction_c"] > T.SOLDER_MELTS_C
    assert any("melting point" in w for w in out["warnings"])


# --- the pieces --------------------------------------------------------------


def test_ring_coverage_is_the_share_of_the_board_at_that_radius(tmp_path):
    parsed = T._pdn._parse_pcb(board(tmp_path, zone("VOUT", "B.Cu", 0, 0, 50, 25)))
    outline = [(0, 0), (50, 0), (50, 50), (0, 50)]
    nets = C.part_nets(parsed, "U1")
    copper = C.CopperMap(parsed, outline)
    # half of every ring, also where the ring leaves the board (r = 30 > 25)
    got = copper.ring_coverage(["B.Cu"], nets, "U1", (25, 25), [5.0, 20.0, 30.0])["B.Cu"]
    assert got == pytest.approx([0.5, 0.5, 0.5], abs=0.02)


def test_the_network_takes_one_coverage_or_one_per_ring():
    def theta(cov, **kw):
        ly = [{"name": n, "t_cu_m": 35e-6, "coverage": cov} for n in ("F.Cu", "B.Cu")]
        return T.solve_radial_network(ly, [1.5e-3], 28e-3, 2e-3, 1.0, 10.0, 10.0,
                                      **kw)["theta_ja_k_w"]

    n = len(T._radial_grid(2e-3, 28e-3)) - 1
    assert theta([0.4] * n) == pytest.approx(theta(0.4), rel=1e-9)
    with pytest.raises(ValueError, match="ring coverages"):
        theta([0.4] * 3)
    # the laminate is nothing beside a plane and most of it on bare board
    assert theta(1.0, k_dielectric_inplane=0.81) == pytest.approx(theta(1.0), rel=0.05)
    assert theta(0.0, k_dielectric_inplane=0.81) < 0.3 * theta(0.0)


def test_bare_laminate_matches_the_flux_tube():
    """With no copper the board is a plain slab, which has a closed-form answer: the
    laminate term of the network is checked against it, not against itself."""
    b, a, h, t = 28e-3, 6e-3, 12.0, 1.6e-3
    exact = T.flux_tube_spreading_resistance(a, b, t, 0.81, h)["r_total_k_w"]
    ly = [{"name": str(i), "t_cu_m": 1e-12, "coverage": 0.0} for i in range(9)]
    got = T.solve_radial_network(ly, [t / 8] * 8, b, a, 1.0, 1e-9, h, k_dielectric=0.81,
                                 k_dielectric_inplane=0.81)["theta_ja_k_w"]
    assert got == pytest.approx(exact, rel=0.02)


def test_near_copper_sees_a_gap():
    """Copper that starts past a bare gap is worth less than the same share of all rings."""
    radii = [2.0 + 0.25 * i for i in range(60)]
    layers = [{"name": "F.Cu", "t_cu_m": 35e-6}]

    def gain(cov):
        return C.near_copper(layers, {"F.Cu": cov}, radii, 2.0, 1.3e-3, 385.0)["spreading_gain"]

    assert gain([0.0] * 60) == 1.0
    assert gain([1.0] * 60) == pytest.approx(1 + 385 * 35e-6 / 1.3e-3, rel=0.01)
    assert gain([0.0 if r < 7 else 1.0 for r in radii]) < C.MIN_SPREADING_GAIN < gain(
        [0.0 if r < 2.4 else 1.0 for r in radii])
    assert not math.isnan(gain([1.0] * 60))
