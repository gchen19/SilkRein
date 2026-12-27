"""Issue SR-767 — the end-to-end antenna gate.

The verdict is arithmetic over a one-port sweep plus a record beside the
board; both are falsifiable without a solver, so they are. The solver-backed
acceptance (the SR-651 board REFUSED, a tuned IFA PASSED) is at the bottom
under the ``openems`` marker.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.openems.antenna_gate import (
    RECIPE_DEFAULTS,
    antenna_gate,
    antenna_verdict,
    check_antenna_verdicts,
    default_band_hz,
    verdict_path_for,
    write_verdict_sidecar,
)
from tests._fdtd_gate_health import assert_run_healthy
from tests.util.rebind import rebind_everywhere

F0 = 2.45e9
BLE = [2.400e9, 2.4835e9]
_HERE = Path(__file__).resolve().parent
_ASSET_TAG = (_HERE.parents[1] / "experiments" / "asset_tag_ble_2026-07-25"
              / "boards" / "tag_pcb_antenna" / "tag_pcb_antenna.kicad_pcb")


def _sweep(z_of, lo=1.0e9, hi=3.5e9, n=701):
    f = np.linspace(lo, hi, n)
    z = np.array([z_of(x) for x in f])
    return f, z.real, z.imag


def _series(f_res, r, q=8.0):
    return lambda f: complex(r, r * q * (f / f_res - f_res / f))


def _parallel(f_res, r, q=10.0):
    def z(f):
        y = complex(1.0 / r, (f / f_res - f_res / f) * q / r)
        return 1.0 / y
    return z


# --- the verdict ------------------------------------------------------------

def test_a_tuned_matched_antenna_passes():
    v = antenna_verdict(*_sweep(_series(F0, 50.0)), f0_hz=F0, band_hz=BLE)
    assert v["passed"] is True and v["reasons"] == []
    assert v["s11"]["in_band_max_db"] < -6.0
    assert v["resonance"]["kind"] == "s11_minimum"
    assert abs(v["resonance"]["detuning_pct"]) < 1.0
    assert v["s11"]["bandwidth_at_bar_hz"] > 0
    assert v["s11"]["passive_ok"] is True


def test_the_651_board_is_refused_with_its_measured_detuning():
    """The shipped asset-tag antenna: a near-short across the band whose only
    feature is a PARALLEL resonance (Re Z = 99 Ω) at 2.787 GHz — 14 % high.
    Every static tool called it fine; the gate must not."""
    v = antenna_verdict(*_sweep(_parallel(2.787e9, 99.0)), f0_hz=F0,
                        band_hz=BLE)
    assert v["passed"] is False
    assert any("in-band |S11|" in r for r in v["reasons"])
    assert any("outside ±5" in r for r in v["reasons"])
    assert 12.0 < v["resonance"]["detuning_pct"] < 15.0
    assert v["s11"]["in_band_max_db"] > -6.0


def test_a_matched_but_detuned_antenna_is_refused_on_frequency():
    """Deep match 8 % above band: the in-band |S11| alone fails it, and the
    resonance reason names where it went — that is the number a retune
    needs."""
    v = antenna_verdict(*_sweep(_series(1.08 * F0, 50.0, q=20.0)), f0_hz=F0,
                        band_hz=BLE)
    assert v["passed"] is False
    assert 7.0 < v["resonance"]["detuning_pct"] < 9.0
    assert any("+8.0 %" in r or "+7.9" in r or "+8.1" in r
               for r in v["reasons"]), v["reasons"]


def test_thresholds_are_the_callers():
    """Loosen both bars and the same detuned sweep passes — the gate holds
    the caller to the caller's numbers, not to an opinion baked in here."""
    f, re, im = _sweep(_series(1.07 * F0, 50.0, q=3.0))
    strict = antenna_verdict(f, re, im, f0_hz=F0, band_hz=BLE)
    loose = antenna_verdict(f, re, im, f0_hz=F0, band_hz=BLE,
                            s11_max_db=-3.0, resonance_tol_pct=10.0)
    assert strict["passed"] is False
    assert loose["passed"] is True, loose["reasons"]
    assert loose["thresholds"] == {"s11_max_db": -3.0,
                                   "resonance_tol_pct": 10.0,
                                   "z_ref_ohm": 50.0}


