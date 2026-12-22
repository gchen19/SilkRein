"""Design orchestrator (issue SR-98 sessions 3-4): requirement → verified design.

Unit tests exercise the pure orchestration (no out_dir → no build/ERC/sim):
decision → executor calls → merged buildable spec, the honest failure
surfaces, and the bounded iterate loop (realization monkeypatched). The
integration test at the bottom is the issue's acceptance bar: one
active-filter requirement goes requirement → spec → build_project →
kicad-cli ERC zero errors → ngspice AC vs the original Bode mask.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring import design_orchestrator as do
from kicad_mcp.authoring.design_orchestrator import synthesize_design
from kicad_mcp.simulation import SpiceBackend

requires_ngspice = pytest.mark.skipif(
    not SpiceBackend().available()["available"],
    reason="ngspice not on PATH",
)
requires_kicad_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None,
    reason="kicad-cli not on PATH",
)


def _lp(cutoff, stop=None, atten=None, **mask_extra):
    mask = {"kind": "lowpass", "cutoff_hz": cutoff, **mask_extra}
    if stop is not None:
        mask.update(stopband_hz=stop, stopband_atten_db=atten)
    return mask


ACTIVE_REQ = {
    # The golden "moderate_active_lp_with_gain" fixture shape (SR-98 session 1),
    # with the corner at 1 kHz so the generic simulation op-amp
    # (kicad_builtin_opamp, GBW 400 kHz) has honest headroom for the
    # H0=10 MFB stage.
    "bode_mask": _lp(1e3, 10e3, 40),
    "gain_db": 20,
    "signal": {"v_peak": 0.1, "f_max_hz": 1e3},
    "constraints": {"supplies_v": [5, -5]},
}


def _steps(result):
    return [s["step"] for s in result["pipeline"]]


# --- pure orchestration (no out_dir) ---------------------------------------------


def test_active_requirement_emits_buildable_spec():
    res = synthesize_design(ACTIVE_REQ)
    assert res["ok"] and res["status"] == "spec_emitted"
    assert res["architecture"] == "active"
    # merged buildable spec with the op-amp + rails present
    spec = res["circuit_spec"]
    refs = {p["ref"] for p in spec["parts"]}
    assert any(r.startswith("U") for r in refs)
    nets = {n["name"] for n in spec["nets"]}
    assert {"IN", "OUT", "GND", "VCC", "VEE"} <= nets
    # audit trail: every executor named, with what it produced
    assert _steps(res)[:2] == ["decide_architecture", "rail_plan"]
    assert "synthesize_filter" in _steps(res)
    filt_step = next(s for s in res["pipeline"]
                     if s["step"] == "synthesize_filter")
    assert filt_step["tool"] == "synthesize_filter"
    assert "circuit_spec" in filt_step["produced"]
    # split supply mapped, no synthesis needed
    assert res["power"]["rail_map"] == {"VCC": 5.0, "VEE": -5.0, "GND": 0.0}
    # the SR-89 part requirement rides through from the architect
    assert any(p["part_class"] == "opamp"
               for p in res["part_requirements"])
    assert res["attempts"][0]["verdict"] == "spec_emitted"
    assert res["filter"]["meets_spec"]


def test_passive_requirement_includes_terminations():
    res = synthesize_design({
        "bode_mask": _lp(2e6, 10e6, 40),
        "source_impedance_ohm": 50,
    })
    assert res["ok"] and res["architecture"] == "passive"
    refs = {p["ref"] for p in res["circuit_spec"]["parts"]}
    # the built artifact carries the terminations it is verified against
    assert {"RS1", "RL1"} <= refs
    assert "power" not in res  # no rails to plan for a passive network


def test_infeasible_reports_the_architect_rationale():
    res = synthesize_design({
        # Brick-wall mask with digital closed by the power budget:
        # order explosion, explicitly infeasible.
        "bode_mask": _lp(10e3, 10.5e3, 100),
        "gain_db": 20,
        "constraints": {"power_budget_w": 1e-3},
    })
    assert not res["ok"] and res["status"] == "infeasible"
    assert "No architecture realizes this mask" in res["why"]
    assert "circuit_spec" not in res  # nothing emitted for an infeasible mask


def test_rf_verdict_is_an_honest_handoff():
    res = synthesize_design({
        "bode_mask": {"kind": "bandpass", "center_hz": 2.44e9,
                      "bandwidth_hz": 80e6, "order": 3},
        "source_impedance_ohm": 50, "load_impedance_ohm": 50,
    })
    assert not res["ok"] and res["status"] == "rf_handoff_only"
    assert "not built yet" in res["why"]
    assert res["handoff"]["path"] == "rf_distributed"
    assert "circuit_spec" not in res


def test_digital_branch_orchestrates_sizing_and_analog_guards():
    res = synthesize_design({
        # The golden "audio_brick_wall" fixture: order-21 chebyshev estimate
        # → digital.
        "bode_mask": _lp(20e3, 24e3, 90, ripple_db=0.1),
        "snr_db": 96,
    })
    assert res["ok"] and res["status"] == "digital_chain_sized"
    assert res["architecture"] == "digital"
    assert res["buildable"] is False
    digital = res["digital"]
    assert digital["sizing"]["recommended"]["fs_hz"] > 2 * 20e3
    # the SR-96 executor ran for both analog guard filters
    for leg in ("anti_alias", "reconstruction"):
        assert digital[leg]["meets_spec"], leg
        assert digital[leg]["circuit_spec"]["parts"]
    # part selection residual is named, not silently skipped
    assert any("part selection is open scope" in r for r in res["residual"])
    steps = _steps(res)
    assert "size_digital_filter_path" in steps
    assert "synthesize_filter[anti_alias]" in steps


def test_single_positive_supply_invokes_power_executor():
    res = synthesize_design({
        "bode_mask": _lp(10e3, 100e3, 40),
        "gain_db": 20,
        "constraints": {"supplies_v": [5]},
    })
    assert res["ok"]
    power = res["power"]
    assert power["rail_map"] == {"VCC": 5.0, "VEE": 0.0, "GND": 0.0}
    # the SR-100 executor produced the mid-supply bias network
    frag = power["bias_subcircuit"]
    assert {p["ref"] for p in frag["parts"]} >= {"R_2V5A_T", "R_2V5A_B"}
    assert any(s["step"] == "rail_synthesis" and s["tool"] ==
               "synthesize_power_tree" for s in res["pipeline"])
    # ...and the not-merged residual is called out, not silent
    assert any("bias" in w for w in res["warnings"])


def test_no_positive_rail_fails_the_rail_plan_honestly():
    res = synthesize_design({
        "bode_mask": _lp(10e3, 100e3, 40),
        "gain_db": 20,
        "constraints": {"supplies_v": [-5]},
    })
    assert not res["ok"] and res["status"] == "rail_plan_failed"
    assert "positive supply" in res["why"]


def test_mfb_gain_distributed_across_stages():
    """A 20 dB total on an order-4 MFB (2 gain stages) must land ~10 dB per
    stage, not 20 dB per stage (which would realize +40 dB)."""
    res = synthesize_design({
        "bode_mask": {"kind": "lowpass", "cutoff_hz": 10e3, "order": 4},
        "gain_db": 20,
        "constraints": {"supplies_v": [12, -12]},
    })
    assert res["ok"]
    gains = res["attempts"][0]["synthesis"]["stage_gains"]
    assert len(gains) == 2
    for g in gains:
        assert g == pytest.approx(10.0 ** 0.5, rel=0.15)  # ~3.16x per stage
    assert any(s["step"] == "gain_distribution" for s in res["pipeline"])


def test_iterate_loop_bumps_order_and_records_attempts(tmp_path, monkeypatch):
    """Mask fail → re-synthesize at order+1, every attempt recorded."""
    calls = []

    def fake_realize(spec, mask, out_dir, name, rail_map, pipeline, **kw):
        order = len(calls)
        calls.append(name)
        verdict = "mask_fail" if len(calls) < 3 else "mask_pass"
        return {
            "verdict": verdict,
            "build": {"project": name, "files": {"sch": f"{name}.kicad_sch"}},
            "erc": {"ok": True, "error_count": 0, "warning_count": 1,
                    "violations": {}},
            "spice_ac": {"ok": True},
            "mask_check": {
                "ok": verdict == "mask_pass", "reference_db": 0.0,
                "bands": [] if verdict == "mask_pass" else [
                    {"band": "stopband",
                     "requirement": "attenuation >= 40 dB",
                     "margin_db": -3.0, "ok": False}],
            },
        }

    monkeypatch.setattr(do, "_realize_attempt", fake_realize)
    res = synthesize_design(ACTIVE_REQ, tmp_path, project_name="loop",
                            max_attempts=3)
    assert res["ok"] and res["status"] == "verified"
    assert [a["verdict"] for a in res["attempts"]] == \
        ["mask_fail", "mask_fail", "mask_pass"]
    orders = [a["order"] for a in res["attempts"]]
    assert orders == sorted(orders) and orders[1] == orders[0] + 1
    assert calls == ["loop", "loop_r2", "loop_r3"]
    # the iterate decisions are in the audit trail
    assert sum(1 for s in res["pipeline"] if s["step"] == "iterate") == 2


def test_iterate_loop_exhausts_and_stays_honest(tmp_path, monkeypatch):
    def always_fail(spec, mask, out_dir, name, rail_map, pipeline, **kw):
        return {
            "verdict": "mask_fail",
            "build": {"project": name, "files": {"sch": f"{name}.kicad_sch"}},
            "erc": {"ok": True, "error_count": 0, "warning_count": 0,
                    "violations": {}},
            "spice_ac": {"ok": True},
            "mask_check": {"ok": False, "reference_db": 0.0, "bands": [
                {"band": "stopband", "requirement": "attenuation >= 40 dB",
                 "margin_db": -5.0, "ok": False}]},
        }

    monkeypatch.setattr(do, "_realize_attempt", always_fail)
    res = synthesize_design(ACTIVE_REQ, tmp_path, max_attempts=2)
    assert not res["ok"] and res["status"] == "mask_failed"
    assert len(res["attempts"]) == 2
    assert "stopband" in res["why"]
    assert any("exhausted" in w for w in res["warnings"])


def test_erc_failure_stops_the_iteration(tmp_path, monkeypatch):
    def erc_fails(spec, mask, out_dir, name, rail_map, pipeline, **kw):
        return {"verdict": "erc_failed",
                "build": {"project": name,
                          "files": {"sch": f"{name}.kicad_sch"}},
                "erc": {"ok": False, "error_count": 2, "warning_count": 0,
                        "violations": {"error:pin_not_driven": 2}}}

    monkeypatch.setattr(do, "_realize_attempt", erc_fails)
    res = synthesize_design(ACTIVE_REQ, tmp_path, max_attempts=3)
    assert not res["ok"] and res["status"] == "erc_failed"
    assert len(res["attempts"]) == 1  # order bumps cannot fix ERC


def test_contradictory_intake_raises():
    with pytest.raises(ValueError, match="stopband"):
        synthesize_design({"bode_mask": _lp(10e3, 5e3, 40)})


# --- part selection: SR-89 triage wired in (the PR SR-224 residual) -------------------


def _listing(mpn, mfr, package, price, gbw, slew, vmin, vmax, output="CMOS, Rail-to-Rail"):
    """An invented op-amp listing in DigiKey's parameter names."""
    return {
        "mpn": mpn, "manufacturer": mfr, "unit_price": price,
        "quantity_available": 1000, "product_status": "Active",
        "parameters": {
            "Gain Bandwidth Product": gbw, "Slew Rate": slew,
            "Voltage - Supply Span (Min)": vmin,
            "Voltage - Supply Span (Max)": vmax,
            "Output Type": output, "Current - Output / Channel": "20 mA",
            "Supplier Device Package": package,
        },
    }


