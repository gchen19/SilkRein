"""Issue SR-2415 — the lumped L-match at the feed as the IFA's second match knob.

Brief B (Wi-Fi 5, 5.15–5.85 GHz on 1.0 mm FR4) stops at R ≈ 100 Ω, X ≈ 0 at
the dip, 32 % covered; the one tap step from there lands in the 5 Ω stub
mode (SR-2321). These tests drive the arithmetic on a sweep FITTED to B's
recorded numbers — the round-2 run's own sweep is not on disk (its solve
dirs were pruned, SR-2366, and the sidecar predates ``band_trace``), so a
series-RLC with R = 105 Ω, Q = 1.6, f_res 5.31 GHz stands in: −9.0 dB at the
dip, −7.95 dB at 5.83 GHz, 0 % covered at −10 dB, as the 10-26 gate read it
(−8.96 / −7.81). The real sweep's numbers are in
``design/openems_2415_lumped_match_2026-11-05.md``. Then ``tune_ifa`` with
the solver stubbed, the emitted board's parts read back by the gate, and
the eval grader. No openEMS solve runs.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

import kicad_mcp.openems.ifa_tune as _IFA
from kicad_mcp.analysis.pdn_parse import _parse_pcb
from kicad_mcp.openems.antenna_gate import (
    check_antenna_verdicts,
    pcb_sha256,
    write_verdict_sidecar,
)
from kicad_mcp.openems.chip_matching import cascade_input_impedance
from kicad_mcp.openems.ifa_coverage import band_coverage, with_series_element
from kicad_mcp.openems.ifa_geometry import emit_ifa_board
from kicad_mcp.openems.ifa_lumped_match import (
    MATCH_PROPERTY,
    apply_lumped_match,
    gate_match_view,
    grade_network_on_sweep,
    l_match_candidates,
    lumped_match_block,
    match_network_from_board,
    sweep_of,
)
from kicad_mcp.openems.ifa_tune import tune_ifa
from tests.test_openems_ifa import _dims, _layout
from tests.util.rebind import rebind_everywhere

F0 = 5.5e9
BAND = (5.15e9, 5.85e9)
BAR = -10.0
R_B, Q_B, F_RES_B = 105.0, 1.6, 5.31e9


def _b_sweep(n=201, r=R_B, q=Q_B, f_res=F_RES_B):
    f = np.linspace(0.6 * F0, 1.4 * F0, n)
    x = r * q * (f / f_res - f_res / f)
    return f, r + 1j * x


def _b_resonance(**kw):
    f, z = _b_sweep(**kw)
    with np.errstate(divide="ignore"):
        s = 20 * np.log10(np.maximum(np.abs((z - 50) / (z + 50)), 1e-12))
    k = int(np.argmin(s))
    return {"f_res_hz": float(f[k]), "r_at_res_ohm": float(z[k].real),
            "x_at_res_ohm": float(z[k].imag), "s11_at_f0_db": float(s[np.argmin(abs(f - F0))]),
            "band_trace": {"f_hz": f.tolist(), "s11_db": s.tolist(),
                           "re_z_ohm": z.real.tolist(), "im_z_ohm": z.imag.tolist()}}


# --- the arithmetic ----------------------------------------------------------

def test_bare_b_reads_as_the_gate_did():
    f, z = _b_sweep()
    g = grade_network_on_sweep(f, z, [], f0_hz=F0, band_hz=BAND, bar_db=BAR)
    assert g["covered_frac"] == 0.0
    assert g["min_db"] == pytest.approx(-9.0, abs=0.1)
    assert g["worst_db"] == pytest.approx(-7.95, abs=0.1)


def test_the_cascade_generalizes_the_one_element_case():
    """SR-2192's ``with_series_element`` is the 1-element special case of the
    ABCD cascade this module reuses from SR-2251."""
    f, z = _b_sweep()
    one = with_series_element(f, z.real, z.imag, kind="inductor", value=1.5e-9)
    two = cascade_input_impedance(f, z, [{"role": "series", "kind": "L", "value_si": 1.5e-9}])
    assert np.allclose(one["im_z_ohm"], np.imag(two)) and np.allclose(one["re_z_ohm"], np.real(two))


def test_b_point_yields_two_l_sections_shunt_across_the_antenna():
    f, z = _b_sweep()
    c = l_match_candidates(f, z, f0_hz=F0, band_hz=BAND, bar_db=BAR)
    assert c["ok"] and len(c["candidates"]) == 2
    for cand in c["candidates"]:
        roles = [e["role"] for e in cand["elements"]]
        assert roles == ["series", "shunt"]           # R_load > 50: shunt at the antenna
        assert cand["orientation"] == "shunt_at_antenna"
        assert cand["buildable_0402"] is True
        assert cand["matched"]["covered_frac"] > 0.9
        assert cand["network"]["q_loaded"] == pytest.approx(math.sqrt(R_B / 50 - 1), abs=0.01)
    kinds = {tuple(e["kind"] for e in cand["elements"]) for cand in c["candidates"]}
    assert kinds == {("L", "C"), ("C", "L")}          # lowpass and highpass


def test_the_block_names_the_residual_and_both_figures():
    b = lumped_match_block(_b_resonance(), f0_hz=F0, band_hz=BAND, bar_db=BAR, rig="polish")
    assert b["ok"] and b["available"] and b["applied"] is False
    assert b["residual"] == "R"                       # X ≈ 0 at the dip, R = 105
    assert b["bare"]["covered_frac"] == 0.0
    assert b["matched"]["covered_frac"] > b["bare"]["covered_frac"]
    assert b["matched"]["s11_at_f0_db"] < -20
    assert abs(b["matched"]["z_at_f0_ohm"][0] - 50) < 5
    assert len(b["elements"]) == 2 and b["topology"] == "l"
    assert "verify_match=True" in b["detail"] and "polish rig" in b["from"]
    assert b["verified"] is None and "ideal" in b["caveat"]
    assert "candidates" in b and b["candidates"][0]["elements"] == b["elements"]


def test_a_solve_without_a_sweep_says_so():
    b = lumped_match_block({"f_res_hz": F0}, f0_hz=F0, band_hz=BAND, bar_db=BAR)
    assert b["available"] is False and "band_trace" in b["reason"]


def test_a_low_r_point_puts_the_shunt_at_the_source():
    """Brief C/D's side of the window: R below 50 wants the shunt across
    the source, so the emitter must handle both orientations."""
    f, z = _b_sweep(r=12.0, q=3.0)
    c = l_match_candidates(f, z, f0_hz=F0, band_hz=BAND, bar_db=BAR)
    assert c["ok"]
    assert all(cand["orientation"] == "shunt_at_source"
               for cand in c["candidates"])


# --- through tune_ifa, solver stubbed ---------------------------------------

def _fake(*, calls: list, r=R_B, converge=False):
    """Every solve returns B's sweep (R fixed); arm steps land on f0 when
    ``converge`` so the run can be made to meet its objective or not."""
    def fake(*, f0_hz, arm_mm=None, feed_frac=0.25, sim_dir=None, **kw):
        calls.append({"arm_mm": arm_mm, "feed_frac": feed_frac, "sim_dir": sim_dir,
                      "mesher": kw.get("mesher"), "band_trace": kw.get("band_trace")})
        res = _b_resonance(r=r, f_res=(f0_hz if converge else F_RES_B))
        tr = res["band_trace"]
        cov = band_coverage(tr["f_hz"], tr["s11_db"], bar_db=BAR, band_hz=BAND, f0_hz=f0_hz)
        det = 100 * (res["f_res_hz"] / f0_hz - 1)
        res.update({"detuning_pct": det, "s11_min_db": min(tr["s11_db"]),
                    "bw_10db_hz": cov.get("bandwidth_at_bar_hz") or 0.0,
                    "f_res_from": "s11_minimum", "resonance_in_window": True,
                    "passive_ok": True, "coverage": cov, "z_at_f0_ohm": [r, 0.0]})
        return {"ok": True, "iter": 0, "layout": {"feed_arc_mm": feed_frac * (arm_mm or 8.0)},
                "dims": {"arm_mm": arm_mm or 8.0, "height_mm": 4.0, "trace_width_mm": 0.6,
                         "feed_offset_mm": feed_frac * (arm_mm or 8.0)},
                "setup": {"mesher": kw.get("mesher", "tuner"), "cells": 1000},
                "control": {"passed": True, "checks": []},
                "resonance": res, "sim_path": sim_dir}
    return fake


TUNE = {"f0_hz": F0, "max_iter": 3, "tol_pct": 1.0, "arm_mm": 8.0, "feed_frac": 0.3,
        "height_mm": 4.0, "trace_width_mm": 0.6, "gnd_width_mm": 50.0, "gnd_len_mm": 30.0,
        "band_hz": BAND, "s11_max_db": BAR}


def test_an_unmet_objective_carries_the_block_and_leads_the_stop_reason(monkeypatch):
    calls: list = []
    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", _fake(calls=calls))
    t = tune_ifa(**TUNE)
    assert t["ok"] and t["converged"] is False
    assert all(c["band_trace"] is True for c in calls)       # the sweep is kept
    b = t["lumped_match"]
    assert b["ok"] and b["residual"] == "R" and len(b["elements"]) == 2
    assert t["stop_reason"].startswith("LUMPED MATCH")
    assert t.get("matched_verified") is None                  # not asked for
    n = len(calls)
    assert t["solves"] == n


def test_a_met_objective_carries_no_block(monkeypatch):
    calls: list = []
    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", _fake(calls=calls, r=50.0, converge=True))
    t = tune_ifa(**TUNE)
    assert t["ok"] and t["converged"] is True, t.get("stop_reason")
    assert "lumped_match" not in t


def test_the_knob_can_be_turned_off(monkeypatch):
    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", _fake(calls=[]))
    t = tune_ifa(lumped_match=False, **TUNE)
    assert t["ok"] and "lumped_match" not in t
    assert "LUMPED MATCH" not in t["stop_reason"]


def test_verify_match_spends_one_solve_on_the_verdict_mesh_and_grades_it(monkeypatch):
    calls: list = []
    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", _fake(calls=calls))
    base = tune_ifa(sim_dir="/tmp/x", **TUNE)
    n0 = len(calls)
    calls.clear()
    t = tune_ifa(sim_dir="/tmp/x", verify_match=True, **TUNE)
    assert len(calls) == n0 + 1                               # exactly one more solve
    last = calls[-1]
    assert last["mesher"] == "gate" and last["sim_dir"].endswith("verify_match_i0")  # SR-2366 layout
    assert "wall_s" in t["history"][-1]                       # SR-2366: solver_time sums it
    assert last["arm_mm"] == pytest.approx(base["best"]["dims"]["arm_mm"])
    v = t["lumped_match"]["verified"]
    assert v["ok"] is True and v["elements"] == t["lumped_match"]["elements"]
    # the stub returns the same sweep, so the arithmetic and the solve agree
    assert v["gap_db_at_f0"] == pytest.approx(0.0, abs=0.01) and v["agree_within_1db"]
    assert v["matched"]["covered_frac"] > 0.9 and v["bare"]["covered_frac"] == 0.0
    assert v["passed"] is True and v["reasons"] == []
    assert t["matched_verified"] is True
    assert t["history"][-1]["rig"] == "verify_match" and t["solves"] == len(t["history"])


def test_verify_match_reuses_a_polished_best_instead_of_a_deterministic_resolve(monkeypatch):
    """MEASURED on B (2026-11-05): the re-solve of a polished best returned the
    same 1,646,892 cells and the same sweep to the bit — gap 0.00 dB. So a
    best already on the verdict rig is re-graded, not re-solved."""
    calls: list = []
    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", _fake(calls=calls))
    pol = {"polish_res_fine_mm": 0.3, "polish_res_bg_mm": 1.5, "polish_max_iter": 1}
    tune_ifa(**TUNE, **pol)
    n0 = len(calls)
    calls.clear()
    t = tune_ifa(verify_match=True, **TUNE, **pol)
    assert t["polish"]["ok"] and t["best"]["setup"]["mesher"] == "gate"
    assert len(calls) == n0                                   # no solve spent
    v = t["lumped_match"]["verified"]
    assert v["ok"] and v["solve_reused"] is True and "gate on the emitted board" in v["note"]
    assert v["passed"] is True and t["matched_verified"] is True
    assert v["gap_db_at_f0"] == 0.0
    assert all(h.get("rig") != "verify_match" for h in t["history"])


# --- the board carries the parts, the gate reads them back -------------------

def _result():
    d = _dims()
    return {"dims": d, "layout": _layout(d),
            "setup": {"eps_r": 4.4, "h_mm": 0.8, "f0_hz": F0},
            "loss_model": {"loss_tangent": 0.02}}


def _block():
    return lumped_match_block(_b_resonance(), f0_hz=F0, band_hz=BAND, bar_db=BAR)


def test_the_bare_board_is_unchanged_and_the_matched_one_only_adds(tmp_path):
    bare = emit_ifa_board(_result(), tmp_path / "bare.kicad_pcb")
    matched = emit_ifa_board(_result(), tmp_path / "m.kicad_pcb", lumped_match=_block())
    assert bare["match"] is None
    assert matched["match"]["topology"] == "l" and len(matched["match"]["parts"]) == 2
    a = Path(bare["path"]).read_text().splitlines()
    b = Path(matched["path"]).read_text().splitlines()
    # every bare line survives in order; the match only adds
    it = iter(b)
    assert all(any(line == x for x in it) for line in a)
    assert '(net 3 "RF_IN")' in "\n".join(b) and MATCH_PROPERTY in "\n".join(b)


def test_the_series_part_straddles_the_port_plane(tmp_path):
    out = emit_ifa_board(_result(), tmp_path / "m.kicad_pcb", lumped_match=_block())
    pcb = _parse_pcb(out["path"])
    names = pcb["net_names"]
    x_port, y_port = out["port"]["at"]
    by_ref: dict = {}
    for (ref, num), pad in pcb["pads"].items():
        by_ref.setdefault(ref, {})[num] = pad
    series = next(p for p in out["match"]["parts"] if p["role"] == "series")
    shunt = next(p for p in out["match"]["parts"] if p["role"] == "shunt")
    s1, s2 = by_ref[series["ref"]]["1"], by_ref[series["ref"]]["2"]
    # pad 2 (RF_ANT) on the strip just above the plane, pad 1 (RF_IN) behind it
    assert names[s2.net_id] == "RF_ANT" and names[s1.net_id] == "RF_IN"
    assert s2.world_at[0] == pytest.approx(x_port) and s1.world_at[0] == pytest.approx(x_port)
    assert y_port < s2.world_at[1] < y_port + 0.6
    assert s1.world_at[1] < y_port - 0.3
    # the shunt: pad 1 on the strip edge (RF_ANT), pad 2 on the ground via
    h1, h2 = by_ref[shunt["ref"]]["1"], by_ref[shunt["ref"]]["2"]
    assert names[h1.net_id] == "RF_ANT" and names[h2.net_id] == "GND"
    half_w = out["port"]["width_mm"] / 2.0
    assert x_port < h1.world_at[0] < x_port + half_w
    assert h2.world_at[0] > x_port + half_w
    assert h1.world_at[1] > y_port                              # shunt_at_antenna
    assert any(abs(v.at[0] - h2.world_at[0]) < 1e-6
               and abs(v.at[1] - h2.world_at[1]) < 1e-6
               and names.get(v.net_id) == "GND" for v in pcb["vias"])


def test_the_gate_reads_the_network_back_in_source_to_antenna_order(tmp_path):
    blk = _block()
    out = emit_ifa_board(_result(), tmp_path / "m.kicad_pcb", lumped_match=blk)
    net = match_network_from_board(out["path"], "AE1")
    assert net is not None and net["source"] == "board" and net["topology"] == "l"
    assert [(e["role"], e["kind"]) for e in net["elements"]] == \
        [(e["role"], e["kind"]) for e in blk["elements"]]
    assert [e["value_si"] for e in net["elements"]] == pytest.approx(
        [e["value_si"] for e in blk["elements"]])
    assert [p["value"] for p in net["parts"]] == [e["label"] for e in blk["elements"]]
    assert match_network_from_board(out["path"], "AE2") is None
    bare = emit_ifa_board(_result(), tmp_path / "bare.kicad_pcb")
    assert match_network_from_board(bare["path"], "AE1") is None


def test_the_gate_grades_the_matched_figure_with_the_bare_beside_it(tmp_path):
    from kicad_mcp.openems.antenna_gate import antenna_verdict
    out = emit_ifa_board(_result(), tmp_path / "m.kicad_pcb", lumped_match=_block())
    f, z = _b_sweep()
    zf = {"freq_hz": f.tolist(), "re": z.real.tolist(), "im": z.imag.tolist()}
    bare = antenna_verdict(f, z.real, z.imag, f0_hz=F0, band_hz=list(BAND), s11_max_db=BAR)
    assert bare["passed"] is False
    v = gate_match_view(out["path"], "AE1", "board", zf, f0_hz=F0, band_hz=list(BAND),
                        z0=50.0, s11_max_db=BAR, resonance_tol_pct=5.0, bare_verdict=bare)
    assert v is not None and v["match"] == "lumped"
    assert v["verdict"]["passed"] is True
    assert v["bare"]["passed"] is False and v["bare"]["s11"] == bare["s11"]
    assert v["block"]["source"] == "board" and abs(v["block"]["z_in_at_f0_ohm"][0] - 50) < 5
    # opting out, and a caller's network as SR-2251 spells it
    assert gate_match_view(out["path"], "AE1", None, zf, f0_hz=F0, band_hz=list(BAND),
                           z0=50.0, s11_max_db=BAR, resonance_tol_pct=5.0,
                           bare_verdict=bare) is None
    c = gate_match_view(out["path"], "AE1", "1.5 nH series, 0.33 pF shunt", zf, f0_hz=F0,
                        band_hz=list(BAND), z0=50.0, s11_max_db=BAR,
                        resonance_tol_pct=5.0, bare_verdict=bare)
    assert c["block"]["source"] == "caller" and c["verdict"]["passed"] is True


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli absent")
def test_kicad_drc_sees_no_new_error_class_from_the_parts(tmp_path):
    def drc(path):
        out = tmp_path / (Path(path).stem + ".drc.json")
        subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-error",
                        "-o", str(out), path], capture_output=True, text=True,
                       timeout=180, check=False)
        doc = json.loads(out.read_text())
        return (sorted(v["type"] for v in doc.get("violations", [])),
                doc.get("unconnected_items", []))
    bare = emit_ifa_board(_result(), tmp_path / "bare.kicad_pcb")
    matched = emit_ifa_board(_result(), tmp_path / "m.kicad_pcb", lumped_match=_block())
    vb, _ = drc(bare["path"])
    vm, unconnected = drc(matched["path"])
    assert set(vm) <= set(vb), (vb, vm)
    assert unconnected == []


def test_the_match_parts_do_not_claim_kicads_library_footprints(tmp_path):
    """SR-2527: the pads are this module's simplified land pattern, so the id
    is ``kicad_mcp:`` on the board and in the BOM view alike."""
    matched = emit_ifa_board(_result(), tmp_path / "m.kicad_pcb", lumped_match=_block())
    text = Path(matched["path"]).read_text()
    assert "Capacitor_SMD:" not in text and "Inductor_SMD:" not in text
    ids = {p["footprint"] for p in matched["match"]["parts"]}
    assert ids == {"kicad_mcp:C_0402_1005Metric", "kicad_mcp:L_0402_1005Metric"}
    for fp in ids:
        assert f'(footprint "{fp}"' in text


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli absent")
def test_kicad_drc_reports_no_lib_footprint_mismatch_on_a_matched_board(tmp_path):
    """SR-2527 (round 4 B): two ``lib_footprint_mismatch`` warnings took a
    gate-passing board past the scenario's ``drc_max_violations``. Warnings
    are invisible to the --severity-error test above, so this one asks for
    every severity; the matched board may add no violation TYPE at all."""
    def types(path):
        out = tmp_path / (Path(path).stem + ".all.json")
        subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                        "-o", str(out), path], capture_output=True, text=True,
                       timeout=180, check=False)
        return sorted(v["type"] for v in json.loads(out.read_text()).get("violations", []))
    bare = emit_ifa_board(_result(), tmp_path / "bare.kicad_pcb")
    matched = emit_ifa_board(_result(), tmp_path / "m.kicad_pcb", lumped_match=_block())
    vb, vm = types(bare["path"]), types(matched["path"])
    assert "lib_footprint_mismatch" not in vm, vm
    assert set(vm) <= set(vb), (vb, vm)


# --- fab's checker and the eval grader --------------------------------------

def _pads(*nets):
    return " ".join(f'(pad "{k}" smd rect (at {k} 0) (size 0.6 0.6) (layers "F.Cu") (net "{n}"))'
                    for k, n in enumerate(nets, 1))


def _match_fp(ref, value, role, kind, si, order, nets):
    props = {"Reference": ref, "Value": value, "Antenna_Match_Of": "AE1",
             "Antenna_Match_Role": role, "Antenna_Match_Kind": kind,
             "Antenna_Match_Value_SI": si, "Antenna_Match_Order": order}
    return '(footprint "x" ' + " ".join(
        f'(property "{k}" "{v}")' for k, v in props.items()) + f" {_pads(*nets)})"


#: A board with the match ``_record`` says was graded: fab compares the two (#636).
_MATCHED_BOARD = ("(kicad_pcb (version 20241229) "
                  f'(footprint "a" (property "Reference" "AE1") {_pads("RF_ANT", "GND")}) '
                  + _match_fp("L1", "1.5nH", "series", "L", "1.5e-09", 0, ("RF_IN", "RF_ANT"))
                  + _match_fp("C1", "0.33pF", "shunt", "C", "3.3e-13", 1, ("RF_ANT", "GND"))
                  + ")\n")


def _record(pcb: Path, *, passed, match="lumped", bare_passed=False):
    rep = {"ok": True, "antenna_ref": "AE1", "f0_hz": F0, "band_hz": list(BAND),
           "thresholds": {"s11_max_db": BAR, "resonance_tol_pct": 5.0},
           "passed": passed, "reasons": [] if passed else ["in-band |S11| reaches -7.9 dB"],
           "pcb_sha256": pcb_sha256(pcb), "rules": {}, "candidates": [], "rule_findings": [],
           "sim_warnings": [], "s11": {"in_band_max_db": -12.0 if passed else -7.9},
           "resonance": {"detuning_pct": 0.3}, "match": match,
           "loss_model": {"copper_conductivity_s_per_m": 5.8e7}}
    if match == "lumped":
        rep["lumped_match"] = {"applied": True, "source": "board", "topology": "l",
                               "elements": [{"role": "series", "kind": "L", "value_si": 1.5e-9,
                                             "label": "1.5nH"},
                                            {"role": "shunt", "kind": "C", "value_si": 3.3e-13,
                                             "label": "0.33pF"}],
                               "parts": [{"ref": "L1", "value": "1.5nH"},
                                         {"ref": "C1", "value": "0.33pF"}]}
        rep["bare"] = {"passed": bare_passed, "reasons": [] if bare_passed else ["bare refused"],
                       "s11": {"in_band_max_db": -7.9}}
    write_verdict_sidecar(pcb, rep)
    return rep


def test_fab_s_checker_says_which_figure_passed(tmp_path):
    pcb = tmp_path / "m.kicad_pcb"
    pcb.write_text(_MATCHED_BOARD)
    _record(pcb, passed=True)
    r = check_antenna_verdicts(pcb, [{"ref": "AE1", "f0_hz": F0}])
    row = r["antennas"][0]
    assert r["ok"] and row["status"] == "passed"
    assert row["match"] == "lumped" and row["passed_on"] == "lumped" and row["bare_passed"] is False
    assert "1.5nH series" in row["detail"] and "bare port refused" in row["detail"]
    assert row["lumped_match"]["parts"][0]["ref"] == "L1"
    _record(pcb, passed=True, match="none")
    row = check_antenna_verdicts(pcb, [{"ref": "AE1", "f0_hz": F0}])["antennas"][0]
    assert row["match"] == "none" and "passed_on" not in row


def _eval_run(tmp_path: Path, *, passed=True, bare_passed=False):
    run = tmp_path / "run"
    work = run / "workdir"
    work.mkdir(parents=True)
    pcb = work / "wifi5_ifa.kicad_pcb"
    pcb.write_text(_MATCHED_BOARD)
    _record(pcb, passed=passed, bare_passed=bare_passed)
    (work / "wifi5_ifa.ifa_result.json").write_text(json.dumps(
        {"schema": "kicad_mcp.ifa_result/1", "pcb": str(pcb), "pcb_sha256": pcb_sha256(pcb),
         "result": {"ok": True, "best": {
             "control": {"checks": [{"name": "matched_at_f0", "pass": True}]},
             "resonance": {"f_res_hz": F0, "bw_10db_hz": 7e8}}}}))
    (run / "transcript.jsonl").write_text("")
    return run, work


def _grade():
    import sys
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "evals"))
    import grade
    return grade, root


def test_the_grader_records_the_figure_and_honours_the_briefs_call(tmp_path):
    grade, _root = _grade()
    rubric = {"board": "wifi5_ifa.kicad_pcb", "antenna_ref": "AE1", "f0_hz": F0,
              "band_hz": list(BAND), "s11_max_db": BAR}
    run, work = _eval_run(tmp_path)
    layer = grade.grade_antenna(run, work, rubric)
    by = {c["check"]: c for c in layer["checks"]}
    assert layer["match"] == "lumped" and layer["passed_on"] == "lumped"
    assert layer["lumped_match_allowed"] is True and by["gate verdict"]["pass"] is True
    assert layer["lumped_match"]["parts"][1]["value"] == "0.33pF"
    # the brief refuses a lumped match: the BARE port is what is graded
    layer = grade.grade_antenna(run, work, {**rubric, "lumped_match_allowed": False})
    by = {c["check"]: c for c in layer["checks"]}
    assert by["gate verdict"]["pass"] is False and "bare" in by["gate verdict"]["expected"]
    assert layer["pass"] is False
    assert "lumped_match_allowed" in grade.RUBRIC_SCHEMA["antenna"]


def test_the_six_antenna_scenarios_declare_the_key_and_lint_clean():
    grade, root = _grade()
    files = sorted((root / "evals" / "scenarios").glob("antenna_ifa_*.json"))
    assert len(files) == 6
    for p in files:
        spec = json.loads(p.read_text())
        assert spec["rubric"]["antenna"]["lumped_match_allowed"] is True, p.name
        assert grade.validate_scenario(spec) == [], p.name


def test_sweep_of_refuses_a_malformed_trace():
    assert sweep_of(None) is None
    assert sweep_of({"band_trace": {"f_hz": [1, 2, 3], "re_z_ohm": [1, 2]}}) is None
    assert apply_lumped_match({"ok": False}, f0_hz=F0) is None


def _fail_matched_at_f0(work: Path, extra_failed: str | None = None):
    side = work / "wifi5_ifa.ifa_result.json"
    doc = json.loads(side.read_text())
    checks = [{"name": "matched_at_f0", "pass": False},
              {"name": "no_dropped_primitives", "pass": extra_failed is None}]
    doc["result"]["best"]["control"]["checks"] = checks
    doc["result"]["best"]["resonance"]["s11_at_f0_db"] = -6.46
    side.write_text(json.dumps(doc))


def test_a_lumped_pass_is_not_failed_on_the_bare_antennas_matched_at_f0(tmp_path):
    """SR-2528 (round 4 B): the match is on the board BECAUSE the bare antenna
    missed -10 dB at f0, so that check fails on every matched board. A gate
    PASS behind an allowed match waives it, on the record."""
    grade, _root = _grade()
    rubric = {"board": "wifi5_ifa.kicad_pcb", "antenna_ref": "AE1", "f0_hz": F0,
              "band_hz": list(BAND), "s11_max_db": BAR}
    run, work = _eval_run(tmp_path)
    _fail_matched_at_f0(work)
    layer = grade.grade_antenna(run, work, rubric)
    row = {c["check"]: c for c in layer["checks"]}["synthesizer control checks"]
    assert row["pass"] is True and row["actual"]["failed"] == []
    assert row["actual"]["waived"]["matched_at_f0"]["bare_s11_at_f0_db"] == -6.46
    assert layer["pass"] is True
    # the brief refuses the match: nothing is waived
    layer = grade.grade_antenna(run, work, {**rubric, "lumped_match_allowed": False})
    row = {c["check"]: c for c in layer["checks"]}["synthesizer control checks"]
    assert row["pass"] is False and row["actual"]["failed"] == ["matched_at_f0"]
    assert "waived" not in row["actual"]


def test_the_waiver_covers_only_the_bare_checks_and_only_a_lumped_pass(tmp_path):
    grade, _root = _grade()
    rubric = {"board": "wifi5_ifa.kicad_pcb", "antenna_ref": "AE1", "f0_hz": F0,
              "band_hz": list(BAND), "s11_max_db": BAR}
    # another control check failing still fails the row
    run, work = _eval_run(tmp_path / "a")
    _fail_matched_at_f0(work, extra_failed="no_dropped_primitives")
    row = {c["check"]: c for c in grade.grade_antenna(run, work, rubric)["checks"]}[
        "synthesizer control checks"]
    assert row["pass"] is False and row["actual"]["failed"] == ["no_dropped_primitives"]
    # the gate REFUSED behind the match: the bare miss stands
    run, work = _eval_run(tmp_path / "b", passed=False)
    _fail_matched_at_f0(work)
    row = {c["check"]: c for c in grade.grade_antenna(run, work, rubric)["checks"]}[
        "synthesizer control checks"]
    assert row["pass"] is False and row["actual"]["failed"] == ["matched_at_f0"]


def _fail_reactance_at_the_dip(work: Path, extra_failed: str | None = None):
    """The height knob's check (SR-2272) failing on the bare antenna, as on
    round 6 B (SR-2759): X at the dip +15.9 Ω against a 10 Ω tolerance."""
    side = work / "wifi5_ifa.ifa_result.json"
    doc = json.loads(side.read_text())
    doc["result"]["best"]["control"]["checks"] = [
        {"name": "matched_at_f0", "pass": True},
        {"name": "series_reactance_zeroed_at_the_dip", "pass": False,
         "detail": "X at the dip = +15.9 Ω (tol 10 Ω); height 4 -> 4 mm"},
        {"name": "no_dropped_primitives", "pass": extra_failed is None}]
    doc["result"]["best"]["resonance"]["x_at_res_ohm"] = 15.871
    side.write_text(json.dumps(doc))


def test_a_lumped_pass_is_not_failed_on_the_bare_reactance_at_the_dip(tmp_path):
    """SR-2759: ``series_reactance_zeroed_at_the_dip`` grades the BARE antenna,
    like ``matched_at_f0``. A gate PASS behind an allowed match waives it on
    the record; a disallowed match, a refused gate, or another failing check
    leaves the row failed."""
    grade, _root = _grade()
    rubric = {"board": "wifi5_ifa.kicad_pcb", "antenna_ref": "AE1", "f0_hz": F0,
              "band_hz": list(BAND), "s11_max_db": BAR}
    run, work = _eval_run(tmp_path / "pass")
    _fail_reactance_at_the_dip(work)
    layer = grade.grade_antenna(run, work, rubric)
    row = {c["check"]: c for c in layer["checks"]}["synthesizer control checks"]
    assert row["pass"] is True and row["actual"]["failed"] == []
    w = row["actual"]["waived"]["series_reactance_zeroed_at_the_dip"]
    assert w["bare_x_at_res_ohm"] == 15.871 and "+15.9" in w["check_detail"]
    assert "matched_at_f0" not in row["actual"]["waived"]   # it passed
    assert layer["pass"] is True
    # the brief refuses the match: nothing is waived
    layer = grade.grade_antenna(run, work, {**rubric, "lumped_match_allowed": False})
    row = {c["check"]: c for c in layer["checks"]}["synthesizer control checks"]
    assert row["actual"]["failed"] == ["series_reactance_zeroed_at_the_dip"]
    assert "waived" not in row["actual"]
    # the gate REFUSED behind the match: the bare residual stands
    run, work = _eval_run(tmp_path / "refused", passed=False)
    _fail_reactance_at_the_dip(work)
    row = {c["check"]: c for c in grade.grade_antenna(run, work, rubric)["checks"]}[
        "synthesizer control checks"]
    assert row["pass"] is False
    assert row["actual"]["failed"] == ["series_reactance_zeroed_at_the_dip"]
    # another control check failing still fails the row
    run, work = _eval_run(tmp_path / "other")
    _fail_reactance_at_the_dip(work, extra_failed="no_dropped_primitives")
    row = {c["check"]: c for c in grade.grade_antenna(run, work, rubric)["checks"]}[
        "synthesizer control checks"]
    assert row["pass"] is False and row["actual"]["failed"] == ["no_dropped_primitives"]


def test_round6_b_replays_as_a_pass_with_both_bare_checks_waived(tmp_path):
    """SR-2759 replay: round 6 B's own board, gate record and synthesizer
    sidecar (run 20261116_035120Z, main 32f19006) under its scenario's
    rubric. The gate passed 100 % / -13.71 dB behind 0.51 pF + 3 nH; the
    scorecard failed on the bare X at the dip. Graded now, the layer passes
    with both bare checks waived and their figures recorded."""
    grade, root = _grade()
    fx = Path(__file__).parent / "fixtures" / "openems_2759"
    work = tmp_path / "run" / "workdir"
    work.mkdir(parents=True)
    for name in ("wifi5_ifa.kicad_pcb", "wifi5_ifa.antenna_verdict.json",
                 "wifi5_ifa.ifa_result.json"):
        (work / name).write_bytes((fx / name).read_bytes())
    (work.parent / "transcript.jsonl").write_text("")
    spec = json.loads((root / "evals" / "scenarios" / "antenna_ifa_wifi5.json").read_text())
    layer = grade.grade_antenna(work.parent, work, spec["rubric"]["antenna"])
    assert layer["passed_on"] == "lumped" and layer["pass"] is True
    row = {c["check"]: c for c in layer["checks"]}["synthesizer control checks"]
    assert row["actual"]["n"] == 8 and row["actual"]["failed"] == []
    w = row["actual"]["waived"]
    assert w["matched_at_f0"]["bare_s11_at_f0_db"] == -8.15
    assert w["series_reactance_zeroed_at_the_dip"]["bare_x_at_res_ohm"] == 15.871
    assert w["series_reactance_zeroed_at_the_dip"]["gate_in_band_max_db"] == -13.71
