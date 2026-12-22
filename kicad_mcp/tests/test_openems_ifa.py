"""Inverted-F antenna generator — issue SR-583 slice B.

Two tiers, matching the openEMS marker convention:

* Fast pure-math tests — always on: the bracketing synthesis, the layout
  geometry (including regressions for the two silent geometry bugs that cost
  this slice its first three solves), the scaling-law grader, and the board
  emitter.
* ``@pytest.mark.openems`` — the tuner against the engine. That is the real
  acceptance: the closed form is explicitly not trusted, so the deliverable is
  "measure, correct, converge", and only a solver can show it does.
"""
from __future__ import annotations

import math
from pathlib import Path

import pytest

# SR-1834: simulate_ifa is called from ifa_tune after the split, so a patch on the
# dotted façade path would not reach it; rebind_everywhere patches every sibling.
from kicad_mcp.openems import ifa as _IFA
from kicad_mcp.openems.ifa import (
    _MAX_TAP_STEP_FRAC,
    _MIN_TAP_GAP_MM,
    _TAP_LAW_BREAK_RATIO,
    IFA_DIRECTIVITY_DBI_RANGE,
    _ifa_layout,
    _joint_cost,
    _limb_bound_tap_step,
    _scaling_law,
    _tap_law,
    _tap_step,
    emit_ifa_board,
    ifa_dimensions_mm,
    match_window_ohm,
    meander_arm_mm,
    tune_ifa,
)
from kicad_mcp.openems.ifa_tune import VERDICT_MESH_RES_BG_MM, VERDICT_MESH_RES_FINE_MM
from tests._fdtd_gate_health import assert_run_healthy
from tests.util.ifa_edge import no_edge_limit
from tests.util.rebind import rebind_everywhere

F0 = 2.45e9


def _dims(**kw):
    base = {"height_mm": 5.0, "trace_width_mm": 0.6}
    return ifa_dimensions_mm(F0, kw.pop("eps_r", 4.4), kw.pop("h_mm", 0.8),
                             **{**base, **kw})


def _layout(dims=None, **kw):
    base = {"gnd_len_mm": 30.0, "gnd_width_mm": 40.0, "feed_width_mm": 1.4528,
            "edge_gap_mm": 1.0}
    return _ifa_layout(dims or _dims(), **{**base, **kw})


# --- bracketing synthesis ---------------------------------------------------

def test_synthesis_returns_a_bracket_not_a_number():
    """The point of the bracket: ε_eff is unknown between 1 and (ε_r+1)/2, and
    the arm is proportional to 1/sqrt(ε_eff), so the honest output is a range
    with the start inside it."""
    d = _dims()
    assert d["arm_min_mm"] < d["arm_mm"] < d["arm_max_mm"]
    assert d["eps_eff_bracket"] == [1.0, pytest.approx(2.7)]
    # arm_max is the UNLOADED limit with no share for the height (SR-2964):
    # the quarter wave itself.
    assert d["arm_max_mm"] == pytest.approx(d["quarter_wave_mm"], abs=1e-3)
    # arm_min is that quarter wave slowed by the fully-loaded eps_eff.
    assert d["arm_min_mm"] == pytest.approx(
        d["quarter_wave_mm"] / 2.7 ** 0.5 - 5.0, abs=1e-3)
    assert d["total_length_mm"] == pytest.approx(d["arm_mm"] + 5.0)


def test_height_counts_toward_the_quarter_wave():
    """A taller IFA is a shorter one — the vertical section radiates and
    resonates just like the horizontal arm. If this ever stops holding, the
    tuner's correction law is wrong too, since it scales (L+H)."""
    short_h, tall_h = _dims(height_mm=2.0), _dims(height_mm=8.0)
    assert short_h["arm_mm"] - tall_h["arm_mm"] == pytest.approx(6.0, abs=1e-3)
    for d in (short_h, tall_h):
        assert d["total_length_mm"] == pytest.approx(
            short_h["total_length_mm"], abs=1e-3)


def test_denser_substrate_shortens_only_the_loaded_end_of_the_bracket():
    """ε_r moves ``arm_min`` (the loaded limit) and must leave ``arm_max``
    alone — the unloaded limit is a property of free space, not the laminate."""
    fr4, rogers = _dims(eps_r=4.4), _dims(eps_r=2.2)
    assert fr4["arm_max_mm"] == pytest.approx(rogers["arm_max_mm"])
    assert fr4["arm_min_mm"] < rogers["arm_min_mm"]
    assert fr4["arm_mm"] < rogers["arm_mm"]


def test_synthesis_validation():
    for bad in ({"height_mm": 0.0}, {"trace_width_mm": -1.0},
                {"feed_frac": 0.0}, {"feed_frac": 1.0}):
        with pytest.raises(ValueError):
            _dims(**bad)
    for bad in ({"eps_r": 0.5}, {"h_mm": 0.0}):
        with pytest.raises(ValueError):
            _dims(**bad)
    # A height that eats the whole quarter wave leaves no arm — say so rather
    # than return a negative length.
    with pytest.raises(ValueError, match="exceeds the quarter wave"):
        _dims(height_mm=25.0)


# --- layout geometry (both of these are regressions) ------------------------

def test_shared_edges_are_bit_identical():
    """SR-583 slice B, bug 1. The port's ``x - w/2`` and the feed strip's ``x1``
    are the SAME edge. Rounding one and not the other put two forced mesh lines
    **19 nm** apart; ``SmoothMeshLines`` graded a 92-cell chain out of the
    sliver and the CFL timestep collapsed to 5.6e-17 s — five orders below the
    physics, i.e. a run that never finishes."""
    lay = _layout()
    x, fw = lay["port_at"][0], lay["feed_width_mm"]
    assert lay["feed_ms"][0] == x - fw / 2.0, "port and feed disagree on x1"
    assert lay["feed_ms"][2] == x + fw / 2.0, "port and feed disagree on x2"
    # Nothing may carry more precision than the rounding grid.
    for key in ("arm", "short", "feed_ms", "feed_tap", "ground", "short_via"):
        for v in lay[key]:
            assert v == round(v, 6), f"{key} coordinate {v!r} is unrounded"


def test_feed_starts_at_the_port_not_the_board_edge():
    """SR-583 slice B, bug 2. A feed strip taken all the way to y=0 leaves the
    length below the port as an open-circuited shunt stub — ~80° of line at
    2.45 GHz, i.e. −j9 Ω across the feed. MEASURED: it dragged the input
    impedance at resonance to **0.58 Ω**, an antenna resonating exactly where
    designed and looking like a dead short."""
    lay = _layout()
    assert lay["feed_ms"][1] == lay["port_at"][1], (
        "the feed microstrip must START at the port; anything below it is an "
        "unterminated shunt stub")
    assert lay["feed_ms"][1] > 0.0


def test_feed_is_fifty_ohm_below_the_plane_edge_and_narrow_above_it():
    """Two conductors, not one: a microstrip while it has a reference plane,
    a narrow tap once it does not. Carrying 50 Ω width into the keepout is
    wrong twice — it is not a microstrip there, and it collides with the
    short at realistic tap spacings."""
    lay, d = _layout(), _dims()
    ms, tap = lay["feed_ms"], lay["feed_tap"]
    assert ms[2] - ms[0] == pytest.approx(lay["feed_width_mm"])
    assert tap[2] - tap[0] == pytest.approx(d["trace_width_mm"])
    assert ms[3] == lay["y_gnd_mm"] == tap[1], "the two must meet at the edge"
    assert tap[3] == lay["arm"][3], "the tap must reach the arm"


def test_layout_refuses_a_tap_that_merges_with_the_short():
    """Below the gap they are one conductor and the 'antenna' is a shorted
    stub — a structure that will still solve cleanly and radiate something."""
    d = _dims(feed_frac=0.25)
    tight = {**d, "feed_offset_mm": d["trace_width_mm"] + _MIN_TAP_GAP_MM / 2}
    with pytest.raises(ValueError, match="from the short"):
        _layout(tight)
    ok = {**d, "feed_offset_mm": d["trace_width_mm"] + _MIN_TAP_GAP_MM * 2}
    _layout(ok)                                   # must not raise


def test_ground_is_the_counterpoise_and_stops_at_the_keepout():
    lay = _layout()
    # SR-3396: inset from the three board edges it borders by KiCad's 0.5 mm
    # copper-to-edge clearance; its top side is the keepout's edge, not the
    # board's, and stays there.
    assert lay["ground_inset_mm"] == 0.5
    assert lay["ground"] == (0.5, 0.5, lay["board_l_mm"] - 0.5, lay["y_gnd_mm"])
    # The radiator lives entirely above the plane edge.
    assert lay["arm"][1] > lay["y_gnd_mm"]
    # The short bridges the edge, and its via wall lands ON the plane.
    assert lay["short"][1] < lay["y_gnd_mm"] < lay["short"][3]
    assert lay["short_via"][3] == lay["y_gnd_mm"]
    assert lay["board_w_mm"] > lay["arm"][3]      # arm clears the board edge


# --- the scaling-law grader -------------------------------------------------

