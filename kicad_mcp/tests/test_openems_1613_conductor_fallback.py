"""Issue SR-1613 — the SR-767 gate's copper conductivity never reached the solver.

openEMS's conducting-sheet extension is a SURFACE-impedance model: it applies
to a 2-D primitive and carries the physical thickness as a material parameter.
Every copper primitive ``export_to_csxcad`` drew was a 3-D extrusion (height =
copper thickness), so the engine logged ``… with dimension: 3 found, fallback
to PEC!`` — 93,516 times on one full gate solve — and solved PEC, while the
sidecar and the caveats claimed σ = 5.8e7. Port probes bit-identical to the PEC
arm.

Two halves, pinned separately:

* **honesty** (solver-free, from captured engine-log text): the fallback is
  counted in ``engine_health``, flags the run, and the loss model / caveats /
  staleness report the conductor the RUN used, not the one the export asked
  for;
* **physics**: lossy copper is drawn as 2-D sheets at each layer's
  dielectric-facing plane, vias stay 3-D PEC by policy, ports land on the
  sheets — so the engine accepts every sheet (a live coarse solve, ``-m
  openems``, confirms zero fallback lines).

The PEC path is byte-identical (CSX XML digests on six boards, recorded in the
PR); ``test_the_pec_export_is_unchanged`` pins its shape here.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.openems.antenna_gate import (
    _conductor_caveat,
    _conductor_sigma,
    _loss_model_stale,
    _with_conductor_model,
    check_antenna_verdicts,
    pcb_sha256,
    write_verdict_sidecar,
)
from kicad_mcp.openems.conductor_model import (
    effective_loss_model,
    fallback_warnings,
    predates_engine_check,
)
from kicad_mcp.openems.export_geometry import _copper_sheet_planes
from kicad_mcp.openems.health import conductor_fallback, parse_engine_log
from tests.conftest import requires_openems_bindings
from tests.util.rebind import rebind_everywhere

REPO = Path(__file__).resolve().parents[2]
EX = REPO / "kicad_mcp" / "examples" / "phase_7c_openems"
COUPON = EX / "microstrip_50ohm.kicad_pcb"          # declares tan δ 0.02
SIGMA = 5.8e7

_FB = ("Operator_Ext_ConductingSheet::BuildExtension: A conducting sheet "
       "primitive (ID: {}) with dimension: 3 found, fallback to PEC!")

#: The shape of the σ = 5.8e7 gate arm's real log (SR-1345 re-gate, 915 MHz IFA,
#: 0.6 mm): header, the per-edge fallback flood, the energy trace, the tail.
#: Trimmed — the real one has 93,516 fallback lines across 15 primitive IDs.
_HEAD = """ | openEMS 64bit -- version v0.0.36-206-g655947c
Create FDTD operator (compressed SSE + multi-threading)
"""
_ENERGY = ("[@  2h04m05s] Timestep: {:>12} || Speed:  120.6 MC/s (3.083e-02 s/TS) "
           "|| Energy: ~{} ({})")
_TAIL = "\n".join([
    "FDTD simulation size: 236x202x78 --> 3.71842e+06 FDTD cells",
    "Excitation signal length is: 38360 timesteps (4.31858e-09s)",
    "Max. number of timesteps: 153440 ( --> 4 * Excitation signal length)",
    "Create FDTD engine (compressed SSE + multi-threading)",
    "Warning: Unused primitive (type: Cylinder) detected in property: metal_GND!",
    "Running FDTD engine... this may take a while... grab a cup of coffee?!?",
    _ENERGY.format(836, "4.69e-21", "- 0.00dB"),
    _ENERGY.format(151316, "5.89e-17", "-44.14dB"),
    _ENERGY.format(152152, "5.60e-17", "-44.37dB"),
    _ENERGY.format(152988, "5.61e-17", "-44.35dB"),
    _ENERGY.format(153440, "5.61e-17", "-44.35dB"),
    ("RunFDTD: Warning: Max. number of timesteps was reached before the "
     "end-criteria of -50dB was reached..."),
    "Time for 153440 iterations with 3718416.00 cells : 7510.60 sec", ""])


def _log(fallback_ids: list[int]) -> str:
    return _HEAD + "".join(_FB.format(i) + "\n" for i in fallback_ids) + _TAIL


# --- A1: the engine log is read ------------------------------------------------

def test_the_fallback_is_counted_and_flags_an_otherwise_clean_run():
    ids = [1] * 40 + [12] * 7 + [16] * 2
    h = parse_engine_log(_log(ids), end_criteria=1e-5)
    fb = h["conductor_fallback"]
    assert fb["lines"] == 49 and fb["primitives"] == 3
    assert fb["primitive_ids"] == [1, 12, 16] and fb["dimensions"] == [3]
    assert fb["fell_back"] is True
    # The energy verdict is the energy verdict — this is a separate axis…
    assert h["verdict"] == "ringing"
    # …but a run that dropped its declared conductor model is not "clean".
    assert h["healthy"] is None
    # (the dropped via is still reported on its own axis, SR-583)
    assert h["dropped_primitives"] == ["metal_GND (Cylinder)"]


def test_a_run_with_no_fallback_stays_healthy_and_says_zero():
    h = parse_engine_log(_log([]), end_criteria=1e-5)
    assert h["healthy"] is True
    assert h["conductor_fallback"] == {
        "lines": 0, "primitives": 0, "primitive_ids": [], "dimensions": [],
        "zero_param_lines": 0, "param_error_lines": 0, "fell_back": False}


def test_the_extensions_other_two_complaints_are_read_too():
    text = ("Operator_Ext_ConductingSheet::BuildExtension: Warning: Zero "
            "conductivity or thickness detected... fallback to PEC!\n"
            "Operator_Ext_ConductingSheet::BuildExtension(): Error, conductor "
            "thickness, conductivity or max. simulation frequency of interest "
            "is too high! Check parameter!\n")
    fb = conductor_fallback(text)
    assert fb["zero_param_lines"] == 1 and fb["lines"] == 1
    assert fb["fell_back"] is True
    assert fb["param_error_lines"] == 1
    # An unparsed (no energy samples) log still carries the count.
    assert parse_engine_log(text)["conductor_fallback"]["fell_back"] is True


def test_an_under_integrated_run_stays_discarded_not_merely_flagged():
    text = _log([1]).replace("Excitation signal length is: 38360",
                             "Excitation signal length is: 98360")
    h = parse_engine_log(text, end_criteria=1e-5)
    assert h["verdict"] == "under_integrated" and h["healthy"] is False


# --- A2: the loss model records what the RUN used --------------------------------

_DRAWN = {"copper": "ConductingSheet", "copper_conductivity_s_per_m": SIGMA,
          "loss_tangent": 0.02, "lossless": False}
_CENSUS = {"primitives": 13, "planar": 13, "solid": 0, "solid_kinds": {}}


def _health(ids: list[int]) -> dict:
    return parse_engine_log(_log(ids), end_criteria=1e-5)


def test_every_sheet_falling_back_is_recorded_as_pec():
    census = {"primitives": 13, "planar": 0, "solid": 13,
              "solid_kinds": {"LinPoly": 13}}
    lm = effective_loss_model(_DRAWN, _health(list(range(13))), census)
    assert lm["copper"].startswith("PEC (engine fell back on all 13")
    assert lm["copper_requested"] == "ConductingSheet"
    assert lm["copper_conductivity_s_per_m"] is None
    assert lm["copper_conductivity_requested_s_per_m"] == SIGMA
    assert lm["pec_conductor"] is True
    assert lm["copper_engine_fallback"]["full"] is True
    assert lm["loss_tangent"] == 0.02                 # substrate half untouched
    assert _conductor_sigma(lm) is None
    w = fallback_warnings(lm)
    assert w and "EVERY" in w[0] and "SR-1613" not in w[0]


def test_an_unknown_census_never_claims_the_loss():
    lm = effective_loss_model(_DRAWN, _health([1, 2]), None)
    assert lm["copper"].startswith("PEC") and _conductor_sigma(lm) is None


def test_some_sheets_falling_back_is_partial_and_keeps_sigma():
    lm = effective_loss_model(_DRAWN, _health([3, 3, 7]), _CENSUS)
    assert lm["copper"].startswith("partial ConductingSheet")
    assert "2 of 13" in lm["copper"]
    assert lm["copper_conductivity_s_per_m"] == SIGMA
    assert lm["copper_engine_fallback"] == {
        "primitives": 2, "of": 13, "lines": 3, "dimensions": [3], "full": False}
    assert "2 of 13" in fallback_warnings(lm)[0]


def test_a_clean_lossy_run_is_marked_checked_and_otherwise_unchanged():
    lm = effective_loss_model(_DRAWN, _health([]), _CENSUS)
    assert lm["copper"] == "ConductingSheet"
    assert lm["copper_engine_fallback"]["primitives"] == 0
    assert lm["copper_sheets"] == _CENSUS
    assert fallback_warnings(lm) == []
    assert not predates_engine_check(lm)


def test_a_pec_request_passes_through_untouched():
    pec = {"copper": "PEC", "copper_conductivity_s_per_m": None,
           "loss_tangent": 0.02}
    assert effective_loss_model(pec, _health([]), None) == pec
    assert effective_loss_model(None, None) == {}


def test_the_ifa_sidecar_shape_is_corrected_too():
    ifa = {"pec_conductor": False, "copper_conductivity_s_per_m": SIGMA,
           "lossless": False}
    census = {"primitives": 3, "planar": 2, "solid": 1,
              "solid_kinds": {"Box": 1}}
    lm = effective_loss_model(ifa, _health([2] * 5), census)
    assert lm["copper"].startswith("partial") and "1 of 3" in lm["copper"]
    assert lm["pec_conductor"] is False
    full = effective_loss_model(ifa, _health([0, 1, 2]), census)
    assert full["pec_conductor"] is True and _conductor_sigma(full) is None


# --- A2 through the gate: caveats and the sidecar ------------------------------

def _run_gate(monkeypatch, tmp_path, sim_loss_model):
    from kicad_mcp.openems import antenna_gate as ag
    from kicad_mcp.openems import run as run_mod
    pcb = tmp_path / "tag.kicad_pcb"
    pcb.write_text("(kicad_pcb (version 20241229))\n")
    f0 = 2.45e9
    f = np.linspace(0.55 * f0, 1.45 * f0, 401)
    z = 50.0 + 1j * 8.0 * 50.0 * (f / f0 - f0 / f)

    def fake(*a, **k):
        return {"ok": True, "z_in_freq_ohm": {"freq_hz": list(f),
                                              "re": list(z.real),
                                              "im": list(z.imag)},
                "engine_health": {"verdict": "decayed", "healthy": None},
                "timestep_budget": None, "mesh": {"estimated_cells": 1},
                "warnings": [], "sim_path": "/x", "loss_model": sim_loss_model}
    rebind_everywhere(monkeypatch, run_mod, "simulate_ports", fake)
    return ag.antenna_gate(pcb, antenna_ref="E1", f0_hz=f0,
                           band_hz=[2.400e9, 2.4835e9],
                           port={"at": [1.0, 1.0], "width_mm": 0.5, "axis": "x"},
                           write_verdict=True)


def test_the_gate_never_claims_loss_the_engine_did_not_apply(monkeypatch, tmp_path):
    census = {"primitives": 13, "planar": 0, "solid": 13,
              "solid_kinds": {"LinPoly": 13}}
    lm = effective_loss_model(_DRAWN, _health(list(range(13))), census)
    r = _run_gate(monkeypatch, tmp_path, lm)
    assert r["loss_model"]["pec_conductor"] is True
    assert r["loss_model"]["copper_conductivity_s_per_m"] is None
    joined = " | ".join(r["caveats"])
    # The SR-1613 lie, verbatim, must be gone…
    assert "as a skin-effect ConductingSheet" not in joined, joined
    # …and the truth told instead, with the requested σ named.
    assert "PEC copper IN EFFECT" in joined and "5.8e+07" in joined, joined
    doc = json.loads(next(tmp_path.glob("*antenna_verdict.json")).read_text())
    rec = doc["antennas"]["E1"]["loss_model"]
    assert rec["pec_conductor"] is True
    assert rec["copper_engine_fallback"]["full"] is True


def test_partial_and_clean_caveats():
    part = effective_loss_model(_DRAWN, _health([3, 7]), _CENSUS)
    assert "only PARTLY applied" in _conductor_caveat(part)
    clean = effective_loss_model(
        {**_DRAWN, "vias": "PEC (3-D barrels/pads/stitches; policy, SR-1613)"},
        _health([]), _CENSUS)
    c = _conductor_caveat(clean)
    assert "sigma 5.8e+07" in c and "vias are PEC by policy" in c
    # The normaliser keeps both shapes agreeing on a corrected record.
    assert _with_conductor_model(part, {})["pec_conductor"] is False



def test_applied_sheets_carry_the_1762_magnitude_caveat_and_pec_does_not():
    """SR-1791 found the export path under-reads the corrected strip+ground
    conductor loss 0.61-0.88x on the coupon, and the sheet is not
    mesh-converged. A run whose sheets the engine APPLIED must say so; a run
    that fell back entirely applied no sheet loss, so it must not."""
    from kicad_mcp.openems.conductor_loss import EXPORT_SHEET_LOSS_CAVEAT
    clean = effective_loss_model(_DRAWN, _health([]), _CENSUS)
    part = effective_loss_model(_DRAWN, _health([3, 7]), _CENSUS)
    full = effective_loss_model(_DRAWN, _health(list(range(13))), None)
    assert clean["conductor_caveat"] == EXPORT_SHEET_LOSS_CAVEAT
    assert part["conductor_caveat"] == EXPORT_SHEET_LOSS_CAVEAT
    assert "conductor_caveat" not in full
    assert "SR-1762" not in EXPORT_SHEET_LOSS_CAVEAT
    assert "SR-1762" not in _conductor_caveat(clean)
    assert "SR-1762" not in _conductor_caveat(full)
    pec = {"copper": "PEC", "copper_conductivity_s_per_m": None}
    assert "conductor_caveat" not in effective_loss_model(pec, _health([]))

# --- A3: staleness compares against the EFFECTIVE model -------------------------

def test_a_pre_1613_lossy_record_is_stale_it_was_graded_on_pec():
    """Every σ verdict recorded before this fix was extruded copper the engine
    graded as PEC; the record says σ, so the stale rule must not believe it."""
    old = {"loss_model": {**_DRAWN, "pec_conductor": False}}
    assert predates_engine_check(old["loss_model"])
    why = _loss_model_stale(old, 0.02)
    assert why and "SR-1613" not in why and "PEC" in why, why
    # Against a deliberate PEC gate it is not stale on the conductor: both PEC
    # in effect — the σ-vs-PEC mismatch message reads the record's σ, which is
    # the SR-1345 rule's business, not SR-1613's.
    assert "SR-1613" not in (_loss_model_stale(old, 0.02,
                                             copper_conductivity_s_per_m=None) or "")


def test_a_checked_clean_record_is_current_and_a_fallen_back_one_is_not():
    clean = {"loss_model": effective_loss_model(_DRAWN, _health([]), _CENSUS)}
    assert _loss_model_stale(clean, 0.02) is None
    full = {"loss_model": _with_conductor_model(effective_loss_model(
        _DRAWN, _health(list(range(13))), {**_CENSUS, "planar": 0}), {})}
    why = _loss_model_stale(full, 0.02)
    assert why and "PEC copper" in why and "5.8e+07" in why, why
    # a full fallback IS a PEC verdict — current against a PEC gate
    assert _loss_model_stale(full, 0.02, copper_conductivity_s_per_m=None) is None
    part = {"loss_model": effective_loss_model(_DRAWN, _health([3, 7]), _CENSUS)}
    why = _loss_model_stale(part, 0.02)
    assert why and "partly" in why and "2 of 13" in why, why


def test_check_antenna_verdicts_reads_the_effective_model(tmp_path):
    board = tmp_path / "ant.kicad_pcb"
    board.write_text(COUPON.read_text())
    base = {"antenna_ref": "AE1", "f0_hz": 915e6, "pcb_sha256": pcb_sha256(board),
            "passed": True, "stage": "verdict",
            "s11": {"in_band_max_db": -6.05}, "resonance": {"detuning_pct": 0.3}}
    write_verdict_sidecar(board, {**base, "loss_model": {**_DRAWN,
                                                          "pec_conductor": False}})
    row = check_antenna_verdicts(board, [{"ref": "AE1", "f0_hz": 915e6}])["antennas"][0]
    assert row["status"] == "stale" and "SR-1613" not in row["detail"], row
    write_verdict_sidecar(board, {**base, "loss_model": _with_conductor_model(
        effective_loss_model(_DRAWN, _health([]), _CENSUS), {})})
    row = check_antenna_verdicts(board, [{"ref": "AE1", "f0_hz": 915e6}])["antennas"][0]
    assert row["status"] == "passed", row


# --- B: lossy copper is drawn 2-D ------------------------------------------------

def test_sheet_planes_are_the_dielectric_facing_faces():
    two = {"B.Cu": (0.0, 0.035), "F.Cu": (0.835, 0.87)}
    assert _copper_sheet_planes(two) == {"B.Cu": 0.035, "F.Cu": 0.835}
    four = {"B.Cu": (0.0, 0.035), "In2.Cu": (0.235, 0.27),
            "In1.Cu": (1.07, 1.105), "F.Cu": (1.305, 1.34)}
    # inner layers face the NEARER outer layer (microstrip over an inner plane)
    assert _copper_sheet_planes(four) == {"B.Cu": 0.035, "In2.Cu": 0.235,
                                          "In1.Cu": 1.105, "F.Cu": 1.305}
    assert _copper_sheet_planes({"F.Cu": (0.0, 0.035)}) == {"F.Cu": 0.0}
    assert _copper_sheet_planes({}) == {}


def _props(model) -> dict:
    out: dict = {}
    for p in model.csx.GetAllProperties():
        prims = p.GetAllPrimitives()
        out.setdefault(p.GetTypeString(), []).append(
            (p.GetName(), sorted({(q.GetTypeName(), q.GetDimension()) for q in prims})))
    return out


@requires_openems_bindings
def test_lossy_copper_is_planar_and_vias_are_pec_by_policy():
    from kicad_mcp.openems.conductor_model import sheet_census
    from kicad_mcp.openems.export import export_to_csxcad
    m = export_to_csxcad(EX / "via_transition.kicad_pcb",
                         copper_conductivity_s_per_m=SIGMA)
    census = sheet_census(m.csx)
    assert census["primitives"] > 0 and census["solid"] == 0, census
    assert census["planar"] == census["primitives"]
    props = _props(m)
    # every via lives on a PEC metal named for it — and only vias do
    vias = [name for name, _ in props.get("Metal", [])]
    assert vias and all(n.endswith("_via") for n in vias), props
    assert all(kinds == [("Cylinder", 3)] for _, kinds in props["Metal"]), props
    lm = m.summary["loss_model"]
    assert lm["copper"] == "ConductingSheet"
    assert lm["vias"].startswith("PEC")
    assert m.copper_sheet_z_mm == _copper_sheet_planes(m.layer_z_mm)
    assert lm["copper_sheet_z_mm"] == m.copper_sheet_z_mm


@requires_openems_bindings
def test_the_pec_export_is_unchanged():
    """The shape half of the byte-identity proof (the XML digests are in the
    PR): no sheet planes, no `_via` metals, every copper polygon a 3-D slab."""
    from kicad_mcp.openems.export import export_to_csxcad
    m = export_to_csxcad(EX / "via_transition.kicad_pcb")
    assert m.copper_sheet_z_mm == {}
    props = _props(m)
    assert "ConductingSheet" not in props
    assert not any(n.endswith("_via") for n, _ in props["Metal"])
    assert {k for _, kinds in props["Metal"] for k in kinds} == {
        ("Cylinder", 3), ("LinPoly", 3)}
    assert set(m.summary["loss_model"]) >= {"copper"}
    assert "vias" not in m.summary["loss_model"]


@requires_openems_bindings
def test_ports_land_on_the_sheets():
    from kicad_mcp.openems.export import export_to_csxcad
    from kicad_mcp.openems.run import _resolve_port
    port = {"at": [5.0, 5.0], "width_mm": 1.0, "axis": "x"}
    lossy = export_to_csxcad(EX / "via_transition.kicad_pcb",
                             copper_conductivity_s_per_m=SIGMA)
    pec = export_to_csxcad(EX / "via_transition.kicad_pcb")
    sheets = lossy.copper_sheet_z_mm
    # F.Cu over In1: identical to the PEC port (both faces face each other)
    a, b = (_resolve_port(port, m, "F.Cu", "In1.Cu") for m in (lossy, pec))
    assert (a["z_bottom"], a["z_top"]) == (b["z_bottom"], b["z_top"]) == (
        sheets["In1.Cu"], sheets["F.Cu"])
    # In1 over In2 (stripline-ish): the PEC port spans the facing faces, the
    # lossy one must land on the sheets, which face the outer layers
    s = _resolve_port(port, lossy, "In1.Cu", "In2.Cu")
    assert (s["z_bottom"], s["z_top"]) == (sheets["In2.Cu"], sheets["In1.Cu"])


# --- live: the engine accepts the sheets (coarse, seconds) -----------------------

@pytest.mark.openems
def test_live_coarse_solve_has_zero_fallback_and_the_control_does_not(
        tmp_path, monkeypatch):
    """The mechanism on a real engine, at a mesh too coarse to mean anything
    physically — the engine LOG is the whole point. Control: the pre-SR-1613
    extrusion (monkeypatched back) floods the log and is recorded as PEC."""
    from kicad_mcp.openems import export_stages as ES
    from kicad_mcp.openems.backend import OpenEMSBackend
    from kicad_mcp.openems.run import simulate_ports
    from tests.conftest import require_openems_solver_run
    if not OpenEMSBackend().available()["available"]:
        pytest.skip("openEMS unavailable")
    # #103: the box this coarse rig was written for (simulate_ports' default
    # until #103). On the 6 mm default its 300 steps end before the port has
    # a second sample, and there is no spectrum to post-process. MUR has no
    # absorber depth, so the small box is not refused.
    kw = {"signal_layer": "F.Cu", "ref_layer": "B.Cu", "driven_port": 0,
          "resolution_mm": 1.0, "min_gap_mm": 0.3, "nr_timesteps": 300,
          "n_freq": 21, "f_max_hz": 6e9, "copper_conductivity_s_per_m": SIGMA,
          "z_air_above_mm": 2.0, "z_air_below_mm": 0.5}
    port = {"at": [5.0, 5.0], "width_mm": 0.33, "axis": "y"}   # the trace's start
    r = simulate_ports(COUPON, [port], sim_dir=str(tmp_path / "planar"), **kw)
    require_openems_solver_run(r)
    fb = r["engine_health"]["conductor_fallback"]
    assert fb["lines"] == 0, fb
    assert r["loss_model"]["copper"] == "ConductingSheet"
    assert r["loss_model"]["copper_engine_fallback"]["primitives"] == 0
    assert r["loss_model"]["copper_sheets"]["solid"] == 0

    monkeypatch.setattr(ES._CsxBuilder, "copper_extent",
                        lambda self, layer, zb, zt: (zb, zt - zb))
    c = simulate_ports(COUPON, [port], sim_dir=str(tmp_path / "extruded"), **kw)
    require_openems_solver_run(c)
    assert c["engine_health"]["conductor_fallback"]["lines"] > 0
    assert c["engine_health"]["healthy"] is not True
    assert c["loss_model"]["copper"].startswith("PEC (engine fell back")
    # The issue-number scrub took the tag out of runtime strings (the other
    # asserts here were flipped then); the fallback warning itself is the point.
    assert any(w.startswith("conductor model: openEMS graded") and "as PEC" in w
               for w in c["warnings"]), c["warnings"]
    assert not any("SR-1613" in w for w in c["warnings"])
