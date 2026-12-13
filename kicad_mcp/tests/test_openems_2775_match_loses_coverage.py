"""SR-2775 — emit_match put a match on the board that its own prediction said
covers LESS of the band than the bare antenna.

Round 7 D (LTE low, 698–960 MHz at −6 dB): the picked 5.6 nH shunt + 7.5 pF
series tuned f0 to −29.6 dB and narrowed the covered window, 41.2 % bare →
24.8 % matched (the gate read 40.5 → 24.3 %: the prediction was right, the
decision to emit was not). ``robustness`` said ``fragile: false`` because it
grades the match against itself under a shift, never against bare.

Now ``lumped_match_block`` marks ``loses_coverage`` and names it in
``detail``, and ``emit_refusal`` leaves such a board bare beside FRAGILE.
Round 7's B and C gain coverage behind their matches and keep them; E is
FRAGILE and stays bare, for the old reason.

Fixtures: the round-7 ``.ifa_result.json`` records as written (SR-2774).
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from kicad_mcp.openems import ifa as ifa_facade
from kicad_mcp.openems import server as srv
from kicad_mcp.openems.ifa_lumped_match import emit_refusal, lumped_match_block

FIX = Path(__file__).parent / "fixtures" / "openems_2775"


def _record(name: str) -> dict:
    return json.loads((FIX / f"{name}.ifa_result.json").read_text())["result"]


def _block(r: dict, **over) -> dict:
    lm = r["lumped_match"]
    kw = {"f0_hz": lm["f0_hz"], "band_hz": lm["band_hz"], "bar_db": lm["bar_db"], **over}
    return lumped_match_block(r["best"]["resonance"], **kw)


def test_round7_d_loses_coverage_and_says_so():
    d = _block(_record("lte_low_r7"))
    assert d["robustness"]["fragile"] is False          # what let it through
    assert d["matched"]["covered_frac"] == pytest.approx(0.248, abs=1e-3)
    assert d["bare"]["covered_frac"] == pytest.approx(0.4118, abs=1e-3)
    assert d["loses_coverage"] is True
    assert "LOSES COVERAGE: 24.8 % of the band behind the match against 41.2 % bare" \
        in d["detail"]
    why = emit_refusal(d)
    assert why and "covers less of the band" in why and "24.8 % vs 41.2 %" in why


@pytest.mark.parametrize("name", ["lte_mid_r7", "wifi5_r7", "lora_r7"])
def test_round7_b_c_e_do_not_lose_coverage(name):
    b = _block(_record(name))
    assert b["loses_coverage"] is False
    assert "LOSES COVERAGE" not in b["detail"]
    assert b["matched"]["covered_frac"] >= b["bare"]["covered_frac"]


def test_the_refusals_in_order():
    e = _block(_record("lora_r7"))
    assert "FRAGILE" in emit_refusal(e)                 # SR-2625 keeps its reason
    assert "no usable lumped_match" in emit_refusal(None)
    assert "no usable lumped_match" in emit_refusal({"ok": False})
    assert emit_refusal(_block(_record("lte_mid_r7"))) is None
    assert emit_refusal(_block(_record("wifi5_r7"))) is None


def test_without_a_band_there_is_no_coverage_to_lose():
    d = _block(_record("lte_low_r7"), band_hz=None)
    assert d["loses_coverage"] is False
    assert emit_refusal(d) is None


def _fake_tune(monkeypatch, name: str):
    base = _record(name)
    # the record's own warnings are round 7's; the replay writes its own
    for k in ("board", "sim_dirs", "solver_time", "result_file", "warnings"):
        base.pop(k, None)
    base["lumped_match"] = _block(base)       # what tune_ifa now attaches
    monkeypatch.setattr(ifa_facade, "tune_ifa", lambda **kw: copy.deepcopy(base))
    monkeypatch.setattr(srv.OpenEMSBackend, "available", lambda self: {"available": True})
    return base


@pytest.mark.parametrize("name, carries, warn", [
    ("lte_low_r7", False, "covers less of the band"),
    ("lte_mid_r7", True, None),
    ("wifi5_r7", True, None),
    ("lora_r7", False, "FRAGILE"),
])
def test_emit_match_on_round7_boards(tmp_path, monkeypatch, name, carries, warn):
    base = _fake_tune(monkeypatch, name)
    lm = base["lumped_match"]
    out = tmp_path / f"{name}.kicad_pcb"
    r = srv.openems_synthesize_ifa(f0_hz=lm["f0_hz"], band_hz=lm["band_hz"],
                                   s11_max_db=lm["bar_db"], out_pcb=str(out),
                                   emit_match=True, detail="full")
    assert r["ok"], r.get("error")
    assert (r["board"]["match"] is not None) is carries
    assert ("Antenna_Match_Of" in out.read_text()) is carries
    warns = [w for w in r.get("warnings", []) if "the board is bare" in w]
    if warn is None:
        assert not warns
    else:
        assert len(warns) == 1 and warn in warns[0]
