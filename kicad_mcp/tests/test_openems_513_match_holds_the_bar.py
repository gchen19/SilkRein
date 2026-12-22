"""#513 — emit_match left a match off a board that needed it.

Round 10 E (LoRa 915, 902-928 MHz at -10 dB): the bare board covered 93.9 % on
the tuner and 93.2 % on the gate (worst -9.88 dB, refused). The 10 nH + 10 pF
match covered 100 %, worst -19.14 dB anywhere on the SR-2763 ±2.5 Ω ring, and
was refused as UNRELIABLE GAIN: a bare port that close to the bar covers the
band somewhere on the ring, so the worst gain is 0 however good the match is.

A match that meets the bar on the sweep and over the whole ring
(``holds_bar``) is now kept when the bare port misses it as solved. The
SR-2763 boards still ship bare. Fixture: the run's ``.ifa_result.json``,
trimmed to the kept solve's sweep, layout and match.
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
    emit_caution,
    emit_refusal,
    gain_under_z_error,
    lumped_match_block,
)

FIX = Path(__file__).parent / "fixtures"
E10 = "openems_513/lora_r10"


def _record(name: str) -> dict:
    return json.loads((FIX / f"{name}.ifa_result.json").read_text())["result"]


def _block(r: dict, **over) -> dict:
    lm = r["lumped_match"]
    kw = {"f0_hz": lm["f0_hz"], "band_hz": lm["band_hz"], "bar_db": lm["bar_db"], **over}
    return lumped_match_block(r["best"]["resonance"], **kw)


def test_round10_e_holds_the_bar_and_is_kept():
    b = _block(_record(E10))
    rb = b["robustness"]
    assert [e["label"] for e in b["elements"]] == ["10nH", "10pF"]
    assert b["bare"]["covered_frac"] == pytest.approx(0.9392, abs=1e-3)
    assert b["matched"]["covered_frac"] == 1.0
    assert rb["gain_min"] == 0.0 and rb["gain_holds"] is False     # what refused it
    assert rb["worst_db_min"] == pytest.approx(-19.14, abs=0.011)
    assert rb["holds_bar"] is True and rb["bare_meets_bar"] is False
    assert emit_refusal(b) is None and emit_caution(b) is None
    assert "HOLDS THE BAR" in b["detail"] and "UNRELIABLE GAIN" not in b["detail"]


def test_bare_is_read_by_coverage_and_not_by_its_worst_sample():
    """E's bare port is 0.04 dB INSIDE the bar at its worst in-band sample and
    still leaves 6 % of the band out: a margin test would call it covered."""
    b = _block(_record(E10))
    assert b["bare"]["margin_db"] > 0
    assert b["bare"]["covered_frac"] < 1.0
    assert b["robustness"]["bare_meets_bar"] is False


def test_a_bare_port_that_meets_the_bar_still_ships_bare():
    """The same sweep at a -9 dB bar: bare covers it, so no parts are added."""
    b = _block(_record(E10), bar_db=-9.0)
    rb = b["robustness"]
    assert rb["bare_meets_bar"] is True and rb["holds_bar"] is True
    assert rb["gain_holds"] is False
    assert "2.5 Ω" in emit_refusal(b) and "UNRELIABLE GAIN" in b["detail"]


@pytest.mark.parametrize("name, why", [
    ("openems_2763/lte_low_r6", "does not survive a ±2.5 Ω error"),
    ("openems_2775/lte_low_r7", "covers less of the band"),
    ("openems_2775/lora_r7", "FRAGILE"),
])
def test_the_earlier_refusals_stand(name, why):
    b = _block(_record(name))
    assert b["robustness"]["holds_bar"] is False
    assert why in emit_refusal(b)
    assert "HOLDS THE BAR" not in b["detail"]


def test_a_match_that_leaves_the_bar_on_the_ring_is_not_kept():
    """Bare misses as solved, the match meets the bar as solved, but not at
    every ring point: ``holds_bar`` is false and the old rule decides."""
    f = np.linspace(850e6, 950e6, 101)
    kw = {"f0_hz": 900e6, "band_hz": [880e6, 920e6], "bar_db": -10.0}
    # 26.5 Ω real is 0.2 dB inside a -10 dB bar; 2.5 Ω less is outside it.
    g = gain_under_z_error(f, np.full(f.shape, 26.5 + 0j), [], **kw)
    assert g["holds_bar"] is False and g["bare_meets_bar"] is True
    b = {"ok": True, "robustness": {**g, "bare_meets_bar": False}}
    assert "does not survive" in emit_refusal(b)


@pytest.mark.parametrize("name, carries", [
    (E10, True), ("openems_2763/lte_low_r6", False)])
def test_emit_match_on_the_board(tmp_path, monkeypatch, name, carries):
    base = _record(name)
    for k in ("board", "sim_dirs", "solver_time", "result_file", "warnings"):
        base.pop(k, None)
    lm = base["lumped_match"] = _block(base)
    monkeypatch.setattr(ifa_facade, "tune_ifa", lambda **kw: copy.deepcopy(base))
    monkeypatch.setattr(srv.OpenEMSBackend, "available", lambda self: {"available": True})
    out = tmp_path / "e.kicad_pcb"
    r = srv.openems_synthesize_ifa(f0_hz=lm["f0_hz"], band_hz=lm["band_hz"],
                                   s11_max_db=lm["bar_db"], out_pcb=str(out),
                                   emit_match=True)
    assert r["ok"], r.get("error")
    assert (r["board"]["match"] is not None) is carries
    assert ("Antenna_Match_Of" in out.read_text()) is carries
    assert bool([w for w in r.get("warnings", []) if "the board is bare" in w]) is not carries