def _opamp_candidates() -> list[dict]:
    """Two parts that suit TRIAGE_REQ, the cheaper first, and two that do not."""
    return [
        _listing("GOOD-A", "Acme", "SOT-23-5", 0.30, "3 MHz", "2V/µs", "2.7 V", "5.5 V"),
        _listing("GOOD-B", "Acme", "SOT-23-5", 0.40, "1 MHz", "1V/µs", "1.8 V", "5.5 V"),
        _listing("SLOW", "Acme", "SOT-23-5", 0.10, "350 kHz", "0.16V/µs", "1.8 V", "5.5 V"),
        _listing("HIGH-V", "Acme", "SOT-23-5", 0.20, "3 MHz", "2V/µs", "4.5 V", "36 V"),
    ]


# Single positive rail: the part must run on a 3.3 V span, and 0.15 V x 10
# around the 1.65 V mid-supply bias comes within 0.15 V of each rail, so the
# output must be rail-to-rail.
TRIAGE_REQ = {
    "bode_mask": _lp(1e3, 10e3, 40),
    "gain_db": 20,
    "signal": {"v_peak": 0.15, "f_max_hz": 1e3},
    "constraints": {"supplies_v": [3.3]},
}


def _opamp_parts(res):
    return [p for p in res["circuit_spec"]["parts"] if p.get("spice")]


