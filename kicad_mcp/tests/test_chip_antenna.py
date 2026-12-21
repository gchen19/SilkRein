"""Issue SR-2223 — a chip antenna evaluated on the user's board.

Two tiers, the openEMS convention:

* Fast, no solver — the EVB geometry from the catalog, the surrogate layout,
  the static rules on emitted boards (the clearance refusal of acceptance 2),
  the solve stage with a recorded ``simulate`` (argument forwarding, the
  deltas, the comparative framing), the calibration loop against an analytic
  stand-in, the MCP tool's forwarding and its docstring head (SR-2196).
* ``@pytest.mark.openems`` — the vendor-EVB known answer (B4): the surrogate
  calibrated on the Johanson 2450AT18 EVB, asserted against what the
  calibration actually reached (see the design note for the numbers).
"""
from __future__ import annotations

import json

import numpy as np
import pytest

import kicad_mcp.openems.chip_antenna_static as cs
import kicad_mcp.openems.chip_matching as cm
import kicad_mcp.openems.server as srv
from kicad_mcp.footprints.antenna_catalog import ChipAntenna
from kicad_mcp.openems.chip_antenna import (
    RIG_VERSION,
    _rect_subtract,
    _stitch_walls,
    calibrate_chip_surrogate,
    evb_geometry,
    ground_plane_sweep,
    load_calibration,
    record_calibration,
    resolve_entry,
    surrogate_layout,
)
from kicad_mcp.openems.chip_antenna_static import (
    FRAMING,
    board_geometry_from_pcb,
    emit_chip_antenna_board,
    evaluate_chip_antenna,
)
from tests._fdtd_gate_health import assert_run_healthy

MPN = "2450AT18A0100001E"
PARAMS = {"limb_mm": 1.0, "limb2_mm": 0.0, "limb3_mm": 0.0, "eps_r_block": 20.0,
          "stub_len_mm": 2.4}


# --- catalog → geometry -------------------------------------------------------

def test_resolve_entry_is_exact_and_alias_aware():
    e = resolve_entry(MPN)
    assert e.id == "johanson-2450at18a0100001e"
    assert resolve_entry("2450at18a100").id == e.id          # legacy alias
    assert resolve_entry(e) is e
    with pytest.raises(ValueError, match="no catalog entry matches"):
        resolve_entry("2450AT18")                            # substring is not a match


def test_evb_geometry_is_the_datasheet_drawing():
    """46 × 20 board, ground everywhere but one 6.5 mm corner square, the
    4 × 6.5 clearance in that square, chip along the 6.5 mm side with the
    FEED pad toward the plane."""
    g = evb_geometry(MPN)
    assert g["board"] == [0.0, 0.0, 46.0, 20.0]
    assert g["plane_len_mm"] == 39.5
    assert g["ground_top"] == [[0.0, 0.0, 39.5, 20.0], [39.5, 6.5, 46.0, 20.0]]
    assert g["ground_bottom"] == g["ground_top"]
    assert g["clearance"] == [42.0, 0.0, 46.0, 6.5]
    assert g["chip"]["axis"] == "y" and g["chip"]["feed_dir"] == 1
    assert 42.0 < g["chip"]["centre"][0] < 46.0
    assert g["stitch_walls"] is True
    assert any("not stated" in a for a in g["assumptions"])
    # The sweep variant keeps the notch and moves the plane.
    g90 = evb_geometry(MPN, plane_len_mm=90.0)
    assert g90["board"][2] == 96.5 and g90["ground_top"][0][2] == 90.0


def test_surrogate_layout_puts_the_port_inside_the_plane_on_the_feed_axis():
    g = evb_geometry(MPN)
    lay = surrogate_layout(MPN, g, PARAMS)
    e = resolve_entry(MPN)
    b = lay["block"]
    assert b[2] - b[0] == pytest.approx(e.package_mm.width)
    assert b[3] - b[1] == pytest.approx(e.package_mm.length)
    # The meander: limbs one cell wide at a two-cell pitch from the feed
    # face inward over stub_len_mm, every rectangle inside the block, the
    # first limb's edge ON the feed face where the riser meets it.
    m = lay["meander"]
    assert lay["n_limbs"] == 4 and len(m) == 2 * 4 - 1
    assert all(b[0] - 1e-9 <= r[0] and r[2] <= b[2] + 1e-9 and
               b[1] - 1e-9 <= r[1] and r[3] <= b[3] + 1e-9 for r in m), m
    assert m[0][3] == pytest.approx(b[3]) and m[0][2] - m[0][0] == pytest.approx(1.0)
    assert lay["conductor_len_mm"] == pytest.approx(4 * 1.0 + 3 * 0.6)
    assert lay["riser"][1] == lay["riser"][3] == pytest.approx(b[3])
    # Feed pad overhangs the body by the land pattern's 0.5 mm; the port sits
    # 4 mm inside the plane region above the notch, on the chip's axis.
    assert lay["pad_feed"][3] == pytest.approx(b[3] + 0.5)
    assert lay["load_box"] is None and lay["eps_r_block"] == 20.0
    # One cell of limb is a straight strip; the package width is the longest.
    one = surrogate_layout(MPN, g, {"stub_len_mm": 3.2, "limb_mm": 0.3})
    assert one["conductor_len_mm"] == pytest.approx(5 * 0.3 + 4 * 0.6)
    full = surrogate_layout(MPN, g, {"stub_len_mm": 3.2, "limb_mm": 1.6})
    assert full["conductor_len_mm"] > one["conductor_len_mm"]
    with pytest.raises(ValueError, match="limb_mm"):
        surrogate_layout(MPN, g, {"stub_len_mm": 3.2, "limb_mm": 2.0})
    assert lay["plane_edge_along_mm"] == 6.5
    assert lay["port_at"] == [pytest.approx(g["chip"]["centre"][0]),
                              pytest.approx(10.5)]
    assert lay["port_axis"] == "x" and lay["feed_kind"] == "gcpw"
    assert lay["feed_unreferenced_mm"] == pytest.approx(1.8)
    # The GCPW channel is carved out of the top ground only.
    assert len(lay["ground_top"]) == 4 and lay["ground_bottom"] == g["ground_bottom"]
    with pytest.raises(ValueError, match="package length"):
        surrogate_layout(MPN, g, {"stub_len_mm": 9.0, "limb_mm": 1.0})
    # The opt-in lumped inductor bridges a gap at the pad's outer edge.
    ld = surrogate_layout(MPN, g, {"stub_len_mm": 3.2, "load_nh": 3.0})
    assert ld["load_box"][1] == pytest.approx(ld["pad_feed"][3])
    assert ld["trace"][1] == pytest.approx(ld["load_box"][3])


def test_feed_that_never_reaches_ground_is_refused():
    g = evb_geometry(MPN)
    g["chip"]["feed_dir"] = -1                               # feed toward the board edge
    with pytest.raises(ValueError, match="never reaches a bottom-layer ground"):
        surrogate_layout(MPN, g, PARAMS)


def test_no_stitch_wall_runs_under_the_feed_trace():
    """The via fence must stop where the feed crosses the plane edge and at
    the trace end — a wall there is a short to ground."""
    g = evb_geometry(MPN)
    lay = surrogate_layout(MPN, g, PARAMS)
    walls = _stitch_walls(g["ground_top"], lay["ground_bottom"], lay["channel"], "y")
    tx0, ty0, tx1, ty1 = lay["trace"]
    for w in walls:
        inside_x = w[0] < tx1 - 1e-9 and w[2] > tx0 + 1e-9
        inside_y = w[1] < ty1 - 1e-9 and w[3] > ty0 + 1e-9
        assert not (inside_x and inside_y), f"wall {w} crosses the trace {lay['trace']}"
    # …but the slot fence beside the trace is there.
    assert any(abs(w[0] - lay["channel"][0]) < 1e-9 and abs(w[2] - w[0]) < 1e-9
               for w in walls)


