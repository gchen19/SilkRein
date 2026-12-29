"""The dual-band inverted-F (#924): copper, tuner and tool, on made-up sweeps.

The real solves are in design/dual_band_antenna_924.md; the marked test at the end
solves one shape."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from silkrein.em.openems import antenna_estimate as est
from silkrein.em.openems import dual_band_tool as tool
from silkrein.em.openems import dual_band_tune as tune
from silkrein.em.openems.dual_band_board import Board, Shape, layout_of, write_board
from silkrein.em.openems.emerge_worker import _far, _halved, _points

BOARD = Board(width_mm=30, ground_mm=42, depth_mm=8, h_mm=1.0, eps_r=4.5, loss_tangent=0.02)
LOW, HIGH = tune.Band(2.4e9, 2.4835e9, -10.0), tune.Band(5.15e9, 5.85e9, -6.0)
BANDS = [LOW, HIGH]
SHAPE = Shape(arm=20.8, height=6.5, tap=4.0, width=1.0, side_length=5.0, side_height=3.0,
              side_gap=0.7, side_width=1.6)
BRIEF = {"board_mm": [30, 50], "substrate": {"base": "fr4", "thickness_mm": 1.0}}


# --- the copper ---------------------------------------------------------------------

def test_side_arm_is_where_its_numbers_put_it():
    lay = layout_of(SHAPE, BOARD, LOW.mid_hz)["layout"]
    side, tap = lay["side_arm"], lay["feed_tap"]
    assert side["foot"][0] - tap[2] == pytest.approx(0.7)
    assert side["foot"][2] - side["foot"][0] == pytest.approx(1.6)
    assert (side["strip"][1] + side["strip"][3]) / 2 - 42 == pytest.approx(3.0)
    assert side["strip"][2] - (side["foot"][0] + side["foot"][2]) / 2 == pytest.approx(5.0)
    assert lay["board_w_mm"] == 50 and lay["board_l_mm"] == 30


@pytest.mark.parametrize(("by", "said"), [
    ({"side_gap": -0.6}, "feed line"),
    ({"side_height": 2.6}, "under the long arm"),
    ({"side_height": -1.5}, "root pad"),
    ({"side_length": 20}, "past the copper limit"),
    ({"side_length": -4.5}, "does not leave"),
    ({"side_width": -1.6}, "positive"), ({"side_width": -0.5}, "two ground vias"),
    ({"side_length": float("nan")}, "positive"),
    ({"arm": 12}, "counterpoise edge"),
    ({"height": 2}, "depth"),
])
def test_a_side_arm_that_does_not_fit_is_refused(by, said):
    with pytest.raises(ValueError, match=said):
        layout_of(SHAPE.moved(**by), BOARD, LOW.mid_hz)


def test_emitted_board_has_the_side_arm_as_copper_on_ground(tmp_path):
    made = write_board(SHAPE, BOARD, LOW.mid_hz, tmp_path / "a.kicad_pcb")
    text = (tmp_path / "a.kicad_pcb").read_text()
    assert '(net_tie_pad_groups "1,2,3")' in text
    assert '(pad "3" smd rect' in text and '(net 2 "GND")' in text
    assert text.count("(via ") == 3                       # the short's and two at the foot
    model = est.board_model(tmp_path / "a.kicad_pcb", made["port"], f0_hz=LOW.mid_hz)
    assert len(model["vias"]) == 3
    assert not model["omitted"].get("items")
    side = layout_of(SHAPE, BOARD, LOW.mid_hz)["layout"]["side_arm"]
    top = max(model["layers"], key=lambda ly: ly["z_mm"])
    boxes = [(min(xs), min(ys), max(xs), max(ys)) for q in top["base"] + top["top"]
             for xs, ys in [zip(*q["outer"], strict=True)]]

    def copper(x, y):
        return any(a <= x <= c and b <= y <= d for a, b, c, d in boxes)
    _, y0, x1, y1 = side["strip"]
    assert copper(x1 - 0.1, (y0 + y1) / 2) and not copper(x1 + 0.1, (y0 + y1) / 2)
    foot = side["foot"]
    assert all(copper((foot[0] + foot[2]) / 2, y) for y in np.arange(foot[1], foot[3], 0.2))


def test_a_wide_feed_line_keeps_off_the_shorts_ground_pad(tmp_path):
    """On 2 mm of PTFE the 50 ohm line is 6 mm wide and lay on the ground pad: a short."""
    board = Board(width_mm=30, ground_mm=40, depth_mm=10, h_mm=2.0, eps_r=2.2,
                  loss_tangent=0.001)
    shape = tune.start_shape(board, [tune.Band(2.7e9, 2.8e9, -10), tune.Band(6e9, 6.4e9, -6)])
    lay = layout_of(shape, board, 2.75e9)["layout"]
    assert lay["feed_ms"][0] - lay["short_via"][2] >= 0.2
    with pytest.raises(ValueError, match="ground pad"):
        layout_of(shape.moved(tap=-0.5), board, 2.75e9)


@pytest.mark.parametrize(("ground", "line"), [(30, 15), (42, 21), (190, 21)])
def test_the_feed_line_does_not_grow_with_the_board(ground, line):
    board = Board(width_mm=35, ground_mm=ground, depth_mm=8, h_mm=1.0, eps_r=4.5,
                  loss_tangent=0.02)
    lay = layout_of(SHAPE, board, LOW.mid_hz)["layout"]
    assert lay["port_at"][1] == lay["feed_ms"][1] == ground - line


def test_the_foot_has_two_vias_at_any_width(tmp_path):
    """A third via at 2.2 mm moved the 5 GHz resonance 110 MHz between 2.19 and 2.23."""
    for w in (-0.2, 0.59, 0.64, 1.4):
        write_board(SHAPE.moved(side_width=w, side_gap=0.4), BOARD, LOW.mid_hz,
                    tmp_path / "a.kicad_pcb")
        assert (tmp_path / "a.kicad_pcb").read_text().count("(via ") == 3


def test_a_board_without_one_is_written_as_before(tmp_path):
    from silkrein.em.openems.ifa_geometry import emit_ifa_board
    r = layout_of(SHAPE, BOARD, LOW.mid_hz)
    del r["layout"]["side_arm"]
    emit_ifa_board(r, tmp_path / "a.kicad_pcb")
    text = (tmp_path / "a.kicad_pcb").read_text()
    assert '(net_tie_pad_groups "1,2")' in text and '(pad "3"' not in text
    assert "side" not in text and text.count("(via ") == 1


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
@pytest.mark.parametrize("by", [{}, {"side_width": -0.2}, {"side_width": 1.2, "side_gap": 0.8}])
def test_emitted_board_passes_drc(tmp_path, by):
    from silkrein.authoring.project_file import ensure_project_file
    write_board(SHAPE.moved(**by), BOARD, LOW.mid_hz, tmp_path / "a.kicad_pcb")
    ensure_project_file(str(tmp_path / "a.kicad_pcb"), fab_profile="jlcpcb_2layer")
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "-o", "drc.json",
                    "a.kicad_pcb"], cwd=tmp_path, check=True, capture_output=True)
    d = json.loads((tmp_path / "drc.json").read_text())
    kinds = {v["type"] for v in d["violations"]} - {"lib_footprint_issues"}
    assert not kinds and not d["unconnected_items"]


# --- the solver's sweep -------------------------------------------------------------

def test_the_solver_is_asked_for_both_bands(monkeypatch, tmp_path):
    seen = {}

    def child(_cmd, spec, *_a, **_k):
        seen.update(spec)
        return {"ok": False, "error": "stop here"}
    monkeypatch.setattr(est, "emerge_status", lambda: {"available": True})
    monkeypatch.setattr(est, "_run_child", child)
    r = tool.solve_shape(SHAPE, BOARD, BANDS, tmp_path / "a.kicad_pcb")
    assert r == {"ok": False, "error": "stop here"}
    sweep = seen["sweep"]
    at = _points(np, sweep)
    for b in BANDS:
        assert {b.lo_hz, b.mid_hz, b.hi_hz} <= set(at)
        assert at.min() < b.lo_hz and at.max() > b.hi_hz
    assert sweep["also_hz"] == [HIGH.mid_hz] and sweep["f0_hz"] in at
    assert _halved(np, np.array([1.0, 3.0, 4.0])).tolist() == [1, 2, 3, 3.5, 4]
    assert _far(sweep, lambda f: f) == {"farfield": LOW.mid_hz, "farfield_also": [HIGH.mid_hz]}
    assert _far({"f0_hz": 1}, lambda f: f) == {"farfield": 1}
    assert _points(np, {"f_min_hz": 1, "f_max_hz": 3, "n": 3}).tolist() == [1, 2, 3]
    # the fit is read between these: short of 5.85 GHz the last value would be repeated
    assert sweep["f_min_hz"] == at.min() and sweep["f_max_hz"] == at.max()


def test_a_sweep_that_no_fit_holds_is_solved_once_more_at_half_the_step(monkeypatch):
    from silkrein.em.openems import emerge_worker as w
    asked, fits = [], iter([(None, "missed"), ("s11", None)])
    monkeypatch.setattr(w, "_fitted", lambda *_a: next(fits))
    mw = SimpleNamespace(run_sweep=lambda nthreads: nthreads, set_frequency=asked.append)
    at, data, s, why = w._swept(np, mw, np.array([1.0, 3.0]), None, 4)
    assert (at.tolist(), data, s, why) == ([1, 2, 3], 4, "s11", None) and asked == [[1, 2, 3]]


def test_a_solve_comes_back_as_s11_and_the_efficiency_of_each_band(monkeypatch, tmp_path):
    s = np.array([0.1 + 0.2j, -0.3j, 0.5 + 0j])
    far = [{"radiation_efficiency": e, "total_efficiency": e / 2} for e in (0.9, 0.7)]
    monkeypatch.setattr(est, "emerge_status", lambda: {"available": True})
    monkeypatch.setattr(est, "_run_child", lambda *_a, **_k: {
        "ok": True, "freq_hz": [2.4e9, 3e9, 5.5e9], "s11_re": s.real.tolist(),
        "s11_im": s.imag.tolist(), "farfield": far[0], "farfield_also": [far[1]],
        "tets": 1, "points": 12, "rss_gb": 1.0, "engine": "EMerge"})
    coated = tool.solve_shape(SHAPE, Board(**{**BOARD.__dict__, "solder_mask": {
        "thickness_mm": 0.02, "epsilon_r": 3.5}}), BANDS, tmp_path / "b.kicad_pcb")
    assert any("solder mask is not in the EMerge" in w for w in coated["warnings"])
    r = tool.solve_shape(SHAPE, BOARD, BANDS, tmp_path / "a.kicad_pcb")
    assert np.allclose(r["s11"], s) and r["freq_hz"].tolist() == [2.4e9, 3e9, 5.5e9]
    assert r["efficiency"] == far


# --- the tuner ----------------------------------------------------------------------

F = np.linspace(2.2e9, 6.3e9, 801)


def antenna(shape: Shape, *, low=0.0, high=0.0, q=1.0) -> dict:
    """A made-up antenna that obeys the real one's rules of thumb: the long arm sets the low
    resonance, the side-arm's length the high one, its gap and width how deep and wide."""
    f1 = 2.442e9 * 27.3 / (shape.arm + shape.height) * (1 + 0.04 * (shape.tap - 3)) + low
    f2 = (5.5e9 - 0.45e9 * (shape.side_length - 4.6) - 0.25e9 * (shape.side_gap - 1.1)
          - 0.6e9 * (shape.side_height - 3.0) + high)
    k1 = 1.0 + 0.25 * (shape.tap - 3.0)
    k2 = q * (0.75 + 0.25 * (shape.side_gap - 0.7) + 0.1 * (shape.side_width - 1.6))

    def notch(f0, k, width):
        x = 2j * (F - f0) / width
        return (1 - k + x) / (1 + k + x)
    return {"ok": True, "freq_hz": F, "engine": "made up", "s11":
            notch(f1, k1, 0.3e9) * notch(f2, max(k2, 0.05), 0.72e9), "efficiency": [
                {"radiation_efficiency": 0.9, "total_efficiency": 0.85}] * 2}