def test_generic_default_never_touches_triage():
    """part_selection='generic' (the default) is the pre-SR-89 behavior:
    no triage import, no SR-89 pipeline steps, parts stay generic."""
    res = synthesize_design(TRIAGE_REQ)
    assert res["ok"]
    assert "part_selection" not in res
    assert all(s["tool"] != "triage_parts" for s in res["pipeline"])
    assert all(p["value"] == "OPAMP" for p in _opamp_parts(res))


def test_triage_selects_real_opamp_and_merges_it_into_the_spec():
    """requirement → the synthesized filter's op-amp profile → triage_parts +
    opamp_check over the supplied listings → the winner's MPN in the
    emitted circuit_spec, with the full verdict in the audit."""
    res = synthesize_design(TRIAGE_REQ, part_selection="triage",
                            part_candidates={"opamp": _opamp_candidates()})
    assert res["ok"] and res["status"] == "spec_emitted"

    # the audit records the verdict: winner, why-this-one, partition counts
    sels = res["part_selection"]["selections"]
    opamp = next(s for s in sels if s["part_class"] == "opamp")
    assert opamp["scope"] == "spec" and opamp["selected"]
    assert opamp["mpn"] == "GOOD-A"          # the cheaper of the two that pass
    # marginal: the listings do not say at which supply they were measured (#590)
    assert opamp["verdict"] == "marginal"
    assert opamp["counts"] == {"candidates": 4, "meets": 0,
                               "marginal": 2, "fails": 2}
    assert opamp["unverified"] == [
        "gain_bandwidth_hz, slew_rate_v_per_us: not given for the 3.3 V supply"]
    assert "cheaper than GOOD-B" in opamp["rationale"]  # why-this-one delta
    assert opamp["opamp_check"]["ok"]
    assert opamp["package"] == "SOT-23-5"
    assert opamp["stock"] and opamp["unit_price"]
    step = next(s for s in res["pipeline"]
                if s["step"] == "part_selection[opamp]")
    assert step["tool"] == "triage_parts" and step["ok"]
    assert "GOOD-A" in step["produced"]
    assert "2 marginal" in step["produced"]

    # the winner flows into the emitted spec parts (value + BOM properties)
    for part in _opamp_parts(res):
        assert part["value"] == "GOOD-A"
        assert part["mpn"] == "GOOD-A"
        assert part["properties"]["MPN"] == "GOOD-A"
        assert part["properties"]["Manufacturer"] == "Acme"
        assert part["properties"]["Package"] == "SOT-23-5"
        # SOT-23-5 cannot host the generic 8-pin op-amp pin map — the
        # footprint is honestly kept generic, never silently mismatched
        assert part["footprint"] == "SOIC-8"
    assert any("pin map" in w and "GOOD-A" in w for w in res["warnings"])
    # ...and the sim-model honesty note is recorded
    assert any("kicad_builtin_opamp" in w and "GOOD-A" in w
               for w in res["warnings"])

    # the SR-100 power-tree regulator requirements (single-supply branch) are
    # triaged too; today they fail triage's interchange validation (SR-100
    # emits its own class/field names) and that is recorded, not shimmed
    info = [s for s in sels if s["scope"] == "informational"]
    assert info, "single positive rail must surface the SR-100 requirements"
    for s in info:
        assert not s["selected"]
        assert "fell back to generic" in s["why"]
        assert "unknown part_class" in s["why"]


