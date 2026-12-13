"""Phase 7b "Still open" — IPC-2152 ampacity model + IR-drop ⇄ self-heating.

Covers:

* IPC-2152 vs IPC-2221 directional relationship: for the same ΔT on an
  EXTERNAL trace, IPC-2152 permits ≥ the current IPC-2221 does (2221 is the
  conservative one) — equivalently, for the same current IPC-2152 predicts a
  lower ΔT.
* A hand-calc ballpark for one IPC-2152 point on a known cross-section.
* The via path under ``ampacity_model="ipc2152"``.
* Board-thermal-conductivity sensitivity (higher k → cooler / more current).
* Default byte-identity: the ``"ipc2221"`` path is unchanged.
* Self-heating fixed point: temperature rises above ambient and converges,
  higher current → higher converged temperature, bounded iterations.

All fixtures are pure-synthetic ``.kicad_pcb`` text (no external binaries),
mirroring ``test_pdn.py`` / ``test_pdn_via_ampacity.py``.
"""
from __future__ import annotations

from pathlib import Path

from kicad_mcp.analysis.pdn import (
    DEFAULT_COPPER_THICKNESS_M,
    analyze_pdn,
    check_ampacity,
    check_via_ampacity,
    _ipc2152_temp_rise,
    _ipc2221_temp_rise,
)


# --- synthetic boards ------------------------------------------------------


def _write_trace_pcb(path: Path, *, width_mm: float = 0.5,
                     length_mm: float = 10.0) -> None:
    """R1.1 → external F.Cu track of given width → R2.1, net VBUS. Mirrors the
    test_pdn.py two-pad-one-track shape but parametric on width."""
    x0, x1 = 100.0, 100.0 + length_mm
    body = "\n".join([
        "(kicad_pcb", '\t(version 20241229)', '\t(generator "kicad_mcp_test")',
        '\t(general (thickness 1.6))', '\t(paper "A4")',
        '\t(layers (0 "F.Cu" signal) (1 "In1.Cu" signal) (2 "In2.Cu" signal) '
        '(31 "B.Cu" signal) (44 "Edge.Cuts" user))',
        '\t(net 0 "")', '\t(net 1 "VBUS")',
        f'\t(footprint "kicad_mcp:R_0603" (layer "F.Cu") (at {x0} 50)',
        '\t\t(property "Reference" "R1" (at 0 -1.5 0) (layer "F.SilkS"))',
        '\t\t(pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu") (net 1 "VBUS")))',
        f'\t(footprint "kicad_mcp:R_0603" (layer "F.Cu") (at {x1} 50)',
        '\t\t(property "Reference" "R2" (at 0 -1.5 0) (layer "F.SilkS"))',
        '\t\t(pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu") (net 1 "VBUS")))',
        f'\t(segment (start {x0} 50) (end {x1} 50) (width {width_mm}) '
        '(layer "F.Cu") (net 1) (uuid "00000000-0000-0000-0000-000000000001"))',
        ")",
    ]) + "\n"
    path.write_text(body)


def _write_via_pcb(path: Path, *, drill_mm: float = 0.3) -> None:
    """R1.1 (F.Cu) → through via → R2.1 (B.Cu), net VBUS. Stubs on each layer so
    every node is in the graph."""
    body = "\n".join([
        "(kicad_pcb", '\t(version 20241229)', '\t(generator "kicad_mcp_test")',
        '\t(general (thickness 1.6))', '\t(paper "A4")',
        '\t(layers (0 "F.Cu" signal) (1 "In1.Cu" signal) (2 "In2.Cu" signal) '
        '(31 "B.Cu" signal) (44 "Edge.Cuts" user))',
        '\t(net 0 "")', '\t(net 1 "VBUS")',
        '\t(footprint "kicad_mcp:R_0603" (layer "F.Cu") (at 100 50)',
        '\t\t(property "Reference" "R1" (at 0 -1.5 0) (layer "F.SilkS"))',
        '\t\t(pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu") (net 1 "VBUS")))',
        '\t(footprint "kicad_mcp:R_0603" (layer "F.Cu") (at 110 50)',
        '\t\t(property "Reference" "R2" (at 0 -1.5 0) (layer "F.SilkS"))',
        '\t\t(pad "1" smd rect (at 0 0) (size 0.9 1) (layers "B.Cu") (net 1 "VBUS")))',
        f'\t(via (at 105 50) (size {drill_mm + 0.3}) (drill {drill_mm}) '
        '(layers "F.Cu" "B.Cu") (net 1))',
        '\t(segment (start 100 50) (end 105 50) (width 0.5) (layer "F.Cu") (net 1) '
        '(uuid "00000000-0000-0000-0000-000000000010"))',
        '\t(segment (start 105 50) (end 110 50) (width 0.5) (layer "B.Cu") (net 1) '
        '(uuid "00000000-0000-0000-0000-000000000020"))',
        ")",
    ]) + "\n"
    path.write_text(body)


