"""Issue SR-2363 — the chip-antenna surrogate's counterpoise-coupling knobs:
``feed_width_mm`` (the line re-solved per slot, capped at the pad),
``ground_side_gap_mm`` (the EVB's lateral plane edge re-cut) and
``ground_under_block`` (the bottom corner under the chip filled). Pure
geometry and plumbing; no solver.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from kicad_mcp.openems.chip_antenna import (
    SURROGATE_KNOBS,
    _stitch_walls,
    calibrate_chip_surrogate,
    evb_geometry,
    resolve_entry,
    surrogate_layout,
)
from kicad_mcp.openems.chip_surrogate_coupling import (
    COUPLING_KNOBS,
    FEED_WIDTH_RULE,
    apply_coupling_geometry,
    coupling_knobs,
    coupling_record,
    feed_width_for_slot,
)

MPN = "2450AT18A0100001E"
RECORD = {"stub_len_mm": 3.2, "limb_mm": 1.6, "limb2_mm": 1.6, "eps_r_block": 33.846,
          "gcpw_gap_mm": 1.0}
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_knobs_are_registered_and_validated():
    assert set(COUPLING_KNOBS) <= set(SURROGATE_KNOBS)
    assert coupling_knobs({}) == (None, None, False)
    assert coupling_knobs({"feed_width_mm": 1.6, "ground_side_gap_mm": 1.5,
                           "ground_under_block": 1}) == (1.6, 1.5, True)
    assert coupling_knobs({"ground_under_block": 0.0}) == (None, None, False)
    for bad in ({"feed_width_mm": 0.1}, {"ground_side_gap_mm": 0.0},
                {"ground_under_block": 2}, {"ground_under_block": 0.5}):
        with pytest.raises(ValueError):
            coupling_knobs(bad)


def test_the_default_is_the_recorded_rig_byte_for_byte():
    g = evb_geometry(MPN)
    assert apply_coupling_geometry(g, RECORD, block_half_w=0.8) is g
    lay = surrogate_layout(MPN, g, RECORD)
    same = surrogate_layout(MPN, g, {**RECORD, "feed_width_mm": None, "ground_side_gap_mm": None,
                                     "ground_under_block": 0})
    assert lay == same
    # The rig rule is the frozen closed form the records were fitted on
    # (SR-3331, ``chip_feed_rule``): the WIDTH did not move with the line model.
    assert lay["feed_width_mm"] == pytest.approx(1.0741, abs=1e-4)
    assert lay["feed_width_from"] == FEED_WIDTH_RULE
    # The SR-2270 §4.5 caveat as a number: the 0.3 mm-slot line at the 1.0 mm
    # slot, on the 2-D solve since SR-3331 (the closed form said 63.1).
    assert lay["feed_z0_model_ohm"] == pytest.approx(63.75, abs=0.2)
    assert lay["ground_side_gap_mm"] is None and lay["ground_under_block"] == 0
    assert coupling_record(lay) == {"feed_width_mm": None, "ground_side_gap_mm": None,
                                    "ground_under_block": 0}
    # A pre-SR-2363 layout (none of the keys) reads back as the rig.
    assert coupling_record({"feed_width_mm": 1.0741}) == coupling_record(lay)


def test_the_feed_width_knob_sizes_trace_channel_and_port_and_stops_at_the_pad():
    g = evb_geometry(MPN)
    e = resolve_entry(MPN)
    lay = surrogate_layout(MPN, g, {**RECORD, "feed_width_mm": 1.6})
    assert lay["feed_width_mm"] == 1.6 and lay["feed_width_from"] == "knob"
    assert lay["trace"][2] - lay["trace"][0] == pytest.approx(1.6)
    assert lay["channel"][2] - lay["channel"][0] == pytest.approx(1.6 + 2.0)
    # The trace's edges ARE the pad's / block's edges: no sliver line.
    assert lay["trace"][0] == pytest.approx(lay["block"][0])
    assert lay["trace"][2] == pytest.approx(lay["block"][2])
    assert lay["feed_z0_model_ohm"] == pytest.approx(52.1, abs=0.2)   # 51.7 before SR-3331
    assert coupling_record(lay)["feed_width_mm"] == 1.6
    with pytest.raises(ValueError, match="package width"):
        surrogate_layout(MPN, g, {**RECORD, "feed_width_mm": e.package_mm.width + 0.1})


def test_the_per_slot_width_is_wider_than_the_pad_from_one_millimetre_and_is_capped():
    """``solved_mm`` and the Z0 columns are the 2-D solve's since SR-3331 (the
    closed form said 1.074 / 1.70 / 1.81 / 1.87 mm and 51.7 / 53.6 / 54.7 ohm);
    ``rule_width_mm`` is the frozen rig rule, which reads 51.8 ohm, not 50, at
    its own slot (SR-3344)."""
    g = evb_geometry(MPN)
    rows = {gap: feed_width_for_slot(MPN, g, gap) for gap in (0.3, 1.0, 1.5, 2.0)}
    assert rows[0.3]["solved_mm"] == pytest.approx(1.170, abs=5e-3) and not rows[0.3]["capped"]
    assert rows[0.3]["z0_rule_width_ohm"] == pytest.approx(51.8, abs=0.2)
    for gap, solved, z0 in ((1.0, 1.727, 52.1), (1.5, 1.812, 53.6), (2.0, 1.846, 54.2)):
        r = rows[gap]
        assert r["solved_mm"] == pytest.approx(solved, abs=0.01) and r["capped"]
        assert r["width_mm"] == 1.6 and r["z0_model_ohm"] == pytest.approx(z0, abs=0.2)
        assert r["z0_rule_width_ohm"] > 60.0          # the record's line at that slot
    assert rows[1.0]["rule_width_mm"] == pytest.approx(1.0741, abs=1e-3)


def test_the_side_gap_recuts_the_notch_on_both_layers_and_the_port_stays():
    g = evb_geometry(MPN)
    rec = surrogate_layout(MPN, g, RECORD)
    for gap in (1.5, 6.0):
        lay = surrogate_layout(MPN, g, {**RECORD, "ground_side_gap_mm": gap})
        x_n = lay["block"][0] - gap
        assert lay["notch_edge_x_mm"] == pytest.approx(x_n)
        assert lay["ground_side_gap_mm"] == gap
        assert lay["ground_bottom"][0][2] == pytest.approx(x_n)
        assert lay["ground_bottom"][1][0] == pytest.approx(x_n)
        assert min(r[0] for r in lay["ground_top"] if r[0] > 1.0) == pytest.approx(x_n)
        assert lay["port_at"] == rec["port_at"] and lay["channel"] == rec["channel"]
        assert lay["feed_unreferenced_mm"] == rec["feed_unreferenced_mm"]
        assert coupling_record(lay)["ground_side_gap_mm"] == gap
        cut = apply_coupling_geometry(g, {**RECORD, "ground_side_gap_mm": gap}, block_half_w=0.8)
        walls = _stitch_walls(cut["ground_top"], lay["ground_bottom"], lay["channel"], "y")
        # The via wall follows the re-cut edge.
        assert any(w[0] == w[2] == pytest.approx(x_n) for w in walls)
    # The EVB's own notch edge is the recorded rig's plane length (3.7 mm from the block).
    assert rec["block"][0] - g["plane_len_mm"] == pytest.approx(3.7)
    with pytest.raises(ValueError, match="no plane left"):
        surrogate_layout(MPN, g, {**RECORD, "ground_side_gap_mm": 43.0})


def test_ground_under_block_fills_the_bottom_corner_only():
    g = evb_geometry(MPN)
    rec = surrogate_layout(MPN, g, RECORD)
    lay = surrogate_layout(MPN, g, {**RECORD, "ground_under_block": 1})
    assert lay["ground_top"] == rec["ground_top"]
    assert lay["ground_bottom"][:2] == rec["ground_bottom"]
    under = lay["ground_bottom"][2]
    b = lay["block"]
    assert under[0] <= b[0] and under[2] >= b[2] and under[1] <= b[1] and under[3] >= b[3]
    assert under == [g["plane_len_mm"], 0.0, g["board"][2], g["clearance"][3]]
    assert lay["port_at"] == rec["port_at"]           # the feed still enters the plane at 6.5
    assert lay["ground_under_block"] == 1 and coupling_record(lay)["ground_under_block"] == 1
    geo = apply_coupling_geometry(g, {**RECORD, "ground_under_block": 1}, block_half_w=0.8)
    walls = _stitch_walls(geo["ground_top"], lay["ground_bottom"], lay["channel"], "y")
    # The notch's top edge (y = 6.5) now lies over bottom ground: a via wall along it.
    assert any(w[1] == w[3] == pytest.approx(6.5) for w in walls)
    assert "ground under block" in geo["label"]


def test_the_plane_knobs_are_evb_only_and_idempotent():
    g = evb_geometry(MPN)
    pcb = {**g, "source": "pcb"}
    with pytest.raises(ValueError, match="EVB"):
        apply_coupling_geometry(pcb, {"ground_under_block": 1}, block_half_w=0.8)
    once = apply_coupling_geometry(g, {"ground_side_gap_mm": 1.5}, block_half_w=0.8)
    assert apply_coupling_geometry(once, {"ground_side_gap_mm": 1.5}, block_half_w=0.8) is once
    with pytest.raises(ValueError, match="already cut"):
        apply_coupling_geometry(once, {"ground_side_gap_mm": 6.0}, block_half_w=0.8)
    assert g["ground_top"][0][2] == g["plane_len_mm"]      # the input was not mutated


def test_the_calibration_holds_the_coupling_knobs_through_every_solve():
    seen = []

    def fake(entry, geo, params, **kw):
        seen.append(dict(params))
        return {"ok": False, "error": "no solver in this test"}

    knobs = {"gcpw_gap_mm": 1.5, "feed_width_mm": 1.6, "ground_side_gap_mm": 1.5,
             "ground_under_block": 1}
    r = calibrate_chip_surrogate(MPN, simulate=fake, max_solves=1, eps_r_start=33.846,
                                 knobs=knobs)
    assert r["ok"] is False
    (p,) = seen
    assert {k: p[k] for k in knobs} == knobs and p["limb2_mm"] == 1.6
    with pytest.raises(ValueError, match="unknown surrogate knob"):
        calibrate_chip_surrogate(MPN, simulate=fake, max_solves=1, knobs={"notch_mm": 1})


def test_the_cache_key_tells_the_coupling_points_apart():
    cal = _load("chip_antenna_2251_match_calibrate")
    base = {"eps_r_block": 33.846, "stub_len_mm": 3.2, "gcpw_gap_mm": 1.0}
    keys = [cal.solve_key(base),
            cal.solve_key({**base, "feed_width_mm": 1.6}),
            cal.solve_key({**base, "feed_width_mm": 1.6, "gcpw_gap_mm": 1.5}),
            cal.solve_key({**base, "ground_under_block": 1}),
            cal.solve_key({**base, "ground_side_gap_mm": 1.5})]
    assert len(set(keys)) == 5 and keys[0] == "eps33.846_stub3.200_gcpw_gap_mm1"
    assert keys[3].endswith("_ground_under_block1")


def test_the_ladder_refuses_a_candidate_that_does_not_name_the_slot():
    lad = _load("chip_antenna_2363_coupling_ladder")
    cands = lad.parse_candidates(["W1:gcpw_gap_mm=1.0,feed_width_mm=1.6@33.846",
                                  "G1:gcpw_gap_mm=1.0,ground_under_block=1@33.846"])
    assert lad.require_slot(cands, allow_package_slot=False) == cands
    assert cands[1][1] == {"gcpw_gap_mm": 1.0, "ground_under_block": 1.0}
    with pytest.raises(SystemExit, match="gcpw_gap_mm"):
        lad.require_slot(lad.parse_candidates(["X:ground_under_block=1@33.846"]),
                         allow_package_slot=False)
    assert [c[0] for c in lad.default_candidates()] == lad.LADDER
    assert all("gcpw_gap_mm" in k for _n, k, _e in lad.default_candidates())
