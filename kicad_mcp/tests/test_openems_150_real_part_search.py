"""#150 — the L match picked through real 0402 parts, on delivered power.

Every sweep here is a recorded one: the tuner's retained sweeps of the eval
rounds' boards, and the two round-9 boards whose gate sweep was kept
(``fixtures/openems_82``), which is the held-out check of a pick made on the
tuner's. The table behind it: ``design/openems_150_real_part_search_2026-12-25.md``.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
import silkrein.em.openems.server as srv
from silkrein.em.openems import ifa_match_search as search
from silkrein.em.openems.antenna_gate import antenna_verdict
from silkrein.em.openems.ifa_lumped_match import (
    emit_caution,
    emit_refusal,
    gate_match_view,
    l_match_candidates,
    lumped_match_block,
    match_footprints,
    sweep_of,
    verify_lumped_match,
)
from silkrein.em.openems.ifa_real_part import cascade_real, network_loss_db

FIX = Path(__file__).parent / "fixtures"
STACK = (4.4, 1.0)
WIFI5 = {"f0_hz": 5.5e9, "band_hz": [5.15e9, 5.85e9], "bar_db": -10.0}


def _result(name: str) -> dict:
    r = json.loads((FIX / f"{name}.ifa_result.json").read_text())
    return r.get("result", r)


def _blocks(name: str) -> tuple[dict, dict]:
    r = _result(name)
    lm = r["lumped_match"]
    kw = {k: lm[k] for k in ("f0_hz", "band_hz", "bar_db")}
    res = r["best"]["resonance"]
    return (lumped_match_block(res, **kw),
            lumped_match_block(res, parts_model="typical_0402", stack=STACK, **kw))


def _labels(block: dict) -> list:
    return [e["label"] for e in block["elements"]]


# ---------------------------------------------------------------- what is ranked
def test_delivered_power_is_mismatch_times_the_network_s_own_loss():
    """The search's one walk against #82's two formulas: |Γ| from cascade_real and
    dissipation from network_loss_db. That one leaves the pads out, so the powers
    are compared without them (with them it reads 0.01-0.04 dB less loss)."""
    f, z = sweep_of(_result("openems_2625/wifi5_r5")["best"]["resonance"])
    els = [{"role": "series", "kind": "L", "value_si": 1.3e-9},
           {"role": "shunt", "kind": "C", "value_si": 0.2e-12}]
    rig = search.parts_rig("typical_0402", STACK, 50.0)
    run = search.cascade_parts(f, z, els, rig)
    zin = cascade_real(f, z, els, pad_pf=rig.pad_pf, via_nh=rig.via_nh)
    assert np.allclose(run["z_in_ohm"], zin, rtol=1e-9)
    rig = search.Rig(via_nh=rig.via_nh)
    run = search.cascade_parts(f, z, els, rig)
    zin = run["z_in_ohm"]
    mismatch = 10 * np.log10(1 - np.abs((zin - 50) / (zin + 50)) ** 2)
    expect = mismatch - network_loss_db(f, z, els, via_nh=rig.via_nh)
    assert np.allclose(run["delivered_db"], expect, atol=1e-6)


def test_a_lossy_network_does_not_buy_coverage():
    """Round-6 LTE-low: ranked on |S11| through these parts, 5.6 nH + 11 pF looks
    best (73 % at −6 dB) and burns 3 dB in band. Delivered power keeps 6.2 nH."""
    ideal, real = _blocks("openems_2763/lte_low_r6")
    assert _labels(real) == ["6.2nH", "11pF"]
    f, z = sweep_of(_result("openems_2763/lte_low_r6")["best"]["resonance"])
    lossy = [{**e, "value_si": 5.6e-9} if e["kind"] == "L" else e for e in real["elements"]]
    rig = search.parts_rig("typical_0402", STACK, 50.0)
    ask = {k: ideal[k] for k in ("f0_hz", "band_hz", "bar_db")}

    def s11_cover(els):
        zin = search.cascade_parts(f, z, els, rig)["z_in_ohm"]
        s = 20 * np.log10(np.abs((zin - 50) / (zin + 50)))
        from silkrein.em.openems.ifa_coverage import band_coverage
        return band_coverage(f, s, bar_db=ask["bar_db"], band_hz=ask["band_hz"])["covered_frac"]
    got = search.delivered_figures(f, search.cascade_parts(f, z, lossy, rig), **ask)
    assert s11_cover(lossy) > s11_cover(real["elements"])               # |S11| prefers it
    assert got["covered_frac"] < real["matched"]["delivered"]["covered_frac"]
    assert got["loss_db_max_in_band"] > 2.5 > real["matched"]["delivered"]["loss_db_max_in_band"]


def test_meeting_the_delivered_bar_meets_the_s11_bar():
    for name in ("openems_2763/lte_mid_r5", "openems_114/wifi5_r9", "openems_2775/lora_r7"):
        m = _blocks(name)[1]["matched"]
        assert m["delivered"]["covered_frac"] <= m["covered_frac"]


# ---------------------------------------------------------------- what is picked
@pytest.mark.parametrize(("name", "was", "was_cover", "now", "cover"), [
    ("openems_2625/wifi5_r5", ["0.51pF", "3nH"], 0.557, ["1.3nH", "0.2pF"], 0.942),
    ("openems_114/wifi5_r9", ["0.51pF", "3nH"], 0.620, ["1.3nH", "0.2pF"], 1.0),
    ("openems_2625/lora_r5", ["10pF", "0.91nH"], 0.0, ["7.5pF", "1nH"], 1.0),
    ("openems_114/lte_mid_r9", ["1.6nH", "1pF"], 1.0, ["2.2nH", "1.3pF"], 1.0),
])
def test_the_pick_moves_with_real_parts(name, was, was_cover, now, cover):
    ideal, real = _blocks(name)
    assert _labels(ideal) == real["real_part"]["ideal_pick"]["elements"] == was
    assert real["real_part"]["ideal_pick"]["typical"]["covered_frac"] == pytest.approx(
        was_cover, abs=2e-3)
    assert _labels(real) == now
    assert real["matched"]["covered_frac"] == pytest.approx(cover, abs=2e-3)
    assert real["real_part"]["typical"]["covered_frac"] == real["matched"]["covered_frac"]
    assert real["matched"]["delivered"]["loss_db_max_in_band"] > 0
    assert real["parts_model"] == "typical_0402" and "typical_0402" in real["caveat"]
    assert "parts_model" not in ideal and "delivered" not in ideal["matched"]


@pytest.mark.parametrize(("name", "recorded", "worst_ideal", "worst_real"), [
    ("wifi5", (True, -13.51), -12.38, -11.23),       # the ideal pick reads -7.59 dB real
    ("lte_mid", (False, -5.63), -7.07, -8.99),     # the gate refused the ideal pick
])
def test_a_pick_from_the_tuner_s_sweep_holds_on_the_gate_s(name, recorded, worst_ideal,
                                                           worst_real):
    """Held out: picked on the tuner's sweep, graded by the whole gate verdict on
    the gate's own, with ideal and with real parts."""
    b = json.loads((FIX / "openems_82" / f"r9_{name}.json").read_text())
    ask = {"f0_hz": b["f0_hz"], "band_hz": b["band_hz"]}
    bar = b["thresholds"]["s11_max_db"]
    pick = lumped_match_block({"band_trace": b["tuner_band_trace"]}, bar_db=bar,
                              parts_model="typical_0402", stack=STACK, **ask)
    g = b["gate_sweep"]
    kw = {**ask, "s11_max_db": bar, "resonance_tol_pct": b["thresholds"]["resonance_tol_pct"]}
    view = gate_match_view(
        None, "AE1", pick["elements"], g, z0=50.0, parts_model="typical_0402", stack=STACK,
        bare_verdict=antenna_verdict(g["freq_hz"], g["re"], g["im"], z_ref_ohm=50.0, **kw), **kw)
    assert (b["recorded_gate"]["passed"], b["recorded_gate"]["worst_db"]) == recorded
    rp = view["block"]["real_part"]
    assert view["verdict"]["passed"] is True and rp["typical"]["passed"] is True
    assert rp["ideal"]["worst_db"] <= worst_ideal and rp["typical"]["worst_db"] <= worst_real


