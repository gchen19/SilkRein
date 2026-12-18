"""Issue SR-95 — ``rf_net_sparams``: the one-call productization of the SR-288
recipe (plan → solve → health-gate).

Three tiers, per the repo's openEMS conventions:

* **Default suite (no bindings):** the health-verdict trust rule as a pure
  function, ``worst_engine_health``, the failure stages, and — the lane-A
  acceptance pin — a kwargs-parity test proving the wrapper forwards *exactly*
  the recipe the SR-288 solar gate validated (so reproducing the gate through
  the wrapper is the same computation, without burning a 30-min solve here).
* **MCP surface:** registration + plan-echo trimming.
* **Solver tier (``@pytest.mark.openems``, quiet box):** the microstrip
  coupon's 242 ps known answer reproduced through the wrapper. The solar gate
  itself runs through the wrapper too — see ``test_openems_region.py``.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.openems import sparams
from kicad_mcp.openems.health import worst_engine_health
from kicad_mcp.openems.region import region_of_net
from kicad_mcp.openems.sparams import health_verdict, rf_net_sparams
from tests._fdtd_gate_health import assert_run_healthy
from tests.conftest import requires_openems_bindings

REPO = Path(__file__).resolve().parents[2]
EX = REPO / "kicad_mcp" / "examples" / "phase_7c_openems"
MICROSTRIP = EX / "microstrip_50ohm.kicad_pcb"
SOLAR = REPO / "solar_charger" / "solar_charger.kicad_pcb"
# Same gate net as test_openems_region.py's solar leg.
NET = "/MCU_Touch_Display_GDEY0213B74-T11/MCU_LPUART_TX"

#: SR-1177 — the shared bindings gate. This was a module-local
#: ``pytest.mark.skipif(not <bindings>, …)``, and a ``skipif`` can only ever
#: *skip*: on a runner that is supposed to carry CSXCAD these tests vanished
#: silently and the lane read green. Absence is now a hard FAILURE under
#: ``KICAD_MCP_OPENEMS_REQUIRED=1`` (SR-1112's convention).
requires_openems = requires_openems_bindings


# ===========================================================================
# health_verdict — the measured trust rule, graded on synthetic results
# ===========================================================================

def _result(healthy, verdict, s_max=-0.1, parsed=True):
    return {
        "engine_health": {"parsed": parsed, "healthy": healthy,
                          "verdict": verdict},
        "s_db": {"S11": [-12.0, -10.0], "S21": [-0.3, s_max]},
    }


def test_verdict_clean_run_is_trusted():
    v = health_verdict(_result(True, "decayed"))
    assert v["trusted"] is True
    assert v["passive"] is True
    assert v["reasons"] == []
    assert v["max_s_db"] == -0.1
    assert v["engine_verdict"] == "decayed"


def test_verdict_under_integrated_is_discard_even_when_passive():
    v = health_verdict(_result(False, "under_integrated"))
    assert v["trusted"] is False
    assert v["passive"] is True          # passivity alone must not rescue it
    assert any("under_integrated" in r for r in v["reasons"])


def test_verdict_rising_flag_is_decided_by_passivity():
    # rising + passive = trusted (measured: the healthy crop cavity rises
    # +13 dB while its poles stay accurate) …
    v = health_verdict(_result(None, "rising"))
    assert v["trusted"] is True
    # … rising + gain = rig failure.
    v = health_verdict(_result(None, "rising", s_max=3.2))
    assert v["trusted"] is False
    assert v["passive"] is False
    assert any("non-passive" in r for r in v["reasons"])


def test_verdict_rising_tail_over_threshold_is_broken_even_when_passive():
    """Measured 2026-07-18 (diag_coupon_matrix): at tail slope +55 dB the
    coupon's S21 phase read −12° vs the −87° known answer while max |S|
    stayed at +0.43 dB — under the passivity ceiling. Passivity alone must
    not rescue a spectrum the instability already owns."""
    def rising(tail):
        r = _result(None, "rising", s_max=0.43)
        r["engine_health"]["tail_slope_db"] = tail
        return r

    assert health_verdict(rising(55.01))["trusted"] is False    # V3 broken
    assert health_verdict(rising(21.28))["trusted"] is False    # V1 broken
    v = health_verdict(rising(55.01))
    assert any("MUR instability" in r for r in v["reasons"])
    # the measured-benign side of the 18 dB midpoint stays trusted
    assert health_verdict(rising(14.25))["trusted"] is True     # crop cavity
    assert health_verdict(rising(1.51))["trusted"] is True      # V2 correct
    # the tripwire is rising-specific: a decayed run with a nonsense slope
    # field is not second-guessed
    ok = _result(True, "decayed")
    ok["engine_health"]["tail_slope_db"] = 55.0
    assert health_verdict(ok)["trusted"] is True


def test_verdict_gain_fails_even_with_clean_engine():
    v = health_verdict(_result(True, "decayed", s_max=15.0))
    assert v["trusted"] is False
    assert any("non-passive" in r for r in v["reasons"])


def test_verdict_needs_engine_evidence():
    v = health_verdict({"s_db": {"S21": [-0.1]}})        # no engine_health
    assert v["trusted"] is False
    assert any("no energy-decay evidence" in r for r in v["reasons"])
    v = health_verdict(_result(None, "no_samples", parsed=False))
    assert v["trusted"] is False


def test_verdict_passivity_threshold_is_the_calibrated_half_db():
    assert health_verdict(_result(True, "decayed", s_max=0.5))["trusted"]
    assert not health_verdict(_result(True, "decayed", s_max=0.6))["trusted"]


def test_verdict_no_samples_at_all():
    v = health_verdict({"engine_health": {"parsed": True, "healthy": True,
                                          "verdict": "decayed"},
                        "s_db": {}})
    assert v["trusted"] is False
    assert v["max_s_db"] is None


def test_worst_engine_health_ranking():
    clean = {"healthy": True, "verdict": "decayed"}
    flag = {"healthy": None, "verdict": "rising"}
    bad = {"healthy": False, "verdict": "under_integrated"}
    assert worst_engine_health([clean, flag, bad]) is bad
    assert worst_engine_health([clean, flag]) is flag
    assert worst_engine_health([clean, clean]) is clean
    assert worst_engine_health([]) is None
    assert worst_engine_health([None, clean]) is clean


# ===========================================================================
# Recipe parity — the wrapper must make EXACTLY the SR-288 gate's calls
# ===========================================================================

_PLAN = {
    "ok": True, "resolution_mm": 0.2,
    "mesh_lines": {"x": [1.0, 2.0], "y": [3.0]},
    "mesh_keep": {"x": [1.5], "y": [3.5]},
    "min_gap_mm": 0.03,
}
_SIM = {
    "ok": True, "n_ports": 2,
    "s_db": {"S11": [-10.0], "S21": [-0.2]},
    "s_deg": {"S11": [10.0], "S21": [-30.0]},
    "engine_health": {"parsed": True, "healthy": True, "verdict": "decayed"},
}


def _record_into(calls, ret):
    def fake(*args, **kwargs):
        calls.append((args, kwargs))
        return dict(ret)
    return fake


def test_wrapper_forwards_exactly_the_solar_gate_recipe(monkeypatch):
    """Lane-A acceptance (kickoff 2026-07-18): the solar gate reproduced
    through the wrapper *byte-comparable to the test path* — pinned here as
    call-for-call kwargs equality with the recipe in
    ``test_solar_pad_ports_s21_phase_delay_matches_eps_eff``, which the gate
    (now itself routed through the wrapper) validated end-to-end."""
    plan_calls, sim_calls = [], []
    monkeypatch.setattr(sparams, "plan_region_mesh",
                        _record_into(plan_calls, _PLAN))
    monkeypatch.setattr(sparams, "simulate_net",
                        _record_into(sim_calls, _SIM))

    reg = region_of_net(SOLAR, NET, margin_mm=2.0)
    r = rf_net_sparams(SOLAR, NET, f_max_hz=5e9, ref_layer="In2.Cu")

    (plan_args, plan_kw), = plan_calls
    assert plan_args == (SOLAR, reg)
    assert plan_kw == {
        "f_max_hz": 5e9, "max_cells": 12_000_000, "air_margin_mm": 5.0,
        "resolve_traces": True, "draw_pads": True,
        "corridor_net": NET, "corridor_cells": 3,
        # issue SR-302/SR-378: the corridor-keyed thin-core cap flows through the
        # planner — ref_layer keys the core gap, min_core_cells opt-in (None).
        "ref_layer": "In2.Cu", "min_core_cells": None,
    }

    (sim_args, sim_kw), = sim_calls
    assert sim_args == (SOLAR, NET)
    assert sim_kw == {
        "ref_layer": "In2.Cu", "z0": 50.0, "full_matrix": False,
        "max_ports": None, "f_max_hz": 5e9,
        "resolution_mm": _PLAN["resolution_mm"],
        "air_margin_mm": 5.0, "boundary": "MUR", "end_criteria": 1e-4,
        "n_freq": 401, "nr_timesteps": 120_000,
        "mesh_override": _PLAN["mesh_lines"],
        "mesh_keep": _PLAN["mesh_keep"],
        "min_gap_mm": _PLAN["min_gap_mm"], "max_cells": 12_000_000,
        "region_mm": reg, "anchor": "pads", "stitch_crop_nets": ["GND"],
        "preflight": False, "sim_dir": None, "verbose": 0,
    }

    assert r["ok"] is True
    assert r["plan"] == _PLAN
    assert r["health"]["trusted"] is True


def test_wrapper_open_ends_anchor_plans_without_pads(monkeypatch):
    plan_calls, sim_calls = [], []
    monkeypatch.setattr(sparams, "plan_region_mesh",
                        _record_into(plan_calls, _PLAN))
    monkeypatch.setattr(sparams, "simulate_net",
                        _record_into(sim_calls, _SIM))
    rf_net_sparams(MICROSTRIP, "RF", f_max_hz=10e9, anchor="open_ends")
    (_, plan_kw), = plan_calls
    assert plan_kw["draw_pads"] is False       # matches simulate_net's choice
    (_, sim_kw), = sim_calls
    assert sim_kw["anchor"] == "open_ends"


def test_wrapper_explicit_region_and_empty_stitch(monkeypatch):
    plan_calls, sim_calls = [], []
    monkeypatch.setattr(sparams, "plan_region_mesh",
                        _record_into(plan_calls, _PLAN))
    monkeypatch.setattr(sparams, "simulate_net",
                        _record_into(sim_calls, _SIM))
    reg = (1.0, 2.0, 3.0, 4.0)
    rf_net_sparams(SOLAR, NET, f_max_hz=5e9, region_mm=list(reg),
                   stitch_crop_nets=())
    (plan_args, _), = plan_calls
    assert plan_args == (SOLAR, reg)
    (_, sim_kw), = sim_calls
    assert sim_kw["region_mm"] == reg
    assert sim_kw["stitch_crop_nets"] is None


def test_wrapper_stage_region_failure():
    r = rf_net_sparams(SOLAR, "NOT_A_NET", f_max_hz=5e9)
    assert r["ok"] is False
    assert r["stage"] == "region"
    assert "NOT_A_NET" in r["error"]


def test_wrapper_stage_plan_failure(monkeypatch):
    monkeypatch.setattr(
        sparams, "plan_region_mesh",
        _record_into([], {"ok": False, "error": "crop a smaller region"}))
    r = rf_net_sparams(SOLAR, NET, f_max_hz=5e9)
    assert r["ok"] is False
    assert r["stage"] == "plan"
    assert "crop a smaller region" in r["error"]
    assert r["plan"]["ok"] is False


def test_wrapper_stage_plan_valueerror(monkeypatch):
    def boom(*a, **kw):
        raise ValueError("corridor net keeps no routed copper")
    monkeypatch.setattr(sparams, "plan_region_mesh", boom)
    r = rf_net_sparams(SOLAR, NET, f_max_hz=5e9)
    assert r["ok"] is False and r["stage"] == "plan"


def test_wrapper_stage_solve_failure_carries_plan(monkeypatch):
    monkeypatch.setattr(sparams, "plan_region_mesh",
                        _record_into([], _PLAN))
    monkeypatch.setattr(sparams, "simulate_net",
                        _record_into([], {"ok": False, "error": "no engine"}))
    r = rf_net_sparams(SOLAR, NET, f_max_hz=5e9)
    assert r["ok"] is False
    assert r["stage"] == "solve"
    assert r["plan"] == _PLAN


# ===========================================================================
# MCP surface
# ===========================================================================

def test_mcp_tool_registered():
    from kicad_mcp.openems.server import _TOOLS, openems_rf_net_sparams
    assert openems_rf_net_sparams in _TOOLS


def test_mcp_tool_trims_plan_echo(monkeypatch):
    from kicad_mcp.openems import server

    def fake(*args, **kwargs):
        fake.kwargs = kwargs
        return {"ok": True, "plan": dict(_PLAN),
                "health": {"trusted": True}, "s_db": {}}
    monkeypatch.setattr(sparams, "rf_net_sparams", fake)
    r = server.openems_rf_net_sparams(str(SOLAR), NET, f_max_hz=5e9)
    # mesh-line lists become per-axis counts (the lattice can be thousands
    # of floats — an agent needs the shape, not the payload)
    assert r["plan"]["mesh_lines"] == {"x": 2, "y": 1}
    assert r["plan"]["mesh_keep"] == {"x": 1, "y": 1}
    assert r["plan"]["min_gap_mm"] == _PLAN["min_gap_mm"]
    assert fake.kwargs["stitch_crop_nets"] == ("GND",)   # default restored


# ===========================================================================
# Solver tier — the coupon known answer through the wrapper
# ===========================================================================

@pytest.mark.openems
@requires_openems
def test_microstrip_coupon_through_wrapper_matches_known_answer():
    """Lane-A acceptance leg 2 (kickoff 2026-07-18): a fixture-grade coupon
    reproduced against its committed oracle through the same wrapper. The
    microstrip coupon (not the stub notch: a z0 lumped port on the notch's
    deliberately-open stub end would load the resonator and destroy the
    physics) — S21 phase slope between the two auto-derived open-end ports
    vs ``expected.json``'s closed-form 242 ps one-way delay. 10 GHz is the
    thin-trace-microstrip class ceiling (λ/50 = 0.29 mm resolves the 0.33 mm
    trace; 4 GHz meshes coarser than the trace and destabilizes MUR).

    ``nr_timesteps=60000``, NOT the wrapper's solar-calibrated 120k default
    — measured matrix 2026-07-18 (``scratchpad/diag_coupon_matrix.py``): the
    cropped coupon is MUR-marginal and never reaches the −40 dB end
    criteria; at 60k the slow instability is +1.5 dB of tail and the phase
    answer is −86.8° vs −87.1° known, at 120k (identical mesh) it is +55 dB
    of tail and the spectrum is garbage (−12°). More timesteps is NOT
    monotonically safer on marginal-MUR boards. At the 120k default this
    board now correctly comes back ``trusted=False`` via the rising-tail
    tripwire — which is the product behavior, and the 60k window below is
    the class-validated integration window.

    A ZERO-THICKNESS comparison (SR-3491). The board export draws the 35 um
    copper as a slab one mesh cell thick; the known answer is the t = 0
    closed form (eps_eff 3.29, 242.012 ps, −87.12° at 1 GHz). The 35 um form
    is eps_eff 3.1596, 237.169 ps, −85.381°. Measured 2026-12-10 (one solve,
    this call): 243.9 ps, 0.8 % above t = 0 and 2.8 % above 35 um — inside
    the 10 % window either way, so this mesh cannot tell the two apart and a
    pass is not evidence for either form."""
    import numpy as np

    known = json.loads((EX / "expected.json").read_text())["known_answer"]
    r = rf_net_sparams(MICROSTRIP, "RF", f_max_hz=10e9, anchor="open_ends",
                       nr_timesteps=60000)
    assert r["ok"], r.get("error")
    assert r["n_ports"] == 2
    assert r["plan"]["resolution_covers_traces"] is True
    assert r["health"]["trusted"], r["health"]
    assert_run_healthy(r)                       # #257: the gate rule

    f = np.asarray(r["freq_hz"])
    phase = np.unwrap(np.deg2rad(np.asarray(r["s_deg"]["S21"])))
    band = (f >= 1.0e9) & (f <= 8.0e9)
    slope, _ = np.polyfit(f[band], phase[band], 1)
    tau_ps = -slope / (2.0 * np.pi) * 1e12
    # ±10 %: the 5 % εeff model tolerance the direct oracle uses, plus the
    # un-de-embedded open-end launch (small here — no pads; SR-302 tracks the
    # de-embed proper). The known answer is the t = 0 delay (SR-3491, above).
    assert tau_ps == pytest.approx(known["total_one_way_delay_ps"], rel=0.10), (
        f"S21 delay {tau_ps:.1f} ps vs known answer "
        f"{known['total_one_way_delay_ps']} ps")