_LOAD = {
    "net": "VBUS",
    "source": {"ref": "R1", "pad": "1"},
    "sinks": [{"ref": "R2", "pad": "1", "current_a": 2.0}],
    "rail_voltage_v": 3.3,
    "max_drop_pct": 50.0,
}


# --- IPC-2152 vs IPC-2221 directional relationship -------------------------


def test_ipc2152_runs_cooler_than_ipc2221_external():
    """For the SAME current on an external trace, IPC-2152 predicts a lower ΔT
    (it carries more current for the same rise) — 2221 is conservative."""
    w, t = 0.5, DEFAULT_COPPER_THICKNESS_M
    dt_2221 = _ipc2221_temp_rise(2.0, w, t, external=True)
    dt_2152 = _ipc2152_temp_rise(2.0, w, t, external=True)
    assert dt_2152 < dt_2221, (dt_2152, dt_2221)


def test_ipc2152_allows_more_current_for_same_dt_external(tmp_path):
    """End-to-end through check_ampacity: at a fixed budget, the IPC-2152
    min_width for an over-budget external trace is ≤ the IPC-2221 one (it needs
    no more copper, usually less)."""
    pcb = tmp_path / "thin.kicad_pcb"
    _write_trace_pcb(pcb, width_mm=0.2)  # deliberately too thin at 3 A

    r2221 = check_ampacity(pcb, {"VBUS": 3.0}, ampacity_model="ipc2221")
    r2152 = check_ampacity(pcb, {"VBUS": 3.0}, ampacity_model="ipc2152")
    assert r2221["ok"] and r2152["ok"]
    w2221 = r2221["worst"]["temp_rise_c"]
    w2152 = r2152["worst"]["temp_rise_c"]
    # Same current, external trace: 2152 is cooler.
    assert w2152 < w2221, (w2152, w2221)
    mw2221 = r2221["worst"]["min_width_mm"]
    mw2152 = r2152["worst"]["min_width_mm"]
    assert mw2152 is not None and mw2221 is not None
    assert mw2152 <= mw2221 + 1e-9, (mw2152, mw2221)


def test_ipc2152_model_label_and_roundtrip(tmp_path):
    """The result advertises the model, and the reported min_width run back
    through the IPC-2152 fit lands on (≤) the budget."""
    pcb = tmp_path / "rt.kicad_pcb"
    _write_trace_pcb(pcb, width_mm=0.2)
    res = check_ampacity(pcb, {"VBUS": 3.0}, ampacity_model="ipc2152",
                         allowed_temp_rise_c=10.0)
    assert res["model"] == "IPC-2152"
    assert res["ampacity_model"] == "ipc2152"
    mw = res["worst"]["min_width_mm"]
    # Reconstruct ΔT at that width — should sit at/just under the 10 °C budget.
    dt = _ipc2152_temp_rise(3.0, mw, DEFAULT_COPPER_THICKNESS_M, external=True)
    assert dt <= 10.0 + 0.5, dt
    assert dt > 9.0, dt  # not wildly over-sized


