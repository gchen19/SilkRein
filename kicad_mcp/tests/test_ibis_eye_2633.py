"""SR-2633 — channel / eye simulation: IBIS driver → lossy line → receiver.

The validation gate the issue sets, before any eye number is trusted:

* matched lossless line → an open eye equal to the launched swing;
* open line with a source-matched driver → the far end doubles; the near
  end shows half the step, then the full step after the round trip;
* lossy line → the ladder's AC attenuation equals the closed-form
  ``α = R(f)/2Z0 + G(f)·Z0/2`` at one frequency, and its DC level equals
  the resistive divider;
* an IBIS driver into a matched line → the eye's high level is the level
  of that model's own 50 Ω-to-ground ``[Rising Waveform]``.

The first three use an ideal linear driver (a PWL source behind ``R``), so
they check the line and the eye engine on their own; the fourth puts the
SR-2634 buffer through the same engine.
"""
from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path

import pytest

from kicad_mcp.analysis import ibis_eye as E
from kicad_mcp.analysis import lossy_line as LL
from kicad_mcp.analysis.ibis import parse_ibis
from kicad_mcp.simulation import SpiceBackend

DATA = Path(__file__).parent / "data" / "ibis"
CMOS = DATA / "hw_cmos33.ibs"
REPO = Path(__file__).resolve().parents[2]
SOLAR = REPO / "solar_charger" / "solar_charger.kicad_pcb"

requires_ngspice = pytest.mark.skipif(
    not SpiceBackend().available()["available"], reason="ngspice not on PATH")

UI = 2e-9                       # 500 Mb/s
IDEAL = {"kind": "ideal", "v_high": 2.0, "v_low": 0.0, "r_ohm": 50.0,
         "rise_s": 100e-12}


def _line(length_mm=50.0, tan_d=0.02):
    return E.line_params(z0_ohm=50.0, eps_eff=3.3, length_mm=length_mm,
                         width_mm=0.3, thickness_mm=0.035, tan_d=tan_d)


def _eye(run, bits, v_th):
    lat = E.latency_of(run["t"], run["v_rx"], bits, UI, run["t0"], v_th)
    return E.eye_metrics(run["t"], run["v_rx"], bits, UI, t0=run["t0"],
                         latency_s=lat, v_th_high=v_th, v_th_low=v_th,
                         skip_bits=4)


# --- the pattern --------------------------------------------------------------

def test_prbs7_is_maximal_length():
    bits = E.prbs(7)
    assert len(bits) == 127 and sum(bits) == 64     # 2^(n-1) ones
    # every 7-bit window but all-zeros appears exactly once per period
    ring = bits + bits[:6]
    windows = {tuple(ring[i:i + 7]) for i in range(127)}
    assert len(windows) == 127 and (0,) * 7 not in windows
    assert len(E.prbs(9)) == 511
    with pytest.raises(ValueError, match="PRBS order"):
        E.prbs(8)


# --- the line ---------------------------------------------------------------

def test_per_metre_values_are_the_line_equations():
    p = _line()
    v = LL.C0_M_PER_S / math.sqrt(3.3)
    assert p["l"] == pytest.approx(50.0 / v)
    assert p["c"] == pytest.approx(1.0 / (50.0 * v))
    assert p["r_dc"] == pytest.approx(1.72e-8 / (0.3e-3 * 0.035e-3))
    assert p["delay_s"] == pytest.approx(0.05 / v)
    a = LL.alpha_closed_form(p, 1e9)
    rs = math.sqrt(math.pi * 1e9 * LL.MU0 * 1.72e-8) / 0.3e-3
    assert a["conductor_db_per_m"] == pytest.approx(
        8.685889638 * math.hypot(p["r_dc"], rs) / 100.0)
    assert a["dielectric_db_per_m"] == pytest.approx(
        8.685889638 * math.pi * 1e9 * p["c"] * 0.02 * 50.0)


def test_the_fitted_branches_follow_sqrt_f_and_f():
    fit = LL.fit_cells(_line())
    assert fit["skin_fit_worst_rel"] < 0.05
    assert fit["dielectric_fit_worst_rel"] < 0.01
    assert fit["skin"] and fit["dielectric"]


@requires_ngspice
@pytest.mark.parametrize("f_hz", [1e8, 1e9])
def test_ladder_attenuation_equals_the_closed_form(f_hz):
    p = _line(length_mm=200.0)
    n = LL.sections_for(p["delay_s"], 100e-12)
    chk = E.check_line(p, n, f_hz)
    assert chk["ok"] and chk["within_tolerance"], chk
    assert chk["rel_error"] < 0.01, chk     # measured 0.2 % / 0.5 %