def test_rect_subtract_yields_the_pieces_of_a_notched_plane():
    assert _rect_subtract([0, 0, 10, 10], [20, 20, 30, 30]) == [[0, 0, 10, 10]]
    pieces = _rect_subtract([0, 0, 10, 10], [6, 0, 10, 4])   # corner notch
    assert sorted(pieces) == [[0.0, 0.0, 6.0, 10.0], [6.0, 4.0, 10.0, 10.0]]
    assert sum((p[2] - p[0]) * (p[3] - p[1]) for p in pieces) == pytest.approx(100 - 16)
    assert _rect_subtract([0, 0, 10, 10], [0, 0, 10, 10]) == []


# --- the static stage ------------------------------------------------------------

def test_compliant_board_passes_the_static_stage(tmp_path):
    b = emit_chip_antenna_board(MPN, tmp_path / "chip.kicad_pcb", board_mm=(50.0, 30.0))
    r = evaluate_chip_antenna(b["path"], MPN, "AE1")
    assert r["ok"] and r["stage"] == "rules" and r["passed"] is True, r["reasons"]
    st = {n: v["status"] for n, v in r["rules"].items()}
    assert st["chip_clearance_vs_catalog"] == "pass"
    assert st["chip_mounting_location"] == "pass"
    assert st["chip_ground_plane_vs_evb"] == "pass"
    assert st["chip_feed_impedance"] == "pass"
    assert st["chip_matching_slots"] == "pass"
    assert st["antenna_keepout_declared"] == "pass" and st["antenna_keepout_clear"] == "pass"
    assert r["rules"]["chip_matching_slots"]["slots_found"] == 3
    assert r["catalog"]["center_mhz"] == 2450 and r["framing"] == FRAMING
    assert len(r["pcb_sha256"]) == 64


def test_undersized_clearance_is_refused_before_any_solve(tmp_path):
    """Acceptance 2: a clearance smaller than the catalog's refuses at the
    static stage, and stage='solve' does not reach the solver."""
    calls = []
    b = emit_chip_antenna_board(MPN, tmp_path / "small.kicad_pcb", clearance_mm=(5.0, 3.0))
    r = evaluate_chip_antenna(b["path"], MPN, "AE1", stage="solve",
                              simulate=lambda *a, **k: calls.append(k) or {"ok": True})
    assert r["passed"] is False and r["stage"] == "rules"
    assert any("chip_clearance_vs_catalog FAILED" in x and "smaller" in x for x in r["reasons"])
    assert r["rules"]["chip_clearance_vs_catalog"]["shortfall_mm"] == {"length": 1.5, "width": 1.0}
    assert calls == [], "a static refusal must not spend a solve"


def test_interior_placement_of_a_corner_mount_part_is_refused(tmp_path):
    b = emit_chip_antenna_board(MPN, tmp_path / "ctr.kicad_pcb", position="centre")
    r = evaluate_chip_antenna(b["path"], MPN, "AE1")
    m = r["rules"]["chip_mounting_location"]
    assert m["status"] == "fail" and m["location"] == "interior"
    assert r["passed"] is False
    e = emit_chip_antenna_board(MPN, tmp_path / "edge.kicad_pcb", position="edge")
    r2 = evaluate_chip_antenna(e["path"], MPN, "AE1")
    assert r2["rules"]["chip_mounting_location"]["location"] == "edge"


def test_missing_matching_slots_fail_when_the_vendor_requires_them(tmp_path):
    b = emit_chip_antenna_board(MPN, tmp_path / "nomatch.kicad_pcb", matching=False)
    r = evaluate_chip_antenna(b["path"], MPN, "AE1")
    assert r["rules"]["chip_matching_slots"]["status"] == "fail"
    assert r["rules"]["chip_feed_impedance"]["status"] == "pass"     # the feed is still there
    assert r["passed"] is False


def test_small_board_warns_against_the_evb_but_does_not_refuse(tmp_path):
    b = emit_chip_antenna_board(MPN, tmp_path / "tiny.kicad_pcb", board_mm=(20.0, 15.0))
    r = evaluate_chip_antenna(b["path"], MPN, "AE1")
    g = r["rules"]["chip_ground_plane_vs_evb"]
    assert g["status"] == "warn" and g["evb_mm"] == [46.0, 20.0]
    assert r["passed"] is True
    assert any("smaller than the EVB" in w for w in r["warnings"])


def test_board_geometry_reduction_names_what_it_substitutes(tmp_path):
    b = emit_chip_antenna_board(MPN, tmp_path / "chip.kicad_pcb", board_mm=(50.0, 30.0),
                                gnd_vias=2)
    g = board_geometry_from_pcb(b["path"], "AE1", MPN)
    assert g["board"] == [0.0, 0.0, 50.0, 30.0]
    assert g["h_mm"] == 1.0 and g["eps_r"] == 4.4 and g["loss_tangent"] == 0.02
    # issue #85: the planes stop KiCad's 0.5 mm edge clearance short of the
    # outline (they were [0, 0, 46, 30] + [46, 0, 50, 23.5], i.e. the pour's
    # outline, 0.5 mm per side wider than the copper the filler makes)
    assert sorted(g["ground_top"]) == [[0.5, 0.5, 46.0, 29.5], [46.0, 0.5, 49.5, 23.5]]
    assert g["ground_bottom"] == g["ground_top"]
    assert g["ground_inset_mm"] == 0.5
    assert any("0.5 mm inside the board outline" in a for a in g["assumptions"])
    assert g["chip"] == b["chip"]
    assert g["stitch_walls"] is False and any("no stitching walls" in a for a in g["assumptions"])
    lay = surrogate_layout(MPN, g, PARAMS)
    assert lay["port_at"][1] == pytest.approx(23.5 - 4.0)


def test_board_reduction_insets_the_planes_by_the_projects_edge_clearance(tmp_path):
    """Issue #85: the inset is the project's ``min_copper_edge_clearance`` when
    the ``.kicad_pro`` beside the board states one — what DRC and the filler
    use — and a plane side that does not reach the edge (the keepout's) does
    not move."""
    import json as _json
    b = emit_chip_antenna_board(MPN, tmp_path / "chip.kicad_pcb", board_mm=(50.0, 30.0),
                                gnd_vias=2)
    (tmp_path / "chip.kicad_pro").write_text(_json.dumps(
        {"board": {"design_settings": {"rules": {"min_copper_edge_clearance": 0.3}}}}))
    g = board_geometry_from_pcb(b["path"], "AE1", MPN)
    assert g["ground_inset_mm"] == 0.3
    assert sorted(g["ground_top"]) == [[0.3, 0.3, 46.0, 29.7], [46.0, 0.3, 49.7, 23.5]]
    assert g["board"] == [0.0, 0.0, 50.0, 30.0]          # the laminate is not inset


# --- the solve stage, solver mocked ----------------------------------------------