def test_scaling_law_needs_two_distinct_arms_to_say_anything():
    one = [{"arm_mm": 20.0, "f_res_hz": 2.5e9}]
    assert _scaling_law(one, 5.0)["ok"] is None
    same = [*one, {"arm_mm": 20.0, "f_res_hz": 2.5e9}]
    assert _scaling_law(same, 5.0)["ok"] is None, (
        "two identical arms are one point; a constant product would be true "
        "by construction, not measured")


def test_scaling_law_accepts_quarter_wave_and_rejects_a_drifting_product():
    # f * (L+H) held constant: the quarter-wave condition, exactly.
    good = [{"arm_mm": 15.0, "f_res_hz": 100e9 / 20.0},
            {"arm_mm": 25.0, "f_res_hz": 100e9 / 30.0}]
    law = _scaling_law(good, 5.0)
    assert law["ok"] is True and law["product_spread_pct"] == pytest.approx(0.0)
    # A resonance that does NOT track length is a different mode, not this one.
    bad = [{"arm_mm": 15.0, "f_res_hz": 2.5e9},
           {"arm_mm": 25.0, "f_res_hz": 2.5e9}]
    assert _scaling_law(bad, 5.0)["ok"] is False


# --- the emitter ------------------------------------------------------------

def _fake_result():
    d = _dims()
    return {"dims": d, "layout": _layout(d),
            "setup": {"eps_r": 4.4, "h_mm": 0.8}}


def test_emitted_board_is_deterministic_and_carries_the_keepout(tmp_path):
    a, b = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    r1 = emit_ifa_board(_fake_result(), a)
    r2 = emit_ifa_board(_fake_result(), b)
    assert a.read_text() == b.read_text(), "UUIDv5 seeding must make it stable"
    text = a.read_text()
    # SR-662: without a real keepout the pour refills over the radiator and
    # shorts it — in the model AND on the board.
    assert "(copperpour not_allowed)" in text
    assert '(keepout' in text and '(tracks not_allowed)' in text
    assert r1["keepout"][1] == _layout()["y_gnd_mm"]
    # The port the simulation used has to be recoverable from the board.
    assert r1["port"]["at"] == list(_layout()["port_at"])
    assert text.startswith("(kicad_pcb") and text.rstrip().endswith(")")
    assert '(version 20241229)' in text          # LIMITATIONS.md: pcb format
    assert r2["path"] == str(b)


def test_emitter_rejects_a_result_with_no_layout(tmp_path):
    with pytest.raises(ValueError, match="no layout"):
        emit_ifa_board({"dims": {}}, tmp_path / "x.kicad_pcb")


def test_emitted_board_parses_and_geometry_matches_what_was_simulated(tmp_path):
    """The emitted copper must be the copper that was verified. A generator
    whose emitted and simulated geometry can drift is worse than none, because
    the verification would be of something nobody fabricates."""
    res = _fake_result()
    out = emit_ifa_board(res, tmp_path / "ifa.kicad_pcb")
    text = Path(out["path"]).read_text()
    lay = res["layout"]
    w, ky = res["dims"]["trace_width_mm"], lay["y_gnd_mm"]
    for key in ("arm", "feed_ms"):
        x1, y1, x2, y2 = lay[key]
        assert f"(xy {x1} {y1})" in text, f"{key} start missing from the board"
        assert f"(xy {x2} {y2})" in text, f"{key} end missing from the board"
    # SR-2195: the short and the tap are each a PAD for the first trace width
    # above the ground edge and a netless polygon above it; the two tile the
    # simulated rectangle exactly (the layout's `short` also carries the w
    # below the edge, which is the board-level via landing `short_via`).
    for key, pad in (("short", "2"), ("feed_tap", "1")):
        x1, _y1, x2, y2 = lay[key]
        top = round(ky + w, 6)
        assert f"(xy {x1} {top})" in text, f"{key} polygon start missing"
        assert f"(xy {x2} {y2})" in text, f"{key} polygon end missing"
        cx = round((x1 + x2) / 2, 6)
        assert f'(pad "{pad}" smd rect (at {cx} {round(ky + w / 2, 6)}) (size {w} {w})' in text, key
    sv = lay["short_via"]
    assert f"(xy {sv[0]} {sv[1]})" in text and f"(xy {sv[2]} {sv[3]})" in text
    assert out["arm_mm"] == res["dims"]["arm_mm"]


# --- the acceptance control (engine) ----------------------------------------

@pytest.mark.openems
def test_ifa_tuner_converges_and_matches():
    """**The slice B acceptance bar.** SR-583: "verify S11 <= -10 dB at f0 with
    the achieved bandwidth reported […] iterate arm length on the measured
    resonance rather than trusting the closed form."

    So this asserts the *loop*, not a lucky geometry: it must converge, land
    the match, keep the tuned arm inside the synthesis bracket, and — the part
    that makes it physics rather than curve-fitting — the visited points must
    obey the quarter-wave law it is exploiting.
    """
    t = tune_ifa(f0_hz=F0, max_iter=5, tol_pct=1.0, band_span=0.45, n_band=241,
                 polish_res_fine_mm=VERDICT_MESH_RES_FINE_MM,
                 polish_res_bg_mm=VERDICT_MESH_RES_BG_MM)
    assert t["ok"], t.get("error")
    assert t["converged"], t["history"]
    coarse = [r for r in t["history"] if r.get("rig") != "polish"]
    assert len(coarse) <= 4, (
        f"a correction on the quarter-wave law should not need "
        f"{len(coarse)} full FDTD solves: {t['history']}")
    # SR-2189: the number below is read on the VERDICT mesh (0.30 mm cell,
    # 1.5 mm background), not the trace-width cell the coarse loop uses, and
    # the rig disagreement is on the record beside it. On the default 0.6 mm
    # trace the cell hides ~0.4-1 % of a 28 mm resonator (LIMITATIONS, "openEMS
    # antenna tuner vs gate"); a shift outside ±3 % is a different problem.
    p = t["polish"]
    assert p["ok"] and p["res_fine_mm"] == VERDICT_MESH_RES_FINE_MM, p
    assert abs(p["mesh_shift_pct"]) < 3.0, p
    assert t["mesh_bias"]["polished"] is True

    best = t["best"]
    assert_run_healthy(best)                    # #257: grade the run first
    assert best["engine_health"]["verdict"] == "decayed", best["engine_health"]
    for c in best["control"]["checks"]:
        assert c["pass"], f"{c['name']}: {c['detail']}"

    res = best["resonance"]
    assert res["s11_at_f0_db"] <= -10.0
    assert res["f_res_from"] == "s11_minimum", (
        "a tuned, matched antenna must be found by its dip; falling back to "
        "the impedance crossing means it never matched")
    assert not res["s11_min_at_band_edge"]
    # SR-583 asks for the achieved bandwidth to be REPORTED, so it must exist
    # and must actually contain the band the antenna was designed for.
    assert res["bw_10db_hz"] > 0 and res["band_10db_hz"] is not None
    lo, hi = res["band_10db_hz"]
    assert lo <= 2.400e9 and hi >= 2.4835e9, (
        f"-10 dB span {lo/1e9:.3f}-{hi/1e9:.3f} GHz does not cover 2.4 GHz ISM")

    # The tuner validates the law it uses, over the arms it actually visited.
    assert t["scaling_law"]["ok"] is True, t["scaling_law"]

    d = best["dims"]
    assert d["arm_min_mm"] <= d["arm_mm"] <= d["arm_max_mm"]
    lo_d, hi_d = IFA_DIRECTIVITY_DBI_RANGE
    assert lo_d <= best["metrics"]["directivity_dbi"] <= hi_d
    assert best["metrics"]["radiated_power_w"] > 0, (
        "negative Prad means inverted nf2ff normals — check the phase centre "
        "is in METRES (farfield.MM_TO_M)")


# --- issue SR-744: meandered arm (sub-GHz, where a straight λ/4 does not fit) ---

def test_meander_conserves_unfolded_length_and_buys_span():
    """The whole point: same electrical length, less linear span. At 868 MHz
    the straight arm is ~62 mm after the height is subtracted — no sub-GHz tag
    has that much board edge."""
    from kicad_mcp.openems.ifa import meander_arm_mm

    d = ifa_dimensions_mm(868e6, 4.4, 0.8, height_mm=5.0, trace_width_mm=0.6)
    m = meander_arm_mm(d["arm_mm"], 0.6, n_limbs=8, amplitude_mm=4.0)

    # span = arm - n*amplitude, and that is what the fold bought
    # (reported values are rounded to 4 dp, hence the 1e-3 tolerances)
    assert m["span_mm"] == pytest.approx(d["arm_mm"] - 8 * 4.0, abs=1e-3)
    assert m["compression"] < 0.5                      # under half the span
    assert m["pitch_mm"] == pytest.approx(m["span_mm"] / 8, abs=1e-3)
    assert m["gap_mm"] == pytest.approx(m["pitch_mm"] - 0.6, abs=1e-3)

    # The centreline actually walks `arm_mm` of copper — measured off the
    # emitted rectangles, not recomputed from the same formula.
    rects = m["rects_from"](2.0, 35.0, 0.6)
    walked = sum(max(x2 - x1, y2 - y1) - 0.6 for x1, y1, x2, y2 in rects)
    assert walked == pytest.approx(d["arm_mm"], abs=1e-3)

    xs = [x for r in rects for x in (r[0], r[2])]
    assert max(xs) - min(xs) == pytest.approx(m["span_mm"] + 0.6, abs=1e-3)


