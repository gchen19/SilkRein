"""Issue SR-2194 — ``_ifa_layout`` widened the board past the declared
counterpoise without a word. ``board_l = max(gnd_width_mm, span the arm
needs)`` and the ground rectangle is ``board_l`` wide, so an arm that did not
fit was simulated and emitted on a LONGER ground than the brief declared. The
eval's LoRa brief declared a 60 mm edge; the 6-limb / 6 mm fold at the arm
the tuner reached spans 64.26 mm and the delivered board was 67.26 mm.

Now the layout refuses, the way the limb-gap floor refuses, naming the edge
the arm needs; a fitting arm lands on exactly the declared edge; and every
solve carries a ``counterpoise_as_declared`` control check. No solver.
"""
from __future__ import annotations

import pytest

import kicad_mcp.openems.ifa_tune as _IFA
from kicad_mcp.openems.ifa_geometry import (
    _feed_width_mm,
    _ifa_layout,
    ifa_dimensions_mm,
    meander_arm_mm,
)
from kicad_mcp.openems.ifa_sim import _arm_connectivity, _ifa_control_checks
from kicad_mcp.openems.ifa_tune import tune_ifa
from tests.util.rebind import rebind_everywhere

FW = _feed_width_mm(50.0, 0.8, 4.4)


def _layout(arm_mm, *, gnd_width_mm, gnd_len_mm=90.0, height_mm=6.0,
            trace_width_mm=1.0, n_limbs=0, amplitude_mm=0.0, f0_hz=915e6,
            feed_frac=0.25):
    d = ifa_dimensions_mm(f0_hz, 4.4, 0.8, height_mm=height_mm,
                          trace_width_mm=trace_width_mm, feed_frac=feed_frac)
    d = {**d, "arm_mm": arm_mm, "feed_offset_mm": feed_frac * arm_mm,
         "total_length_mm": arm_mm + height_mm}
    fold = (meander_arm_mm(arm_mm, trace_width_mm, n_limbs=n_limbs,
                           amplitude_mm=amplitude_mm)
            if n_limbs else None)
    return _ifa_layout(d, gnd_len_mm=gnd_len_mm, gnd_width_mm=gnd_width_mm,
                       feed_width_mm=FW, edge_gap_mm=1.0, meander=fold)


def test_the_eval_s_lora_board_is_refused_with_the_edge_it_needs():
    """The E brief's geometry: 100.26 mm arm, 6 limbs × 6 mm, 1.0 mm trace,
    on a declared 60 mm edge. It used to come back 67.26 mm wide."""
    with pytest.raises(ValueError) as ei:
        _layout(100.2644, gnd_width_mm=60.0, n_limbs=6, amplitude_mm=6.0)
    msg = str(ei.value)
    assert "6-limb fold spans 64.26 mm" in msg
    assert "needs a 67.26 mm counterpoise edge" in msg
    assert "gnd_width_mm=60" in msg and "7.26 mm short" in msg
    assert "SR-2194" not in msg and "more limbs or amplitude" in msg


def test_a_straight_arm_that_does_not_fit_is_refused_too():
    """A straight quarter wave at 915 MHz on the tool's default 40 mm edge
    used to grow the board to ~84 mm, silently."""
    with pytest.raises(ValueError, match=r"straight 78\.00 mm arm.*gnd_width_mm=40"):
        _layout(78.0, gnd_width_mm=40.0)


def test_a_fitting_arm_lands_on_exactly_the_declared_edge():
    """Not ``max(...)``: the board and its ground are the declared width."""
    lay = _layout(22.0, gnd_width_mm=40.0, f0_hz=2.45e9, trace_width_mm=0.6,
                  height_mm=5.0)
    assert lay["board_l_mm"] == 40.0
    # SR-3396: the declared edge, less KiCad's 0.5 mm copper-to-edge clearance
    # on each side — recorded, so the check below can state it.
    assert lay["ground"] == (0.5, 0.5, 39.5, lay["y_gnd_mm"])
    assert lay["ground_inset_mm"] == 0.5
    # Exactly fitting is fitting: x0 + span + w/2 + edge_gap == gnd_width.
    x0, w = lay["x_short_mm"], 0.6
    exact = x0 + 22.0 + w / 2.0 + 1.0
    tight = _layout(22.0, gnd_width_mm=exact, f0_hz=2.45e9, trace_width_mm=0.6,
                    height_mm=5.0)
    assert tight["board_l_mm"] == pytest.approx(exact)
    with pytest.raises(ValueError):
        _layout(22.0, gnd_width_mm=exact - 0.01, f0_hz=2.45e9,
                trace_width_mm=0.6, height_mm=5.0)


def _checks(lay, gnd_width_mm):
    return {c["name"]: c for c in _ifa_control_checks(
        {"arm_mm": 22.0, "arm_min_mm": 0.0, "arm_max_mm": 200.0},
        {"s11_at_f0_db": -20.0},
        {"directivity_dbi": 2.0, "radiation_efficiency": 0.9},
        connectivity=_arm_connectivity(lay), layout=lay,
        gnd_width_mm=gnd_width_mm)}


