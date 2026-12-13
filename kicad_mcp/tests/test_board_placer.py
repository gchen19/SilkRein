"""Phase 14b: board (PCB) floorplan engine.

Validates the deterministic placement cascade against toy fixtures (the same
small-hand-built-spec discipline the schematic side uses):
  * connectors anchored to a board edge
  * decoupling caps snapped adjacent to their IC power pad
  * subsystems clustered + ordered by signal flow
  * zero courtyard overlaps + all parts on-board
  * the coordinate seam: pcb pose overrides schematic coords, default off is
    byte-identical
  * a placed board passes kicad-cli pcb drc
"""
from __future__ import annotations

import statistics
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import (
    BoardPlacerConfig, place_board,
)
from kicad_mcp.authoring.pcb.board_score import score_board
from kicad_mcp.analysis.layout_rules import SwitcherKeepout
from kicad_mcp.cli import KiCadCli


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


def _spec(parts, nets):
    return parse_spec({"parts": parts, "nets": nets})


# --- coordinate seam / canary ----------------------------------------------

def test_default_off_is_byte_identical(tmp_path: Path):
    spec = _spec(
        [{"ref": "R1", "value": "1k", "footprint": "0603", "at_mm": [100, 50]}],
        [{"name": "N", "nodes": [["R1", "1"]]}],
    )
    a, b = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    build_pcb(spec, a)                       # default place_board=False
    build_pcb(spec, b, place_board=False)
    assert a.read_bytes() == b.read_bytes()
    assert "(at 100.0000 50.0000)" in a.read_text()


def test_pcb_pose_overrides_schematic_coords(tmp_path: Path):
    import dataclasses
    spec = _spec(
        [{"ref": "R1", "value": "1k", "footprint": "0603", "at_mm": [100, 50]}],
        [{"name": "N", "nodes": [["R1", "1"]]}],
    )
    spec.parts[0] = dataclasses.replace(
        spec.parts[0], pcb_at_mm=(20.0, 30.0), pcb_rotation_deg=90.0)
    out = tmp_path / "p.kicad_pcb"
    build_pcb(spec, out)
    assert "(at 20.0000 30.0000 90)" in out.read_text()


# --- cascade invariants ----------------------------------------------------

def _full_fixture():
    return _spec(
        [
            {"ref": "J1", "value": "USB", "footprint": "0805", "role": "connector"},
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "subsystem": "mcu"},
            {"ref": "C1", "value": "100nF", "footprint": "0402",
             "subsystem": "mcu", "decouples": "U1.8"},
            {"ref": "U2", "value": "OUT", "footprint": "SOIC-8", "subsystem": "out"},
            {"ref": "R1", "value": "1k", "footprint": "0603", "subsystem": "out"},
        ],
        [
            {"name": "D", "nodes": [["J1", "1"], ["U1", "1"]]},
            {"name": "SIG", "direction": "out", "driver": "U1/4",
             "nodes": [["U1", "4"], ["U2", "1"]]},
            {"name": "VCC", "nodes": [["U1", "8"], ["C1", "1"]]},
            {"name": "O", "nodes": [["U2", "5"], ["R1", "1"]]},
        ],
    )


def test_no_courtyard_overlaps_or_off_board():
    pl = place_board(_full_fixture())
    assert len(pl.score.courtyard_overlaps) == 0
    assert len(pl.score.off_board_parts) == 0


def test_connector_on_edge():
    spec = _full_fixture()
    pl = place_board(spec)
    j1 = next(p for p in spec.parts if p.ref == "J1")
    x0, y0, x1, y1 = geom.courtyard_rect_world(j1, at=pl.positions["J1"])
    ox0, oy0, ox1, oy1 = pl.outline_bbox
    near = min(abs(x0 - ox0), abs(x1 - ox1), abs(y0 - oy0), abs(y1 - oy1))
    assert near <= 1.0, f"J1 not on a board edge (nearest {near:.2f} mm)"
    assert len(pl.score.keepout_violations) == 0


def test_decoupler_snapped_near_ic_pin():
    spec = _full_fixture()
    pl = place_board(spec)
    u1 = next(p for p in spec.parts if p.ref == "U1")
    c1 = next(p for p in spec.parts if p.ref == "C1")
    pad8 = geom.pad_world_positions(u1, at=pl.positions["U1"])["8"]
    c1_pads = geom.pad_world_positions(c1, at=pl.positions["C1"])
    d = min(((px - pad8[0]) ** 2 + (py - pad8[1]) ** 2) ** 0.5
            for px, py in c1_pads.values())
    assert d <= 4.0, f"C1 near pad is {d:.2f} mm from U1.8 — not adjacent"
    assert "C1" in pl.report["decouplers_snapped"]