def test_the_fit_follows_a_resonance():
    r = antenna(SHAPE)
    for b in BANDS:
        x = tune._x(np.linspace(b.lo_hz, b.hi_hz, 50), b)
        got = tune.eval_band(tune.fit_band(F, r["s11"], b), x)
        s = r["s11"]
        f = np.linspace(b.lo_hz, b.hi_hz, 50)
        true = np.interp(f, F, s.real) + 1j * np.interp(f, F, s.imag)
        assert np.abs(got - true).max() < 0.03


def test_read_band_finds_the_worst_point_and_moves_with_the_antenna():
    s = np.where(F < 2.45e9, 0.1, 0.5).astype(complex)
    got = tune.read_band(F, s, LOW)
    assert got["worst_db"] == pytest.approx(-6.02, abs=0.01) and not got["met"]
    assert got["worst_at_hz"] > 2.45e9 and 0.5 < got["covered_frac"] < 0.7
    assert tune.read_band(F, s, LOW, shift=0.02)["met"]          # the step is at 2.499 now
    assert tune.read_band(F, s, LOW, shift=-0.03)["covered_frac"] == 0


@pytest.mark.parametrize("knobs", [{}, {"low": 0.2e9, "high": -0.5e9},
                                   {"low": -0.15e9, "high": 0.4e9, "q": 0.95}])