def test_meander_refuses_an_unbuildable_gap():
    """Limb-to-limb gap is the constraint that bites. SWRA117D's own meander
    runs 0.30 mm; below that, refuse rather than emit copper nobody can make."""
    from kicad_mcp.openems.ifa import meander_arm_mm

    # 30 mm of span over 40 limbs → 0.75 mm pitch → 0.15 mm gap at w=0.6
    with pytest.raises(ValueError, match="limb-to-limb gap"):
        meander_arm_mm(62.0, 0.6, n_limbs=40, amplitude_mm=0.8)
    # and the same fold with a narrower trace is fine
    assert meander_arm_mm(62.0, 0.3, n_limbs=40, amplitude_mm=0.8)["gap_mm"] \
        >= 0.3


def test_meander_rejects_odd_limb_counts_and_overlong_folds():
    """An odd limb count leaves the tip a full amplitude off-axis — a different
    antenna, not a shorter one. An over-tall fold eats the whole arm."""
    from kicad_mcp.openems.ifa import meander_arm_mm

    with pytest.raises(ValueError, match="even"):
        meander_arm_mm(62.0, 0.6, n_limbs=7, amplitude_mm=4.0)
    with pytest.raises(ValueError, match="consumes"):
        meander_arm_mm(20.0, 0.6, n_limbs=8, amplitude_mm=4.0)
    with pytest.raises(ValueError, match="n_limbs"):
        meander_arm_mm(62.0, 0.6, n_limbs=1, amplitude_mm=4.0)


def test_meander_layout_shrinks_the_span_and_keeps_one_copper_description():
    """simulate and emit must walk the SAME copper (the slice-B rule), so the
    arm is a list of rectangles in both cases — one when straight, many when
    folded. (Until SR-2194 this asserted that the BOARD shrank, which only held
    because the layout grew the board under a straight arm that did not fit
    a 40 mm edge; the board is the declared edge now, and the thing the fold
    buys back is the span.)"""
    from kicad_mcp.openems.ifa import _ifa_layout, meander_arm_mm

    d = ifa_dimensions_mm(868e6, 4.4, 0.8, height_mm=5.0, trace_width_mm=0.6)
    kw = {"gnd_len_mm": 30.0, "gnd_width_mm": 70.0, "feed_width_mm": 1.45,
          "edge_gap_mm": 1.0}
    straight = _ifa_layout(d, **kw)
    folded = _ifa_layout(d, meander=meander_arm_mm(
        d["arm_mm"], 0.6, n_limbs=8, amplitude_mm=4.0), **kw)

    assert len(straight["arm_rects"]) == 1
    assert len(folded["arm_rects"]) > 1
    assert straight["meander"] is None and folded["meander"]["n_limbs"] == 8
    # the span gets materially shorter, the board taller by the amplitude,
    # and the board edge is the declared one in both cases (SR-2194)
    assert folded["arm_span_mm"] < straight["arm_span_mm"] * 0.7
    assert folded["board_w_mm"] > straight["board_w_mm"]
    assert straight["board_l_mm"] == folded["board_l_mm"] == 70.0
    # every arm rectangle stays inside the board
    for x1, y1, x2, y2 in folded["arm_rects"]:
        assert 0 <= x1 < x2 <= folded["board_l_mm"]
        assert 0 <= y1 < y2 <= folded["board_w_mm"]


# --- issue SR-837: the feed tap, and the 2-D (arm, tap) search ---------------
#
# The tap is the *impedance* knob. SR-744 measured R at resonance of 2.5-4.5 ohm
# against a 50 ohm port in every 868 MHz run, straight arm included, and
# lengthening the arm does not fix that. These tests cover the law the search
# steps on, the ceiling it reports, and — with a synthetic antenna in place of
# the solver — the search loop itself, including that the arm-only path is
# untouched.

def test_match_target_is_a_window_not_a_point():
    """**The bug this nearly shipped.** ``-10 dB`` is not "match to 50 ohm": it
    is any purely-real R from 26.0 to 96.2 ohm, a factor of 3.7. A ceiling test
    written against 50 ohm calls a -13 dB match impossible."""
    lo, hi = match_window_ohm(-10.0)
    assert lo == pytest.approx(25.97, abs=0.05)
    assert hi == pytest.approx(96.25, abs=0.05)
    # The window is what it claims: R at each edge really is -10 dB.
    for r in (lo, hi):
        s11 = abs(r - 50.0) / (r + 50.0)
        assert 20.0 * math.log10(s11) == pytest.approx(-10.0, abs=1e-6)
    # Tighter target => narrower window, and it must stay bracketing 50 ohm.
    lo20, hi20 = match_window_ohm(-20.0)
    assert lo < lo20 < 50.0 < hi20 < hi
    with pytest.raises(ValueError):
        match_window_ohm(0.0)


def test_tap_step_inverts_its_own_law():
    """A step on a law is only worth taking if the law inverts exactly: the tap
    it returns must be predicted to land on the target resistance."""
    arm, height = 22.71, 5.0
    step = _tap_step(0.25, arm, height, 40.0)     # a move inside the cap
    assert not step["saturated"] and not step["clamped"]
    assert not step["step_capped"], "this test is about the law, not the cap"
    assert step["r_predicted_ohm"] == pytest.approx(50.0, abs=0.05)
    # R_ref is a property of the radiator, so re-measuring at the NEW tap and
    # stepping again must be a no-op — the law is self-consistent.
    again = _tap_step(step["next_feed_frac"], arm, height,
                      step["r_predicted_ohm"])
    assert again["next_feed_frac"] == pytest.approx(step["next_feed_frac"],
                                                    abs=1e-3)
    assert again["r_ref_ohm"] == pytest.approx(step["r_ref_ohm"], rel=1e-3)


def test_tap_step_moves_outward_to_raise_r_and_inward_to_lower_it():
    """Direction, from the physics: current is maximum at the short, so a tap
    further out sees more resistance."""
    arm, height = 62.36, 5.0
    assert _tap_step(0.25, arm, height, 10.0)["next_feed_frac"] > 0.25
    assert _tap_step(0.25, arm, height, 200.0)["next_feed_frac"] < 0.25


def test_tap_step_refuses_when_the_ceiling_is_below_the_window():
    """SR-744's 30 x 40 mm counterpoise at 868 MHz, from its own measured R.

    ``sin^2`` is bounded, so R_ref caps what the tap can reach. When the cap is
    under the window the answer is a bigger counterpoise, not more solves — and
    the search must say that rather than grind to max_iter."""
    step = _tap_step(0.25, 62.36, 5.0, 2.5)      # SR-744: straight, 30 x 40
    assert step["saturated"] is True
    assert step["next_feed_frac"] is None
    assert step["r_ref_ohm"] == pytest.approx(19.77, abs=0.1)
    assert step["r_ceiling_ohm"] == pytest.approx(17.64, abs=0.1)
    assert "RADIATION RESISTANCE" in step["detail"]
    assert "counterpoise" in step["detail"]
    # ...and it must NOT sell that diagnosis as proven. The ceiling is an
    # extrapolation from one anchor, measured wrong in BOTH directions (SR-837:
    # 34x low at a 3.4x tap move; 5.7x high at a capped one, where a "2.4 ohm
    # ceiling" was one capped step from a measured 80 ohm). A refusal that
    # reads as a fact is how a matchable antenna gets abandoned.
    assert "EXTRAPOLATION" in step["detail"]
    assert "re-measure" in step["detail"]


def test_tap_step_clamps_instead_of_refusing_when_the_ceiling_still_matches():
    """SR-744's 60 x 90 mm counterpoise, from its own measured R — the case that
    separates a real refusal from a lazy one.

    The ceiling (31.7 ohm) never reaches 50 ohm, so a step aimed at 50 ohm
    saturates; but 31.7 ohm IS a -13.2 dB match. The step must clamp to the tap
    bound and let the search continue."""
    step = _tap_step(0.25, 62.36, 5.0, 4.5)      # SR-744: straight, 60 x 90
    assert step["saturated"] is False, step["detail"]
    assert step["clamped"] is True, "the law's target is past the tap bound"
    assert step["r_ceiling_ohm"] == pytest.approx(31.75, abs=0.1)
    # ...but the move is still taken in a bounded hop, not in one leap.
    assert step["step_capped"] is True
    assert step["next_feed_frac"] == pytest.approx(0.25 + _MAX_TAP_STEP_FRAC,
                                                   abs=1e-6)
    # And that ceiling really does clear the bar the search is held to.
    s11_db = 20.0 * math.log10(abs(31.75 - 50.0) / (31.75 + 50.0))
    assert s11_db < -10.0


def test_tap_step_rejects_a_non_positive_resistance_as_a_rig_problem():
    for bad in (0.0, -3.0, None):
        step = _tap_step(0.25, 62.36, 5.0, bad)
        assert step["next_feed_frac"] is None
        assert "rig problem" in step["detail"]