def _fake_solve(f_res_hz, *, bw=180e6, eta=0.62, in_band_max=-7.0):
    return {"ok": True, "f_res_hz": f_res_hz,
            "detuning_pct": round(100 * (f_res_hz / 2.45e9 - 1), 2),
            "f_res_from": "s11_minimum", "r_at_res_ohm": 31.0, "bw_10db_hz": bw,
            "eta_rad": eta, "eta_rad_at_res": eta + 0.02,
            "in_band": {"max_db": in_band_max, "bar_db": -9.5, "meets_bar": in_band_max <= -9.5},
            "matching": {"applied": True, "source": "fake", "topology": "tee",
                         "elements": [{"label": "1.0 pF", "role": "series", "kind": "C",
                                       "value_si": 1e-12},
                                      {"label": "2.7 nH", "role": "shunt", "kind": "L",
                                       "value_si": 2.7e-9},
                                      {"label": "3.9 nH", "role": "series", "kind": "L",
                                       "value_si": 3.9e-9}]},
            "unmatched": {"f_res_hz": f_res_hz, "f_res_from": "argmin_s11_fallback",
                          "r_at_res_ohm": 31.0, "bw_10db_hz": 0.0,
                          "in_band": {"max_db": -0.39, "bar_db": -9.5, "meets_bar": False}},
            "s11": {}, "metrics": {}, "setup": {"rig_version": RIG_VERSION, "res_fine_mm": 0.3,
                                                "res_bg_mm": 1.5, "cells": 1},
            "engine_health": {"parsed": True, "verdict": "decayed", "healthy": True},
            "loss_model": {"loss_tangent": 0.02, "dielectric_model": "constant_kappa",
                           "copper_conductivity_s_per_m": 5.8e7, "pec_conductor": False},
            "dropped_primitives": None, "band_hz": [2.4e9, 2.5e9]}


def _record(tmp_path, *, meets_f=True):
    cal = {"params": PARAMS, "measured": _fake_solve(2.452e9, bw=210e6, eta=0.71),
           "residual_pct": 0.08 if meets_f else 2.9, "f_tol_pct": 1.0,
           "meets": {"f_res": meets_f, "return_loss": True},
           "rig": {"rig_version": RIG_VERSION}, "calibrated_at": "2026-10-24T00:00:00Z",
           "geometry": {}, "assumptions": [], "loss_model": {}}
    return record_calibration(MPN, cal, path=tmp_path / "cal.json")


def test_solve_stage_forwards_the_recorded_params_and_reports_deltas(tmp_path):
    path = _record(tmp_path)
    b = emit_chip_antenna_board(MPN, tmp_path / "chip.kicad_pcb", board_mm=(50.0, 30.0))
    calls = []

    def fake(entry, geo, params, **kw):
        calls.append((entry.mpn, geo, params, kw))
        return _fake_solve(2.391e9, bw=150e6, eta=0.58)

    r = evaluate_chip_antenna(b["path"], MPN, "AE1", stage="solve", simulate=fake,
                              calibration_path=path, nr_timesteps=12345)
    assert r["ok"] and r["stage"] == "solve" and r["passed"] is True, r
    (mpn, geo, params, kw), = calls
    assert mpn == MPN and params == PARAMS and kw["nr_timesteps"] == 12345
    assert geo["source"] == "pcb" and geo["board"] == [0.0, 0.0, 50.0, 30.0]
    d = r["delta_vs_evb"]
    assert d["f_res_mhz"] == pytest.approx(-61.0)
    assert d["f_res_pct"] == pytest.approx(-2.49, abs=0.01)
    assert d["bw_10db_mhz"] == pytest.approx(-60.0)
    assert d["eta_rad_points"] == pytest.approx(-13.0)
    assert d["eta_rad_ratio"] == pytest.approx(0.817)
    assert d["catalog_efficiency_pct"] == 74
    assert d["catalog_efficiency_pct_scaled"] == pytest.approx(60.5, abs=0.1)
    assert r["evb"]["source"].startswith("calibration record")
    # Framing: comparative, and the loss model named.
    assert r["caveats"][0] == FRAMING and "COMPARATIVE" in FRAMING
    assert any("tan δ 0.02" in c for c in r["caveats"])
    assert any("5.8e+07" in c for c in r["caveats"])
    assert r["loss_model"]["loss_tangent"] == 0.02


def test_solve_stage_refuses_without_a_calibration_and_warns_on_a_missed_fit(tmp_path):
    b = emit_chip_antenna_board(MPN, tmp_path / "chip.kicad_pcb")
    r = evaluate_chip_antenna(b["path"], MPN, "AE1", stage="solve",
                              simulate=lambda *a, **k: _fake_solve(2.45e9),
                              calibration_path=tmp_path / "absent.json")
    assert r["ok"] is False and "no recorded surrogate calibration" in r["error"]
    path = _record(tmp_path, meets_f=False)
    r = evaluate_chip_antenna(b["path"], MPN, "AE1", stage="solve",
                              simulate=lambda *a, **k: _fake_solve(2.45e9),
                              calibration_path=path)
    assert r["ok"] and any("did NOT reach" in w for w in r["warnings"])


def test_an_unhealthy_solve_is_a_refusal_not_a_number(tmp_path):
    path = _record(tmp_path)
    b = emit_chip_antenna_board(MPN, tmp_path / "chip.kicad_pcb")
    bad = _fake_solve(2.45e9)
    bad["engine_health"] = {"verdict": "under_integrated", "healthy": False}
    r = evaluate_chip_antenna(b["path"], MPN, "AE1", stage="solve",
                              simulate=lambda *a, **k: bad, calibration_path=path)
    assert r["passed"] is False and any("engine health" in x for x in r["reasons"])


def test_a_stale_rig_calibration_is_said_so(tmp_path):
    path = _record(tmp_path)
    doc = json.loads(path.read_text())
    doc["entries"]["johanson-2450at18a0100001e"]["rig"]["rig_version"] = "older"
    path.write_text(json.dumps(doc))
    assert "older" in load_calibration(MPN, path=path)["stale"]
    assert load_calibration(MPN, path=tmp_path / "none.json") is None


# --- calibration against an analytic stand-in --------------------------------------

def _analytic_sim(f_at_20_mhz: float = 3097.0, slope_mhz_per_unit: float = 12.0):
    """f_res falls linearly with the block permittivity from its εr-20 value
    (the two-layer mode couples through the ceramic). Records every call."""
    calls = []

    def sim(entry, geo, params, **kw):
        calls.append(dict(params))
        f = (f_at_20_mhz - slope_mhz_per_unit * (params["eps_r_block"] - 20.0)) * 1e6
        return _fake_solve(f, in_band_max=-10.5)
    return sim, calls


def test_calibration_converges_on_the_stub_and_records_provenance(tmp_path):
    sim, calls = _analytic_sim()
    r = calibrate_chip_surrogate(MPN, simulate=sim, record=True,
                                 record_path=tmp_path / "cal.json")
    assert r["ok"] and r["converged"] and r["meets"] == {"f_res": True, "return_loss": True}
    assert abs(r["residual_pct"]) <= 1.0 and r["n_solves"] == len(calls) <= 4
    assert r["params"]["stub_len_mm"] == 3.2
    assert r["params"]["limb_mm"] == r["params"]["limb2_mm"] == 1.6
    assert r["params"]["limb3_mm"] == 0.0 and 7.0 <= r["params"]["eps_r_block"] <= 120.0
    rec = load_calibration(MPN, path=tmp_path / "cal.json")
    assert rec["params"] == r["params"] and rec["stale"] is None
    assert rec["catalog_verified_on"] == "2026-09-06" and rec["datasheet"].startswith("https://")
    assert any("not stated" in a for a in rec["assumptions"])
    assert rec["rig"]["rig_version"] == RIG_VERSION
    assert r["history"][0]["params"]["eps_r_block"] == 60.0     # the default start