def test_triage_footprint_follows_a_pin_compatible_package():
    """An 8-pin winner package rides the existing map_ic_footprint plumbing
    into the spec footprint (HSOIC-8 → catalog SOIC-8-EP, pads 1-9 cover
    the generic op-amp pin map) — no new footprint pipeline."""
    cand = {
        "mpn": "FAKE8-OP", "manufacturer": "Acme", "unit_price": 0.5,
        "quantity_available": 1000, "product_status": "Active",
        "parameters": {
            "Gain Bandwidth Product": "2 MHz",
            "Slew Rate": "1V/us",
            "Voltage - Supply Span (Min)": "1.8 V",
            "Voltage - Supply Span (Max)": "5.5 V",
            "Output Type": "Rail-to-Rail",
            "Supplier Device Package": "HSOIC-8",
        },
    }
    res = synthesize_design(TRIAGE_REQ, part_selection="triage",
                            part_candidates={"opamp": [cand]})
    assert res["ok"]
    part = _opamp_parts(res)[0]
    assert part["value"] == "FAKE8-OP"
    assert part["footprint"] == "SOIC-8-EP"
    assert part["symbol"] == "Connector_Generic:Conn_01x09"
    assert not any("pin map" in w for w in res["warnings"])
    merge = next(s for s in res["pipeline"] if s["step"] == "spec_merge[opamp]")
    assert "SOIC-8-EP" in merge["produced"]