def test_tap_law_needs_two_distinct_taps_and_arm_only_tuning_has_none():
    """The exact counterpart of ``_scaling_law``'s two-arm rule. Arm-only
    tuning never moves the tap, so it must report ``ok: None`` rather than
    manufacture a verdict from points that are true by construction."""
    one_tap = [{"feed_frac": 0.25, "arm_mm": 20.0, "r_at_res_ohm": 30.0},
               {"feed_frac": 0.25, "arm_mm": 22.0, "r_at_res_ohm": 33.0}]
    law = _tap_law(one_tap, 5.0)
    assert law["ok"] is None
    assert "arm-only" in law["detail"] and "saturated" in law["detail"]
    assert law["r_ref_ohm"] is not None


def test_tap_law_recovers_a_planted_r_ref_and_catches_a_drifting_one():
    """Falsifiable, like the scaling law: plant an R_ref, generate points from
    the tapped-resonator law, and the fit must return it."""
    arm, height, r_ref = 62.36, 5.0, 180.0
    total = arm + height
    pts = []
    for ff in (0.10, 0.25, 0.45, 0.70):
        s = math.sin(0.5 * math.pi * (ff * arm) / total)
        pts.append({"feed_frac": ff, "arm_mm": arm,
                    "r_at_res_ohm": r_ref * s * s})
    law = _tap_law(pts, height)
    assert law["ok"] is True
    assert law["r_ref_ohm"] == pytest.approx(r_ref, rel=1e-6)
    assert law["r_ref_spread_pct"] == pytest.approx(0.0, abs=1e-6)
    assert law["tap_can_reach_the_window"] is True

    # A radiator whose R_ref wanders is not a tapped resonator, and saying so
    # is the whole point of reporting the law rather than just the step.
    drift = [dict(p, r_at_res_ohm=p["r_at_res_ohm"] * (1.0 + 0.25 * i))
             for i, p in enumerate(pts)]
    assert _tap_law(drift, height)["ok"] is False
    # A ceiling under the window must read as unreachable.
    tiny = [dict(p, r_at_res_ohm=p["r_at_res_ohm"] * 20.0 / r_ref)
            for p in pts]
    assert _tap_law(tiny, height)["tap_can_reach_the_window"] is False


# --- the search loop, against a synthetic antenna instead of the solver -----

def _fake_antenna(monkeypatch, *, r_ref_ohm, c_mm_hz, tap_pull=0.0,
                  height_mm=5.0):
    """Install a closed-form stand-in for ``simulate_ifa`` and record calls.

    Lets the *search* be tested without 15-minute FDTD solves — the loop's
    stepping, ranking, budget and stop conditions are logic, and logic deserves
    a deterministic oracle. The model carries the one coupling that makes this
    a 2-D problem at all: ``tap_pull`` moves the resonance with the tap, which
    is what ``ifa_dimensions_mm`` measured at 26 % and why the arm cannot
    simply be solved first and frozen.
    """
    calls = []

    def fake(*, f0_hz, arm_mm=None, feed_frac=0.25, sim_dir=None, **kw):
        arm = float(arm_mm) if arm_mm is not None else 60.0
        total = arm + height_mm
        f_res = c_mm_hz / total * (1.0 + tap_pull * (feed_frac - 0.25))
        s = math.sin(0.5 * math.pi * (feed_frac * arm) / total)
        r = r_ref_ohm * s * s
        # |S11| at f0 from a series-resonant one-pole: R at resonance, plus a
        # reactance that grows with detuning.
        x = 2.0 * r_ref_ohm * (f0_hz - f_res) / f_res * 8.0
        z = complex(r, x)
        s11 = abs((z - 50.0) / (z + 50.0))
        s11_db = round(20.0 * math.log10(max(s11, 1e-12)), 2)
        calls.append({"arm_mm": arm, "feed_frac": feed_frac,
                      "sim_dir": sim_dir})
        return {
            "ok": True,
            "dims": {"arm_mm": round(arm, 4), "height_mm": height_mm},
            "resonance": {
                "f_res_hz": f_res, "f_res_from": "s11_minimum",
                "detuning_pct": round(100.0 * (f_res - f0_hz) / f0_hz, 2),
                "s11_at_f0_db": s11_db, "s11_min_db": s11_db,
                "r_at_res_ohm": round(r, 3),
                "bw_10db_hz": 3.0e7 if s11_db <= -10.0 else 0.0,
            },
        }

    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", fake)
    no_edge_limit(monkeypatch)   # #116: no copper laid out
    return calls


def test_arm_only_mode_is_untouched_by_the_two_d_search(monkeypatch):
    """**The non-regression that matters.** SR-837 says do not buy generality
    with the 2.45 GHz result. ``tune_tap=False`` must still be the slice B
    loop: same solves, same sim-dir names, and the tap never moves."""
    calls = _fake_antenna(monkeypatch, r_ref_ohm=500.0, c_mm_hz=6.9e10)
    t = tune_ifa(f0_hz=F0, max_iter=6, tol_pct=1.0, sim_dir="/x/run",
                 height_mm=5.0)
    assert t["ok"] and t["converged"]
    assert {c["feed_frac"] for c in calls} == {0.25}, "arm-only moved the tap"
    # SR-2366: each solve is a folder INSIDE sim_dir, not a prefix beside it.
    assert [c["sim_dir"] for c in calls] == [f"/x/run/tune_i{i}"
                                             for i in range(len(calls))]
    # Converges on the quarter-wave law in a couple of solves, as slice B does.
    assert t["solves"] == len(calls) <= 3
    assert t["iterations"] == t["solves"]
    assert t["scaling_law"]["ok"] is True
    # It has no tap evidence, and must not pretend otherwise.
    assert t["tap_law"]["ok"] is None
    assert "tap_steps" not in t


def test_two_d_search_lands_the_match_the_arm_loop_cannot(monkeypatch):
    """The issue's core claim, on a synthetic antenna whose R_ref is high
    enough that the tap CAN reach the window: arm-only converges on frequency
    and misses the match; the 2-D search gets both."""
    kw = {"r_ref_ohm": 120.0, "c_mm_hz": 5.85e10, "tap_pull": 0.9}

    calls = _fake_antenna(monkeypatch, **kw)
    arm_only = tune_ifa(f0_hz=868e6, max_iter=6, tol_pct=1.0, height_mm=5.0)
    assert arm_only["converged"] is True, "arm-only should still hit f0"
    assert arm_only["best"]["resonance"]["s11_at_f0_db"] > -10.0, (
        "the premise of SR-837 is that the arm alone does not match")

    calls = _fake_antenna(monkeypatch, **kw)
    two_d = tune_ifa(f0_hz=868e6, max_iter=12, tol_pct=1.0, tune_tap=True,
                     height_mm=5.0)
    assert two_d["ok"] and two_d["converged"], two_d["history"]
    best = two_d["best"]["resonance"]
    assert best["s11_at_f0_db"] <= -10.0
    assert abs(best["detuning_pct"]) <= 1.0, "matched but off frequency"
    # It really did turn both knobs, and it costs more than the arm loop.
    assert len({c["feed_frac"] for c in calls}) >= 2
    assert two_d["solves"] > arm_only["solves"]
    assert two_d["tap_law"]["ok"] is True
    assert two_d["scaling_law"] is not None


def test_two_d_search_stops_early_when_the_tap_cannot_reach_the_window(
        monkeypatch):
    """The sub-GHz failure mode, and it must fail *informatively*: a radiator
    whose R_ref is 20 ohm cannot be matched from any tap, so the loop reports
    the ceiling and stops instead of spending its whole budget."""
    calls = _fake_antenna(monkeypatch, r_ref_ohm=20.0, c_mm_hz=5.85e10)
    t = tune_ifa(f0_hz=868e6, max_iter=12, tol_pct=1.0, tune_tap=True,
                 height_mm=5.0)
    assert t["ok"] and not t["converged"]
    assert t["solves"] < 12, "a hopeless match must not burn the whole budget"
    assert "RADIATION RESISTANCE" in t["stop_reason"]
    assert "EXTRAPOLATION" in t["stop_reason"]   # reported, not proven (SR-837)
    assert t["tap_steps"][-1]["saturated"] is True
    assert len(calls) == t["solves"]


def test_two_d_search_is_held_to_its_solve_budget(monkeypatch):
    """``max_iter`` is a total FDTD budget in both modes — the cost is the
    solve count, so that is what must be capped and reported."""
    _fake_antenna(monkeypatch, r_ref_ohm=120.0, c_mm_hz=5.85e10, tap_pull=6.0)
    t = tune_ifa(f0_hz=868e6, max_iter=5, tol_pct=0.01, tune_tap=True,
                 arm_iter_per_tap=2, height_mm=5.0)
    assert t["ok"]
    assert t["solves"] <= 5
    assert len(t["history"]) == t["solves"]
    # Global solve numbering, not per-tap restarts: the history counts cost.
    assert [h["iter"] for h in t["history"]] == list(range(t["solves"]))