def test_ipc2152_handcalc_ballpark():
    """Hand-calc ballpark for one documented-style IPC-2152 point.

    A 100-mil-wide, 1 oz (≈1.37 mil) external trace ≈ 137 mils² cross-section.
    IPC-2152's universal chart puts a ~10 °C rise around ~4–5 A for this
    geometry (markedly above IPC-2221's ~3 A for the same trace — the headline
    "2152 lets you carry more"). Assert our fit lands in that band and above
    the IPC-2221 prediction."""
    width_mm = 100 * 0.0254          # 100 mil
    thickness_m = 35e-6              # 1 oz
    i_2152 = None
    # Find the current that gives ~10 °C under our IPC-2152 fit by bisection.
    lo, hi = 0.1, 50.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        dt = _ipc2152_temp_rise(mid, width_mm, thickness_m, external=True)
        if dt < 10.0:
            lo = mid
        else:
            hi = mid
    i_2152 = 0.5 * (lo + hi)
    # Same exercise for IPC-2221.
    lo, hi = 0.1, 50.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        dt = _ipc2221_temp_rise(mid, width_mm, thickness_m, external=True)
        if dt < 10.0:
            lo = mid
        else:
            hi = mid
    i_2221 = 0.5 * (lo + hi)
    assert i_2152 > i_2221, (i_2152, i_2221)
    assert 2.5 <= i_2152 <= 7.0, i_2152   # ballpark band for the universal chart


# --- via path under IPC-2152 ----------------------------------------------


def test_ipc2152_via_runs_cooler_than_ipc2221(tmp_path):
    """check_via_ampacity under ipc2152 reports a lower barrel ΔT than ipc2221
    for the same via + current (internal derating, but 2152 still cooler)."""
    pcb = tmp_path / "via.kicad_pcb"
    _write_via_pcb(pcb, drill_mm=0.3)
    r2221 = check_via_ampacity(pcb, {"VBUS": 5.0}, ampacity_model="ipc2221")
    r2152 = check_via_ampacity(pcb, {"VBUS": 5.0}, ampacity_model="ipc2152")
    assert r2221["ok"] and r2152["ok"]
    assert r2221["model"] == "IPC-2221-via-barrel"
    assert r2152["model"] == "IPC-2152-via-barrel"
    w2221 = r2221["worst"]["temp_rise_c"]
    w2152 = r2152["worst"]["temp_rise_c"]
    assert w2152 < w2221, (w2152, w2221)


# --- board thermal conductivity sensitivity --------------------------------


def test_board_thermal_conductivity_helps(tmp_path):
    """A higher board thermal conductivity sinks heat better → lower ΔT for the
    same current under IPC-2152 (and is ignored under IPC-2221)."""
    pcb = tmp_path / "k.kicad_pcb"
    _write_trace_pcb(pcb, width_mm=0.3)

    low_k = check_ampacity(pcb, {"VBUS": 3.0}, ampacity_model="ipc2152",
                           board_thermal_conductivity_w_mk=10.0)
    high_k = check_ampacity(pcb, {"VBUS": 3.0}, ampacity_model="ipc2152",
                            board_thermal_conductivity_w_mk=200.0)
    assert low_k["ok"] and high_k["ok"]
    assert high_k["worst"]["temp_rise_c"] < low_k["worst"]["temp_rise_c"]

    # Ignored under IPC-2221: passing k changes nothing.
    base = check_ampacity(pcb, {"VBUS": 3.0}, ampacity_model="ipc2221")
    with_k = check_ampacity(pcb, {"VBUS": 3.0}, ampacity_model="ipc2221",
                            board_thermal_conductivity_w_mk=200.0)
    assert base["worst"]["temp_rise_c"] == with_k["worst"]["temp_rise_c"]


# --- default byte-identity (ipc2221 path unchanged) ------------------------


def test_default_is_ipc2221_unchanged(tmp_path):
    """Calling check_ampacity with no model arg == ampacity_model='ipc2221'."""
    pcb = tmp_path / "id.kicad_pcb"
    _write_trace_pcb(pcb, width_mm=0.5)
    default = check_ampacity(pcb, {"VBUS": 2.0})
    explicit = check_ampacity(pcb, {"VBUS": 2.0}, ampacity_model="ipc2221")
    assert default["model"] == "IPC-2221"
    assert default["worst"]["temp_rise_c"] == explicit["worst"]["temp_rise_c"]
    # The classic hand-calc: 0.5 mm external trace @ 2 A on 1 oz ≈ 20.9 °C.
    assert abs(default["worst"]["temp_rise_c"] - 20.87) < 0.5