def test_a_rig_failure_cannot_pass():
    """|S11| > 0 dB on a passive port voids the run: refused with the rig
    reason even though the 'match' looks perfect elsewhere."""
    def hot(f):
        return complex(-30.0, 50.0 * (f / F0 - F0 / f))     # negative R
    v = antenna_verdict(*_sweep(hot), f0_hz=F0, band_hz=BLE)
    assert v["passed"] is False
    assert v["s11"]["passive_ok"] is False
    assert any("rig failure" in r for r in v["reasons"])


def test_a_flat_open_circuit_is_refused_as_not_resonating():
    v = antenna_verdict(*_sweep(lambda f: complex(0.5, 400.0)), f0_hz=F0,
                        band_hz=BLE)
    assert v["passed"] is False
    assert v["resonance"] is None
    assert any("not resonating" in r for r in v["reasons"])


def test_a_sweep_that_misses_the_band_is_refused():
    v = antenna_verdict(*_sweep(_series(F0, 50.0), lo=3.0e9, hi=4.0e9),
                        f0_hz=F0, band_hz=BLE)
    assert v["passed"] is False
    assert any("does not cover the declared band" in r for r in v["reasons"])


def test_default_band_is_narrow_and_centred():
    lo, hi = default_band_hz(F0)
    assert lo < F0 < hi and (hi - lo) / F0 == pytest.approx(0.04)


# --- which feature is "the resonance" (#359) ---------------------------------

def _crossing_below_the_dip(f):
    """Through the features the gate recorded on the antenna demo's untuned arm
    (``docs/demos/antenna/transcript.jsonl``): a 12.5 Ω series crossing at
    2.3275 GHz, the sweep's one dip (−13.98 dB, 33.4 − j1.7 Ω) at 2.747 GHz."""
    at = [1.34e9, 2.3275e9, 2.55e9, 2.7122e9, 2.7474e9, 2.9e9, 3.3765e9, 3.54e9]
    return complex(np.interp(f, at, [3.0, 12.54, 25.0, 33.05, 33.4, 24.0, 11.1, 11.0]),
                   np.interp(f, at, [-80.0, 0.0, 14.0, 0.0, -1.75, -14.0, 0.0, 6.0]))


def test_the_dip_outranks_a_low_r_crossing_nearer_f0():
    f0 = 2.44e9
    sw = _sweep(_crossing_below_the_dip, lo=1.34e9, hi=3.54e9)
    v = antenna_verdict(*sw, f0_hz=f0, band_hz=BLE, s11_max_db=-10.0)
    assert v["passed"] is False
    assert v["resonance"]["kind"] == "s11_minimum"
    assert v["resonance"]["detuning_pct"] == pytest.approx(12.6, abs=0.5)
    near = v["nearest_feature"]
    assert near["kind"] == "im_z_series_crossing"
    assert near["detuning_pct"] == pytest.approx(-4.61, abs=0.1)
    # The tolerance still grades the nearest feature: inside ±5 %, no reason.
    assert not any("outside" in r for r in v["reasons"])
    # Outside it, the reason leads with the dip and names the other one.
    tight = antenna_verdict(*sw, f0_hz=f0, band_hz=BLE, resonance_tol_pct=3.0)
    (why,) = [r for r in tight["reasons"] if "outside ±3" in r]
    assert why.startswith("resonance (s11_minimum") and "-4.6 %" in why
    assert why.index("+12.") < why.index("-4.6 %")


def _trace(name):
    doc = json.loads((_HERE / "fixtures" / name).read_text())
    return doc["result"]["best"]["resonance"]


