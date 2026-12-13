"""Issue SR-2381 — a fold choice bounds the tap's reach, and the result says so.

SR-2362 round 2, brief E (LoRa 915 MHz, 60 mm edge): call 1's 4 × 8 mm fold
left ~4.9 mm of straight arm before the first limb, the tap law wanted
~26 mm of arc, and the tune spent seven solves on a bare ``matched_at_f0``
failure. Call 2's 2 × 8 mm fold converged. These tests replay call 1's
geometry (4 limbs × 8 mm, w 0.6 mm, a 70 mm arm, 60 mm edge) on the real
``_limb_bound_tap_step`` and through ``tune_ifa`` with the solver stubbed.
No openEMS solve runs.
"""
from __future__ import annotations

import math

import pytest

import kicad_mcp.openems.ifa_tune as _IFA
from kicad_mcp.openems.ifa_geometry import meander_arm_mm
from kicad_mcp.openems.ifa_laws import _limb_bound_tap_step
from kicad_mcp.openems.ifa_tap_reach import fold_remedy, tap_reach_block
from kicad_mcp.openems.ifa_tune import tune_ifa
from tests.util.rebind import rebind_everywhere

F0 = 915e6
ARM = 70.0
W = 0.6
FOLD = {"n_limbs": 4, "amplitude_mm": 8.0}
EDGE = 60.0


def _call1_steps():
    """Two real SR-1094 steps: clamp to the first segment's edge, then cross."""
    s1 = _limb_bound_tap_step(
        {"next_feed_frac": 26.0 / ARM, "detail": "tap", "r_ref_ohm": 100.0},
        feed_frac=0.05, arm_mm=ARM, height_mm=12.0, tap_arc_mm=3.5,
        meander=FOLD, trace_width_mm=W)
    s2 = _limb_bound_tap_step(
        {"next_feed_frac": 26.0 / ARM, "detail": "tap"},
        feed_frac=s1["next_feed_frac"], arm_mm=ARM, height_mm=12.0,
        tap_arc_mm=4.75, meander=FOLD, trace_width_mm=W)
    return [{**s1, "tap_iter": 0, "arm_mm": ARM},
            {**s2, "tap_iter": 1, "arm_mm": ARM}]


def test_the_bounded_step_records_the_arc_it_wanted():
    s1, s2 = _call1_steps()
    assert s1["limb_bounded"] and s1["wanted_arc_mm"] == pytest.approx(26.0)
    assert s2["segment_cross"] and s2["wanted_arc_mm"] == pytest.approx(26.0)


def test_call1_block_names_the_two_numbers_and_the_two_limb_fold():
    hist = [{"arm_mm": ARM, "feed_arc_mm": 3.5, "r_at_res_ohm": 21.0},
            {"arm_mm": ARM, "feed_arc_mm": 4.75, "r_at_res_ohm": 26.7}]
    b = tap_reach_block(_call1_steps()[:1], hist, meander=FOLD,
                        trace_width_mm=W, gnd_width_mm=EDGE, edge_gap_mm=1.0)
    assert b is not None and b["bounded_by"] == "fold"
    assert b["wanted_arc_mm"] == pytest.approx(26.0)
    # pitch = (70 − 4·8)/4 = 9.5 → the leading half-pitch is 4.75 mm
    assert b["first_segment_mm"] == pytest.approx(4.75)
    assert b["segment_arc_mm"] == pytest.approx([0.0, 4.75])
    assert (b["n_limbs"], b["amplitude_mm"]) == (4, 8.0)
    assert b["r_max_on_segment_ohm"] == pytest.approx(26.7)
    assert "wants 26.0 mm" in b["detail"] and "4 x 8 mm" in b["detail"]
    assert "~27 Ω" in b["detail"]
    rem = b["remedy"]
    assert rem["fold"]["n_limbs"] == 2 and rem["fold"]["amplitude_mm"] == 8.0
    # (70 − 2·8)/4 = 13.5 mm on the first segment, a 54 mm span in 60 mm
    assert rem["fold"]["first_segment_mm"] == pytest.approx(13.5)
    assert rem["fold"]["span_mm"] == pytest.approx(54.0)
    assert rem["fold"]["fits_edge"] is True
    # 13.5 mm does not hold 26 mm: honest about it, and the second knob named
    assert rem["covers"] is False
    assert "SR-2272" not in rem["detail"] and "series element" in rem["detail"]