def test_triage_all_fail_falls_back_to_generic_and_says_why():
    """A split ±5 V supply is a 10 V span, which no 5.5 V part covers — the
    design continues on the generic part with the reason in the
    audit, never pretending a real part was chosen."""
    res = synthesize_design(ACTIVE_REQ, part_selection="triage",
                            part_candidates={"opamp": _opamp_candidates()[:3]})
    assert res["ok"] and res["status"] == "spec_emitted"  # still emits
    opamp = next(s for s in res["part_selection"]["selections"]
                 if s["part_class"] == "opamp")
    assert not opamp["selected"]
    assert opamp["why"].startswith("fell back to generic — ")
    step = next(s for s in res["pipeline"]
                if s["step"] == "part_selection[opamp]")
    assert not step["ok"]
    assert "fell back to generic" in step["produced"]
    assert any("fell back to generic" in w for w in res["warnings"])
    assert all(p["value"] == "OPAMP" for p in _opamp_parts(res))


def test_triage_ranks_without_price_when_candidates_are_in_two_currencies():
    """The requirement is written here, so the caller cannot add rates (#579)."""
    usd = _opamp_candidates()
    alone = synthesize_design(TRIAGE_REQ, part_selection="triage",
                              part_candidates={"opamp": usd})
    pick = alone["part_selection"]["selections"][0]["mpn"]
    mixed = [{**c, "currency": "USD" if c["mpn"] == pick else "EUR"} for c in usd]
    res = synthesize_design(TRIAGE_REQ, part_selection="triage", require_real_parts=True,
                            part_candidates={"opamp": mixed})
    assert res["ok"], res
    [opamp] = [s for s in res["part_selection"]["selections"] if s["part_class"] == "opamp"]
    assert opamp["selected"]
    said = [w for w in res["warnings"] if w.startswith("part_selection (opamp): ")]
    assert "price was left out of the ranking" in said[0] and "(EUR, USD)" in said[0]
    assert "one currency" in said[1]
    assert not any("left out" in w for w in alone["warnings"])


def test_triage_no_candidates_falls_back_honestly():
    res = synthesize_design(TRIAGE_REQ, part_selection="triage",
                            part_candidates={"opamp": []})
    assert res["ok"]
    opamp = next(s for s in res["part_selection"]["selections"]
                 if s["part_class"] == "opamp")
    assert not opamp["selected"]
    assert "no candidate" in opamp["why"]
    assert all(p["value"] == "OPAMP" for p in _opamp_parts(res))