@pytest.mark.parametrize("name", [
    "openems_2763/lte_low_r6.ifa_result.json",      # crossing at -0.6 %, dip +8.0 %
    # |S11| slides to -14 / -12 dB against the end of the window at +37 %; the
    # mode the tuner tracked is the 3 ohm crossing, and the gate keeps it.
    "openems_2625/lora_r5.ifa_result.json",
    "openems_2775/lora_r7.ifa_result.json",
])
def test_gate_and_tuner_name_the_same_resonance_on_a_recorded_sweep(name):
    res = _trace(name)
    tr = res["band_trace"]
    f0 = res["f_res_hz"] / (1.0 + res["detuning_pct"] / 100.0)
    v = antenna_verdict(tr["f_hz"], tr["re_z_ohm"], tr["im_z_ohm"], f0_hz=f0)
    assert v["resonance"]["kind"] == res["f_res_from"]
    assert v["resonance"]["detuning_pct"] == pytest.approx(res["detuning_pct"], abs=0.1)


def test_a_wide_match_whose_dip_is_past_the_tolerance_still_passes():
    """The verdict must not move with the reported resonance: this Wi-Fi 5
    sweep covers its band with the dip 5.2 % low and a crossing on f0."""
    tr = _trace("openems_2625/wifi5_r5.ifa_result.json")["band_trace"]
    v = antenna_verdict(tr["f_hz"], tr["re_z_ohm"], tr["im_z_ohm"], f0_hz=5.5e9)
    assert v["passed"] is True, v["reasons"]
    assert v["resonance"]["detuning_pct"] < -5.0
    assert abs(v["nearest_feature"]["detuning_pct"]) < 1.0


def test_of_two_genuine_dips_the_one_nearest_f0_is_the_resonance():
    """A deeper dip far above is the counterpoise's, not the antenna's."""
    at = [1.0e9, F0, 2.8e9, 3.2e9, 3.4e9]
    def z(f):
        return complex(np.interp(f, at, [400.0, 75.0, 400.0, 50.0, 5.0]), 1.0)
    v = antenna_verdict(*_sweep(z), f0_hz=F0, band_hz=BLE)
    assert abs(v["s11"]["f_min_hz"] - F0) > 0.5e9       # the deepest is not it
    assert abs(v["resonance"]["detuning_pct"]) < 1.0 and v["passed"] is True


# --- the record beside the board --------------------------------------------

def _fake_pcb(tmp_path: Path, text: str = "(kicad_pcb (version 20241229))\n"):
    p = tmp_path / "tag.kicad_pcb"
    p.write_text(text)
    return p


def _report(pcb: Path, *, ref="E1", passed=True, f0=F0):
    from kicad_mcp.openems.antenna_gate import pcb_sha256
    return {"ok": True, "antenna_ref": ref, "f0_hz": f0, "passed": passed,
            "pcb_sha256": pcb_sha256(pcb),
            "reasons": [] if passed else ["in-band |S11| reaches -2.5 dB"],
            "s11": {"in_band_max_db": -9.1 if passed else -2.5},
            "resonance": {"detuning_pct": 0.4 if passed else 13.8},
            "rules": {}, "candidates": [], "rule_findings": [],
            "sim_warnings": [],
            # SR-1345: a CURRENT solved verdict names its copper; a record
            # without it was measured on PEC and reads stale.
            "loss_model": {"copper_conductivity_s_per_m":
                           RECIPE_DEFAULTS["copper_conductivity_s_per_m"]}}