# --- Phase 15 slice 4: routability-refine comfort gate ----------------------

def _routability_fixture():
    """A comfortable multi-IC board with cross-cluster nets — the cascade leaves
    every pad ≥2 mm from a foreign pad (escape_deficit 0), but the wirelength
    refine can still compact it (the 14c length lever).

    SR-2657: R1/R2 are 0805, not 0603. Once the SOIC-8 courtyard grew to cover its
    4.9 mm body, the 0603 variant seeded with R1-U1 as the board's tightest
    cross-net pair (3.66 mm), and the refine's seed-relative gap floor then
    refused every compacting move (0 accepted) — the fixture stopped being a
    board the length lever can compact. One resistor size up compacts again."""
    return parse_spec({
        "parts": [
            {"ref": "J1", "value": "PWR", "footprint": "0805", "role": "connector"},
            {"ref": "U1", "value": "U1", "footprint": "SOIC-8", "subsystem": "a"},
            {"ref": "C1", "value": "100n", "footprint": "0402", "subsystem": "a", "decouples": "U1.8"},
            {"ref": "R1", "value": "1k", "footprint": "0805", "subsystem": "a"},
            {"ref": "U2", "value": "U2", "footprint": "SOIC-8", "subsystem": "b"},
            {"ref": "C2", "value": "100n", "footprint": "0402", "subsystem": "b", "decouples": "U2.8"},
            {"ref": "R2", "value": "1k", "footprint": "0805", "subsystem": "b"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["J1", "1"], ["U1", "1"], ["U2", "1"]]},
            {"name": "GND", "nodes": [["J1", "2"], ["U1", "5"], ["C1", "2"], ["U2", "5"], ["C2", "2"]]},
            {"name": "VDD1", "nodes": [["U1", "8"], ["C1", "1"]]},
            {"name": "VDD2", "nodes": [["U2", "8"], ["C2", "1"]]},
            {"name": "SIG", "direction": "out", "driver": "U1/3", "nodes": [["U1", "3"], ["U2", "2"]]},
            {"name": "O1", "nodes": [["U1", "4"], ["R1", "1"]]},
            {"name": "O2", "nodes": [["U2", "4"], ["R2", "1"]]},
        ],
        "board": {"layers": 2, "fab_profile": "generic_2layer"},
    })


def test_routability_refine_comfort_gate_skips_length_compaction():
    """Slice-4 P1: on a comfortable board (escape_deficit 0) the routability
    objective has no routability work to do, so its only effect would be
    wirelength compaction — which erodes the cascade's routing-channel structure
    and on the large comfortable 47-part mcu subset broke an otherwise-clean
    route (routed dirty 0→108). Slice 4 showed the damage is *structural*: an
    escape_deficit(4 mm) channel guard that passed the corpus ρ gate still routed
    that board dirty 108, so no route-free pad proxy distinguishes a safe move
    from a channel-eroding one. The validated fix is to not compact a comfortable
    board at all: the comfort gate forces the demoted length weight to 0 there, so
    the routability refine makes no moves and leaves the clean cascade untouched —
    while the hpwl objective (an explicit length request) still compacts."""
    from kicad_mcp.authoring.pcb import routability as rb
    from kicad_mcp.authoring.pcb.board_score import board_hpwl
    spec = _routability_fixture()

    cascade = place_board(spec, config=BoardPlacerConfig())
    ed = rb.escape_deficit(spec.parts, cascade.positions, cascade.rotations,
                           spec.nets, target_mm=2.0)
    assert ed == 0.0, "fixture precondition: the cascade must be comfortable"

    def hpwl(pl):
        return board_hpwl(spec.parts, pl.positions, pl.rotations, spec.nets)

    hpwl_ref = place_board(spec, config=BoardPlacerConfig(
        refine=True, refine_objective="hpwl"))
    rout_ref = place_board(spec, config=BoardPlacerConfig(
        refine=True, refine_objective="routability"))

    # The hpwl objective compacts a comfortable board (the length lever works)...
    assert hpwl(hpwl_ref) < hpwl(cascade)
    # ...the routability objective does NOT — comfort gate ⇒ no length moves.
    assert hpwl(rout_ref) == hpwl(cascade)
    assert rout_ref.positions == cascade.positions
    assert rout_ref.report["refine"]["accepted_moves"] == 0