def test_every_solve_carries_counterpoise_as_declared():
    lay = _layout(22.0, gnd_width_mm=40.0, f0_hz=2.45e9, trace_width_mm=0.6,
                  height_mm=5.0)
    c = _checks(lay, 40.0)["counterpoise_as_declared"]
    assert c["pass"] is True
    assert "declared gnd_width_mm=40" in c["detail"]
    # SR-3396: the inset is stated, not folded silently into "as declared".
    assert "inset 0.5 mm from the board edge" in c["detail"]
    assert "ground plane 39.000 x" in c["detail"]
    # A ground narrower than the declared edge less the RECORDED inset is a
    # different counterpoise, and fails.
    shrunk = {**lay, "ground": (1.0, 0.5, 39.0, lay["y_gnd_mm"])}
    assert _checks(shrunk, 40.0)["counterpoise_as_declared"]["pass"] is False
    # A pre-SR-3396 layout (full rectangle, no inset recorded) still passes as
    # the copper it solved.
    legacy = {k: v for k, v in lay.items() if k != "ground_inset_mm"}
    legacy["ground"] = (0.0, 0.0, 40.0, lay["y_gnd_mm"])
    lc = _checks(legacy, 40.0)["counterpoise_as_declared"]
    assert lc["pass"] is True and "inset" not in lc["detail"]
    # The guard discriminates: a layout whose board grew fails it.
    grown = {**lay, "board_l_mm": 47.0,
             "ground": (0.5, 0.5, 46.5, lay["y_gnd_mm"])}
    g = _checks(grown, 40.0)["counterpoise_as_declared"]
    assert g["pass"] is False and "grew to fit the arm" in g["detail"]
    # Not graded vacuously: without a layout the check is absent, not green.
    names = {c["name"] for c in _ifa_control_checks(
        {"arm_mm": 22.0, "arm_min_mm": 0.0, "arm_max_mm": 200.0},
        {"s11_at_f0_db": -20.0},
        {"directivity_dbi": 2.0, "radiation_efficiency": 0.9})}
    assert "counterpoise_as_declared" not in names


def test_the_tuner_hands_the_refusal_back_the_moment_the_arm_outgrows_the_edge(monkeypatch):
    """Through ``tune_ifa``, the way it happened: the folded start (77.8 mm,
    spans less than 60 mm) solves and reads 25 % high, and the arm law asks
    for ~98 mm. Since #116 the tuner knows the edge holds 93.00 mm
    (``arm_max_fit_mm``) before it steps: the law puts the resonance there
    only ~1 % high, inside ``FIT_REFUSE_MARGIN_PCT``, so that limit is
    solved ONCE, still reads high, and the tune is refused — no layout past
    the edge is ever asked for. The fake keeps ``f ∝ 1/(L_eff + H)`` so the
    solve at the limit moves the way a real one does."""
    solved = []
    hidden = 0.552 * 6 * 6.0             # (1 − η) · n · A, η = 0.448

    def fake(*, f0_hz, arm_mm=None, feed_frac=0.25, meander=None,
             gnd_width_mm=40.0, gnd_len_mm=30.0, height_mm=5.0,
             trace_width_mm=0.6, **kw):
        # The real simulate_ifa lays the copper out before the engine runs;
        # do the same so a refusal would come from the same place.
        lay = _layout(arm_mm, gnd_width_mm=gnd_width_mm,
                      gnd_len_mm=gnd_len_mm, height_mm=height_mm,
                      trace_width_mm=trace_width_mm, f0_hz=f0_hz,
                      feed_frac=feed_frac,
                      n_limbs=(meander or {}).get("n_limbs", 0),
                      amplitude_mm=(meander or {}).get("amplitude_mm", 0.0))
        solved.append(arm_mm)
        total = arm_mm - hidden + height_mm
        k = solved_k.setdefault("k", 1.25 * f0_hz * total)
        f_res = k / total
        return {"ok": True, "layout": lay,
                "dims": {"arm_mm": arm_mm, "height_mm": height_mm},
                "resonance": {"f_res_hz": f_res,
                              "detuning_pct": round(100 * (f_res / f0_hz - 1), 3),
                              "s11_at_f0_db": -1.0, "s11_min_db": -8.0,
                              "r_at_res_ohm": 20.0, "bw_10db_hz": 0.0,
                              "f_res_from": "s11_minimum"}}

    solved_k: dict = {}
    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", fake)
    t = tune_ifa(f0_hz=915e6, max_iter=4, height_mm=6.0, trace_width_mm=1.0,
                 gnd_len_mm=90.0, gnd_width_mm=60.0,
                 meander={"n_limbs": 6, "amplitude_mm": 6.0})
    assert t["ok"] is False
    assert "geometry refused" not in t["error"], "the layout was never reached"
    assert "arm_max_fit_mm=93.00" in t["error"] and "gnd_width_mm=60" in t["error"]
    assert "already measured above f0" in t["error"]
    assert t["arm_max_fit_mm"] == pytest.approx(93.0)
    # One solve on the fitting start, one AT the limit, none past it.
    assert len(solved) == 2 and len(t["history"]) == 2
    assert solved[0] < 80.0 and solved[1] == pytest.approx(93.0)


def test_the_refusal_names_the_start_when_even_the_start_does_not_fit(monkeypatch):
    """A caller seeding ``arm_mm`` past the edge is refused at zero solves."""
    def fake(**kw):
        pytest.fail("no solve should run")

    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", lambda **kw: _layout(
        kw["arm_mm"], gnd_width_mm=60.0, n_limbs=6, amplitude_mm=6.0))
    t = tune_ifa(f0_hz=915e6, max_iter=4, height_mm=6.0, trace_width_mm=1.0,
                 gnd_len_mm=90.0, gnd_width_mm=60.0, arm_mm=100.2644,
                 meander={"n_limbs": 6, "amplitude_mm": 6.0})
    assert t["ok"] is False and t["history"] == []
    assert "67.26 mm counterpoise edge" in t["error"]