def test_ideal_stays_the_default_and_the_exact_pick():
    f, z = sweep_of(_result("openems_2625/wifi5_r5")["best"]["resonance"])
    c = l_match_candidates(f, z, **WIFI5)
    assert "ideal_pick" not in c and [e["label"] for e in c["candidates"][0]["elements"]] == [
        "0.51pF", "3nH"]


@pytest.mark.parametrize(("name", "at_least_mhz"), [
    ("openems_2763/lte_low_r6", 280),    # f0 alone: 85, narrower than the bare 131
    ("openems_2775/lte_low_r7", 180),    # 59, bare 108
    ("openems_513/lora_r10", 170),       # 121
])
def test_without_a_band_the_bar_at_f0_then_the_widest_window(name, at_least_mhz):
    """A tenth of a dB at f0 bought a window narrower than the bare antenna's."""
    r = _result(name)
    lm = r["lumped_match"]
    b = lumped_match_block(r["best"]["resonance"], f0_hz=lm["f0_hz"], bar_db=lm["bar_db"],
                           parts_model="typical_0402", stack=STACK)
    assert b["matched"]["window_width_hz"] > max(
        b["bare"]["window_width_hz"], at_least_mhz * 1e6)
    assert b["matched"]["delivered"]["at_f0_db"] >= b["matched"]["delivered"]["bar_db"]