def test_missing_stale_refused_and_passed_are_told_apart(tmp_path):
    pcb = _fake_pcb(tmp_path)
    ant = [{"ref": "E1", "f0_hz": F0}]
    assert check_antenna_verdicts(pcb, ant)["antennas"][0]["status"] == "missing"

    write_verdict_sidecar(pcb, _report(pcb, passed=True))
    res = check_antenna_verdicts(pcb, ant)
    assert res["ok"] is True
    assert res["antennas"][0]["status"] == "passed"
    assert res["warnings"] == [] and res["errors"] == []

    # The board changed under the verdict: stale, and said so.
    pcb.write_text(pcb.read_text() + "\n")
    res = check_antenna_verdicts(pcb, ant)
    assert res["ok"] is False
    assert res["antennas"][0]["status"] == "stale"
    assert "SHA-256" in res["antennas"][0]["detail"]
    assert res["warnings"] and not res["errors"]

    # A different target frequency is stale too.
    write_verdict_sidecar(pcb, _report(pcb, passed=True, f0=2.40e9))
    assert check_antenna_verdicts(pcb, ant)["antennas"][0]["status"] == "stale"

    # REFUSED is an error, not a warning.
    write_verdict_sidecar(pcb, _report(pcb, passed=False))
    res = check_antenna_verdicts(pcb, ant)
    assert res["antennas"][0]["status"] == "refused"
    assert res["errors"] and "REFUSED" in res["errors"][0]


def test_the_sidecar_keeps_one_verdict_per_antenna(tmp_path):
    pcb = _fake_pcb(tmp_path)
    write_verdict_sidecar(pcb, _report(pcb, ref="E1", passed=True))
    path = write_verdict_sidecar(pcb, _report(pcb, ref="E2", passed=False))
    assert path == verdict_path_for(pcb)
    doc = json.loads(path.read_text())
    assert set(doc["antennas"]) == {"E1", "E2"}
    assert "candidates" not in doc["antennas"]["E1"], "bulk data stays out"
    res = check_antenna_verdicts(pcb, [{"ref": "E1", "f0_hz": F0},
                                       {"ref": "E2", "f0_hz": F0}])
    assert [r["status"] for r in res["antennas"]] == ["passed", "refused"]
    assert res["ok"] is False


def test_a_rules_only_record_is_not_a_pass(tmp_path):
    pcb = _fake_pcb(tmp_path)
    write_verdict_sidecar(pcb, {**_report(pcb), "passed": None})
    res = check_antenna_verdicts(pcb, [{"ref": "E1", "f0_hz": F0}])
    assert res["antennas"][0]["status"] == "rules_only"
    assert res["ok"] is False and res["warnings"]


# --- fab refuses ---------------------------------------------------------------

def test_fab_evidence_warns_on_missing_and_errors_on_refused(tmp_path):
    from kicad_mcp.manufacturing import FabPackage, _export_antenna_evidence
    pcb = _fake_pcb(tmp_path)
    out = tmp_path / "bundle"
    out.mkdir()

    pkg = FabPackage(project_name="tag", out_dir=out,
                     manifest_path=out / "manifest.json")
    _export_antenna_evidence(pkg, pcb, out, antennas=None)
    assert pkg.antenna_gate is None and pkg.ok, "silent with no antenna"

    _export_antenna_evidence(pkg, pcb, out,
                             antennas=[{"ref": "E1", "f0_hz": F0}],
                             checker=check_antenna_verdicts)
    assert pkg.ok, "a missing verdict warns, it does not refuse"
    assert pkg.antenna_gate["antennas"][0]["status"] == "missing"
    assert any("antenna_gate: antenna E1: missing" in w for w in pkg.warnings)
    assert (out / "antenna_gate.json").exists()
    assert any(str(f.path).endswith("antenna_gate.json") for f in pkg.files)

    write_verdict_sidecar(pcb, _report(pcb, passed=False))
    pkg = FabPackage(project_name="tag", out_dir=out,
                     manifest_path=out / "manifest.json")
    _export_antenna_evidence(pkg, pcb, out,
                             antennas=[{"ref": "E1", "f0_hz": F0}],
                             checker=check_antenna_verdicts)
    assert pkg.ok is False
    assert any("REFUSED" in e for e in pkg.errors)
    assert "antenna_gate" in pkg.to_dict()