def test_two_d_search_ranks_on_the_match_not_only_on_detuning(monkeypatch):
    """A run that resonates perfectly but reflects everything is not "best".
    Ranking on detuning alone is precisely the bug SR-837 is about — and SR-2193
    found the ranking still put "on frequency" ahead of "clears the bar", so a
    −1.6 dB board on f0 beat a −10 dB board 2 % off. The bar comes first."""
    on_freq_unmatched = {"resonance": {"detuning_pct": 0.0,
                                       "s11_at_f0_db": -0.3}}
    on_freq_matched = {"resonance": {"detuning_pct": 0.6,
                                     "s11_at_f0_db": -18.0}}
    off_freq_matched = {"resonance": {"detuning_pct": 9.0,
                                      "s11_at_f0_db": -25.0}}
    bar = -10.0
    assert (_joint_cost(on_freq_matched, 1.0, bar)
            < _joint_cost(on_freq_unmatched, 1.0, bar))
    # Clearing the bar at f0 outranks sitting on f0 without clearing it: the
    # bar is the deliverable, the detuning is a tiebreak (SR-2193).
    assert (_joint_cost(off_freq_matched, 1.0, bar)
            < _joint_cost(on_freq_unmatched, 1.0, bar))
    # ...and among the two that clear it, on frequency wins.
    assert (_joint_cost(on_freq_matched, 1.0, bar)
            < _joint_cost(off_freq_matched, 1.0, bar))
    # Without a bar (arm-only) the objective is the resonance.
    assert (_joint_cost(on_freq_unmatched, 1.0)
            < _joint_cost(off_freq_matched, 1.0))


def test_tap_step_is_capped_because_the_law_is_local():
    """**Measured, not chosen for taste** (SR-837). One point at feed_frac 0.25
    (R = 3.147 ohm) extrapolated to R(0.85) = 21.99 ohm; the solve at 0.85
    measured 0.644 ohm — 34x low and falling where the law says rising. So a
    step that wants to cross the arm must be taken in bounded hops."""
    step = _tap_step(0.25, 71.1494, 5.0, 10.0)   # ceiling 69 ohm: not saturated
    assert step["saturated"] is False
    assert step["step_capped"] is True
    assert step["next_feed_frac"] == pytest.approx(0.25 + _MAX_TAP_STEP_FRAC,
                                                   abs=1e-6)
    assert "local" in step["detail"]
    # A step the law can reach without crossing the cap is left alone.
    small = _tap_step(0.25, 22.71, 5.0, 40.0)
    assert small["step_capped"] is False
    assert abs(small["next_feed_frac"] - 0.25) < _MAX_TAP_STEP_FRAC


def test_saturation_stays_conservative_even_though_the_ceiling_is_optimistic():
    """The one asymmetry that survives the falsification, and the reason the
    refusal is still safe: the extrapolated ceiling came out OPTIMISTIC
    (22.0 ohm predicted, 0.64 ohm measured). A ceiling below the window is
    therefore a conservative verdict — the true one is lower still."""
    # The tuned 868 MHz geometry, from its own measured R at solve 2.
    step = _tap_step(0.25, 71.1494, 5.0, 3.147, match_target_db=-10.0)
    assert step["r_ceiling_ohm"] == pytest.approx(21.99, abs=0.1)
    assert step["r_ceiling_ohm"] < match_window_ohm(-10.0)[0]
    assert step["saturated"] is True and step["next_feed_frac"] is None
    # The measured truth at that tap was 0.644 ohm, so here the ceiling was
    # OPTIMISTIC. That once read as "refusing is always safe"; the h = 10 mm
    # point falsified it (a 2.4 ohm ceiling one capped step from a measured
    # 80 ohm), so this pins the direction of THIS anchor, not a general rule.
    assert step["r_ceiling_ohm"] > 0.644


def test_two_d_search_stops_when_its_own_law_is_falsified(monkeypatch):
    """A search that keeps stepping on a broken law spends 20-minute solves
    walking the wrong way. So the tap law is graded DURING the search, not
    only afterwards — the counterpart of `scaling_law`, moved earlier because
    SR-837 measured the law failing by 34x."""
    calls = []

    def fake(*, f0_hz, arm_mm=None, feed_frac=0.25, sim_dir=None, **kw):
        arm = float(arm_mm) if arm_mm is not None else 60.0
        calls.append(feed_frac)
        # On frequency always; R obeys the law at the start tap and collapses
        # the moment the tap moves — exactly the measured failure.
        r = 12.0 if feed_frac <= 0.2501 else 0.05
        return {"ok": True,
                "dims": {"arm_mm": round(arm, 4), "height_mm": 5.0},
                "resonance": {"f_res_hz": f0_hz, "f_res_from": "s11_minimum",
                              "detuning_pct": 0.0, "s11_at_f0_db": -0.5,
                              "s11_min_db": -0.5, "r_at_res_ohm": r,
                              "bw_10db_hz": 0.0}}

    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", fake)
    no_edge_limit(monkeypatch)   # #116: no copper laid out
    t = tune_ifa(f0_hz=868e6, max_iter=10, tol_pct=1.0, tune_tap=True,
                 height_mm=5.0)
    assert t["ok"] and not t["converged"]
    assert "tap law broke" in t["stop_reason"], t["stop_reason"]
    assert t["solves"] < 10, "it must stop, not spend the whole budget"
    last = t["tap_steps"][-1]
    assert last["law_ratio"] > _TAP_LAW_BREAK_RATIO
    assert last["r_measured_ohm"] == pytest.approx(0.05)


# --- issue SR-1127: the verdict-mesh polish stage ----------------------------
#
# The tuner's λ/30 background mis-measures the resonance at sub-GHz: measured
# on the SR-744 868 MHz n4/a8 board, λ/30 read 864.53 MHz where the gate
# recipe's 3.0 mm background read 847.17 (−2.0 % pure mesh; air margin 0.00 %,
# exported-board residual −0.18 %). The polish finishes the tune on the mesh
# the verdict is made on. These tests drive the STAGE with a mesh-biased
# closed-form antenna; the physics lives in the calibration above.

def _fake_mesh_biased_antenna(monkeypatch, *, c_mm_hz, bias_pct=2.0,
                              fine_frac=35.0, height_mm=5.0,
                              fine_fails=False, snap_mm=None,
                              fine_cell_mm=None, cell_bias_pct=0.0):
    """A ``simulate_ifa`` stand-in whose measurement depends on the MESH:
    below ``fine_frac`` the rig reads ``bias_pct`` high (the coarse-background
    error SR-1127 measured); at or above it the rig reads the true resonance.

    ``fine_cell_mm`` / ``cell_bias_pct`` add the OTHER axis (SR-2189): a solve
    whose ``res_fine_mm`` is absent or coarser than ``fine_cell_mm`` reads
    ``cell_bias_pct`` LOW — the sign the 2.44 GHz eval board measured (the
    0.30 mm cell read 2.2 % above the 1.5 mm one). The two biases add, so a
    polish that fixes only the background still reads the cell's share.

    ``snap_mm`` makes it a FOLDED antenna: it reports a ``layout`` block and
    the tap it BUILDS is the requested arc rounded to that grid, which is the
    snap-to-reachable-copper behaviour (SR-991) the arc hold (SR-1047) exists to
    pin down. Left ``None`` the stand-in is a straight arm and reports no
    layout, exactly as before.
    """
    calls = []

    def fake(*, f0_hz, arm_mm=None, feed_frac=0.25, sim_dir=None,
             lambda_frac=30, track_hz=None, **kw):
        arm = float(arm_mm) if arm_mm is not None else 60.0
        coarse = float(lambda_frac) < fine_frac
        if fine_fails and not coarse:
            return {"ok": False, "error": "fine rig refused"}
        total = arm + height_mm
        f_true = c_mm_hz / total
        f_res = f_true * (1.0 + bias_pct / 100.0) if coarse else f_true
        cell = kw.get("res_fine_mm")
        coarse_cell = (fine_cell_mm is not None
                       and (cell is None or float(cell) > fine_cell_mm))
        if coarse_cell:
            f_res *= 1.0 - cell_bias_pct / 100.0
        det = 100.0 * (f_res - f0_hz) / f0_hz
        s11_db = -20.0 if abs(det) <= 1.0 else -6.0
        requested = kw.get("feed_arc_mm")
        calls.append({"arm_mm": arm, "feed_frac": feed_frac,
                      "lambda_frac": float(lambda_frac),
                      "res_fine_mm": cell,
                      "sim_dir": sim_dir, "track_hz": track_hz,
                      "feed_arc_mm": requested})
        arc = float(requested) if requested is not None else feed_frac * arm
        run = {
            "ok": True,
            "setup": {"res_fine_mm": (float(cell) if cell is not None
                                      else max(kw.get("trace_width_mm", 0.6),
                                               0.4))},
            "dims": {"arm_mm": round(arm, 4), "height_mm": height_mm,
                     "feed_offset_mm": round(0.25 * arm, 4)},
            "resonance": {
                "f_res_hz": f_res, "f_res_from": "s11_minimum",
                "detuning_pct": round(det, 2),
                "s11_at_f0_db": s11_db, "s11_min_db": s11_db,
                "r_at_res_ohm": 50.0, "bw_10db_hz": 3.0e7,
            },
        }
        if snap_mm:
            built = round(round(arc / snap_mm) * snap_mm, 4)
            run["dims"]["feed_offset_mm"] = built
            run["layout"] = {"feed_arc_mm": built,
                             "meander": {"n_limbs": 4, "span_mm": 0.5 * arm,
                                         "gap_mm": 0.4, "hidden_mm": 0.0}}
        return run

    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", fake)
    no_edge_limit(monkeypatch)   # #116: no copper laid out
    return calls