def test_the_calibration_record_carries_what_the_run_health_rule_reads(tmp_path):
    """#429: ``measured`` was a bare solve summary — no engine trace, no S-parameter
    sweep — so the #257 gate read an empty record on a solve that had run. It
    now carries the best solve's ``engine_health`` (log path dropped: a machine
    path) and graded ``s11`` block, and grades exactly as that solve does."""
    from silkroute.em.openems.run_health import run_misses

    from tests._fdtd_gate_health import run_health_misses

    def solve_with(engine: dict, s11_max_db: float):
        def sim(entry, geo, params, **kw):
            f = (3097.0 - 12.0 * (params["eps_r_block"] - 20.0)) * 1e6
            return {**_fake_solve(f, in_band_max=-10.5),
                    "s11": {"max_db": s11_max_db, "in_band_max_db": -10.5},
                    "engine_health": {**engine, "log_path": "/x/engine.log"}}
        return sim

    healthy = {"parsed": True, "verdict": "decayed", "healthy": True,
               "tail_slope_db": -30.0, "last_timestep": 9000}
    r = calibrate_chip_surrogate(MPN, simulate=solve_with(healthy, -0.02), record=True,
                                 record_path=tmp_path / "cal.json")
    m = r["measured"]
    assert m["engine_health"]["verdict"] == "decayed" and "log_path" not in m["engine_health"]
    assert m["s11"]["max_db"] == -0.02
    assert run_health_misses(m) == []
    rec = load_calibration(MPN, path=tmp_path / "cal.json")
    assert run_misses(rec["measured"]) == [] and "/x/" not in json.dumps(rec)
    # the record keeps the run's evidence, so a bad run reads bad on it
    diverged = {"parsed": True, "verdict": "rising", "healthy": None, "tail_slope_db": 30.0}
    r = calibrate_chip_surrogate(MPN, simulate=solve_with(diverged, -0.02))
    assert any("rising 30.0 dB" in x for x in run_health_misses(r["measured"]))
    r = calibrate_chip_surrogate(MPN, simulate=solve_with(healthy, 1.2))
    assert any("non-passive" in x for x in run_health_misses(r["measured"]))


def test_a_seed_point_is_used_instead_of_re_solved():
    sim, calls = _analytic_sim()
    r = calibrate_chip_surrogate(MPN, simulate=sim, seed=[(20.0, 26.4)])
    assert r["converged"] and all(c["eps_r_block"] != 20.0 for c in calls)
    assert len(calls) <= 3


def test_calibration_that_cannot_reach_the_target_says_so(tmp_path):
    sim, _calls = _analytic_sim(f_at_20_mhz=4400.0)                # unreachable: still high
    r = calibrate_chip_surrogate(MPN, simulate=sim, max_solves=8, record=True,
                                 record_path=tmp_path / "cal.json")
    assert r["ok"] and r["converged"] is False and r["meets"]["f_res"] is False
    assert "upper bound" in r["stop_reason"], r["stop_reason"]
    assert abs(r["residual_pct"]) > 1.0
    assert load_calibration(MPN, path=tmp_path / "cal.json")["meets"]["f_res"] is False


def test_ground_plane_sweep_rows_carry_the_plane_length():
    sim, calls = _analytic_sim()
    r = ground_plane_sweep(MPN, PARAMS, [15, 39.5, 90], simulate=sim)
    assert r["ok"] and [row["plane_len_mm"] for row in r["rows"]] == [15.0, 39.5, 90.0]
    assert len(calls) == 3 and all(c == PARAMS for c in calls)


# --- the MCP tool --------------------------------------------------------------------

def test_the_mcp_tool_forwards_and_its_docstring_head_carries_the_framing(monkeypatch, tmp_path):
    seen = {}

    def fake(pcb_path, mpn, antenna_ref, **kw):
        seen.update(pcb_path=pcb_path, mpn=mpn, antenna_ref=antenna_ref, **kw)
        return {"ok": True, "stage": kw["stage"]}

    monkeypatch.setattr(cs, "evaluate_chip_antenna", fake)
    r = srv.openems_chip_antenna_check("b.kicad_pcb", MPN, "AE1", stage="rules",
                                       reference_nets=["GND", "AGND"], nr_timesteps=777)
    assert r["ok"] and seen["stage"] == "rules"
    assert seen["reference_nets"] == ("GND", "AGND") and seen["nr_timesteps"] == 777
    assert seen["loss_tangent"] == "geometry" and seen["copper_conductivity_s_per_m"] == 5.8e7
    head = srv.openems_chip_antenna_check.__doc__[:2048]
    for needle in ("COMPARATIVE", "SR-2223", "delta_vs_evb", "un-tuned", "REFUSES"):
        assert needle in head, needle
    assert "openems_chip_antenna_check" in [f.__name__ for f in srv._TOOLS]


def test_the_mcp_tool_needs_the_backend_only_for_a_solve(monkeypatch, tmp_path):
    monkeypatch.setattr(srv.OpenEMSBackend, "available",
                        lambda self: {"available": False, "reason": "no engine"})
    b = emit_chip_antenna_board(MPN, tmp_path / "chip.kicad_pcb")
    assert srv.openems_chip_antenna_check(b["path"], MPN, "AE1")["ok"] is True
    r = srv.openems_chip_antenna_check(b["path"], MPN, "AE1", stage="solve")
    assert r["ok"] is False and r["error"] == "no engine"


# --- SR-2251: the vendor matching network at the port ---------------------------------

def _rlc_stand_in(f, *, r_ohm=31.0, x_at_f0_ohm=-256.0, l_h=10e-9, f0=2.45e9):
    """A series-RLC element presenting ``r + j x_at_f0`` at f0 — the shape the
    SR-2226 EVB solve implied (R 31 ohm at |S11| −0.39 dB → |X| ≈ 256 ohm)."""
    w, w0 = 2 * np.pi * np.asarray(f, float), 2 * np.pi * f0
    c = 1.0 / (w0 * (w0 * l_h + abs(x_at_f0_ohm)))
    return r_ohm + 1j * (w * l_h - 1.0 / (w * c))


def test_the_catalog_tee_parses_in_datasheet_order_with_its_part_numbers():
    e = resolve_entry(MPN)
    net = cm.network_from_catalog(e)
    assert net["topology"] == "tee" and net["order"] == "source_to_antenna"
    assert [(x["label"], x["role"], x["kind"]) for x in net["elements"]] == [
        ("1.0 pF", "series", "C"), ("2.7 nH", "shunt", "L"), ("3.9 nH", "series", "L")]
    assert [x["mpn"] for x in net["elements"]] == [
        "QSCF500Q1R0B1GV001T", "LRC0402CS2N7GV001T", "LRC0402CS3N9GV001T"]
    assert net["elements"][0]["value_si"] == pytest.approx(1.0e-12)
    assert net["elements"][2]["value_si"] == pytest.approx(3.9e-9)
    assert cm.parse_evb_values("values differ on the client's PCB") == []
    assert cm.parse_evb_values(None) == []


def test_the_vendor_tee_transforms_the_back_solved_evb_chip_impedance_to_50_ohm():
    """The EVB reads −16 dB at 2.45 GHz THROUGH the tee; removing the tee from
    50 ohm in the datasheet's order (GCPW → 1.0 pF → 2.7 nH shunt → 3.9 nH →
    chip) gives a chip-side 28.4 − j114.9 ohm. Cascading the catalog network
    back onto that point must return 50 ohm — and the reversed order must
    not, which is what "topology honoured" means."""
    net = cm.network_from_catalog(resolve_entry(MPN))
    z = cm.cascade_input_impedance([2.45e9], [28.4 - 114.9j], net["elements"])[0]
    assert abs(z - 50.0) < 0.6, z
    zr = cm.cascade_input_impedance([2.45e9], [28.4 - 114.9j],
                                    list(reversed(net["elements"])))[0]
    assert abs(zr - 50.0) > 20.0, zr


def test_cascade_arithmetic_series_adds_and_shunt_parallels():
    f = np.array([1e9])
    w = 2 * np.pi * 1e9
    series_l = [{"role": "series", "kind": "L", "value_si": 2e-9}]
    z_series = cm.cascade_input_impedance(f, [10 + 0j], series_l)[0]
    assert z_series == pytest.approx(10 + 1j * w * 2e-9)
    shunt_c = [{"role": "shunt", "kind": "C", "value_si": 1e-12}]
    y = 1 / (10 + 0j) + 1j * w * 1e-12
    assert cm.cascade_input_impedance(f, [10 + 0j], shunt_c)[0] == pytest.approx(1 / y)