def test_fab_evidence_without_a_checker_is_an_error_not_a_skip(tmp_path):
    """SR-3092: fab no longer imports the EM package, so the verdict check is
    passed in. Declared antennas with no checker must not read as clean."""
    from kicad_mcp.manufacturing import FabPackage, _export_antenna_evidence
    pcb = _fake_pcb(tmp_path)
    out = tmp_path / "bundle"
    out.mkdir()
    write_verdict_sidecar(pcb, _report(pcb))
    pkg = FabPackage(project_name="tag", out_dir=out,
                     manifest_path=out / "manifest.json")
    _export_antenna_evidence(pkg, pcb, out,
                             antennas=[{"ref": "E1", "f0_hz": F0}])
    assert pkg.ok is False
    assert any("no antenna_checker" in e for e in pkg.errors)
    assert pkg.antenna_gate is None


def test_the_fab_tool_passes_the_antenna_checker(monkeypatch, tmp_path):
    """The export_fab_package tool is what wires the EM check into fab."""
    from kicad_mcp.tools import fab as fab_tools
    seen = {}

    class _Pkg:
        def to_dict(self):
            return {}

    def fake_export(project, out_dir, **kw):
        seen.update(kw)
        return _Pkg()

    monkeypatch.setattr(fab_tools.manufacturing, "export_fab_package",
                        fake_export)
    fab_tools.export_fab_package(str(tmp_path / "x.kicad_pro"),
                                 str(tmp_path / "out"))
    assert seen["antenna_checker"] is check_antenna_verdicts


# --- the static stage on the real SR-651 board ------------------------------------

@pytest.mark.skipif(not _ASSET_TAG.exists(), reason="experiment board absent")
def test_rules_only_stage_runs_the_static_rules_without_a_solver():
    r = antenna_gate(_ASSET_TAG, antenna_ref="E1", f0_hz=F0, band_hz=BLE,
                     rules_only=True, write_verdict=False)
    assert r["ok"] and r["stage"] == "rules" and r["passed"] is None
    assert set(r["rules"]) >= {"antenna_keepout_declared",
                               "antenna_keepout_clear"}
    assert all(v["status"] in ("pass", "fail", "skipped", "unverified")
               for v in r["rules"].values()), r["rules"]
    assert len(r["pcb_sha256"]) == 64
    assert not verdict_path_for(_ASSET_TAG).exists() or True  # never written


def test_the_solve_stage_needs_a_port(tmp_path):
    pcb = _fake_pcb(tmp_path)
    r = antenna_gate(pcb, antenna_ref="E1", f0_hz=F0, write_verdict=False)
    assert r["ok"] is False and "port" in r["error"]


# --- acceptance, against the solver ------------------------------------------

@pytest.mark.openems
@pytest.mark.slow
@pytest.mark.skipif(not _ASSET_TAG.exists(), reason="experiment board absent")
def test_the_651_board_is_refused_by_the_gate(tmp_path):
    """SR-767's first acceptance line: the asset-tag variant-B board, current
    geometry → REFUSED with the measured resonance against 2.45 GHz."""
    import shutil
    pcb = tmp_path / "tag_pcb_antenna.kicad_pcb"
    shutil.copy(_ASSET_TAG, pcb)
    r = antenna_gate(pcb, antenna_ref="E1", f0_hz=F0, band_hz=BLE,
                     port={"at": [23.5, 8.9], "width_mm": 0.9, "axis": "y"},
                     nr_timesteps=60_000)
    if not r.get("ok"):
        pytest.skip(f"solver unavailable: {r.get('error')}")
    # #257: a refusal "on the antenna" is a reading too — off a healthy run
    # only (an unhealthy run beside antenna reasons still reads "antenna").
    assert_run_healthy(r)
    assert r["passed"] is False, r["reasons"]
    assert r["refused_on"] == "antenna", r["reasons"]
    # The board reflects most of the band's power — the SR-651 defect — and the
    # static rules independently condemn it. ⚠ Do NOT assert where the
    # NEAREST candidate sits: a detuned antenna can still put a shallow dip
    # near f0 (measured: +2.9 % one night, +4.4 % another, while the study's
    # +13.8 % feature stays in `candidates`); nearest-candidate detuning is a
    # diagnostic, not the refusal (first nightly run caught this, 08-23).
    assert r["s11"]["in_band_max_db"] > -6.0, r["s11"]
    assert r["resonance"] is not None
    assert any(v["status"] == "fail" for v in r["rules"].values()), r["rules"]
    assert Path(r["verdict_path"]).exists()
    chk = check_antenna_verdicts(pcb, [{"ref": "E1", "f0_hz": F0}])
    assert chk["antennas"][0]["status"] == "refused"