def test_the_remedy_picks_the_fewest_limb_covering_fold():
    """SR-2411: of the folds whose first segment holds the want, the FEWEST
    limbs — the longest first segment, the most margin — at the current
    amplitude. 70 mm arm, 8 x 4 mm in 60 mm, wanting 3.5 mm: 8 x 4 holds
    2.375 (no), 6 x 4 3.83 (yes — the SR-2381 most-limb pick), 4 x 4 6.75
    (yes), 2 x 4 spans 62 mm (does not fit). The pick is 4 x 4."""
    rem = fold_remedy(wanted_arc_mm=3.5, arm_mm=70.0, n_limbs=8,
                      amplitude_mm=4.0, trace_width_mm=W, gnd_width_mm=EDGE,
                      edge_gap_mm=1.0)
    f = rem["fold"]
    assert rem["covers"] is True and f["fits_edge"] and f["covers"]
    assert (f["n_limbs"], f["amplitude_mm"]) == (4, 4.0)
    assert f["first_segment_mm"] == pytest.approx(6.75)
    six = [c for c in rem["candidates"]
           if (c["n_limbs"], c["amplitude_mm"]) == (6, 4.0)]
    assert six and six[0]["covers"] and six[0]["fits_edge"]
    assert "holds 3.5 mm" in rem["detail"]


def test_the_edge_filling_amplitude_is_the_fallback_and_also_fewest():
    # 100 mm arm, 8 x 6 mm in a 60 mm edge, wanting 6 mm. At 6 mm nothing
    # with fewer limbs fits (6 x 6 spans 64 mm) and 8 x 6 holds 3.25, so the
    # pick moves to the edge-filling amplitude (span 57.36 mm): 6 limbs hold
    # 4.78 (no), 4 limbs 7.17 (yes — the SR-2381 pick), 2 limbs 14.34 (yes).
    # Fewest wins: 2 limbs, at a much taller amplitude.
    rem = fold_remedy(wanted_arc_mm=6.0, arm_mm=100.0, n_limbs=8,
                      amplitude_mm=6.0, trace_width_mm=W, gnd_width_mm=EDGE,
                      edge_gap_mm=1.0)
    f = rem["fold"]
    assert rem["covers"] is True and f["fits_edge"] and f["covers"]
    assert f["n_limbs"] == 2 and f["amplitude_mm"] > 6.0
    assert f["first_segment_mm"] == pytest.approx(14.34, abs=0.01)
    assert "holds 6.0 mm" in rem["detail"]


def test_no_fold_with_fewer_limbs_says_so():
    rem = fold_remedy(wanted_arc_mm=30.0, arm_mm=ARM, n_limbs=2,
                      amplitude_mm=8.0, trace_width_mm=W, gnd_width_mm=EDGE,
                      edge_gap_mm=1.0)
    assert rem["covers"] is False
    assert "no fold" in rem["detail"] and "SR-2272" not in rem["detail"]


def test_a_straight_arm_or_an_unbounded_fold_carries_no_block():
    hist = [{"arm_mm": ARM, "feed_arc_mm": 3.5, "r_at_res_ohm": 21.0}]
    assert tap_reach_block(_call1_steps(), hist, meander=None,
                           trace_width_mm=W, gnd_width_mm=EDGE,
                           edge_gap_mm=1.0) is None
    plain = [{"tap_iter": 0, "arm_mm": ARM, "next_feed_frac": 0.04}]
    assert tap_reach_block(plain, hist, meander=FOLD, trace_width_mm=W,
                           gnd_width_mm=EDGE, edge_gap_mm=1.0) is None


# --- through tune_ifa, solver stubbed ---------------------------------------