@requires_ngspice
def test_lossless_ladder_has_no_loss():
    p = _line()
    chk = E.check_line(p, 40, 1e9, lossless=True)
    assert chk["within_tolerance"] and abs(chk["ladder_db"]) < 0.05


# --- the closed-form transients ----------------------------------------------

@requires_ngspice
def test_matched_lossless_line_eye_is_the_launched_swing():
    bits = E.prbs(7, 48)
    run = E.simulate_channel(bits=bits, ui_s=UI, line=_line(), driver=IDEAL,
                             termination={"r_ohm": 50.0}, lossless=True)
    assert run["ok"], run
    eye = _eye(run, bits, 0.5)
    # 2 V behind 50 Ω into 50 Ω: 1 V, no ISI
    assert eye["eye_height_v"] == pytest.approx(1.0, abs=0.01)
    assert eye["v_one_min"] == pytest.approx(1.0, abs=0.01)
    assert eye["eye_width_ui"] > 0.95


@requires_ngspice
def test_open_line_doubles_and_the_near_end_steps_half_then_full():
    bits = [0, 0, 0] + [1] * 20
    p = _line()
    run = E.simulate_channel(bits=bits, ui_s=UI, line=p, driver=IDEAL,
                             lossless=True)
    assert run["ok"], run
    t_on = 3 * UI
    td = p["delay_s"]
    # far end: twice the 1 V launched step once it has arrived
    assert E.sample(run["t"], run["v_rx"], t_on + td + 0.5 * UI) == \
        pytest.approx(2.0, abs=0.02)
    # near end (series-terminated): half before the reflection is back …
    assert E.sample(run["t"], run["v_tx"], t_on + td) == \
        pytest.approx(1.0, abs=0.02)
    # … and full after it
    assert E.sample(run["t"], run["v_tx"], t_on + 2 * td + 0.5 * UI) == \
        pytest.approx(2.0, abs=0.02)


@requires_ngspice
def test_lossy_line_dc_level_is_the_resistive_divider():
    bits = [0, 0] + [1] * 30
    p = _line(length_mm=300.0)
    run = E.simulate_channel(bits=bits, ui_s=UI, line=p, driver=IDEAL,
                             termination={"r_ohm": 50.0})
    assert run["ok"], run
    r_line = p["r_dc"] * p["length_m"]
    want = 2.0 * 50.0 / (50.0 + r_line + 50.0)
    assert run["v_rx"][-1] == pytest.approx(want, rel=2e-3)
    # and the loss is there at all: it is below the lossless 1 V
    assert run["v_rx"][-1] < 0.999


@requires_ngspice
def test_lossy_line_closes_the_eye_against_the_lossless_one():
    bits = E.prbs(7, 48)
    kw = {"bits": bits, "ui_s": 0.4e-9, "line": _line(length_mm=300.0),
          "driver": IDEAL, "termination": {"r_ohm": 50.0}}
    loss = E.simulate_channel(**kw)
    ref = E.simulate_channel(**kw, lossless=True)

    def height(run):
        lat = E.latency_of(run["t"], run["v_rx"], bits, 0.4e-9, 0.0, 0.5)
        return E.eye_metrics(run["t"], run["v_rx"], bits, 0.4e-9, t0=0.0,
                             latency_s=lat, v_th_high=0.5, v_th_low=0.5,
                             skip_bits=4)["eye_height_v"]
    assert height(ref) == pytest.approx(1.0, abs=0.01)
    assert height(loss) < height(ref) - 0.02


# --- the IBIS driver through the same engine ---------------------------------

@requires_ngspice
def test_ibis_driver_matched_eye_high_level_is_its_own_fixture():
    f = parse_ibis(CMOS)
    m = f.models["IO33_8MA"]
    bits = E.prbs(7, 40)
    p = _line(length_mm=50.0, tan_d=0.0)
    run = E.simulate_channel(
        bits=bits, ui_s=4e-9, line=p, lossless=True,
        driver={"kind": "ibis", "model": m, "package": False},
        termination={"r_ohm": 50.0})
    assert run["ok"], run
    lat = E.latency_of(run["t"], run["v_rx"], bits, 4e-9, 0.0, 1.0)
    eye = E.eye_metrics(run["t"], run["v_rx"], bits, 4e-9, t0=0.0,
                        latency_s=lat, v_th_high=1.0, v_th_low=1.0,
                        skip_bits=3)
    high = next(w for w in m.rising_waveforms
                if w.fixture.get("v_fixture") == 0.0).column("typ")[-1][1]
    assert eye["v_one_min"] == pytest.approx(high, rel=0.01)   # 2.0727 V
    assert eye["v_zero_max"] == pytest.approx(0.0, abs=0.02)