def test_resolve_network_accepts_catalog_string_list_and_none_and_refuses_junk():
    e = resolve_entry(MPN)
    assert cm.resolve_network(e, None)[0] is None
    assert cm.resolve_network(e, "none")[0] is None
    assert cm.resolve_network(e, "catalog")[0]["source"] == "catalog matching.evb_values"
    net, _ = cm.resolve_network(e, "2.2 nH series, 1.5 pF shunt")
    assert net["topology"] == "l" and net["elements"][1]["kind"] == "C"
    net, _ = cm.resolve_network(e, {"order": "antenna_to_source", "elements": [
        {"role": "series", "kind": "L", "value_si": 3.9e-9},
        {"role": "shunt", "kind": "L", "value_si": 2.7e-9},
        {"role": "series", "kind": "C", "value_si": 1e-12}]})
    assert [x["label"] for x in net["elements"]] == ["1 pF", "2.7 nH", "3.9 nH"]
    with pytest.raises(ValueError, match="parses to no element"):
        cm.resolve_network(e, "a tee")
    with pytest.raises(ValueError, match="value_si must be a positive"):
        cm.resolve_network(e, [{"role": "series", "kind": "L", "value_si": -1}])
    bare = ChipAntenna.from_dict({**e.raw, "matching": {"required": True}})
    net, why = cm.resolve_network(bare, "catalog")
    assert net is None and "no parseable" in why


def test_matched_port_is_graded_by_the_gates_own_ladder():
    """MatchedPort duck-types the openEMS port, so `_port_resonance` (dip →
    crossing → fallback, bw_10db, r_at_res) grades a swept impedance with the
    same code the raw port goes through. A series RLC at 2.45 GHz with R 50
    is a real dip there with a −10 dB bandwidth of f0 / Q × (S−1)/√S."""
    from kicad_mcp.openems.farfield import _port_resonance
    f = np.linspace(1.35e9, 3.55e9, 701)
    w, l_h = 2 * np.pi * f, 4e-9
    c = 1 / ((2 * np.pi * 2.45e9) ** 2 * l_h)
    z = 50.0 + 1j * (w * l_h - 1 / (w * c))
    res, s11_f0, p_inc = _port_resonance(cm.MatchedPort(f, z), "", 2.45e9, span=0.45, n_freq=301)
    assert res["f_res_from"] == "s11_minimum" and abs(res["detuning_pct"]) < 0.5
    assert res["r_at_res_ohm"] == pytest.approx(50.0, abs=0.5)
    q = 2 * np.pi * 2.45e9 * l_h / 50.0
    assert res["bw_10db_hz"] == pytest.approx(2.45e9 / q * 0.6675, rel=0.06)
    assert s11_f0 < 0.05 and p_inc > 0


def test_matched_view_grades_the_vendor_tee_and_the_tuned_section_on_a_stand_in():
    """On a 31 − j256 ohm element the vendor tee does NOT reach the bar (its
    values are for the real chip's ~28 − j115) — the block says so, keeps the
    raw port, and the L-section diagnostic shows a match IS reachable."""
    e = resolve_entry(MPN)
    f = np.linspace(1.35e9, 3.55e9, 701)
    zp = _rlc_stand_in(f)
    mv = cm.matched_view(e, "catalog", f, zp, f0_hz=2.45e9, band_hz=[2.4e9, 2.5e9],
                         bar_db=-9.5, resonance_tol_pct=1.0, span=0.45,
                         feed_in_plane_mm=4.0, unreferenced_mm=1.8)
    b = mv["block"]
    assert mv["applied"] and b["applied"] and b["topology"] == "tee"
    assert b["z_port_at_f0_ohm"] == [31.0, -256.0]
    assert b["z_in_at_f0_ohm"] != b["z_port_at_f0_ohm"]
    assert mv["verdict"]["s11"]["in_band_max_db"] > -9.5
    assert "4 mm inside the plane edge" in b["caveat"] and "1.8 mm" in b["caveat"]
    t = b["tuned"]
    assert t["ok"] and t["topology"] == "l" and len(t["elements"]) == 2
    assert t["meets_bar"] is True and t["bw_10db_hz"] > 0
    assert abs(t["detuning_pct"]) < 2.0 and t["f_res_from"] == "s11_minimum"
    off = cm.matched_view(e, None, f, zp, f0_hz=2.45e9, band_hz=[2.4e9, 2.5e9],
                          bar_db=-9.5, resonance_tol_pct=1.0, span=0.45)
    assert off["applied"] is False and off["verdict"] is None
    assert off["block"] == {"applied": False, "reason": "not requested (matching=None)",
                            "requested": None}


def test_grade_port_keeps_the_raw_port_under_unmatched_and_the_sweep_is_retained():
    from kicad_mcp.openems.chip_antenna import _grade_port, _solve_result
    e = resolve_entry(MPN)
    f = np.linspace(1.35e9, 3.55e9, 701)
    zp = _rlc_stand_in(f)
    raw_res = {"f_res_hz": 2.43e9, "detuning_pct": -0.8, "f_res_from": "argmin_s11_fallback",
               "r_at_res_ohm": 31.0, "bw_10db_hz": 0.0, "z_at_f0_ohm": [31.0, -256.0]}
    lay = {"feed_in_plane_mm": 4.0, "feed_unreferenced_mm": 1.8, "limb_mm": 1.6,
           "limb2_mm": 1.6, "limb3_mm": 0.0, "load_nh": 0.0, "eps_r_block": 33.8}
    g = _grade_port(e, lay, (f, zp.real, zp.imag), raw_res, matching="catalog",
                    f0=2.45e9, band=[2.4e9, 2.5e9], bar_db=-9.5, resonance_tol_pct=1.0)
    assert g["matching"]["applied"] and g["unmatched"]["f_res_hz"] == 2.43e9
    assert g["unmatched"]["in_band"]["meets_bar"] is False
    assert g["unmatched"]["in_band"]["max_db"] > -1.0        # the raw stand-in reflects ~all
    assert g["resonance"] is not raw_res
    # the matched feature TRACKS the element's resonance, not the network's dip
    assert g["matching"]["tracked_hz"] == 2.43e9 and g["resonance"]["tracked"] is True
    r = _solve_result(e, {"h_mm": 1.0}, lay, {"stub_len_mm": 3.2}, f0=2.45e9,
                      band=[2.4e9, 2.5e9], bar_db=-9.5, verdict=g["verdict"],
                      resonance=g["resonance"], far={}, engine_health={}, timestep_budget=None,
                      loss_model={}, setup={}, path="/tmp/x", sweep=(f, zp.real, zp.imag),
                      matching=g["matching"], unmatched=g["unmatched"])
    assert len(r["port_sweep"]["f_hz"]) == 701 and r["port_sweep"]["re_z_ohm"][350] == 31.0
    assert r["matching"]["applied"] and r["unmatched"]["r_at_res_ohm"] == 31.0
    # re-applying the vendor tee to the RETAINED sweep reproduces the graded numbers
    z2 = np.array(r["port_sweep"]["re_z_ohm"]) + 1j * np.array(r["port_sweep"]["im_z_ohm"])
    again = cm.matched_view(e, "catalog", np.array(r["port_sweep"]["f_hz"]), z2, f0_hz=2.45e9,
                            band_hz=[2.4e9, 2.5e9], bar_db=-9.5, resonance_tol_pct=1.0,
                            span=0.45, tune=False)
    assert again["verdict"]["s11"]["in_band_max_db"] == pytest.approx(
        r["in_band"]["max_db"], abs=0.02)
    g_off = _grade_port(e, lay, (f, zp.real, zp.imag), raw_res, matching=None,
                        f0=2.45e9, band=[2.4e9, 2.5e9], bar_db=-9.5, resonance_tol_pct=1.0)
    assert g_off["resonance"] is raw_res and g_off["unmatched"] is None