def test_the_tuner_brings_both_bands_under_their_bars(knobs):
    out = tune.tune_dual_band(BOARD, BANDS, lambda s: antenna(s, **knobs), max_solves=14)
    assert out["stop_reason"] == "goal reached", [r["over_goal_db"] for r in out["history"]]
    low, high = out["best"]["bands"]
    assert low["met"] and high["met"]
    assert abs(low["dip_hz"] / LOW.mid_hz - 1) <= tune.DIP_OFF
    assert out["best"] in out["history"] and len(out["history"]) <= 14


def test_the_goal_is_more_than_the_bars():
    """Met on the skirt, 7 % off, is met and still not where the tuner stops."""
    def over(s):
        return tune.over_goal(F, s, tune._goal(LOW, 0.5))
    assert over(np.full(F.size, 0.3 + 0j)) == pytest.approx(0.04, abs=0.01)    # -10.46 dB
    assert over(np.where(F < 2.38e9, 0.4, 0.1)) == pytest.approx(
        2.09, abs=0.05)                                            # outside, within a shift
    assert over(np.where(F < 2.30e9, 0.9, 0.1)) < -9


def test_a_resonance_is_wanted_where_the_gate_would_pass_it():
    """The gate allows 5 % off its band's middle, or anywhere in the second band."""
    wide = tune.Band(2.2e9, 2.8e9, -10.0)
    low, high = tune.dip_rooms(BANDS)
    assert tune.dip_penalty(0.04, low) == pytest.approx(1.0)
    assert tune.dip_penalty(-0.045, high) < 0 < tune.dip_penalty(-0.06, high)
    assert tune.dip_rooms([wide, HIGH])[0] == tune.DIP_OFF == low  # the gate's main band