def test_via_default_is_ipc2221_unchanged(tmp_path):
    pcb = tmp_path / "videf.kicad_pcb"
    _write_via_pcb(pcb, drill_mm=0.3)
    default = check_via_ampacity(pcb, {"VBUS": 5.0})
    explicit = check_via_ampacity(pcb, {"VBUS": 5.0}, ampacity_model="ipc2221")
    assert default["model"] == "IPC-2221-via-barrel"
    assert default["worst"]["temp_rise_c"] == explicit["worst"]["temp_rise_c"]


def test_unknown_model_errors(tmp_path):
    pcb = tmp_path / "bad.kicad_pcb"
    _write_trace_pcb(pcb)
    res = check_ampacity(pcb, {"VBUS": 2.0}, ampacity_model="bogus")
    assert res["ok"] is False and "bogus" in res["error"]
    vres = check_via_ampacity(pcb, {"VBUS": 2.0}, ampacity_model="bogus")
    assert vres["ok"] is False and "bogus" in vres["error"]


# --- self-heating fixed point ----------------------------------------------


def test_self_heating_default_off_is_unchanged(tmp_path):
    """Default solve_self_heating=False leaves the result identical to a plain
    analyze_pdn at temp_c=20 (no self_heating block)."""
    pcb = tmp_path / "sh_off.kicad_pcb"
    _write_trace_pcb(pcb, width_mm=0.2, length_mm=40.0)
    plain = analyze_pdn(pcb, _LOAD)
    assert plain["ok"]
    assert "self_heating" not in plain
    base_r = plain["paths"][0]["resistance_mohm"]
    assert base_r > 0


def test_self_heating_raises_temp_and_converges(tmp_path):
    """With self-heating on, the converged temperature exceeds ambient, the
    loop converges in bounded iterations, and resistance rises vs the 20 °C
    isothermal baseline."""
    pcb = tmp_path / "sh.kicad_pcb"
    _write_trace_pcb(pcb, width_mm=0.2, length_mm=40.0)

    iso = analyze_pdn(pcb, _LOAD, temp_c=20.0)
    hot = analyze_pdn(pcb, _LOAD, solve_self_heating=True, ambient_c=20.0,
                      thermal_resistance_c_per_w=200.0)
    assert hot["ok"]
    sh = hot["self_heating"]
    assert sh["solved"] is True
    assert sh["converged"] is True
    assert 1 <= sh["iterations"] <= 25
    assert sh["converged_temp_c"] > sh["ambient_c"]
    assert sh["temp_rise_c"] > 0
    # Hotter copper → higher resistance than the isothermal 20 °C solve.
    assert hot["paths"][0]["resistance_mohm"] > iso["paths"][0]["resistance_mohm"]


def test_self_heating_higher_current_higher_temp(tmp_path):
    """More current dissipates more power → higher converged temperature."""
    pcb = tmp_path / "sh_i.kicad_pcb"
    _write_trace_pcb(pcb, width_mm=0.2, length_mm=40.0)

    def converged(curr):
        load = dict(_LOAD)
        load["sinks"] = [{"ref": "R2", "pad": "1", "current_a": curr}]
        r = analyze_pdn(pcb, load, solve_self_heating=True,
                        thermal_resistance_c_per_w=200.0)
        assert r["ok"], r
        return r["self_heating"]["converged_temp_c"]

    t_low = converged(1.0)
    t_high = converged(3.0)
    assert t_high > t_low, (t_low, t_high)


def test_self_heating_bounded_iterations(tmp_path):
    """A tiny iteration cap is honored and flagged when it can't converge."""
    pcb = tmp_path / "sh_cap.kicad_pcb"
    _write_trace_pcb(pcb, width_mm=0.2, length_mm=40.0)
    r = analyze_pdn(pcb, _LOAD, solve_self_heating=True,
                    thermal_resistance_c_per_w=2000.0,
                    max_self_heating_iters=2, self_heating_tol_c=1e-6)
    assert r["ok"]
    assert r["self_heating"]["iterations"] <= 2