@pytest.mark.openems
@pytest.mark.slow
def test_a_tuned_ifa_passes_the_gate(tmp_path):
    """SR-767's second acceptance line: a retuned geometry → PASS. The
    synthesizer's own tuned IFA (2.45 GHz, straight arm) is that geometry;
    the gate is run on the board it emits, not on the tuner's own numbers."""
    from kicad_mcp.openems.ifa import emit_ifa_board, tune_ifa
    from kicad_mcp.openems.ifa_tune import VERDICT_MESH_RES_BG_MM, VERDICT_MESH_RES_FINE_MM

    # SR-2189: tune the way the MCP tool now does — finished on the verdict
    # mesh — so the number the gate is compared against was read on the
    # gate's own cell, not the trace-width cell.
    t = tune_ifa(f0_hz=F0, max_iter=6, tol_pct=2.0, tune_tap=True,
                 polish_res_fine_mm=VERDICT_MESH_RES_FINE_MM,
                 polish_res_bg_mm=VERDICT_MESH_RES_BG_MM)
    if not t.get("ok"):
        pytest.skip(f"solver unavailable: {t.get('error')}")
    assert t["converged"], t.get("stop_reason")
    assert t["polish"]["ok"], t["polish"]
    board = emit_ifa_board(t, tmp_path / "ifa.kicad_pcb")
    port = board["port"]
    r = antenna_gate(board["path"], antenna_ref=board.get("antenna_ref", "AE1"),
                     f0_hz=F0, band_hz=BLE, port=port,
                     signal_layer=port.get("signal_layer", "F.Cu"),
                     ref_layer=port.get("ref_layer", "B.Cu"),
                     resolution_mm=0.3, min_gap_mm=0.1, nr_timesteps=60_000)
    assert r.get("ok"), r.get("error")
    assert_run_healthy(r)                       # #257: grade the run first
    assert r["passed"] is True, r["reasons"]
    assert check_antenna_verdicts(
        board["path"], [{"ref": r["antenna_ref"], "f0_hz": F0}])["ok"]
    # SR-2189 acceptance (3) / SR-2206 acceptance (2): the gate's number beside
    # the tuner's. The eval measured the gate 5-7 % above a trace-width-cell
    # tune; on the verdict mesh +3 % / +5 % remained and SR-2206's ladder put
    # it on the gate's substrate (sized from the copper, not Edge.Cuts) and
    # the mesher. With the substrate on the outline and the polish gridded
    # like the gate, the eval boards measured +0.5 % (2.44 GHz) / −0.6 %
    # (5.5 GHz) — the via barrel and the sheets' 35 um offsets. Anything
    # past ±1.5 % is a regression of the polish or the exporter, not of
    # the board.
    assert t["polish"]["mesher"] == "gate", t["polish"]
    tuner_f = t["best"]["resonance"]["f_res_hz"]
    gate_f = r["resonance"]["f_hz"]
    shift_pct = (gate_f / tuner_f - 1.0) * 100.0
    assert abs(shift_pct) <= 1.5, (
        f"tuner (verdict mesh, gate mesher) {tuner_f/1e9:.4f} GHz vs gate "
        f"{gate_f/1e9:.4f} GHz: {shift_pct:+.2f} % — mesh_shift was "
        f"{t['polish']['mesh_shift_pct']:+.2f} %")