def test_a_moved_network_keeps_none_of_the_ideal_ones_figures():
    ideal, real = _blocks("openems_2625/wifi5_r5")
    assert "return_loss_db_at_f0_constant_load" in ideal["network"]
    assert set(real["network"]) == {"q_loaded"}
    assert not [e for e in real["elements"] if "exact_si" in e]


def test_a_match_marked_no_gain_does_not_lead_the_stop_reason():
    from silkrein.em.openems.ifa_lumped_match import apply_lumped_match
    r = {**_result("openems_2775/lte_low_r7"), "converged": False, "stop_reason": "x"}
    lm = r["lumped_match"]
    apply_lumped_match(r, f0_hz=lm["f0_hz"], band_hz=lm["band_hz"], bar_db=lm["bar_db"],
                       parts_model="typical_0402", stack=STACK)
    assert r["lumped_match"]["loses_coverage"] and r["stop_reason"] == "x"


# ---------------------------------------------------------------- values one can buy
@pytest.mark.parametrize(("kind", "value", "says"), [
    ("C", 0.51e-12, "nearest one is 0.5 pF"), ("C", 0.43e-12, "nearest one is 0.4 pF"),
    ("C", 0.62e-12, "nearest one is 0.6 pF"), ("C", 0.5e-12, None), ("C", 5.1e-12, None),
    ("C", 47e-12, None), ("C", 75e-12, "above the 47 pF"),
    ("L", 1.3e-9, "below the 1.5 nH"), ("L", 2.2e-9, "LQW15AN has no 2.2 nH"),
    ("L", 1.5e-9, None), ("L", 3e-9, None),
])
def test_stock_notes(kind, value, says):
    note = search.stock_note(kind, value)
    assert (note is None) if says is None else (says in note)


def test_every_searched_capacitor_is_on_the_tenth_picofarad_grid():
    for v in (0.24e-12, 0.43e-12, 0.91e-12, 5.1e-12, 9.1e-12):
        pf = [x * 1e12 for x in search._around("C", v)]
        assert all(abs(p * 10 - round(p * 10)) < 1e-6 for p in pf) and len(pf) >= 3
    assert search.stock_value("C", 0.02e-12) == pytest.approx(0.1e-12)   # never 0