def test_require_real_parts_fails_loudly_instead_of_degrading():
    res = synthesize_design(TRIAGE_REQ, part_selection="triage",
                            part_candidates={"opamp": []},
                            require_real_parts=True)
    assert not res["ok"] and res["status"] == "part_selection_failed"
    assert "opamp" in res["why"]
    assert "fell back to generic" in res["why"]
    assert "circuit_spec" not in res  # failed before synthesis, loudly


def test_part_selection_knob_contract():
    with pytest.raises(ValueError, match="part_selection"):
        synthesize_design(TRIAGE_REQ, part_selection="bogus")
    with pytest.raises(ValueError, match="require_real_parts"):
        synthesize_design(TRIAGE_REQ, require_real_parts=True)
    with pytest.raises(ValueError, match="part_candidates"):
        synthesize_design(TRIAGE_REQ, part_candidates={"opamp": []})
    with pytest.raises(ValueError, match="part_candidates"):
        synthesize_design(TRIAGE_REQ, part_selection="triage",
                          part_candidates=[{"mpn": "X"}])


def test_triage_winner_reaches_the_spec_handed_to_build(tmp_path, monkeypatch):
    """Every realization attempt builds the MERGED spec — the MPN is on the
    part before build_project ever sees it."""
    captured = []

    def fake_realize(spec, mask, out_dir, name, rail_map, pipeline, **kw):
        captured.append(spec)
        return {
            "verdict": "mask_pass",
            "build": {"project": name, "files": {"sch": f"{name}.kicad_sch"}},
            "erc": {"ok": True, "error_count": 0, "warning_count": 0,
                    "violations": {}},
            "spice_ac": {"ok": True},
            "mask_check": {"ok": True, "reference_db": 0.0, "bands": []},
        }

    monkeypatch.setattr(do, "_realize_attempt", fake_realize)
    res = synthesize_design(TRIAGE_REQ, tmp_path, part_selection="triage",
                            part_candidates={"opamp": _opamp_candidates()})
    assert res["ok"] and res["status"] == "verified"
    assert captured
    built_opamps = [p for p in captured[0]["parts"] if p.get("spice")]
    assert built_opamps
    assert all(p["value"] == "GOOD-A" for p in built_opamps)


def test_passive_verdict_records_nothing_to_triage():
    res = synthesize_design({
        "bode_mask": _lp(2e6, 10e6, 40),
        "source_impedance_ohm": 50,
    }, part_selection="triage")
    assert res["ok"]
    step = next(s for s in res["pipeline"] if s["step"] == "part_selection")
    assert step["ok"]
    assert "no derived part requirements" in step["produced"]
    assert res["part_selection"]["selections"] == []


def test_digital_branch_records_triage_skip_not_a_pretend_pick():
    res = synthesize_design({
        "bode_mask": _lp(20e3, 24e3, 90, ripple_db=0.1),
        "snr_db": 96,
    }, part_selection="triage")
    assert res["ok"] and res["status"] == "digital_chain_sized"
    step = next(s for s in res["pipeline"] if s["step"] == "part_selection")
    assert not step["ok"]
    assert "placeholders" in step["produced"]
    assert any("part_selection='triage' has no effect" in w
               for w in res["warnings"])


def test_synthesize_design_triage_knob_exposed_as_mcp_tool():
    """The MCP tool registration carries the SR-89 knobs as a thin
    passthrough (parity with the decide_architecture tool test)."""
    from kicad_mcp import server

    cands = _opamp_candidates()
    via_tool = server.synthesize_design(
        TRIAGE_REQ, part_selection="triage",
        part_candidates={"opamp": cands})
    direct = synthesize_design(
        TRIAGE_REQ, part_selection="triage",
        part_candidates={"opamp": cands})
    assert via_tool["part_selection"]["selections"][0]["mpn"] == "GOOD-A"
    assert via_tool == direct


# --- integration: the issue SR-98 acceptance bar -----------------------------------