def test_calibration_fits_the_block_mode_not_the_networks_dip():
    """MEASURED SR-2251 on the EVB: the matched port read 1634 MHz for eps_r
    33.8, 11.3 and 7.0 alike (the tee's own dip on a near-open element)
    while the raw block mode moved. The knob is fitted on `unmatched`."""
    calls = []

    def sim(entry, geo, params, **kw):
        calls.append(params["eps_r_block"])
        f_block = (3097.0 - 12.0 * (params["eps_r_block"] - 20.0)) * 1e6
        r = _fake_solve(1.634e9, in_band_max=-0.22)          # matched: the network's dip
        r["unmatched"]["f_res_hz"] = f_block
        return r

    r = calibrate_chip_surrogate(MPN, simulate=sim, max_solves=8)
    assert r["ok"] and r["converged"] and abs(r["residual_pct"]) <= 1.0, r["stop_reason"]
    assert r["residual_matched_pct"] == pytest.approx(-33.3, abs=0.1)
    assert r["meets"] == {"f_res": True, "return_loss": False}
    assert abs(r["params"]["eps_r_block"] - 73.9) < 2.0        # 3097 - 12 (eps - 20) = 2450


def test_regrade_result_reapplies_a_network_to_a_cached_solve_without_a_solver():
    from kicad_mcp.openems.chip_antenna import _grade_port, _solve_result, regrade_result
    e = resolve_entry(MPN)
    f = np.linspace(1.35e9, 3.55e9, 701)
    zp = _rlc_stand_in(f)
    raw_res = {"f_res_hz": 2.43e9, "detuning_pct": -0.8, "f_res_from": "argmin_s11_fallback",
               "r_at_res_ohm": 31.0, "bw_10db_hz": 0.0, "z_at_f0_ohm": [31.0, -256.0]}
    lay = {"feed_in_plane_mm": 4.0, "feed_unreferenced_mm": 1.8, "limb_mm": 1.6,
           "limb2_mm": 1.6, "limb3_mm": 0.0, "load_nh": 0.0, "eps_r_block": 33.8}
    g = _grade_port(e, lay, (f, zp.real, zp.imag), raw_res, matching=None,
                    f0=2.45e9, band=[2.4e9, 2.5e9], bar_db=-9.5, resonance_tol_pct=1.0)
    raw_result = _solve_result(
        e, {"h_mm": 1.0}, lay, {"stub_len_mm": 3.2}, f0=2.45e9, band=[2.4e9, 2.5e9],
        bar_db=-9.5, verdict=g["verdict"], resonance=g["resonance"],
        far={"metrics": {"radiation_efficiency": 0.5},
             "metrics_at_resonance": {"radiation_efficiency": 0.4, "freq_hz": 2.43e9},
             "farfield_at": {"freq_hz": 2.45e9}},
        engine_health={"verdict": "decayed"}, timestep_budget=None, loss_model={}, setup={},
        path="/tmp/x", sweep=(f, zp.real, zp.imag), matching=g["matching"], unmatched=None)
    assert raw_result["matching"]["applied"] is False and raw_result["unmatched"] is None
    m = regrade_result(MPN, raw_result)                      # catalog tee, from the sweep
    assert m["matching"]["applied"] and m["unmatched"]["f_res_hz"] == 2.43e9
    assert m["regraded"]["previous_f_res_hz"] == 2.43e9
    assert m["in_band"]["max_db"] > -9.5 and m["matching"]["tuned"]["meets_bar"] is True
    assert m["eta_rad"] == 0.5
    # the at-resonance far field is dropped when the graded resonance moved, not misreported
    if m["f_res_hz"] != 2.43e9:
        assert m["eta_rad_at_res"] is None and "regrade_note" in m["farfield_at"]
    back = regrade_result(MPN, m, matching=None)
    assert back["matching"]["applied"] is False and back["f_res_hz"] == 2.43e9
    assert back["in_band"]["max_db"] == pytest.approx(raw_result["in_band"]["max_db"], abs=0.01)
    with pytest.raises(ValueError, match="no port_sweep"):
        regrade_result(MPN, {"f0_hz": 2.45e9})


def test_calibration_records_the_network_it_was_graded_behind(tmp_path):
    sim, _calls = _analytic_sim()
    r = calibrate_chip_surrogate(MPN, simulate=sim, record=True,
                                 record_path=tmp_path / "cal.json")
    assert r["ok"] and r["converged"]
    assert r["rig"]["matching"] == {"applied": True, "source": "fake", "topology": "tee",
                                    "elements": ["1.0 pF series", "2.7 nH shunt",
                                                 "3.9 nH series"]}
    rec = load_calibration(MPN, path=tmp_path / "cal.json")
    assert rec["matching"]["applied"] is True and rec["measured"]["matching"]["applied"]
    assert rec["rig"]["rig_version"] == RIG_VERSION == "2270-v1"


def test_solve_stage_forwards_matching_and_warns_when_the_planes_differ(tmp_path):
    path = _record(tmp_path)
    b = emit_chip_antenna_board(MPN, tmp_path / "chip.kicad_pcb", board_mm=(50.0, 30.0))
    calls = []

    def fake(entry, geo, params, **kw):
        calls.append(kw)
        return _fake_solve(2.391e9)

    r = evaluate_chip_antenna(b["path"], MPN, "AE1", stage="solve", simulate=fake,
                              calibration_path=path, matching=None)
    assert calls[-1]["matching"] is None
    assert any("graded behind its matching network" in w for w in r["warnings"]), r["warnings"]
    assert r["user"]["matching"]["applied"] is True        # the fake's block, forwarded
    r = evaluate_chip_antenna(b["path"], MPN, "AE1", stage="solve", simulate=fake,
                              calibration_path=path)
    assert calls[-1]["matching"] == "catalog"
    assert not any("reference planes" in w for w in r["warnings"]), r["warnings"]
    assert r["evb"]["matching"]["applied"] is True and r["evb"]["unmatched"]["f_res_hz"] == 2.452e9


# --- SR-2270: the Q knobs and the raw dip width -----------------------------------------

def test_the_q_knobs_default_to_the_2223_rig_and_a_2251_record_is_stale(tmp_path):
    """Absent knobs ARE the old rig: one-cell strip at a two-cell pitch, the
    slot on the chip body's edge, a lossless block — and a solve's params
    carry the three so a record says what it was fitted on."""
    from kicad_mcp.openems.chip_antenna import STUB_WIDTH_MM
    from kicad_mcp.openems.chip_surrogate_q import BLOCK_TAN_D, SURROGATE_KNOBS
    g = evb_geometry(MPN)
    base = {"limb_mm": 1.6, "limb2_mm": 1.6, "stub_len_mm": 3.2, "eps_r_block": 33.846}
    lay = surrogate_layout(MPN, g, base)
    assert lay["strip_width_mm"] == lay["stub_width_mm"] == STUB_WIDTH_MM == 0.3
    assert lay["n_limbs"] == 5 and lay["conductor_len_mm"] == pytest.approx(20.8)
    assert lay["gcpw_gap_mm"] == pytest.approx((1.6 - lay["feed_width_mm"]) / 2.0, abs=1e-3)
    assert lay["gcpw_gap_from"] == "package rule" and lay["tan_d_block"] == BLOCK_TAN_D == 0.0
    assert SURROGATE_KNOBS[:3] == ("tan_d_block", "strip_width_mm", "gcpw_gap_mm")
    assert SURROGATE_KNOBS[3:5] == ("layers", "top_plate_mm")     # SR-2325 topology
    assert SURROGATE_KNOBS[5:] == ("feed_width_mm", "ground_side_gap_mm",
                                   "ground_under_block")       # SR-2363 coupling
    # a record from the lossless one-cell rig is stale on purpose
    path = tmp_path / "cal.json"
    path.write_text(json.dumps({"schema_version": 1, "entries": {
        "johanson-2450at18a0100001e": {"params": base, "measured": {},
                                       "rig": {"rig_version": "2251-v1"}}}}))
    rec = load_calibration(MPN, path=path)
    assert rec["stale"] and "2251-v1" in rec["stale"] and "2270-v1" in rec["stale"]


