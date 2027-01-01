"""SR-1917 — a board whose connectors went to the edges is arranged around its
main IC's pin order.

After SR-1899 ``place_board`` made a LEGAL rp2040_min at 64 x 36 mm, but the
interior was a shelf pack: 577 cross-net ratsnest crossings where six agent
placements on the same outline have 50-70 (and 26 open nets routed against
their 1-6). The lever is route-free: rotate the hub, order / flip the
connectors to its pin order, seat the other parts by the pins they attach to.

The crossing count here is the test's OWN (per-net Euclidean MST, ground
excluded — the SR-1883 report's definition), so the headline assertions do not
lean on the module under test.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig, place_board
from kicad_mcp.authoring.pcb.placer_types import CASCADE
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

_RP2040 = Path(__file__).resolve().parent / "fixtures" / "placement_1899" / "rp2040_min.json"
_HDR = "Connector_PinHeader_2.54mm:PinHeader_1x{n:02d}_P2.54mm_Vertical"

# The agents' range on this outline is 50-70 crossings / 840-905 mm (SR-1915);
# the issue's bar is "within 2x". Measured here: 83 / 993 mm.
_CROSSINGS_BAR = 140
_BASELINE_CROSSINGS = 400          # the shelf pack measures 577


def _rp2040(size=None):
    spec = json.loads(_RP2040.read_text())
    if size is not None:
        spec["board"]["size_mm"] = list(size)
    return parse_spec(spec)


def _pads(circuit, placement):
    """``{net: [pad centres]}`` over EVERY pad, ground dropped."""
    net_of = {(str(r), str(p)): n.name for n in circuit.nets for r, p in n.nodes}
    out: dict[str, list] = {}
    for part in circuit.parts:
        x, y = placement.positions[part.ref]
        rot = placement.rotations[part.ref]
        for num, (px, py), _size in geom.catalog_entry(part)["pads"]:
            net = net_of.get((part.ref, str(num)))
            if net and net != "GND":
                dx, dy = geom._rotate2(px, py, rot)
                out.setdefault(net, []).append((x + dx, y + dy))
    return out


def _mst(points):
    pts = sorted(set(points))
    inside, rest, edges = {pts[0]}, set(pts[1:]), []
    while rest:
        u, v = min(((u, v) for u in inside for v in rest),
                   key=lambda uv: math.dist(uv[0], uv[1]))
        edges.append((u, v))
        inside.add(v)
        rest.discard(v)
    return edges


def _proper_cross(a, b, c, d):
    def o(p, q, r):
        v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return (v > 1e-9) - (v < -1e-9)
    return o(a, b, c) * o(a, b, d) < 0 and o(c, d, a) * o(c, d, b) < 0


def _ratsnest(circuit, placement):
    edges = [(u, v, n) for n, pts in sorted(_pads(circuit, placement).items())
             for u, v in _mst(pts)]
    x = sum(1 for i, (a, b, na) in enumerate(edges) for c, d, nb in edges[i + 1:]
            if na != nb and _proper_cross(a, b, c, d))
    return x, sum(math.dist(u, v) for u, v, _n in edges)


def _legal(circuit, placement, outline=None):
    s = placement.score
    assert not s.courtyard_overlaps and not s.off_board_parts and not s.constraint_violations
    if outline is not None:
        by = {p.ref: p for p in circuit.parts}
        for ref, at in placement.positions.items():
            r = geom.courtyard_rect_world(by[ref], at=at, rot_deg=placement.rotations[ref])
            assert r[0] >= -1e-6 and r[1] >= -1e-6, ref
            assert r[2] <= outline[0] + 1e-6 and r[3] <= outline[1] + 1e-6, ref


@pytest.fixture(scope="module")
def placed_6436():
    circuit = _rp2040((64, 36))
    return circuit, place_board(circuit)


# --- the headline -------------------------------------------------------------

def test_rp2040_min_64_by_36_crossings_are_within_twice_the_agents(placed_6436):
    circuit, placement = placed_6436
    crossings, length = _ratsnest(circuit, placement)
    assert crossings <= _CROSSINGS_BAR, (crossings, length)
    assert length <= 1200.0, length                    # the shelf pack: 1627 mm
    _legal(circuit, placement, (64, 36))


def test_the_reported_ratsnest_is_the_independent_count(placed_6436):
    circuit, placement = placed_6436
    crossings, length = _ratsnest(circuit, placement)
    rep = placement.report["pin_order"]["ratsnest"]
    assert rep["crossings"] == crossings
    assert rep["length_mm"] == pytest.approx(length, abs=0.1)


def test_opting_out_restores_the_shelf_pack(placed_6436):
    circuit, _placement = placed_6436
    off = place_board(circuit, config=BoardPlacerConfig(pin_order="off"))
    assert "pin_order" not in off.report
    assert off.report["connector_arrangement"]["edges"] == {
        "J1": "left", "J2": "top", "J3": "bottom", "J4": "top"}
    assert off.rotations["U1"] == 0.0
    assert _ratsnest(circuit, off)[0] > _BASELINE_CROSSINGS


# --- (a) + (b): the hub and the connectors ---------------------------------------

def test_the_hub_is_found_rotated_and_the_skeleton_untangled(placed_6436):
    _circuit, placement = placed_6436
    rep = placement.report["pin_order"]
    assert rep["hub"] == "U1"
    assert placement.rotations["U1"] == rep["hub_rotation_deg"]
    sk = rep["skeleton_crossings"]
    assert sk["before"] >= 40 and sk["after"] <= 10, sk
    assert rep["skeleton_lines"] >= 30


def test_each_header_runs_in_the_hubs_pin_order(placed_6436):
    """J3 carries GPIO0-15 and J4 GPIO16-29 in pin order: seen from the hub,
    the pins of one header must sweep one way round — no two of its lines
    cross."""
    circuit, placement = placed_6436
    by = {p.ref: p for p in circuit.parts}
    xy = {ref: geom.pad_world_positions(by[ref], at=placement.positions[ref],
                                        rot_deg=placement.rotations[ref])
          for ref in ("U1", "J3", "J4")}
    for hdr in ("J3", "J4"):
        lines = []
        for n in circuit.nets:
            nodes = {str(r): str(p) for r, p in n.nodes}
            if n.name.startswith("GPIO") and hdr in nodes and "U1" in nodes:
                lines.append((xy[hdr][nodes[hdr]], xy["U1"][nodes["U1"]]))
        assert len(lines) >= 13
        crossed = sum(1 for i, (a, b) in enumerate(lines) for c, d in lines[i + 1:]
                      if _proper_cross(a, b, c, d))
        assert crossed <= 2, (hdr, crossed)


def test_a_receptacle_is_never_flipped_and_a_header_can_be():
    from kicad_mcp.authoring.pcb import connector_edges as ce
    from kicad_mcp.authoring.pcb import pin_order as po
    circuit = _rp2040()
    by = {p.ref: p for p in circuit.parts}
    clr = geom.COURTYARD_CLEARANCE_MM
    cands = ce._candidates([by["J1"], by["J3"]], clr)
    for edge in ce.EDGES:
        assert po._flip_cand(by["J1"], edge, cands["J1"][edge], clr) is None
        twin = po._flip_cand(by["J3"], edge, cands["J3"][edge], clr)
        assert twin is not None
        assert twin.rot == (cands["J3"][edge].rot + 180.0) % 360.0
        assert (twin.along, twin.depth) == (cands["J3"][edge].along, cands["J3"][edge].depth)


def test_usb_mouth_still_faces_off_the_board(placed_6436):
    circuit, placement = placed_6436
    by = {p.ref: p for p in circuit.parts}
    edge = placement.report["connector_arrangement"]["edges"]["J1"]
    from kicad_mcp.authoring.pcb import connector_edges as ce
    assert ce.pads_outward(by["J1"], edge, placement.rotations["J1"],
                           geom.COURTYARD_CLEARANCE_MM) < 0.0      # pads inboard


# --- (c): satellites ----------------------------------------------------------

def test_satellites_sit_at_the_pins_they_attach_to(placed_6436):
    circuit, placement = placed_6436
    by = {p.ref: p for p in circuit.parts}

    def pad(ref, num):
        return geom.pad_world_positions(by[ref], at=placement.positions[ref],
                                        rot_deg=placement.rotations[ref])[num]

    # every cap on a hub rail is near a hub pin of that rail
    rails = {n.name: [str(p) for r, p in n.nodes if r == "U1"]
             for n in circuit.nets if n.name in ("+3V3", "+1V1")}
    far = {}
    for n in circuit.nets:
        if n.name not in rails:
            continue
        for ref, num in n.nodes:
            if ref.startswith("C") and ref not in ("C3", "C4"):
                d = min(math.dist(pad(ref, str(num)), pad("U1", hp)) for hp in rails[n.name])
                if d > 8.0:
                    far[ref] = round(d, 2)
    assert not far, far
    # the crystal at its pins, the flash at its bus, the USB series pair between
    assert math.dist(pad("Y1", "1"), pad("U1", "20")) <= 8.0
    assert math.dist(pad("U2", "6"), pad("U1", "52")) <= 14.0
    assert math.dist(pad("R4", "1"), pad("U1", "47")) <= 16.0


# --- the trigger --------------------------------------------------------------

def _board(parts, nets, size=None):
    board = {"layers": 2}
    if size is not None:
        board["size_mm"] = list(size)
    return parse_spec({"board": board, "parts": parts, "nets": nets})


def _same(a, b):
    return (a.positions == b.positions and a.rotations == b.rotations
            and a.outline_bbox == b.outline_bbox and repr(a.score) == repr(b.score))


def test_a_board_that_keeps_its_connector_column_is_untouched():
    """An MCU and two small headers: the column fits, SR-1899 does not take over,
    and neither does this — identical with the lever on and off."""
    parts = [{"ref": "U1", "value": "RP2040",
              "footprint": "Package_DFN_QFN:QFN-56-1EP_7x7mm_P0.4mm_EP3.2x3.2mm"}]
    parts += [{"ref": f"J{i}", "value": "H", "footprint": _HDR.format(n=4),
               "role": "connector"} for i in (1, 2)]
    nets = [{"name": f"S{i}{k}", "nodes": [["U1", str(2 + 4 * (i - 1) + k)], [f"J{i}", str(k + 1)]]}
            for i in (1, 2) for k in range(4)]
    for size in (None, (40, 40)):
        circuit = _board(parts, nets, size=size)
        on = place_board(circuit, config=BoardPlacerConfig(pin_order="always"))
        assert "connector_arrangement" not in on.report and "pin_order" not in on.report
        assert _same(on, place_board(circuit, config=BoardPlacerConfig(pin_order="off")))


def test_edge_connectors_without_a_hub_are_untouched():
    """Two long headers bridged by resistors: SR-1899 moves them to the edges,
    but nothing on the board has pins to order them by."""
    parts = [{"ref": f"J{i}", "value": "H", "footprint": _HDR.format(n=20),
              "role": "connector"} for i in (1, 2)]
    parts += [{"ref": f"R{k}", "value": "1k", "footprint": "0603"} for k in range(1, 9)]
    nets = [{"name": f"A{k}", "nodes": [["J1", str(k)], [f"R{k}", "1"]]} for k in range(1, 9)]
    nets += [{"name": f"B{k}", "nodes": [["J2", str(k)], [f"R{k}", "2"]]} for k in range(1, 9)]
    circuit = _board(parts, nets)
    on = place_board(circuit, config=BoardPlacerConfig(pin_order="always"))
    assert "connector_arrangement" in on.report and "pin_order" not in on.report
    assert _same(on, place_board(circuit, config=BoardPlacerConfig(pin_order="off")))


def test_a_reversed_header_is_flipped_to_match_the_hub():
    """One header wired to a hub side in REVERSE pin order, one in order: the
    skeleton of the as-authored arrangement is a fan of crossings, and the
    chosen one has none."""
    parts = [{"ref": "U1", "value": "MCU",
              "footprint": "Package_DFN_QFN:QFN-56-1EP_7x7mm_P0.4mm_EP3.2x3.2mm"},
             {"ref": "J1", "value": "A", "footprint": _HDR.format(n=20), "role": "connector"},
             {"ref": "J2", "value": "B", "footprint": _HDR.format(n=20), "role": "connector"}]
    nets = [{"name": f"A{k}", "nodes": [["U1", str(k)], ["J1", str(k)]]} for k in range(1, 13)]
    nets += [{"name": f"B{k}", "nodes": [["U1", str(28 + k)], ["J2", str(13 - k)]]}
             for k in range(1, 13)]
    placement = place_board(_board(parts, nets, size=(60, 30)))
    rep = placement.report["pin_order"]
    assert rep["hub"] == "U1" and rep["skeleton_crossings"]["after"] == 0, rep
    assert rep["skeleton_crossings"]["before"] > 20
    assert not placement.score.courtyard_overlaps and not placement.score.off_board_parts


# --- the count itself ------------------------------------------------------------

def test_ratsnest_counts_a_cross_and_ignores_ground():
    from kicad_mcp.authoring.pcb.pin_order import ratsnest
    parts = [{"ref": f"R{k}", "value": "1k", "footprint": "0603"} for k in range(1, 5)]
    nets = [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]},
            {"name": "B", "nodes": [["R3", "1"], ["R4", "1"]]},
            {"name": "GND", "nodes": [["R1", "2"], ["R2", "2"], ["R3", "2"], ["R4", "2"]]}]
    circuit = _board(parts, nets)
    rot = dict.fromkeys(("R1", "R2", "R3", "R4"), 0.0)
    crossed = {"R1": (0.0, 0.0), "R2": (10.0, 10.0), "R3": (10.0, 0.0), "R4": (0.0, 10.0)}
    apart = {"R1": (0.0, 0.0), "R2": (10.0, 0.0), "R3": (0.0, 10.0), "R4": (10.0, 10.0)}
    assert ratsnest(circuit.parts, crossed, rot, circuit.nets)["crossings"] == 1
    got = ratsnest(circuit.parts, apart, rot, circuit.nets)
    assert got == {"crossings": 0, "length_mm": 20.0}


# --- the free outline and the build seam -------------------------------------------

def test_a_free_outline_is_left_alone_by_default():
    """Measured: on its own outline the arranged board is smaller and routes
    WORSE (2 open → 9), so the default only acts on a requested outline."""
    circuit = _rp2040()
    default = place_board(circuit)
    assert "connector_arrangement" in default.report and "pin_order" not in default.report
    assert _same(default, place_board(circuit, config=BoardPlacerConfig(pin_order="off")))


def test_an_unknown_mode_is_refused():
    with pytest.raises(ValueError, match="pin_order"):
        place_board(_rp2040((64, 36)), config=BoardPlacerConfig(pin_order="yes"))


def test_rp2040_min_free_outline_can_be_arranged_on_request():
    circuit = _rp2040()
    placement = place_board(circuit, config=BoardPlacerConfig(pin_order="always"))
    crossings, _length = _ratsnest(circuit, placement)
    assert placement.report["pin_order"]["hub"] == "U1"
    assert crossings <= 200, crossings                 # the shelf pack: 416
    _legal(circuit, placement)
    x0, y0, x1, y1 = placement.outline_bbox
    assert (x1 - x0) * (y1 - y0) <= 57.5 * 58.3 + 1.0  # no larger than before


def test_the_placement_checks_of_1892_no_longer_flag_the_tools_board(tmp_path):
    """SR-1892's ``check_placement`` warns on a grossly tangled ratsnest and its
    channel report counts the crossings between an IC and each header. Both
    were calibrated on this very board, shelf-packed (586 crossings, J3 alone
    66). The default build must now pass both."""
    from kicad_mcp.authoring.pcb.placement_channels import report_placement_channels
    from kicad_mcp.authoring.pcb.placement_check import check_placement
    spec = json.loads(_RP2040.read_text())
    spec["board"]["size_mm"] = [64, 36]
    build_project(spec, tmp_path, project_name="rp", schematic=False,
                  place_board=True, place_intent=False, generate_pours=True)
    pcb = tmp_path / "rp.kicad_pcb"
    res = check_placement(pcb, spec=spec, run_drc=False)
    assert res["errors"] == 0 and res["ratsnest"]["warning"] is False, res["ratsnest"]
    rows = {r["with"]: r for r in report_placement_channels(pcb)["pin_order"] if r["ic"] == "U1"}
    # J4 also carries RUN, which is not in GPIO order on the hub: 5 measured
    assert rows["J3"]["crossings"] == 0 and rows["J4"]["crossings"] <= 8, rows


def test_build_project_reports_the_arrangement_and_is_drc_clean(tmp_path):
    import shutil
    import subprocess
    spec = json.loads(_RP2040.read_text())
    spec["board"]["size_mm"] = [64, 36]
    res = build_project(spec, tmp_path, project_name="rp", schematic=False,
                        place_board=True, placer=CASCADE, generate_pours=True)
    assert res["ok"] is True and res["outline_ok"] is True
    assert res["placement"]["pin_order"]["hub"] == "U1"
    assert res["placement"]["pin_order"]["ratsnest"]["crossings"] <= _CROSSINGS_BAR
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not installed")
    rep = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-error",
                    "-o", str(rep), str(tmp_path / "rp.kicad_pcb")],
                   capture_output=True, text=True, timeout=300, check=False)
    assert json.loads(rep.read_text())["violations"] == []