def test_polish_retunes_on_the_verdict_mesh(monkeypatch):
    """The full mechanism: coarse converges 2 % off-truth, the polish
    re-measures on the fine mesh, steps the arm on the same law, and the
    result that ships is the fine-rig solve — with the rig disagreement
    itself reported as ``mesh_shift_pct``."""
    from kicad_mcp.openems.farfield import lambda0_mm

    calls = _fake_mesh_biased_antenna(monkeypatch, c_mm_hz=6.9e10,
                                      bias_pct=2.0)
    t = tune_ifa(f0_hz=F0, max_iter=6, tol_pct=1.0, sim_dir="/x/run",
                 height_mm=5.0, polish_res_bg_mm=3.0)
    assert t["ok"] and t["converged"]
    p = t["polish"]
    assert p["ok"] and p["converged"] and p["on_frequency"]
    assert p["matched"] is None, "arm-only mode has no match target"
    # It ran at λ0 / res_bg — the verdict rig's background, not λ/30.
    fine = [c for c in calls if c["lambda_frac"] >= 35.0]
    assert fine, "no fine-mesh solve ran"
    assert fine[0]["lambda_frac"] == pytest.approx(lambda0_mm(F0) / 3.0)
    assert all(c["lambda_frac"] < 35.0 for c in calls[:len(calls) - len(fine)])
    # The first fine solve re-measures the COARSE-converged geometry, seeded
    # with the coarse measurement (the coarse phase paid for that knowledge)…
    coarse_best_f = max(r["f_res_hz"] for r in t["history"]
                        if r.get("rig") != "polish")
    assert fine[0]["track_hz"] == pytest.approx(p["coarse_f_res_hz"])
    assert p["coarse_f_res_hz"] == pytest.approx(coarse_best_f)
    # …and the measured rig disagreement is the bias the fake carries.
    assert p["mesh_shift_pct"] == pytest.approx(-2.0 / 1.02, abs=0.05)
    # What ships is the fine-rig solve, back on frequency.
    assert abs(t["best"]["resonance"]["detuning_pct"]) <= 1.0
    assert any(r.get("rig") == "polish" for r in t["history"])
    assert t["solves"] == len(t["history"]) == len(calls)
    # The polish solves land in their own sim dirs.
    assert all("/polish_i" in c["sim_dir"] for c in fine)


def test_polish_on_a_FOLD_holds_the_coarse_tap_arc(monkeypatch):
    """Issue SR-1373 — the polish stage on a MEANDERED antenna.

    Two correct changes collided here and the collision was a hard crash:
    ``_arm_loop`` re-requests the arc the previous solve BUILT on a fold
    (SR-1047) while ``_polish_on_verdict_mesh`` seeds the coarse arc INTO
    ``kw`` (SR-1127). The call splatted both — ``**hold, **kw`` — so polish
    solve 2 of any folded tune raised ``TypeError: simulate_ifa() got
    multiple values for keyword argument 'feed_arc_mm'``, uncaught, after
    the coarse tune had spent its whole budget. It was the sole failure of
    the nightly ``-m openems`` lane for eight nights; it was invisible here
    because every other polish test drives a STRAIGHT stand-in, where the
    hold branch is dead.

    So: run the stage on a fold and pin the precedence both issues wanted.
    The requested arc must be the coarse-converged one on every polish
    solve — a value that does NOT track the arm, which is what makes it a
    hold rather than a re-derived ``feed_frac x arm``.
    """
    # A longer resonator than the straight cases use: a 4x8 mm fold cannot be
    # built shorter than ~35.6 mm of arm, so `c_mm_hz` has to put f0 well
    # above that clamp or the coarse phase never leaves it.
    calls = _fake_mesh_biased_antenna(monkeypatch, c_mm_hz=1.4e11,
                                      bias_pct=2.0, snap_mm=1.0)
    t = tune_ifa(f0_hz=F0, max_iter=6, tol_pct=1.0, height_mm=5.0,
                 meander={"n_limbs": 4, "amplitude_mm": 8.0},
                 polish_res_bg_mm=3.0)
    assert t["ok"] and t["converged"]
    p = t["polish"]
    assert p["ok"] and p["converged"] and p["on_frequency"], p

    fine = [c for c in calls if c["lambda_frac"] >= 35.0]
    coarse = [c for c in calls if c["lambda_frac"] < 35.0]
    assert len(fine) >= 2, (("the crash was on polish solve 2 — a one-solve "
                             "polish would not have reached it"), fine)

    # The seed (SR-1127): the first fine solve asks for the arc the coarse
    # phase's best solve BUILT, not a fraction of the arm. (The coarse best
    # is its last solve — the one it converged on.)
    held = t["history"][len(coarse) - 1]["feed_arc_mm"]
    assert held is not None
    assert fine[0]["feed_arc_mm"] == pytest.approx(held)

    # The hold (SR-1047): every later fine solve asks for the SAME arc, and
    # the arm moved underneath it — so this cannot be `feed_frac x arm`.
    assert all(c["feed_arc_mm"] == pytest.approx(held) for c in fine), fine
    assert len({round(c["arm_mm"], 6) for c in fine}) > 1, \
        "the polish never stepped the arm, so the hold is not under test"


def test_polish_does_not_run_without_the_knob(monkeypatch):
    calls = _fake_mesh_biased_antenna(monkeypatch, c_mm_hz=6.9e10)
    t = tune_ifa(f0_hz=F0, max_iter=6, tol_pct=1.0, height_mm=5.0)
    assert t["ok"] and "polish" not in t
    assert all(c["lambda_frac"] < 35.0 for c in calls)


# --- issue SR-2189: the fine-mesh axis, and the mesh-bias band ----------------
#
# Above ~2 GHz the BACKGROUND is not the axis — the copper cell is. Measured
# on the 2026-10-21 eval's 2.44 GHz board (1.5 mm trace, so a 1.5 mm cell),
# same copper re-meshed on the tuner's own rig: 1.5 mm cell 2.4637 GHz, 1.0 mm
# 2.4759, 0.5 mm 2.5077, 0.30 mm 2.5174 (+2.2 %); the background 4.09 → 1.5 mm
# moved it +0.1 %. `converged` / `control` / `scaling_law` were all green on
# the 1.5 mm cell and the SR-767 gate refused the board. These drive the stage
# with a cell-biased stand-in; the numbers live in LIMITATIONS.

def test_verdict_mesh_constants_are_the_gate_recipe():
    """The tuner pins the verdict mesh rather than importing the gate; the
    two must not drift apart."""
    from kicad_mcp.openems.antenna_gate import RECIPE_DEFAULTS
    gate_cell = RECIPE_DEFAULTS["resolution_mm"]
    assert gate_cell == VERDICT_MESH_RES_FINE_MM
    # mesh.py: res_bg = resolution_mm * 5.0 when the gate passes none
    assert gate_cell * 5.0 == pytest.approx(VERDICT_MESH_RES_BG_MM)


def test_polish_on_the_fine_cell_lands_the_frequency_the_coarse_cell_missed(
        monkeypatch):
    """The SR-2189 mechanism: the trace-width cell reads 2.2 % LOW, the coarse
    loop converges on that reading, the fine-cell polish re-measures the same
    copper high, steps the arm on the law and ships the fine-rig solve."""
    calls = _fake_mesh_biased_antenna(monkeypatch, c_mm_hz=6.9e10,
                                      bias_pct=0.0, fine_cell_mm=0.3,
                                      cell_bias_pct=2.2)
    t = tune_ifa(f0_hz=F0, max_iter=6, tol_pct=1.0, height_mm=5.0,
                 trace_width_mm=1.5, polish_res_fine_mm=0.3)
    assert t["ok"] and t["converged"], t.get("polish")
    p = t["polish"]
    assert p["ok"] and p["converged"] and p["on_frequency"]
    assert p["res_fine_mm"] == 0.3 and p["res_bg_mm"] is None
    assert p["lambda_frac"] is None, "the background axis was left alone"
    fine = [c for c in calls if c["res_fine_mm"] == 0.3]
    coarse = [c for c in calls if c["res_fine_mm"] is None]
    assert fine and coarse and calls[:len(coarse)] == coarse
    assert all(c["lambda_frac"] == pytest.approx(30.0) for c in calls)
    # The fine rig read the coarse-converged copper HIGHER — the eval's sign.
    assert p["mesh_shift_pct"] == pytest.approx(2.2 / (1 - 0.022), abs=0.05)
    assert abs(t["best"]["resonance"]["detuning_pct"]) <= 1.0
    # And the bias block says what shipped was read on the verdict mesh.
    mb = t["mesh_bias"]
    assert mb["polished"] is True and mb["exceeds_tol"] is False
    assert mb["measured_shift_pct"] == p["mesh_shift_pct"]