def test_a_wider_strip_keeps_one_cell_gaps_and_holds_fewer_limbs():
    """strip 0.6 mm: pitch 0.9 (0.6 + one cell), 3 limbs over the 3.2 mm body,
    every limb and connector 0.6 wide, the riser and the inter-layer square
    too; the limb must be at least the strip; the strip is one cell to the
    package width."""
    g = evb_geometry(MPN)
    base = {"limb_mm": 1.6, "limb2_mm": 1.6, "stub_len_mm": 3.2, "eps_r_block": 33.846}
    lay = surrogate_layout(MPN, g, {**base, "strip_width_mm": 0.6})
    assert lay["n_limbs"] == 3 and len(lay["meander"]) == 5
    assert lay["conductor_len_mm"] == pytest.approx(2 * (3 * 1.6 + 2 * 0.9))   # two layers
    limbs = lay["meander"][0::2]
    assert all(r[3] - r[1] == pytest.approx(0.6) and r[2] - r[0] == pytest.approx(1.6)
               for r in limbs)
    conns = lay["meander"][1::2]
    assert all(r[2] - r[0] == pytest.approx(0.6) and r[3] - r[1] == pytest.approx(0.9)
               for r in conns)
    assert lay["riser"][2] - lay["riser"][0] == pytest.approx(0.6)
    v = lay["via2"]
    assert v[2] - v[0] == pytest.approx(0.6) and v[3] - v[1] == pytest.approx(0.6)
    b = lay["block"]
    assert all(b[0] - 1e-9 <= r[0] and r[2] <= b[2] + 1e-9 and b[1] - 1e-9 <= r[1]
               and r[3] <= b[3] + 1e-9 for r in lay["meander"] + lay["meander2"])
    # the second layer's limb is clamped to the strip width, never below it
    thin = surrogate_layout(MPN, g, {**base, "limb2_mm": 0.3, "strip_width_mm": 0.6})
    assert thin["limb2_mm"] == 0.6
    with pytest.raises(ValueError, match=r"limb_mm must be in \[0.6"):
        surrogate_layout(MPN, g, {**base, "limb_mm": 0.5, "strip_width_mm": 0.6})
    with pytest.raises(ValueError, match="strip_width_mm"):
        surrogate_layout(MPN, g, {**base, "strip_width_mm": 0.2})
    with pytest.raises(ValueError, match="strip_width_mm"):
        surrogate_layout(MPN, g, {**base, "strip_width_mm": 1.7})


def test_the_feed_gap_knob_widens_the_slot_and_the_block_loss_is_named():
    from kicad_mcp.openems.chip_surrogate_q import block_kappa, block_loss_model
    g = evb_geometry(MPN)
    base = {"limb_mm": 1.6, "limb2_mm": 1.6, "stub_len_mm": 3.2, "eps_r_block": 33.846}
    auto = surrogate_layout(MPN, g, base)
    wide = surrogate_layout(MPN, g, {**base, "gcpw_gap_mm": 0.6})
    assert wide["gcpw_gap_mm"] == 0.6 and wide["gcpw_gap_from"] == "knob"
    assert (wide["channel"][2] - wide["channel"][0]) == pytest.approx(
        wide["feed_width_mm"] + 1.2, abs=1e-6)
    assert (wide["channel"][2] - wide["channel"][0]) > (auto["channel"][2] - auto["channel"][0])
    assert wide["trace"] == auto["trace"]                   # the trace itself is unchanged
    with pytest.raises(ValueError, match="gcpw_gap_mm"):
        surrogate_layout(MPN, g, {**base, "gcpw_gap_mm": 0.0})
    with pytest.raises(ValueError, match="tan_d_block"):
        surrogate_layout(MPN, g, {**base, "tan_d_block": -0.1})
    lossy = surrogate_layout(MPN, g, {**base, "tan_d_block": 0.05})
    assert lossy["tan_d_block"] == 0.05
    # constant-kappa, the substrate's own model: kappa = 2 pi f eps0 eps_r tan d
    k = block_kappa(33.846, 0.05, 2.45e9)
    assert k == pytest.approx(2 * np.pi * 2.45e9 * 8.8541878e-12 * 33.846 * 0.05, rel=1e-6)
    assert block_kappa(33.846, 0.0, 2.45e9) == 0.0
    lm = block_loss_model(lossy, 2.45e9)
    assert lm["lossless"] is False and lm["tan_delta"] == 0.05
    assert lm["kappa_s_per_m"] == pytest.approx(k) and lm["dielectric_model"] == "constant_kappa"
    assert block_loss_model(auto, 2.45e9) == {"eps_r": 33.846, "tan_delta": 0.0,
                                               "lossless": True}


def test_calibration_holds_the_knobs_through_every_solve_and_records_them(tmp_path):
    sim, calls = _analytic_sim()
    knobs = {"tan_d_block": 0.05, "strip_width_mm": 0.6}
    r = calibrate_chip_surrogate(MPN, simulate=sim, knobs=knobs, record=True,
                                 record_path=tmp_path / "cal.json")
    assert r["ok"] and r["converged"] and len(calls) >= 1
    assert all(c["tan_d_block"] == 0.05 and c["strip_width_mm"] == 0.6 for c in calls)
    assert all("gcpw_gap_mm" not in c for c in calls)          # absent = the package rule
    assert r["params"]["tan_d_block"] == 0.05 and r["params"]["strip_width_mm"] == 0.6
    with pytest.raises(ValueError, match="unknown surrogate knob"):
        calibrate_chip_surrogate(MPN, simulate=sim, knobs={"tan_d": 0.1})