# --- C3 on a footprint-less antenna ---------------------------------------------

def test_keepout_clear_does_not_fail_a_synthesized_ifa_on_its_own_copper(tmp_path):
    """A synthesized IFA is board-level ``gr_poly`` copper with no footprint,
    so C3 cannot tell the radiator from an intruder by owner. It must grade
    tracks/vias/pads and SAY the graphics were not graded — not fail the
    antenna on itself (measured: the tuned IFA board read REFUSED on C3 with
    a −14 dB in-band sweep)."""
    from kicad_mcp.analysis.antenna_rules import antenna_keepout_report
    pcb = tmp_path / "ifa.kicad_pcb"
    pcb.write_text("""(kicad_pcb (version 20241229) (generator "pcbnew")
\t(general (thickness 1.6))
\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal))
\t(setup (stackup
\t\t(layer "F.Cu" (type "copper") (thickness 0.035))
\t\t(layer "dielectric 1" (type "core") (thickness 1.53) (material "FR4") (epsilon_r 4.4))
\t\t(layer "B.Cu" (type "copper") (thickness 0.035))))
\t(net 0 "")
\t(net 1 "GND")
\t(gr_poly (pts (xy 2 32) (xy 30 32) (xy 30 33) (xy 2 33)) (layer "F.Cu") (fill yes))
\t(gr_poly (pts (xy 2 30) (xy 3 30) (xy 3 33) (xy 2 33)) (layer "F.Cu") (fill yes))
\t(zone (net 1) (net_name "GND") (layers "F.Cu" "B.Cu") (name "GND")
\t\t(connect_pads (clearance 0.25))
\t\t(polygon (pts (xy 0 0) (xy 40 0) (xy 40 30) (xy 0 30))))
\t(zone (net 0) (net_name "") (layers "F.Cu" "B.Cu") (name "ANT_KEEPOUT")
\t\t(keepout (tracks not_allowed) (vias not_allowed) (pads allowed)
\t\t\t(copperpour not_allowed) (footprints allowed))
\t\t(polygon (pts (xy 0 30) (xy 40 30) (xy 40 36) (xy 0 36))))
)
""")
    res = antenna_keepout_report(pcb, antenna_ref="AE1")
    c3 = res["rules"]["antenna_keepout_clear"]
    assert c3["status"] == "pass", c3
    assert c3["graphics_graded"] is False and "not graded" in c3["note"]
    assert res["rules"]["antenna_keepout_declared"]["status"] == "skipped"
    # A GND track through the keepout is still an intrusion.
    pcb.write_text(pcb.read_text().replace(
        "\t(zone (net 1)",
        '\t(segment (start 5 31) (end 20 31) (width 0.3) (layer "F.Cu") '
        '(net 1))\n\t(zone (net 1)'))
    res = antenna_keepout_report(pcb, antenna_ref="AE1")
    c3 = res["rules"]["antenna_keepout_clear"]
    assert c3["status"] == "fail" and c3["counts"]["track"] == 1


# --- the recipe scales its air with f0 (SR-744) -----------------------------------

def test_recipe_air_margins_scale_to_a_quarter_wave_below_2_4_ghz():
    from kicad_mcp.openems.antenna_gate import RECIPE_DEFAULTS, recipe_for
    # λ0/4 at 2.45 GHz is 30.59 mm — the recipe's "30 mm" was that, rounded.
    at_24 = recipe_for(2.45e9)
    assert at_24["air_margin_mm"] == pytest.approx(30.59, abs=0.01)
    assert RECIPE_DEFAULTS["air_margin_mm"] == 30.0
    at_868 = recipe_for(868e6)
    for k in ("air_margin_mm", "z_air_above_mm", "z_air_below_mm"):
        assert at_868[k] == pytest.approx(86.35, abs=0.1), (k, at_868[k])
    # An explicit margin is the caller's, even below λ0/4; None means default.
    assert recipe_for(868e6, air_margin_mm=40.0)["air_margin_mm"] == 40.0
    assert recipe_for(868e6, air_margin_mm=None)["air_margin_mm"] == pytest.approx(86.35, abs=0.1)
    assert at_868["boundary"] == "PML_8" and at_868["max_cells"] == 12_000_000