def sweep(low_db=-20.0, high_db=-20.0, dips=(2.44e9, 5.5e9)):
    """Flat |S11| in each half, with a dip where it is asked for."""
    s = np.where(F < 3.6e9, 10 ** (low_db / 20), 10 ** (high_db / 20)).astype(complex)
    for f in dips:
        s[np.argmin(np.abs(F - f))] = 0.01
    return {**antenna(SHAPE), "s11": s}


def test_a_band_met_on_its_skirt_is_not_the_goal():
    out = tune.tune_dual_band(BOARD, BANDS, lambda _s: sweep(dips=(2.61e9, 5.5e9)),
                              max_solves=1)
    assert out["best"]["met"] and out["best"]["over_goal_db"] == pytest.approx(3.9, abs=0.3)
    assert out["stop_reason"] == "max_solves"


@pytest.mark.parametrize("n", [1, 2, 3, 5])
def test_the_budget_holds_while_it_centres_and_learns(n):
    out = tune.tune_dual_band(BOARD, BANDS, lambda s: antenna(s, low=0.2e9, high=-0.5e9),
                              max_solves=n)
    assert len(out["history"]) == n


def test_the_best_is_kept_when_later_shapes_are_worse():
    levels = iter([-7.0, -5.8, -5.0, -4.9, -4.8, -4.7, -4.6, -4.5, -4.4, -4.3, -4.2, -4.1])
    out = tune.tune_dual_band(BOARD, [LOW, tune.Band(5.15e9, 5.85e9, -6.9)],
                              lambda _s: sweep(high_db=next(levels)), max_solves=12)
    assert out["best"] is out["history"][0] and out["best"]["met"]
    assert out["stop_reason"] == "no further gain"
    assert [r["why"] for r in out["history"]][-3:] == ["plan"] * 3
    assert len(out["history"]) < 12