def test_the_raw_dip_width_is_read_off_the_sweep_at_minus_6_and_minus_3_db():
    """A series RLC of known Q: the −6 dB width is where |Γ| = 0.501, checked
    against a brute-force fine grid; the SR-2251 stand-in (31 − j256 Ω, no dip)
    reads 0; a solve result carries both widths beside `unmatched`."""
    from kicad_mcp.openems.chip_antenna import _grade_port, _solve_result
    from kicad_mcp.openems.chip_surrogate_q import s11_dip_width
    f = np.linspace(1.35e9, 3.55e9, 701)
    r_ohm, l_h, f0 = 31.0, 8e-9, 2.45e9
    c = 1.0 / ((2 * np.pi * f0) ** 2 * l_h)
    w = 2 * np.pi * f
    z = r_ohm + 1j * (w * l_h - 1.0 / (w * c))
    d6 = s11_dip_width(f, z.real, z.imag, near_hz=f0)
    d3 = s11_dip_width(f, z.real, z.imag, level_db=-3.0, near_hz=f0)
    ff = np.linspace(1.35e9, 3.55e9, 200001)
    zz = r_ohm + 1j * (2 * np.pi * ff * l_h - 1.0 / (2 * np.pi * ff * c))
    gg = 20 * np.log10(np.abs((zz - 50) / (zz + 50)))
    brute = ff[gg <= -6.0]
    assert d6["width_hz"] == pytest.approx(brute[-1] - brute[0], rel=0.01)
    assert d6["lo_hz"] < f0 < d6["hi_hz"] and d6["min_db"] < -6
    assert d6["f_min_hz"] == pytest.approx(f0, rel=0.01)
    assert d3["width_hz"] > d6["width_hz"] and d3["level_db"] == -3.0
    assert d6["z_at_lo_ohm"][1] < 0 < d6["z_at_hi_ohm"][1]    # capacitive below, inductive above
    none = s11_dip_width(f, *(lambda zp: (zp.real, zp.imag))(_rlc_stand_in(f)), near_hz=f0)
    assert none["width_hz"] == 0.0 and none["lo_hz"] is None and none["min_db"] > -6
    e = resolve_entry(MPN)
    raw_res = {"f_res_hz": f0, "detuning_pct": 0.0, "f_res_from": "s11_minimum",
               "r_at_res_ohm": r_ohm, "bw_10db_hz": 0.0, "z_at_f0_ohm": [r_ohm, 0.0]}
    lay = {"feed_in_plane_mm": 4.0, "feed_unreferenced_mm": 1.8, "limb_mm": 1.6,
           "limb2_mm": 1.6, "limb3_mm": 0.0, "load_nh": 0.0, "eps_r_block": 33.8}
    g = _grade_port(e, lay, (f, z.real, z.imag), raw_res, matching="catalog", f0=f0,
                    band=[2.4e9, 2.5e9], bar_db=-9.5, resonance_tol_pct=1.0)
    assert g["raw_dip_6db"]["width_hz"] == d6["width_hz"]
    res = _solve_result(e, {"h_mm": 1.0}, lay, {"stub_len_mm": 3.2}, f0=f0,
                        band=[2.4e9, 2.5e9], bar_db=-9.5, verdict=g["verdict"],
                        resonance=g["resonance"], far={}, engine_health={}, timestep_budget=None,
                        loss_model={}, setup={}, path="/tmp/x", sweep=(f, z.real, z.imag),
                        matching=g["matching"], unmatched=g["unmatched"],
                        raw_dip_6db=g["raw_dip_6db"], raw_dip_3db=g["raw_dip_3db"])
    assert res["raw_dip_6db"]["width_hz"] == d6["width_hz"]
    assert res["raw_dip_3db"]["width_hz"] == d3["width_hz"]
    # a 2251-v1 layout carries no knobs: the params read back as that rig
    assert res["params"]["tan_d_block"] == 0.0 and res["params"]["strip_width_mm"] == 0.3
    assert res["params"]["gcpw_gap_mm"] is None


# --- B4: the vendor-EVB known answer, against the solver --------------------------------

@pytest.mark.openems
@pytest.mark.slow
def test_the_2450at18_surrogate_calibrates_on_its_evb(tmp_path):
    """B4 + SR-2251: the recorded calibration re-verified against the solver on
    the vendor EVB, graded behind the vendor's tee (1.0 pF series, 2.7 nH
    shunt, 3.9 nH series — ideal lumped elements at the port). Starts the
    search AT the recorded εr so an unchanged rig converges in one ~15–25 min
    solve; a drift past ±1 % costs a second.

    What is asserted is what the RECORD says was reached, not what the
    catalog wanted: ``meets.return_loss`` must agree with the record and the
    matched in-band |S11| must sit within 1 dB of it.

    MEASURED 2026-10-26 on the EVB (design/openems_584_chip_matching_2026-10-26.md
    §3; rig 2251-v1, eps_r_block 33.846, 1.41 M cells, 81 min at end_criteria
    1e-4): the raw port's block mode is a −6.0 dB dip at 2424.8 MHz
    (Z = 31 − j42 Ω; the gate's feature reads 2427.95 MHz, −0.9 %) but only
    ~25 MHz wide — Z is already 9 − j62 Ω at 2450. Through the vendor tee the
    element's feature sits at 2435.3 MHz at −3.0 dB (tracked; the tee's OWN
    dip is −8 dB at 1634 MHz on every εr), and the in-band max |S11| is
    −0.22 dB — the tee DETUNES the surrogate (raw −0.39 dB). The ideal
    L-section tuned for Z_port(2450) reaches −1.32 dB in band with 0 MHz of
    −10 dB bandwidth. So the bar (−9.5 dB) is NOT met and the residual is
    9.3 dB, and the reason is the surrogate's Q — far above the real chip's
    (≥ 9.5 dB over 100 MHz) — not the vendor's values. When the record flips
    to ``return_loss: True`` this test follows it without edits, and the
    docstring is what to update.

    MEASURED 2026-10-30, rig 2270-v1 (design/openems_2270_chip_surrogate_q_2026-10-29.md
    §4–5): the record is the slot-1.0 mm point of the Q ladder — ``params``
    carry the knobs (``tan_d_block 0.0``, ``strip_width_mm 0.3``,
    ``gcpw_gap_mm 1.0``), the search holds them. Raw block mode 2435.3 MHz
    (−0.6 %), a −8.15 dB dip with R = 50.3 Ω at 2434.3 MHz, 18.1 MHz wide at
    −6 dB (the 2251-v1 record only touched −6.0 dB); through the tee the
    in-band max is −0.85 dB — the bar is still NOT met, the element's Q is the
    stacked meander's and the slot only coupled it better. Block loss was
    measured monotone wrong (tan δ 0.01 shallows the dip, 0.05 erases it) and
    a 0.6 mm strip has no mode in the window at this εr."""
    from tests.conftest import require_openems_solver_run
    rec = load_calibration(MPN)
    assert rec is not None and rec["stale"] is None, (
        "no current recorded calibration (a SR-2270 re-record on rig 2270-v1 is required)")
    assert rec["meets"]["f_res"] is True and abs(rec["residual_pct"]) <= 1.0
    assert (rec.get("matching") or {}).get("applied") is True, (
        "the record must be graded behind the vendor network (SR-2251)")
    knobs = {k: rec["params"].get(k) for k in ("tan_d_block", "strip_width_mm", "gcpw_gap_mm")
             if rec["params"].get(k) is not None}
    r = calibrate_chip_surrogate(MPN, max_solves=2, eps_r_start=rec["params"]["eps_r_block"],
                                 end_criteria=1e-4, record=True, knobs=knobs,
                                 record_path=tmp_path / "cal.json")
    require_openems_solver_run(r)
    assert r["converged"], (r["stop_reason"], r["residual_pct"], r["history"])
    assert abs(r["residual_pct"]) <= 1.0
    m = r["measured"]
    assert_run_healthy(m)                       # #257: grade the run first
    assert m["matching"]["applied"] is True and m["matching"]["topology"] == "tee"
    assert [x["label"] for x in m["matching"]["elements"]] == ["1.0 pF", "2.7 nH", "3.9 nH"]
    assert m["in_band"]["bar_db"] == -9.5
    rec_ib = rec["measured"]["in_band"]["max_db"]
    assert m["in_band"]["max_db"] == pytest.approx(rec_ib, abs=1.0), (
        f"the matched in-band |S11| moved more than 1 dB from the record "
        f"({m['in_band']['max_db']} vs {rec_ib} dB)")
    assert r["meets"]["return_loss"] is rec["meets"]["return_loss"], (
        f"return_loss {r['meets']['return_loss']} disagrees with the record "
        f"{rec['meets']['return_loss']} — re-record the calibration and update the "
        f"design note (a flip to True is a better surrogate; say what changed)")
    # The raw element still reflects nearly everything — the match is the
    # network's doing, and `unmatched` keeps that visible.
    assert m["unmatched"]["in_band"]["max_db"] > -1.5
    # SR-2346: behind the tee the graded resonance can land ON f0 (2270-v1 does);
    # then the f0 pattern is the resonance's and the twin is not evaluated.
    if m["farfield_at"]["is_resonance"]:
        assert m["eta_rad_at_res"] is None
        eta_res = m["eta_rad"]
    else:
        eta_res = m["eta_rad_at_res"]
    assert eta_res is not None and 0.0 < eta_res <= 1.0
    assert abs(r["params"]["eps_r_block"] - rec["params"]["eps_r_block"]) < 10.0, (
        "the rig moved: the recorded εr no longer lands the EVB within ±1 %")
