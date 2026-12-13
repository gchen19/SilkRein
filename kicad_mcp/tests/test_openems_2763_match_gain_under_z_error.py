"""SR-2763 — the lumped-match prediction said 63.4 % on round 6 D; the gate
read 44.5 % (bare 45.0): the match bought nothing, and SR-2625's frequency-shift
check (worst 55.0 %, ``fragile: false``) let it onto the board.

The gate's matched figure IS the same cascade on the gate's own bare sweep
(``gate_match_view``), so the 18.9 points are the two sweeps' IMPEDANCE
disagreeing — Z(f0) 13.74 + 1.24j Ω on the tuner, 12.87 − 2.89j on the gate —
amplified by a 13 → 50 Ω match, while bare |S11| happened to agree. That
offset added to the tuner sweep reproduces 45.4 % / 40.9 %.

``match_robustness`` now also grades the GAIN over bare with a constant
``ROBUST_Z_OHM`` error added to the sweep in ``ROBUST_Z_DIRECTIONS``
directions; ``gain_holds: false`` is named in ``detail`` and refused by
``emit_refusal``. Fixtures: the round 5-7 ``.ifa_result.json`` records as
written; gate figures quoted from their ``.antenna_verdict.json``.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.openems import ifa as ifa_facade
from kicad_mcp.openems import server as srv
from kicad_mcp.openems.ifa_lumped_match import (
    ROBUST_Z_DIRECTIONS,
    ROBUST_Z_OHM,
    emit_refusal,
    gain_under_z_error,
    grade_network_on_sweep,
    lumped_match_block,
    sweep_of,
)

HERE = Path(__file__).parent / "fixtures"


def _record(name: str) -> dict:
    d = "openems_2763" if name.endswith(("_r6", "_r5")) else "openems_2775"
    return json.loads((HERE / d / f"{name}.ifa_result.json").read_text())["result"]


def _block(r: dict) -> dict:
    lm = r["lumped_match"]
    return lumped_match_block(r["best"]["resonance"], f0_hz=lm["f0_hz"],
                              band_hz=lm["band_hz"], bar_db=lm["bar_db"])


def test_the_gate_offset_reproduces_round6_d():
    """The diagnosis: the tuner sweep moved by the gate's Z(f0) offset reads
    what the gate read, bare and matched — no frequency shift needed."""
    r = _record("lte_low_r6")
    lm = r["lumped_match"]
    f, z = sweep_of(r["best"]["resonance"])
    d = complex(12.87, -2.89) - complex(13.74, 1.24)       # gate − tuner at f0
    kw = {"f0_hz": lm["f0_hz"], "band_hz": lm["band_hz"], "bar_db": lm["bar_db"]}
    bare = grade_network_on_sweep(f, z + d, [], **kw)["covered_frac"]
    matched = grade_network_on_sweep(f, z + d, lm["elements"], **kw)["covered_frac"]
    assert bare == pytest.approx(0.450, abs=0.01)           # gate 45.0 %
    assert matched == pytest.approx(0.445, abs=0.04)        # gate 44.5 %, predicted 63.4


def test_round6_d_gain_does_not_hold_and_is_refused():
    b = _block(_record("lte_low_r6"))
    rb = b["robustness"]
    assert b["matched"]["covered_frac"] == pytest.approx(0.6336, abs=1e-3)
    assert rb["fragile"] is False                            # what let it through
    assert rb["z_error_ohm"] == ROBUST_Z_OHM == 2.5 and ROBUST_Z_DIRECTIONS == 12
    assert rb["gain_nominal"] == pytest.approx(0.171, abs=2e-3)
    assert rb["gain_min"] < 0 and rb["gain_holds"] is False
    assert b["loses_coverage"] is False                      # SR-2775 does not see it
    assert "UNRELIABLE GAIN" in b["detail"]
    why = emit_refusal(b)
    assert why and "SR-2763" not in why and "2.5 Ω" in why


@pytest.mark.parametrize("name, gate_gain", [
    ("lte_mid_r5", 0.038), ("lte_mid_r6", 0.109), ("wifi5_r7", 0.644),
])
def test_matches_the_gate_kept_still_hold(name, gate_gain):
    b = _block(_record(name))
    assert b["robustness"]["gain_holds"] is True, b["robustness"]
    assert b["robustness"]["gain_min"] > 0
    assert "UNRELIABLE GAIN" not in b["detail"]
    assert emit_refusal(b) is None


def test_the_earlier_refusals_keep_their_reasons():
    assert "SR-2775" not in emit_refusal(_block(_record("lte_low_r7")))
    assert "FRAGILE" in emit_refusal(_block(_record("lora_r7")))


def test_gain_under_z_error_on_a_constant_load():
    """A frequency-flat 50 Ω load needs no match: bare covers everything,
    so the gain is 0 at nominal and under error, and does not hold."""
    f = np.linspace(800e6, 1000e6, 101)
    z = np.full(f.shape, 50.0 + 0j)
    g = gain_under_z_error(f, z, [], f0_hz=900e6, band_hz=[850e6, 950e6], bar_db=-10.0)
    assert g["gain_nominal"] == 0.0 and g["gain_min"] == 0.0 and g["gain_holds"] is False


def _fake_tune(monkeypatch, name: str):
    base = _record(name)
    for k in ("board", "sim_dirs", "solver_time", "result_file", "warnings"):
        base.pop(k, None)
    base["lumped_match"] = _block(base)
    monkeypatch.setattr(ifa_facade, "tune_ifa", lambda **kw: copy.deepcopy(base))
    monkeypatch.setattr(srv.OpenEMSBackend, "available", lambda self: {"available": True})
    return base


@pytest.mark.parametrize("name, carries", [("lte_low_r6", False), ("lte_mid_r6", True)])
def test_emit_match_on_round6_boards(tmp_path, monkeypatch, name, carries):
    lm = _fake_tune(monkeypatch, name)["lumped_match"]
    out = tmp_path / f"{name}.kicad_pcb"
    r = srv.openems_synthesize_ifa(f0_hz=lm["f0_hz"], band_hz=lm["band_hz"],
                                   s11_max_db=lm["bar_db"], out_pcb=str(out),
                                   emit_match=True, detail="full")
    assert r["ok"], r.get("error")
    assert (r["board"]["match"] is not None) is carries
    assert ("Antenna_Match_Of" in out.read_text()) is carries
    warns = [w for w in r.get("warnings", []) if "the board is bare" in w]
    assert (len(warns) == 1 and "SR-2763" not in warns[0]) if not carries else not warns