def test_met_bars_come_before_a_nearer_goal():
    rows = iter([sweep(high_db=-5.9), sweep(dips=(2.65e9, 5.5e9))])
    out = tune.tune_dual_band(BOARD, BANDS, lambda _s: next(rows), max_solves=2)
    a, b = out["history"]
    assert a["over_goal_db"] < b["over_goal_db"] and out["best"] is b


def test_both_bands_well_met_but_not_robust_still_learns():
    """Both bars met by over 2 dB with the shifted band failing once ended the search."""
    out = tune.tune_dual_band(BOARD, BANDS, lambda s: sweep(dips=(2.55e9, 5.5e9)) if (
        s == tune.start_shape(BOARD, BANDS)) else sweep(), max_solves=12)
    assert [r["why"] for r in out["history"]] == ["start", "arm"]
    assert out["history"][0]["met"] and out["stop_reason"] == "goal reached"


def test_a_solver_that_never_moves_gets_no_shape_twice():
    out = tune.tune_dual_band(BOARD, BANDS, lambda _s: sweep(high_db=-5.0), max_solves=12)
    shapes = [r["shape"] for r in out["history"]]
    assert out["stop_reason"] == "no further gain" and len(set(shapes)) == len(shapes) < 12


@pytest.mark.parametrize("kw", [{"high_db": -5.0}, {"dips": (2.61e9, 5.5e9)}])
def test_a_step_of_nothing_forecasts_what_was_solved(kw):
    t = tune._Tuner(BOARD, BANDS, lambda _s: sweep(**kw), 0.5)
    row = t.solve(tune.start_shape(BOARD, BANDS), "start")
    v = t.points[0][1]
    got = t._forecast(0, v, np.zeros((1, v.size)))(np.zeros((1, 1)))
    assert row["over_goal_db"] > 0 and got[0] == pytest.approx(row["over_goal_db"], abs=1e-6)


def test_a_long_arm_at_the_edge_still_leaves_steps_that_fit():
    board = Board(width_mm=22, ground_mm=42, depth_mm=8, h_mm=1.0, eps_r=4.5,
                  loss_tangent=0.02)
    out = tune.tune_dual_band(board, BANDS, lambda s: antenna(s, low=0.13e9, high=0.6e9))
    assert {"side_length", "side_gap", "plan"} <= {r["why"] for r in out["history"]}


def test_a_length_that_fitted_no_step_is_not_planned_with():
    """It has no slope, so a planned step would move it as if it did nothing."""
    t = tune._Tuner(BOARD, BANDS, antenna, 0.5)
    t.solve(tune.start_shape(BOARD, BANDS), "start")
    fits, width = t.fits, t.points[0][0].side_width
    t.fits = lambda s: "no room" if abs(abs(s.side_width - width) - 0.4) < 1e-9 else fits(s)
    assert t.probe("side_width") is None and t.plan(1.0) is None
    for key in ("arm", "side_length"):
        t.solve(t.probe(key), key)
    shape, over = t.plan(1.0)
    assert shape.side_width == width and over < t.nearest["over_goal_db"] - 1