# --- the tool ---------------------------------------------------------------

def _call(name: str, args: dict) -> dict:
    import kicad_mcp.server as server
    out = asyncio.run(server.mcp._tool_manager.call_tool(name, args))
    return out if isinstance(out, dict) else out[1]


@requires_ngspice
def test_mcp_seam_eye_tool():
    r = _call("analyze_ibis_eye_tool", {
        "driver_ibis": {"path": str(CMOS), "pin": "3"},
        "receiver_ibis": {"path": str(CMOS), "pin": "4"},
        "bit_rate_mbps": 250.0, "n_bits": 48,
        "z0_ohm": 50.0, "eps_eff": 3.3, "length_mm": 80.0,
        "width_mm": 0.3, "tan_d": 0.02})
    assert r["ok"], r
    assert r["validation"]["passed"]
    assert r["line"]["loss_check"]["within_tolerance"]
    assert r["line"]["loss_sources"]["tan_d"] == "caller"
    assert r["thresholds"]["vinh"] == 2.0 and r["thresholds"]["vinl"] == 0.8
    eye = r["eye"]
    assert eye["eye_open"] and eye["eye_height_v"] > 2.0
    assert eye["margin_high_v"] > 0 and eye["margin_low_v"] > 0
    json.dumps(r)


@requires_ngspice
def test_eye_tool_on_a_board_net_takes_the_stackup():
    if not SOLAR.is_file():
        pytest.skip("solar_charger not in this checkout")
    r = E.analyze_eye(driver_ibis={"path": str(CMOS), "model": "IO33_8MA"},
                      bit_rate_mbps=200.0, n_bits=40,
                      pcb_path=str(SOLAR), net="MCU_LPUART_TX")
    assert r["ok"], r
    assert r["line"]["source"] == "board"
    assert r["line"]["loss_sources"]["width_mm"] == "board (routed width)"
    assert r["line"]["loss_sources"]["tan_d"] == "board (stackup)"


@pytest.mark.parametrize("args, needle", [
    ({"bit_rate_mbps": 100.0, "z0_ohm": 50.0, "eps_eff": 3.3,
      "length_mm": 50.0, "width_mm": 0.3}, "needs tan_d"),
    ({"bit_rate_mbps": 0.0, "z0_ohm": 50.0, "eps_eff": 3.3,
      "length_mm": 50.0, "width_mm": 0.3, "tan_d": 0.02},
     "bit_rate_mbps > 0"),
    ({"bit_rate_mbps": 100.0, "pattern": "prbs8"}, "pattern must be"),
    ({"bit_rate_mbps": 100.0, "corner": "slow"}, "composite corner"),
])
def test_eye_tool_errors_are_named(args, needle):
    r = E.analyze_eye(driver_ibis={"path": str(CMOS), "pin": "3"}, **args)
    assert r["ok"] is False and needle in r["error"], r


def test_eye_tool_is_registered_and_grouped():
    import kicad_mcp.server as server
    tools = {t.name: t for t in server.mcp._tool_manager.list_tools()}
    assert sorted(tools["analyze_ibis_eye_tool"].parameters["required"]) == \
        ["bit_rate_mbps", "driver_ibis"]
    groups = json.loads(
        (REPO / "evals" / "tool_groups.json").read_text())["groups"]
    assert "analyze_ibis_eye_tool" in groups["si_pi_rf"]["tools"]


# --- real vendor files (KICAD_MCP_IBIS_SAMPLES) -------------------------------

@requires_ngspice
def test_real_hct1g08_eye_over_a_lossy_line():
    import os
    samples = os.environ.get("KICAD_MCP_IBIS_SAMPLES")
    path = Path(samples or "") / "hct1g08.ibs"
    if not samples or not path.is_file():
        pytest.skip("KICAD_MCP_IBIS_SAMPLES / hct1g08.ibs not available")
    spec = {"path": str(path), "component": "74HCT1G08_GW"}
    r = E.analyze_eye(driver_ibis={**spec, "pin": "4"},
                      receiver_ibis={**spec, "pin": "1"},
                      bit_rate_mbps=50.0, n_bits=40, z0_ohm=50.0,
                      eps_eff=3.3, length_mm=150.0, width_mm=0.3,
                      tan_d=0.02)
    assert r["ok"], r
    assert r["validation"]["passed"]
    assert r["driver"]["k_methods"] == {"rising": "two-waveform",
                                        "falling": "two-waveform"}
    assert r["thresholds"]["vinh_source"].startswith("[Model Spec]")
    assert r["eye"]["eye_open"] and r["eye"]["margin_high_v"] > 0