def test_polish_takes_both_axes_at_once(monkeypatch):
    """The MCP default: fine cell AND background together. Both biases are
    present in the fake and the polish solve carries both knobs."""
    from kicad_mcp.openems.farfield import lambda0_mm
    calls = _fake_mesh_biased_antenna(monkeypatch, c_mm_hz=6.9e10,
                                      bias_pct=2.0, fine_cell_mm=0.3,
                                      cell_bias_pct=2.2)
    t = tune_ifa(f0_hz=F0, max_iter=6, tol_pct=1.0, height_mm=5.0,
                 polish_res_fine_mm=0.3, polish_res_bg_mm=1.5)
    assert t["ok"] and t["converged"]
    fine = [c for c in calls if c["res_fine_mm"] == 0.3]
    assert fine and all(
        c["lambda_frac"] == pytest.approx(lambda0_mm(F0) / 1.5) for c in fine)
    assert t["polish"]["res_bg_mm"] == 1.5 and t["polish"]["res_fine_mm"] == 0.3


def test_mesh_bias_flags_a_coarse_cell_that_exceeds_the_tolerance(monkeypatch):
    """Without a polish, the result still says how far the verdict rig is
    expected to sit from the number that `converged` describes — and flags
    it when that is more than the tolerance the tune claims."""
    from kicad_mcp.openems.ifa_tune import MESH_BIAS_SLOPE_RANGE
    _fake_mesh_biased_antenna(monkeypatch, c_mm_hz=6.9e10, bias_pct=0.0)
    # A 1.5 mm cell on a ~24 mm resonator: the eval's case A.
    t = tune_ifa(f0_hz=F0, max_iter=6, tol_pct=0.3, height_mm=5.0,
                 trace_width_mm=1.5)
    assert t["ok"] and t["converged"] and "polish" not in t
    mb = t["mesh_bias"]
    assert mb["polished"] is False and mb["res_fine_mm"] == 1.5
    length = t["best"]["dims"]["arm_mm"] + 5.0
    assert mb["length_mm"] == pytest.approx(length, abs=1e-3)
    lo, hi = (k * (1.5 - 0.3) / length * 100.0 for k in MESH_BIAS_SLOPE_RANGE)
    assert mb["expected_shift_pct"] == pytest.approx([lo, hi], abs=1e-3)
    assert hi > 0.3 and mb["exceeds_tol"] is True
    assert "converged" in mb["note"] and "SR-2189" not in mb["note"]
    f = t["best"]["resonance"]["f_res_hz"]
    assert mb["f_res_verdict_mesh_band_hz"] == pytest.approx(
        [f * (1 + lo / 100), f * (1 + hi / 100)], rel=1e-6)


def test_mesh_bias_is_quiet_on_a_cell_the_tolerance_absorbs(monkeypatch):
    """Sub-GHz: a 0.6 mm cell on an 80 mm resonator hides ~0.2 % — within a
    1 % tolerance, so no flag; the block still says which cell it was."""
    _fake_mesh_biased_antenna(monkeypatch, c_mm_hz=6.9e10, bias_pct=0.0)
    t = tune_ifa(f0_hz=868e6, max_iter=6, tol_pct=1.0, height_mm=5.0,
                 trace_width_mm=0.6)
    mb = t["mesh_bias"]
    assert mb["exceeds_tol"] is False and mb["res_fine_mm"] == 0.6
    assert 0.0 < mb["expected_shift_pct"][0] < mb["expected_shift_pct"][1] < 1.0


def test_mesh_bias_treats_the_verdict_cell_as_unbiased(monkeypatch):
    _fake_mesh_biased_antenna(monkeypatch, c_mm_hz=6.9e10, bias_pct=0.0)
    t = tune_ifa(f0_hz=F0, max_iter=6, tol_pct=0.3, height_mm=5.0,
                 trace_width_mm=0.3, res_fine_mm=0.3)
    mb = t["mesh_bias"]
    assert mb["expected_shift_pct"] == [0.0, 0.0] and mb["exceeds_tol"] is False


def test_polish_error_keeps_the_coarse_result_and_says_so(monkeypatch):
    """A fine-rig solver failure must not destroy the coarse tune — the
    coarse best stands, and ``polish`` carries the error for the caller."""
    _fake_mesh_biased_antenna(monkeypatch, c_mm_hz=6.9e10, bias_pct=2.0,
                              fine_fails=True)
    t = tune_ifa(f0_hz=F0, max_iter=6, tol_pct=1.0, height_mm=5.0,
                 polish_res_bg_mm=3.0)
    assert t["ok"]
    assert t["polish"]["ok"] is False
    assert "refused" in t["polish"]["error"]
    assert t["best"] is not None
    assert abs(t["best"]["resonance"]["detuning_pct"]) <= 1.0, \
        "the coarse best must survive a failed polish"


# --- issue SR-1094: the tap step is bounded to its reachable segment ---------
#
# On the 868 MHz n_limbs=8 amplitude=4 fold, a feed_frac 0.25 → 0.40 request
# snapped the tap from the 20 mm arc segment to the 43 mm one — a different
# antenna (+40.8 % f_res, 13 → 111 Ω) — and the tap-law guard stopped the
# search unmatched. The step must walk its own segment first and cross a limb
# boundary only as a deliberate, ungraded fresh anchor.

_FOLD_1094 = {"n_limbs": 8, "amplitude_mm": 4.0}
_ARM_1094 = 94.254   # the issue's measured case; pitch 7.78, tap seg ~[19.7, 27.5]


def _step_wanting(ff_next, *, feed_frac=0.25, r_ref=97.6):
    """A _tap_step-shaped dict that wants ``ff_next``."""
    return {"next_feed_frac": ff_next, "r_ref_ohm": r_ref,
            "r_ceiling_ohm": 90.0, "saturated": False, "clamped": False,
            "step_capped": False, "r_predicted_ohm": 50.0, "detail": "want"}


def test_limb_bound_clamps_the_want_to_the_current_segment():
    """The issue's exact jump: tap built at 20.16 mm of arc, the law wants
    feed_frac 0.40 (37.7 mm) — outside the [19.67, 27.46] mm segment. The
    bounded step lands on the segment EDGE and re-predicts R there, so the
    in-flight guard grades the move taken."""
    step = _limb_bound_tap_step(
        _step_wanting(0.40), feed_frac=0.25, arm_mm=_ARM_1094, height_mm=5.0,
        tap_arc_mm=20.16, meander=_FOLD_1094, trace_width_mm=0.6)
    assert step["limb_bounded"] is True
    assert "segment_cross" not in step
    a_lo, a_hi = step["segment_arc_mm"]
    assert a_lo <= 20.16 <= a_hi
    assert step["next_feed_frac"] == pytest.approx(a_hi / _ARM_1094, abs=1e-4)
    # prediction re-evaluated at the clamped arc, NOT at the wanted one
    total = _ARM_1094 + 5.0
    r_at_edge = 97.6 * math.sin(0.5 * math.pi * a_hi / total) ** 2
    assert step["r_predicted_ohm"] == pytest.approx(r_at_edge, abs=0.1)


def test_limb_bound_crosses_a_boundary_only_as_a_fresh_anchor():
    """At the segment edge with the want still beyond it, the step crosses to
    the NEAR edge of the adjacent reachable segment — the 43.24 mm limb foot
    the issue measured — with the sin² prediction dropped, so the tap-law
    guard cannot condemn a prediction the law never made."""
    fold = meander_arm_mm(_ARM_1094, 0.6, **_FOLD_1094)
    edge = fold["snap_tap"](27.46)["arc_mm"]        # the segment's outer edge
    step = _limb_bound_tap_step(
        _step_wanting(0.53), feed_frac=edge / _ARM_1094, arm_mm=_ARM_1094,
        height_mm=5.0, tap_arc_mm=edge, meander=_FOLD_1094,
        trace_width_mm=0.6)
    assert step.get("segment_cross") is True
    assert step["r_predicted_ohm"] is None
    assert step["next_feed_frac"] * _ARM_1094 == pytest.approx(43.24, abs=0.05)


def test_limb_bound_refuses_past_the_last_segment():
    """Defensive: the reachable set runs to the arm's end, so this branch
    needs an out-of-range want (ff > 1) — but if it ever fires, the step must
    refuse with the segments named, not invent a tap."""
    fold = meander_arm_mm(_ARM_1094, 0.6, **_FOLD_1094)
    last_edge = fold["snap_tap"](_ARM_1094)["arc_mm"]   # outer end of reach
    step = _limb_bound_tap_step(
        _step_wanting(1.2), feed_frac=last_edge / _ARM_1094,
        arm_mm=_ARM_1094, height_mm=5.0, tap_arc_mm=last_edge,
        meander=_FOLD_1094, trace_width_mm=0.6)
    assert step["next_feed_frac"] is None
    assert "no segment lies beyond" in step["detail"]


def test_limb_bound_crosses_inward_too():
    """The cross works toward the short as well: from the inner edge of the
    [19.67, 27.46] mm run, an inward want lands on the first limb's foot at
    3.89 mm — the adjacent reachable tap below — as a fresh anchor."""
    step = _limb_bound_tap_step(
        _step_wanting(0.05), feed_frac=19.673 / _ARM_1094,
        arm_mm=_ARM_1094, height_mm=5.0, tap_arc_mm=19.673,
        meander=_FOLD_1094, trace_width_mm=0.6)
    assert step.get("segment_cross") is True
    assert step["next_feed_frac"] * _ARM_1094 == pytest.approx(3.891,
                                                               abs=0.01)
    assert step["r_predicted_ohm"] is None