def test_an_arm_just_too_long_for_the_board_is_cut_to_fit():
    board = Board(width_mm=19.5, ground_mm=42, depth_mm=8, h_mm=1.0, eps_r=4.5,
                  loss_tangent=0.02)
    shape = tune.start_shape(board, BANDS)
    layout_of(shape, board, LOW.mid_hz)
    assert shape.arm == pytest.approx(17.49)
    narrow = tune.start_shape(replace(board, width_mm=18), BANDS)
    assert narrow.arm == pytest.approx(tune._REF.arm, abs=0.01)     # left for the refusal


def test_a_solve_that_fails_later_keeps_what_was_solved():
    n = []

    def solve(s):
        n.append(s)
        return antenna(s, low=0.2e9) if len(n) < 5 else {"ok": False, "error": "no fit"}
    out = tune.tune_dual_band(BOARD, BANDS, solve)
    assert len(out["history"]) == 4 and out["stop_reason"] == "a solve failed: no fit"


def test_a_dense_laminate_still_leaves_a_side_arm():
    board = Board(width_mm=30, ground_mm=42, depth_mm=8, h_mm=1.0, eps_r=10, loss_tangent=0.002)
    bands = [tune.Band(2.9e9, 3.0e9, -10), tune.Band(6.0e9, 6.6e9, -6)]
    layout_of(tune.start_shape(board, bands), board, bands[0].mid_hz)


def test_a_slower_laminate_starts_shorter():
    def arm(eps):
        return tune.start_shape(Board(30, 42, 8, 1.0, eps, 0.02), BANDS).arm
    assert arm(3.0) > arm(4.5) > arm(6.0)


def test_an_out_of_reach_bar_gives_the_best_solved_and_says_so():
    hard = [LOW, tune.Band(5.15e9, 5.85e9, -25.0)]
    out = tune.tune_dual_band(BOARD, hard, antenna, max_solves=9)
    assert out["stop_reason"] in ("max_solves", "no further gain")
    assert out["best"]["over_goal_db"] == min(r["over_goal_db"] for r in out["history"]) > 0


def test_a_failed_solve_stops_the_search():
    with pytest.raises(RuntimeError, match="out of memory"):
        tune.tune_dual_band(BOARD, BANDS, lambda _s: {"ok": False, "error": "out of memory"})


def test_a_board_too_narrow_is_refused_before_a_solve():
    narrow = Board(width_mm=18, ground_mm=42, depth_mm=8, h_mm=1.0, eps_r=4.5,
                   loss_tangent=0.02)
    with pytest.raises(ValueError, match="counterpoise edge"):
        tune.tune_dual_band(narrow, BANDS, lambda _s: pytest.fail("solved"))


@pytest.mark.parametrize("size", [(30, 42, 8, 1.0), (40, 60, 10, 1.53), (60, 34, 7, 0.8),
                                  (28, 40, 9, 1.0), (30, 42, 6, 1.0), (35, 42, 14, 1.6)])
def test_the_start_shape_fits_the_board(size):
    w, g, d, h = size
    board = Board(width_mm=w, ground_mm=g, depth_mm=d, h_mm=h, eps_r=4.5, loss_tangent=0.02)
    layout_of(tune.start_shape(board, BANDS), board, LOW.mid_hz)


# --- the tool -----------------------------------------------------------------------

@pytest.fixture
def made_up(monkeypatch):
    monkeypatch.setattr(est, "emerge_status", lambda: {"available": True, "why": None})
    monkeypatch.setattr(tool, "solve_shape", lambda s, *_a, **_k: antenna(s, low=0.1e9))