def _fake(meander):
    """On frequency at every arm; R rises with the tap on the first segment
    and reads 25 Ω at its edge (call 1: 26.7 Ω, −9.65 dB), 110 Ω anywhere else (a
    different antenna, the SR-1094 n8/a4 reading)."""
    def fake(*, f0_hz, arm_mm=None, feed_frac=0.05, sim_dir=None, **kw):
        arm = ARM if arm_mm is None else arm_mm
        if meander:
            arc = meander_arm_mm(arm, W, **meander)["snap_tap"](
                feed_frac * arm)["arc_mm"]
            r = 3.6 + 4.5 * arc if arc <= 4.75 + 1e-6 else 110.0
        else:
            arc = feed_frac * arm
            r = 3.6 + 4.5 * min(arc, 4.75)
        g = abs((r - 50.0) / (r + 50.0))
        db = 20 * math.log10(max(g, 1e-6))
        return {"ok": True, "iter": 0,
                "layout": {"feed_arc_mm": arc},
                "dims": {"arm_mm": arm, "height_mm": 12.0,
                         "trace_width_mm": W, "feed_offset_mm": arc},
                "resonance": {"f_res_hz": f0_hz, "detuning_pct": 0.0,
                              "s11_at_f0_db": db, "s11_min_db": db,
                              "r_at_res_ohm": r, "bw_10db_hz": 0.0,
                              "f_res_from": "s11_minimum",
                              "resonance_in_window": True,
                              "passive_ok": True}}
    return fake


TUNE = {"f0_hz": F0, "max_iter": 6, "tol_pct": 1.0, "tune_tap": True,
        "match_target_db": -10.0, "arm_mm": ARM, "feed_frac": 0.05,
        "height_mm": 12.0, "trace_width_mm": W, "gnd_width_mm": EDGE,
        "gnd_len_mm": 30.0}


def test_call1_tune_reports_the_reach_bound_in_its_stop_reason(monkeypatch):
    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", _fake(FOLD))
    t = tune_ifa(meander=dict(FOLD), **TUNE)
    assert t["ok"] is True, t.get("error")
    assert t["converged"] is False
    assert any(s.get("limb_bounded") for s in t["tap_steps"]), t["tap_steps"]
    b = t["tap_reach"]
    assert b["first_segment_mm"] == pytest.approx(4.75)
    assert b["wanted_arc_mm"] is not None and b["wanted_arc_mm"] > 4.75
    assert b["remedy"]["fold"]["n_limbs"] == 2
    assert t["stop_reason"].startswith("TAP REACH BOUND BY THE FOLD")


def test_a_straight_arm_tune_carries_no_block(monkeypatch):
    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", _fake(None))
    t = tune_ifa(**{**TUNE, "gnd_width_mm": 80.0})
    assert t["ok"] is True, t.get("error")
    assert "tap_reach" not in t
    assert "SR-2381" not in (t.get("stop_reason") or "")


def test_a_current_fold_that_already_covers_is_kept():
    """SR-2443: 70 mm arm, 6 x 4 mm in 60 mm, wanting 3.5 mm. The current 6 x 4
    fold holds 3.83 mm and fits; 4 x 4 (6.75 mm) also covers with fewer
    limbs, but the current fold is kept — a different fold is a different
    antenna (SR-1094)."""
    rem = fold_remedy(wanted_arc_mm=3.5, arm_mm=70.0, n_limbs=6,
                      amplitude_mm=4.0, trace_width_mm=W, gnd_width_mm=EDGE,
                      edge_gap_mm=1.0)
    f = rem["fold"]
    assert rem["covers"] is True and rem.get("kept_current") is True
    assert f["current"] and (f["n_limbs"], f["amplitude_mm"]) == (6, 4.0)
    four = [c for c in rem["candidates"]
            if (c["n_limbs"], c["amplitude_mm"]) == (4, 4.0)]
    assert four and four[0]["covers"] and four[0]["fits_edge"]
    assert "keep it" in rem["detail"] and "holds 3.5 mm" in rem["detail"]


def test_a_current_fold_short_of_the_want_still_moves_to_fewest():
    """The keep rule only fires when the current fold covers: 8 x 4 holds
    2.375 mm of a 3.5 mm want, so the SR-2411 fewest-limb pick stands."""
    rem = fold_remedy(wanted_arc_mm=3.5, arm_mm=70.0, n_limbs=8,
                      amplitude_mm=4.0, trace_width_mm=W, gnd_width_mm=EDGE,
                      edge_gap_mm=1.0)
    assert not rem.get("kept_current") and rem["fold"]["n_limbs"] == 4