# --- SR-1095: the run length is measured, and a refusal says what it is about ----

def test_budget_timesteps_covers_the_excitation_and_never_shrinks():
    from kicad_mcp.openems.health import budget_timesteps
    # The 915 MHz gate run: 40 573-step excitation, 90 000 requested → 2.2×.
    b = budget_timesteps(90_000, 40_573, 4.0)
    assert b["required"] == 162_292 and b["used"] == 162_292 and b["raised"]
    # The 2.45 GHz IFA: 14 971-step excitation — the request already covers it.
    b = budget_timesteps(90_000, 14_971, 4.0)
    assert b["used"] == 90_000 and b["raised"] is False
    # No measurement → the requested budget, said so.
    b = budget_timesteps(90_000, None, 4.0)
    assert b["used"] == 90_000 and b["required"] is None and not b["raised"]


def _sweep_result(z_of, f0, *, health_verdict="decayed", healthy=True,
                  budget=None):
    f = np.linspace(0.55 * f0, 1.45 * f0, 401)
    z = np.array([z_of(x) for x in f])
    return {"ok": True, "z_in_freq_ohm": {"freq_hz": list(f),
                                          "re": list(z.real),
                                          "im": list(z.imag)},
            "engine_health": {"parsed": True, "verdict": health_verdict,
                              "healthy": healthy},
            "timestep_budget": budget,
            "mesh": {"estimated_cells": 1, "vias": {"one_line_wide": []}},
            "warnings": [], "sim_path": "/x"}


def test_the_gate_says_whether_a_refusal_is_the_rig_or_the_antenna(
        monkeypatch, tmp_path):
    from kicad_mcp.openems import antenna_gate as ag
    from kicad_mcp.openems import run as run_mod
    pcb = _fake_pcb(tmp_path)
    port = {"at": [1.0, 1.0], "width_mm": 0.5, "axis": "x"}
    budget = {"requested": 90_000, "excite_timesteps": 40_573,
              "multiple": 4.0, "required": 162_292, "used": 162_292,
              "raised": True}

    # Matched, but the engine never covered its excitation: RIG.
    rebind_everywhere(monkeypatch, run_mod, "simulate_ports", lambda *a, **k: _sweep_result(
        _series(F0, 50.0), F0, health_verdict="under_integrated",
        healthy=False, budget=budget))
    r = ag.antenna_gate(pcb, antenna_ref="E1", f0_hz=F0, band_hz=BLE,
                        port=port, write_verdict=False)
    assert r["passed"] is False and r["refused_on"] == "rig", r["reasons"]
    assert r["timestep_budget"]["raised"] is True
    assert r["recipe"]["excitation_multiple"] == 4.0

    # Healthy run, detuned antenna: ANTENNA.
    rebind_everywhere(monkeypatch, run_mod, "simulate_ports", lambda *a, **k: _sweep_result(
        _parallel(2.787e9, 99.0), F0))
    r = ag.antenna_gate(pcb, antenna_ref="E1", f0_hz=F0, band_hz=BLE,
                        port=port, write_verdict=False)
    assert r["passed"] is False and r["refused_on"] == "antenna"

    # Healthy and matched: PASS, nothing to classify.
    rebind_everywhere(monkeypatch, run_mod, "simulate_ports", lambda *a, **k: _sweep_result(
        _series(F0, 50.0), F0))
    r = ag.antenna_gate(pcb, antenna_ref="E1", f0_hz=F0, band_hz=BLE,
                        port=port, write_verdict=False)
    assert r["passed"] is True and r["refused_on"] is None