def test_limb_bound_passes_straight_arms_and_refusals_through():
    s0 = _step_wanting(0.40)
    assert _limb_bound_tap_step(
        s0, feed_frac=0.25, arm_mm=60.0, height_mm=5.0, tap_arc_mm=None,
        meander=None, trace_width_mm=0.6) is s0
    s1 = {**s0, "next_feed_frac": None}
    assert _limb_bound_tap_step(
        s1, feed_frac=0.25, arm_mm=_ARM_1094, height_mm=5.0, tap_arc_mm=20.0,
        meander=_FOLD_1094, trace_width_mm=0.6) is s1


def _fake_folded_antenna(monkeypatch, *, r_ref_ohm, c_mm_hz, height_mm=5.0):
    """Fold-aware stand-in: the tap request is SNAPPED exactly as the real
    layout snaps it, and R follows the global sin² law of the BUILT arc —
    law-consistent within and across segments, so what the test observes is
    the search's trajectory, not a contrived physics."""
    calls = []

    def fake(*, f0_hz, arm_mm=None, feed_frac=0.25, feed_arc_mm=None,
             sim_dir=None, meander=None, **kw):
        arm = float(arm_mm) if arm_mm is not None else 60.0
        fold = meander_arm_mm(arm, 0.6, n_limbs=int(meander["n_limbs"]),
                              amplitude_mm=float(meander["amplitude_mm"]))
        req = float(feed_arc_mm) if feed_arc_mm is not None \
            else feed_frac * arm
        snap = fold["snap_tap"](req)
        ell = snap["arc_mm"]
        total = arm + height_mm
        f_res = c_mm_hz / total
        r = r_ref_ohm * math.sin(0.5 * math.pi * ell / total) ** 2
        z = complex(r, 2.0 * r_ref_ohm * (f0_hz - f_res) / f_res * 8.0)
        s11 = abs((z - 50.0) / (z + 50.0))
        s11_db = round(20.0 * math.log10(max(s11, 1e-12)), 2)
        calls.append({"arm_mm": arm, "feed_frac": feed_frac,
                      "requested_arc_mm": req, "built_arc_mm": ell})
        return {
            "ok": True,
            "dims": {"arm_mm": round(arm, 4), "height_mm": height_mm,
                     "feed_offset_mm": round(ell, 4)},
            "layout": {"feed_arc_mm": ell},
            "resonance": {
                "f_res_hz": f_res, "f_res_from": "s11_minimum",
                "detuning_pct": round(100.0 * (f_res - f0_hz) / f0_hz, 2),
                "s11_at_f0_db": s11_db, "s11_min_db": s11_db,
                "r_at_res_ohm": round(r, 3), "bw_10db_hz": 3.0e7,
            },
        }

    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", fake)
    no_edge_limit(monkeypatch)   # #116: no copper laid out
    return calls


def test_two_d_search_walks_the_fold_segment_by_segment(monkeypatch):
    """End to end on the issue's fold: the search matches WITHOUT ever
    letting a law step teleport the tap across a limb — every move either
    stays on the previous tap's segment or lands exactly on the adjacent
    segment's near edge as a recorded cross."""
    _fake_folded_antenna(monkeypatch, r_ref_ohm=97.6, c_mm_hz=8.615e10)
    t = tune_ifa(f0_hz=868e6, max_iter=12, tol_pct=1.5, tune_tap=True,
                 match_target_db=-10.0, arm_iter_per_tap=3,
                 meander=_FOLD_1094, height_mm=5.0, arm_mm=_ARM_1094)
    assert t["ok"], t.get("error")
    assert t["converged"] is True, (t["stop_reason"], t["history"])
    assert t["solves"] <= 12
    # The trajectory: a bounded walk plus deliberate crosses, never a jump.
    kinds = [("cross" if st.get("segment_cross") else
              "bounded" if st.get("limb_bounded") else "in-segment")
             for st in t["tap_steps"]]
    assert "cross" in kinds, (kinds, t["tap_steps"])
    fold = meander_arm_mm(_ARM_1094, 0.6, **_FOLD_1094)
    for st in t["tap_steps"]:
        if st.get("segment_cross") or st["next_feed_frac"] is None:
            continue
        # a non-cross step's landing arc must share the segment of the arc
        # it stepped from (both snap to the same reachable interval)
        req = st["next_feed_frac"] * st["arm_mm"]
        assert abs(fold["snap_tap"](req)["moved_mm"]) < 1e-6, st
    assert t["best"]["resonance"]["s11_at_f0_db"] <= -10.0


def test_a_within_segment_law_break_probes_the_next_segment(monkeypatch):
    """The n8/a4 acceptance shape: R falls 13 → 4 Ω across the anchor's own
    segment (a >3× law miss — the guard fires), while the segment beyond
    holds a matchable 50 Ω. The search must escalate to a fresh-anchor cross
    and match there, not stop with most of its budget unspent."""
    calls = []

    def fake(*, f0_hz, arm_mm=None, feed_frac=0.25, feed_arc_mm=None,
             sim_dir=None, meander=None, **kw):
        arm = float(arm_mm) if arm_mm is not None else _ARM_1094
        fold = meander_arm_mm(arm, 0.6, n_limbs=int(meander["n_limbs"]),
                              amplitude_mm=float(meander["amplitude_mm"]))
        req = float(feed_arc_mm) if feed_arc_mm is not None \
            else feed_frac * arm
        ell = fold["snap_tap"](req)["arc_mm"]
        r = 13.0 if ell < 24.0 else (4.0 if ell < 40.0 else 50.0)
        s11_db = -30.0 if abs(r - 50.0) < 5.0 else -2.0
        calls.append({"built_arc_mm": ell, "r": r})
        return {
            "ok": True,
            "dims": {"arm_mm": round(arm, 4), "height_mm": 5.0,
                     "feed_offset_mm": round(ell, 4)},
            "layout": {"feed_arc_mm": ell},
            "resonance": {
                "f_res_hz": f0_hz, "f_res_from": "s11_minimum",
                "detuning_pct": 0.0, "s11_at_f0_db": s11_db,
                "s11_min_db": s11_db, "r_at_res_ohm": r,
                "bw_10db_hz": 3.0e7,
            },
        }

    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", fake)
    no_edge_limit(monkeypatch)   # #116: no copper laid out
    t = tune_ifa(f0_hz=868e6, max_iter=12, tol_pct=1.5, tune_tap=True,
                 match_target_db=-10.0, arm_iter_per_tap=3,
                 meander=_FOLD_1094, height_mm=5.0, arm_mm=_ARM_1094)
    assert t["ok"], t.get("error")
    assert t["converged"] is True, (t["stop_reason"], t["tap_steps"])
    crosses = [st for st in t["tap_steps"] if st.get("segment_cross")]
    assert crosses, t["tap_steps"]
    assert any(st.get("after_law_break") for st in crosses), \
        "the cross must record the law break that forced it"
    # It matched on the far segment — the 43.24 mm limb foot or beyond.
    assert calls[-1]["built_arc_mm"] >= 43.0
    assert t["best"]["resonance"]["s11_at_f0_db"] <= -10.0
    assert t["solves"] <= 12


# --- issue SR-1157: the loops refuse to fit laws on an untrusted spectrum ----

@pytest.mark.parametrize("verdict", ["under_integrated", "rising"])
def test_arm_loop_refuses_to_fit_on_a_condemned_spectrum(monkeypatch, verdict):
    """SR-1094's acceptance measured an under_integrated solve feeding both
    laws; SR-1095 measured truncation FLATTERING S-params. A condemned engine
    verdict is a rig failure, refused exactly like a passivity violation —
    not evidence to step on."""
    def fake(*, f0_hz, arm_mm=None, feed_frac=0.25, sim_dir=None, **kw):
        arm = float(arm_mm) if arm_mm is not None else 60.0
        return {
            "ok": True,
            "dims": {"arm_mm": round(arm, 4), "height_mm": 5.0},
            # #284: the gate's rule — a rising tail is condemned at the
            # 18 dB line, not on the word "rising"
            "engine_health": {"parsed": True, "verdict": verdict,
                              "healthy": (False if verdict == "under_integrated"
                                          else None),
                              "tail_slope_db": 25.0},
            "resonance": {
                "f_res_hz": f0_hz * 1.05, "f_res_from": "s11_minimum",
                "detuning_pct": 5.0, "s11_at_f0_db": -3.0,
                "s11_min_db": -9.0, "r_at_res_ohm": 20.0,
                "bw_10db_hz": 0.0,
            },
        }

    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", fake)
    no_edge_limit(monkeypatch)   # #116: no copper laid out
    t = tune_ifa(f0_hz=F0, max_iter=6, tol_pct=1.0, height_mm=5.0)
    assert t["ok"] is False
    assert verdict in t["error"] and "SR-1157" not in t["error"]
    assert len(t["history"]) == 1, "it must stop after the first bad solve"