def test_the_tool_writes_the_tuned_board_and_how_to_check_it(made_up, tmp_path):
    pcb = tmp_path / "wifi.kicad_pcb"
    out = tool.synthesize_dual_band_antenna(str(pcb), **BRIEF)
    assert out["ok"] and out["met"] and not out["is_verdict"], out
    assert [b["bar_db"] for b in out["bands"]] == [-10, -6]
    assert set(out["if_shifted"]) == {"-2 %", "+2 %"}
    asked = {}
    eval(out["next"][0], {"openems_antenna_gate": lambda **kw: asked.update(kw)})
    assert asked == {"pcb_path": str(pcb), "antenna_ref": "AE1", "f0_hz": LOW.mid_hz,
                     "band_hz": [2.4e9, 2.4835e9], "s11_max_db": -10,
                     "also_bands": [{"band_hz": [5.15e9, 5.85e9], "s11_max_db": -6}]}
    from silkrein.em.openems.server import openems_antenna_gate
    rules = openems_antenna_gate(**asked, rules_only=True)
    assert rules.get("ok", True) and not rules.get("error"), rules
    side = json.loads((tmp_path / "wifi.antenna_result.json").read_text())
    assert side["pcb_sha256"] == hashlib.sha256(pcb.read_bytes()).hexdigest()
    best = min(out["history"], key=lambda r: r["over_goal_db"])
    assert all(out["shape"][k] == best[k] for k in out["shape"])
    again = tool.synthesize_dual_band_antenna(str(pcb), max_solves=0, **BRIEF)
    assert again["replaced"]["files"] and "NOT SOLVED" in again["notes"][0]
    assert not again["met"] and "bands" not in again


def test_a_miss_is_said_and_a_thin_margin_too(made_up, tmp_path):
    out = tool.synthesize_dual_band_antenna(str(tmp_path / "a.kicad_pcb"), high_max_db=-25,
                                            max_solves=2, **BRIEF)
    assert out["ok"] and not out["met"]
    assert any(n.startswith("NOT MET: 5.15-5.85 GHz") for n in out["notes"])
    worst = out["bands"][1]["worst_db"]
    out = tool.synthesize_dual_band_antenna(
        str(tmp_path / "a.kicad_pcb"), high_max_db=worst + 0.5, max_solves=2, **BRIEF)
    assert any("5.15-5.85 GHz" in n and "by only 0.5 dB" in n for n in out["notes"])


def test_the_shifted_figures_and_their_notes(made_up, monkeypatch, tmp_path):
    """A band whose lower neighbour is bad fails when the antenna shifts UP in frequency."""
    s = np.where((F > 2.30e9) & (F < 2.39e9), 0.5, 0.1).astype(complex)
    s[np.argmin(np.abs(F - 2.56e9))] = 0.01
    s[np.argmin(np.abs(F - 5.95e9))] = 0.01
    monkeypatch.setattr(tool, "solve_shape", lambda *_a, **_k: {**sweep(), "s11": s})
    out = tool.synthesize_dual_band_antenna(str(tmp_path / "a.kicad_pcb"), max_solves=1, **BRIEF)
    assert out["met"]
    assert out["if_shifted"]["+2 %"][0] == {"worst_db": pytest.approx(-6.02, abs=0.05),
                                            "met": False}
    assert out["if_shifted"]["-2 %"][0] == {"worst_db": -20.0, "met": True}
    notes = " | ".join(out["notes"])
    assert "+2 % in frequency and 2.4-2.4835 GHz reads" in notes and "-2 % in" not in notes
    assert "the lower resonance is +4.8 % off its band's middle: the gate may refuse" in notes
    assert "the upper resonance is +8.2 % off" in notes


def test_a_late_failure_still_gives_a_board(made_up, monkeypatch, tmp_path):
    n = []

    def solve(s, *_a, **_k):
        n.append(s)
        return antenna(s, low=0.2e9) if len(n) < 4 else {"ok": False, "error": "no fit"}
    monkeypatch.setattr(tool, "solve_shape", solve)
    out = tool.synthesize_dual_band_antenna(str(tmp_path / "a.kicad_pcb"), **BRIEF)
    assert out["ok"] and out["notes"][0].startswith("a solve failed: no fit")
    assert (tmp_path / "a.kicad_pcb").is_file()