def test_signal_flow_orders_clusters_left_to_right():
    spec = _full_fixture()
    pl = place_board(spec)
    mcu_cx = statistics.mean(pl.positions[r][0] for r in ("U1", "C1"))
    out_cx = statistics.mean(pl.positions[r][0] for r in ("U2", "R1"))
    assert mcu_cx < out_cx
    assert pl.report["cluster_order"].index("mcu") < pl.report["cluster_order"].index("out")


# --- page centering (placer floorplan sits in the middle of the sheet) ------

def _outline_center(res: dict) -> tuple[float, float]:
    b = res["outline_bbox_mm"]
    return ((b["min_x"] + b["max_x"]) / 2, (b["min_y"] + b["max_y"]) / 2)


def test_place_board_centers_on_page(tmp_path: Path):
    """A placed board is centred on the A4 sheet (297x210 -> centre 148.5,105),
    not jammed against the top-left origin."""
    res = build_pcb(_full_fixture(), tmp_path / "c.kicad_pcb", place_board=True)
    cx, cy = _outline_center(res)
    assert abs(cx - 148.5) <= 1.0 and abs(cy - 105.0) <= 1.0, (cx, cy)


def test_center_on_page_off_keeps_origin(tmp_path: Path):
    """center_on_page=False reproduces the historical top-left placement."""
    res = build_pcb(_full_fixture(), tmp_path / "o.kicad_pcb",
                    place_board=True, center_on_page=False)
    cx, cy = _outline_center(res)
    assert cx < 100 and cy < 100  # near the origin, not page centre


def test_centering_is_rigid_translation(tmp_path: Path):
    """Centring only translates — the outline size (hence all relative geometry)
    is identical with it on vs off."""
    on = build_pcb(_full_fixture(), tmp_path / "on.kicad_pcb", place_board=True)
    off = build_pcb(_full_fixture(), tmp_path / "off.kicad_pcb",
                    place_board=True, center_on_page=False)
    def wh(r):
        b = r["outline_bbox_mm"]
        return (round(b["max_x"] - b["min_x"], 4), round(b["max_y"] - b["min_y"], 4))
    assert wh(on) == wh(off)


def test_centering_is_deterministic(tmp_path: Path):
    a = tmp_path / "a.kicad_pcb"
    b = tmp_path / "b.kicad_pcb"
    build_pcb(_full_fixture(), a, place_board=True)
    build_pcb(_full_fixture(), b, place_board=True)
    assert a.read_bytes() == b.read_bytes()


def test_explicit_outline_not_centered(tmp_path: Path):
    """An explicit board size_mm pins absolute coordinates — placement is not
    re-centred (the user positioned the board deliberately)."""
    spec = parse_spec({
        "parts": [
            {"ref": "J1", "value": "USB", "footprint": "0805", "role": "connector"},
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "subsystem": "mcu"},
        ],
        "nets": [{"name": "D", "nodes": [["J1", "1"], ["U1", "1"]]}],
        "board": {"layers": 2, "size_mm": [40, 30], "origin_mm": [5, 5]},
    })
    res = build_pcb(spec, tmp_path / "e.kicad_pcb", place_board=True)
    b = res["outline_bbox_mm"]
    assert (b["min_x"], b["min_y"], b["max_x"], b["max_y"]) == (5, 5, 45, 35)


def test_deterministic():
    a = place_board(_full_fixture())
    b = place_board(_full_fixture())
    assert a.positions == b.positions
    assert a.outline_bbox == b.outline_bbox


def test_many_clusters_wrap_to_bounded_aspect():
    """Render-revealed: many subsystems must wrap onto multiple rows instead of
    a single long strip, so the board stays a sane shape (and routable)."""
    subs = ["pwr", "mcu", "rf", "sens", "io", "clk", "led", "usb"]
    parts = []
    for i, s in enumerate(subs):
        parts += [
            {"ref": f"U{i}", "value": s, "footprint": "SOIC-8", "subsystem": s},
            {"ref": f"C{i}", "value": "100n", "footprint": "0402",
             "subsystem": s, "decouples": f"U{i}.8"},
            {"ref": f"R{i}", "value": "1k", "footprint": "0603", "subsystem": s},
        ]
    pl = place_board(_spec(parts, []))
    x0, y0, x1, y1 = pl.outline_bbox
    aspect = (x1 - x0) / (y1 - y0)
    assert aspect < 3.0, f"8-cluster board aspect {aspect:.2f} — too strip-like"
    assert len(pl.score.courtyard_overlaps) == 0
    assert len(pl.score.off_board_parts) == 0


# --- switcher keepout ------------------------------------------------------