def test_the_bom_line_of_an_emitted_part_says_how_to_order_it():
    ideal, _ = _blocks("openems_2625/wifi5_r5")
    assert "ORDERING: 0.51 pF is not a high-Q 0402 C0G value" in ideal["detail"]
    got = match_footprints({"port_at": [0.0, 0.0], "feed_width_mm": 1.0}, ideal["elements"],
                           antenna_ref="AE1", uuid_fn=str, source="t",
                           net_ids={"RF_ANT": 1, "GND": 2, "RF_IN": 3})
    notes = {p["value"]: p.get("stock_note") for p in got["parts"]}
    assert "0.5 pF" in notes["0.51pF"] and notes["3nH"] is None


# ---------------------------------------------------------------- emit_match
def test_emit_reads_the_real_part_grade():
    """Round-7 LTE-low behind its real-part pick covers 63 % on |S11| and 37 % in
    delivered power, against 41 % bare: the board stays bare."""
    real = _blocks("openems_2775/lte_low_r7")[1]
    assert real["matched"]["covered_frac"] > real["bare"]["covered_frac"]
    assert real["loses_coverage"] and "NO GAIN" in real["detail"]
    assert "counting the power that reaches the antenna" in emit_refusal(real)


def test_a_sensitive_match_that_still_helps_is_emitted_with_a_warning():
    """Round-5 wifi5: ideal PASS, real 94.2 %, bare 0 %. Refusing on the flip would
    put a worse board out."""
    real = _blocks("openems_2625/wifi5_r5")[1]
    assert real["real_part"]["sensitive"] and "verdict flips" in real["real_part"]["triggers"][0]
    assert emit_refusal(real) is None
    assert "REAL-PART SENSITIVE" in emit_caution(real)


def test_the_z_error_alone_is_not_a_trigger_on_a_real_part_pick():
    """lte_mid is worth 15 ohm at the antenna plane and its grade holds in both models."""
    real = _blocks("openems_114/lte_mid_r9")[1]
    assert real["real_part"]["z_error_ohm"] > 10 and not real["real_part"]["sensitive"]
    assert emit_refusal(real) is None and emit_caution(real) is None


@pytest.mark.parametrize(("name", "bar", "carries", "said"), [
    ("openems_2775/lte_low_r7", -6.0, None, "board is bare"),
    ("openems_2625/wifi5_r5", -10.0, ["1.3nH", "0.2pF"], "REAL-PART SENSITIVE"),
])
def test_emit_match_through_the_tool(tmp_path, monkeypatch, name, bar, carries, said):
    import silkrein.em.openems.ifa as ifa_mod
    r = _result(name)
    lm = r["lumped_match"]
    _, real = _blocks(name)
    monkeypatch.setattr(srv.OpenEMSBackend, "available", lambda _self: {"available": True})
    seen = {}

    def tune(**kw):
        seen.update(kw)
        return {**r, "ok": True, "lumped_match": real}
    monkeypatch.setattr(ifa_mod, "tune_ifa", tune)
    out = srv.openems_synthesize_ifa(
        f0_hz=lm["f0_hz"], band_hz=lm["band_hz"], s11_max_db=bar, detail="full",
        out_pcb=str(tmp_path / "a.kicad_pcb"), emit_match=True, parts_model="typical_0402")
    assert out["ok"], out.get("error")
    assert seen["parts_model"] == "typical_0402"
    match = out["board"]["match"]
    assert (match and [p["value"] for p in match["parts"]]) == carries
    assert any(said in w for w in out["warnings"])


def test_verify_grades_with_the_parts_it_was_picked_with():
    r = _result("openems_2625/wifi5_r5")
    r["lumped_match"] = _blocks("openems_2625/wifi5_r5")[1]
    r["polish"] = {"ok": True}
    mesher = (r["best"].get("setup") or {}).get("mesher")
    verify_lumped_match(r, sim_dir=None, kw={}, res_bg_mm=None, res_fine_mm=None,
                        mesher=mesher, **WIFI5)
    v = r["lumped_match"]["verified"]
    assert v["parts_model"] == "typical_0402" and v["gap_db_at_f0"] == 0.0
    assert v["matched"]["worst_db"] == r["lumped_match"]["matched"]["worst_db"]
    assert v["passed"] is False                      # 94.2 % of the band, and it says so