@requires_kicad_cli
@requires_ngspice
def test_active_filter_requirement_to_verified_design(tmp_path):
    """requirement → decision → spec → build → ERC(0 errors) → ngspice AC vs
    the original Bode mask, zero hand edits."""
    res = synthesize_design(ACTIVE_REQ, tmp_path, project_name="acc98")
    assert res["ok"], (res["status"], res.get("why"))
    assert res["status"] == "verified"
    assert res["architecture"] == "active"
    # ERC: zero errors on the emitted schematic
    assert res["erc"]["error_count"] == 0
    # the measured AC response meets every requirement-carrying band
    mc = res["mask_check"]
    assert mc["ok"]
    for band in mc["bands"]:
        if band["requirement"]:
            assert band["ok"], band
            assert "margin_db" in band
    # realized in-band gain ≈ the requested 20 dB (1 V stimulus)
    gain = res["attempts"][-1]["gain"]
    assert gain["measured_passband_db"] == pytest.approx(20.0, abs=3.0)
    # artifacts exist on disk
    from pathlib import Path
    for f in ("sch", "pcb", "pro"):
        assert Path(res["files"][f]).exists()


@requires_kicad_cli
@requires_ngspice
def test_triage_winner_lands_in_the_built_schematic(tmp_path):
    """requirement → triage → build: the real
    MPN is the part value AND a BOM-visible property in the .kicad_sch,
    with ERC still at zero errors.

    The single-3.3V-rail requirement realizes with its stages biased at GND
    (the named SR-96 bias-net residual), so the AC mask legitimately fails —
    the assertion is the honest part-selection chain, not the mask verdict.
    """
    res = synthesize_design(TRIAGE_REQ, tmp_path, project_name="tri89",
                            part_selection="triage",
                            part_candidates={"opamp": _opamp_candidates()})
    assert res["status"] in ("verified", "mask_failed"), \
        (res["status"], res.get("why"))
    assert res["erc"]["error_count"] == 0
    sch_text = Path(res["files"]["sch"]).read_text()
    assert "GOOD-A" in sch_text
    assert '(property "MPN" "GOOD-A"' in sch_text
    assert '(property "Manufacturer" "Acme"' in sch_text


def _digikey_creds() -> dict:
    """DigiKey creds from the env or ~/.secrets/digikey_client_* files."""
    creds = {}
    for env, fname in (("DIGIKEY_CLIENT_ID", "digikey_client_id"),
                       ("DIGIKEY_CLIENT_SECRET", "digikey_client_secret")):
        val = os.environ.get(env)
        if not val:
            path = Path.home() / ".secrets" / fname
            if path.is_file():
                val = path.read_text().strip()
        if val:
            creds[env] = val
    return creds


@pytest.mark.skipif(len(_digikey_creds()) < 2,
                    reason="DigiKey creds not present (env or ~/.secrets)")
def test_triage_live_smoke_one_pull(monkeypatch):
    """Guarded live smoke — ONE distributor search: the op-amp requirement
    goes through triage's own live pull (no caller candidates). Any
    structured outcome is acceptable; the contract under test is that live
    mode either selects a real part into the spec or records an honest
    fallback — never raises, never pretends."""
    for env, val in _digikey_creds().items():
        monkeypatch.setenv(env, val)
    res = synthesize_design(TRIAGE_REQ, part_selection="triage")
    assert res["status"] in ("spec_emitted", "part_selection_failed") or \
        res["ok"]
    opamp = next(s for s in res["part_selection"]["selections"]
                 if s["part_class"] == "opamp")
    if opamp["selected"]:
        assert opamp["mpn"]
        assert all(p["value"] == opamp["mpn"] for p in _opamp_parts(res))
        assert opamp.get("source", {}).get("query")
    else:
        assert "fell back to generic" in opamp["why"]


@requires_kicad_cli
@requires_ngspice
def test_passive_filter_requirement_round_trip(tmp_path):
    res = synthesize_design({
        "bode_mask": _lp(2e6, 10e6, 40),
        "source_impedance_ohm": 50,
    }, tmp_path, project_name="lc98")
    assert res["ok"], (res["status"], res.get("why"))
    assert res["status"] == "verified"
    assert res["architecture"] == "passive"
    assert res["erc"]["error_count"] == 0
    assert res["mask_check"]["ok"]