@pytest.mark.parametrize(("kw", "said"), [
    ({"high_band_hz": [2.45e9, 8e9]}, "overlap"), ({"high_band_hz": [-1e9, 12e9]}, "high_band_hz"),
    ({"high_band_hz": [4.5e9, 7.6e9]}, "too far apart"),
    ({"board_mm": [30]}, "board_mm"), ({"board_mm": [30, 20]}, "board_mm"),
    ({"antenna_depth_mm": 4}, "antenna_depth_mm"), ({"antenna_depth_mm": True}, "antenna_depth"),
    ({"low_band_hz": [2.4835e9, 2.4e9]}, "low_band_hz"),
    ({"low_band_hz": [0.8e9, 0.9e9]}, "low_band_hz"),
    ({"high_band_hz": [7.0e9, 8.0e9]}, "high_band_hz"), ({"high_band_hz": 5.5e9}, "high_band"),
    ({"high_max_db": 0}, "high_max_db"), ({"max_solves": 2.5}, "max_solves"),
    ({"out_pcb": "a.txt"}, "out_pcb"), ({"substrate": "flex"}, "rigid"),
    ({"substrate": {"base": "fr4", "copper_mm": 0.07}}, "copper"),
    ({"board_mm": [18, 50]}, "board_mm[0] is"),
])
def test_bad_requests_are_refused_and_nothing_is_written(made_up, tmp_path, kw, said):
    out = tool.synthesize_dual_band_antenna(
        **{"out_pcb": str(tmp_path / "a.kicad_pcb"), **BRIEF, **kw})
    assert not out["ok"] and said in out["error"]
    assert not list(tmp_path.iterdir())


def test_without_the_solver_it_says_what_to_install(monkeypatch, tmp_path):
    monkeypatch.setattr(est, "emerge_status", lambda: {"available": False, "why": "no EMerge"})
    out = tool.synthesize_dual_band_antenna(str(tmp_path / "a.kicad_pcb"), **BRIEF)
    assert not out["ok"] and "no EMerge; max_solves=0" in out["error"]


def test_the_server_registers_it_one_solve_at_a_time():
    from silkrein.server.tools import antenna
    fn = next(f for f in antenna._TOOLS if f.__name__ == "synthesize_dual_band_antenna")
    assert fn.one_solve_at_a_time and len(fn.__doc__) <= 2000


def test_the_board_says_what_it_is(made_up, tmp_path):
    pcb = tmp_path / "a.kicad_pcb"
    out = tool.synthesize_dual_band_antenna(str(pcb), max_solves=0, **BRIEF)
    assert "synthesize_dual_band_antenna: a shape drawn" in pcb.read_text()
    assert any("no solder mask is declared" in n for n in out["notes"])
    tool.synthesize_dual_band_antenna(str(pcb), max_solves=1, **BRIEF)
    assert "synthesize_dual_band_antenna: tuned on this stackup" in pcb.read_text()


@pytest.mark.parametrize("solves", [0, 2])
def test_a_board_too_narrow_is_refused_in_this_tools_words(made_up, tmp_path, solves):
    pcb = tmp_path / "a.kicad_pcb"
    pcb.write_text("(kicad_pcb mine)")
    out = tool.synthesize_dual_band_antenna(
        str(pcb), **{**BRIEF, "board_mm": [18, 50]}, max_solves=solves)
    assert not out["ok"] and "board_mm[0] is 18" in out["error"]
    assert [p.name for p in tmp_path.iterdir()] == ["a.kicad_pcb"]


def test_copper_kept_further_from_the_edge_lowers_the_arm(made_up, tmp_path):
    out = tool.synthesize_dual_band_antenna(
        str(tmp_path / "a.kicad_pcb"), [40, 60], max_solves=0,
        substrate={"base": "fr4", "thickness_mm": 1.0, "edge_mm": 1.5})
    assert out["ok"] and out["shape"]["height_mm"] == 5.5


@pytest.mark.openems
@pytest.mark.skipif(not est.emerge_status()["available"], reason="no EMerge on this machine")
def test_the_start_shape_solved_for_real(tmp_path):
    out = tool.synthesize_dual_band_antenna(str(tmp_path / "a.kicad_pcb"), max_solves=1, **BRIEF)
    low, high = out["bands"]
    assert low["worst_db"] == pytest.approx(-14.9, abs=1.5)
    assert high["worst_db"] == pytest.approx(-7.7, abs=0.8)
    assert low["radiation_efficiency"] > 0.8 and high["radiation_efficiency"] > 0.65