def _switcher_fixture():
    return _spec(
        [
            {"ref": "U2", "value": "buck", "footprint": "SOIC-8", "subsystem": "reg"},
            {"ref": "L1", "value": "4u7", "footprint": "1206", "subsystem": "reg"},
            {"ref": "C2", "value": "10u", "footprint": "0805", "subsystem": "reg"},
            {"ref": "R5", "value": "FBa", "footprint": "0402", "subsystem": "sense"},
            {"ref": "R6", "value": "FBb", "footprint": "0402", "subsystem": "sense"},
        ],
        [
            {"name": "SW", "nodes": [["U2", "1"], ["L1", "1"]]},
            {"name": "FB", "nodes": [["U2", "4"], ["R5", "1"], ["R6", "2"]]},
        ],
    )


_KEEPOUT = SwitcherKeepout(
    ref="U2", value="buck", kind="buck", switch_nets=["SW"], inductors=["L1"],
    loop_components=["U2", "L1", "C2"], keepout_radius_mm=6.0,
    sensitive_nets=["FB"],
)


def test_switcher_loop_clusters_tight_sensitive_outside():
    spec = _switcher_fixture()
    pl = place_board(spec, switcher_keepouts=[_KEEPOUT])
    # The switching loop stays clustered; the FB divider is in another cluster
    # and the scorer finds no sensitive part inside the quiet zone.
    assert len(pl.score.keepout_violations) == 0
    cx = statistics.mean(pl.positions[r][0] for r in ("U2", "L1", "C2"))
    cy = statistics.mean(pl.positions[r][1] for r in ("U2", "L1", "C2"))
    loop_max = max(((pl.positions[r][0] - cx) ** 2 + (pl.positions[r][1] - cy) ** 2) ** 0.5
                   for r in ("U2", "L1", "C2"))
    sense_min = min(((pl.positions[r][0] - cx) ** 2 + (pl.positions[r][1] - cy) ** 2) ** 0.5
                    for r in ("R5", "R6"))
    assert sense_min > loop_max, "FB divider not separated from the switch loop"


def test_scorer_flags_sensitive_inside_keepout():
    """Direct scorer check: a sensitive part forced into the quiet zone fires."""
    spec = _switcher_fixture()
    # Force R5 to sit on top of the loop centroid.
    positions = {"U2": (50, 50), "L1": (53, 50), "C2": (50, 53),
                 "R5": (51, 51), "R6": (90, 90)}
    rotations = {p.ref: 0.0 for p in spec.parts}
    sc = score_board(spec.parts, positions, rotations, (0, 0, 100, 100),
                     switcher_keepouts=[_KEEPOUT], nets=spec.nets)
    kinds = {v.kind for v in sc.keepout_violations}
    assert "sensitive_in_keepout" in kinds


# --- footprint geometry ----------------------------------------------------

@pytest.mark.parametrize("fp", ["0402", "0603", "SOIC-8", "QFN-32"])
def test_courtyard_half_extents_positive(fp):
    part = parse_spec({"parts": [{"ref": "X1", "value": "v", "footprint": fp}],
                       "nets": []}).parts[0]
    hw, hh = geom.courtyard_half_extents(part)
    assert hw > 0 and hh > 0


def test_courtyard_rotation_swaps_axes():
    part = parse_spec({"parts": [{"ref": "C1", "value": "1u", "footprint": "1206"}],
                       "nets": []}).parts[0]
    hw0, hh0 = geom.courtyard_half_extents(part)
    x0, y0, x1, y1 = geom.courtyard_rect_world(part, at=(0, 0), rot_deg=90)
    # At 90° the AABB width ≈ the un-rotated height and vice-versa.
    assert (x1 - x0) / 2 == pytest.approx(hh0, abs=1e-6)
    assert (y1 - y0) / 2 == pytest.approx(hw0, abs=1e-6)


# --- DRC round-trip --------------------------------------------------------

def test_placed_board_is_drc_clean(cli: KiCadCli, tmp_path: Path):
    spec = _full_fixture()
    placed = place_board(spec).apply_to(spec)
    out = tmp_path / "placed.kicad_pcb"
    build_pcb(placed, out)
    res = cli.drc(out, report_path=tmp_path / "drc.json", schematic_parity=False)
    assert res.returncode == 0, res.stderr
    types = {v["type"] for v in (res.report.get("violations", []) or [])}
    for bad in ("courtyards_overlap", "invalid_outline", "malformed_courtyard"):
        assert bad not in types, f"{bad} present: {sorted(types)}"
