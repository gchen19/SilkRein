"""#114 — emit_match put a match on the board whose predicted worst point was
0.57 dB inside the bar, as confidently as one with 3 dB of room; the gate then
read it 0.37 dB short (round 9 C: -6.57 dB predicted, -5.63 dB measured, bar -6).

``margin_db`` is now on every graded network, and ``thin_margin`` marks a
prediction that meets the bar but loses it inside the SR-2763 ±2.5 Ω impedance
ring. ``emit_match`` still emits such a match, with a warning: the bare port
covers less.

``GATED`` is every distinct board of rounds 4-9 whose matched prediction met
the bar, whose match was not FRAGILE and that the gate graded: (record, gate
worst dB, gate passed). Fixtures are the runs' ``.ifa_result.json`` records;
all but round 9 C's are trimmed to the kept sweep and its match.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from kicad_mcp.openems import ifa as ifa_facade
from kicad_mcp.openems import server as srv
from kicad_mcp.openems.ifa_lumped_match import (
    emit_caution,
    emit_refusal,
    lumped_match_block,
)
from kicad_mcp.openems.ifa_result_view import compact_ifa_result

FIXTURES = Path(__file__).parent / "fixtures"

GATED = [
    # record, margin_db, ring margin, gate worst, gate passed
    ("openems_114/wifi5_r4", 0.48, 0.00, -11.28, True),
    ("openems_2775/wifi5_r7", 2.45, 2.05, -13.71, True),
    ("openems_114/wifi5_r9", 3.66, 3.23, -13.51, True),
    ("openems_2763/lte_mid_r6", 1.98, 1.23, -7.35, True),
    ("openems_114/lte_mid_r8", 1.29, 0.48, -6.74, True),
    ("openems_114/lte_mid_r9", 0.57, -0.06, -5.63, False),
]


def _record(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.ifa_result.json").read_text())["result"]


def _block(r: dict, **over) -> dict:
    lm = r["lumped_match"]
    kw = {"f0_hz": lm["f0_hz"], "band_hz": lm["band_hz"], "bar_db": lm["bar_db"], **over}
    return lumped_match_block(r["best"]["resonance"], **kw)


@pytest.mark.parametrize("name, margin, ring, gate_worst, gate_passed", GATED)
def test_thin_margin_flags_the_one_gated_board_the_gate_refused(
        name, margin, ring, gate_worst, gate_passed):
    rec = _record(name)
    b = _block(rec)
    assert [e["label"] for e in b["elements"]] == \
        [e["label"] for e in rec["lumped_match"]["elements"]]    # the gated network
    assert (gate_worst <= b["bar_db"]) is gate_passed
    assert b["matched"]["margin_db"] == pytest.approx(margin, abs=0.011)
    assert b["robustness"]["margin_db_min"] == pytest.approx(ring, abs=0.011)
    assert b["thin_margin"] is (not gate_passed)
    assert ("THIN MARGIN" in b["detail"]) is (not gate_passed)
    assert (emit_caution(b) is not None) is (not gate_passed)
    assert emit_refusal(b) is None                  # a warning, never a refusal


def test_a_flat_1db_floor_would_flag_a_board_that_passed():
    """Why the rule is the ring and not a dB floor over the measured gap."""
    under = {n for n, margin, *_ in GATED if margin < 1.0}
    assert under == {"openems_114/wifi5_r4", "openems_114/lte_mid_r9"}


def test_margin_is_on_every_graded_network():
    b = _block(_record("openems_114/lte_mid_r9"))
    for fig in (b["bare"], b["matched"], *(c["matched"] for c in b["candidates"])):
        assert fig["margin_db"] == pytest.approx(b["bar_db"] - fig["worst_db"], abs=0.011)
    assert b["bare"]["margin_db"] < 0 < b["matched"]["margin_db"]
    assert "worst -6.57 dB, 0.57 dB inside the bar" in b["detail"]


def test_a_prediction_already_short_of_the_bar_is_not_thin():
    b = _block(_record("openems_2775/lte_mid_r7"))
    assert b["matched"]["margin_db"] == pytest.approx(-0.17, abs=0.011)
    assert "0.17 dB short of the bar" in b["detail"]
    assert b["thin_margin"] is False and emit_caution(b) is None


def test_without_a_band_the_margin_is_at_f0():
    b = _block(_record("openems_114/lte_mid_r9"), band_hz=None)
    m = b["matched"]
    assert m["margin_db"] == pytest.approx(b["bar_db"] - m["s11_at_f0_db"], abs=0.011)
    assert b["thin_margin"] is False


def test_a_match_left_off_the_board_does_not_claim_to_be_emitted():
    b = _block(_record("openems_2775/lora_r7"))     # FRAGILE
    assert "FRAGILE" in emit_refusal(b)
    assert "emit_match still emits it" not in b["detail"]


def test_the_compact_result_keeps_the_margin():
    rec = _record("openems_114/lte_mid_r9")
    rec["lumped_match"] = _block(rec)
    lm = compact_ifa_result(rec, full_record=None)["lumped_match"]
    assert lm["matched"]["margin_db"] == pytest.approx(0.57, abs=0.011)
    assert lm["thin_margin"] is True


def test_emit_match_emits_round9_c_with_the_warning(tmp_path, monkeypatch):
    base = _record("openems_114/lte_mid_r9")
    for k in ("board", "sim_dirs", "solver_time", "result_file", "warnings"):
        base.pop(k, None)
    lm = base["lumped_match"] = _block(base)
    monkeypatch.setattr(ifa_facade, "tune_ifa", lambda **kw: copy.deepcopy(base))
    monkeypatch.setattr(srv.OpenEMSBackend, "available", lambda self: {"available": True})

    def run(emit: bool) -> dict:
        return srv.openems_synthesize_ifa(
            f0_hz=lm["f0_hz"], band_hz=lm["band_hz"], s11_max_db=lm["bar_db"],
            out_pcb=str(tmp_path / f"c_{emit}.kicad_pcb"), emit_match=emit)
    r = run(True)
    assert r["ok"], r.get("error")
    assert r["board"]["match"] is not None
    thin = [w for w in r["warnings"] if "THIN MARGIN" in w]
    assert len(thin) == 1 and "0.57 dB inside the bar" in thin[0]
    assert not [w for w in run(False).get("warnings", []) if "THIN MARGIN" in w]
