"""SR-2625 — emit_match fitted an L match to a sweep the gate did not reproduce.

Round 5 E (LoRa, SR-2539): an unconverged tune 6.5 % low with R ≈ 5 Ω; the
synthesizer's 10 pF shunt + 0.91 nH series predicted 100 % of 902–928 MHz at
−10 dB and the gate, on the emitted board, read 0 % (−2.53 dB worst). The
tuner and gate disagree on f_res by a few percent, and a Q-3 match on a 2.8 %
band cannot survive that: shifted ±3 % the same sweep keeps 5.9 %. The five
other matches rounds 4–5 emitted keep 79–95 % of their nominal coverage.

Fixtures: the round-5 E and B ``.ifa_result.json`` records as written.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from kicad_mcp.openems import ifa as ifa_facade
from kicad_mcp.openems import server as srv
from kicad_mcp.openems.ifa_lumped_match import (
    ROBUST_SHIFT_PCT,
    lumped_match_block,
    match_robustness,
    sweep_of,
)

FIX = Path(__file__).parent / "fixtures" / "openems_2625"


def _record(name: str) -> dict:
    return json.loads((FIX / f"{name}.ifa_result.json").read_text())["result"]


def _block(r: dict) -> dict:
    lm = r["lumped_match"]
    return lumped_match_block(r["best"]["resonance"], f0_hz=lm["f0_hz"],
                              band_hz=lm["band_hz"], bar_db=lm["bar_db"])


def test_round5_e_is_fragile_and_b_is_not():
    e, b = _block(_record("lora_r5")), _block(_record("wifi5_r5"))
    assert e["matched"]["covered_frac"] == 1.0            # the claim it made
    assert e["robustness"]["fragile"] is True
    assert e["robustness"]["covered_frac_min"] < 0.1       # 5.9 % measured
    assert "FRAGILE" in e["detail"]
    assert b["robustness"]["fragile"] is False
    assert b["robustness"]["covered_frac_min"] > 0.9       # 94.6 % measured
    assert "FRAGILE" not in b["detail"]
    # the pick itself is unchanged: robustness reports, it does not re-rank
    assert e["elements"] == _record("lora_r5")["lumped_match"]["elements"]


def test_the_shift_range_is_symmetric_and_includes_the_nominal():
    r = _record("wifi5_r5")
    f, z = sweep_of(r["best"]["resonance"])
    lm = r["lumped_match"]
    rb = match_robustness(f, z, lm["elements"], f0_hz=lm["f0_hz"],
                          band_hz=lm["band_hz"], bar_db=lm["bar_db"])
    shifts = [row["shift_pct"] for row in rb["by_shift"]]
    assert shifts[0] == -ROBUST_SHIFT_PCT and shifts[-1] == ROBUST_SHIFT_PCT and 0.0 in shifts
    nominal = next(row for row in rb["by_shift"] if row["shift_pct"] == 0.0)
    assert nominal["covered_frac"] == rb["nominal_covered_frac"]
    assert match_robustness(f, z, lm["elements"], f0_hz=lm["f0_hz"], band_hz=None,
                            bar_db=lm["bar_db"]) is None


def _fake_tune(monkeypatch, name: str):
    base = _record(name)
    for k in ("board", "sim_dirs", "solver_time", "result_file"):
        base.pop(k, None)
    base["lumped_match"] = _block(base)       # what tune_ifa now attaches

    def fake_tune(**kw):
        return copy.deepcopy(base)

    monkeypatch.setattr(ifa_facade, "tune_ifa", fake_tune)
    monkeypatch.setattr(srv.OpenEMSBackend, "available", lambda self: {"available": True})
    return base


@pytest.mark.parametrize("name, f0, band, bar, carries", [
    ("lora_r5", 915e6, [902e6, 928e6], -10.0, False),
    ("wifi5_r5", 5.5e9, [5.15e9, 5.85e9], -10.0, True),
])
def test_emit_match_leaves_a_fragile_match_off_the_board(tmp_path, monkeypatch,
                                                         name, f0, band, bar, carries):
    _fake_tune(monkeypatch, name)
    out = tmp_path / f"{name}.kicad_pcb"
    r = srv.openems_synthesize_ifa(f0_hz=f0, band_hz=band, s11_max_db=bar,
                                   out_pcb=str(out), emit_match=True, detail="full")
    assert r["ok"], r.get("error")
    assert (r["board"]["match"] is not None) is carries
    text = out.read_text()
    assert ("Antenna_Match_Of" in text) is carries
    fragile_warn = [w for w in r.get("warnings", []) if "FRAGILE" in w]
    assert bool(fragile_warn) is (not carries)
