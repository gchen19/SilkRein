"""SR-2634 — the IBIS behavioural buffer (I-V tables switched by K(t) from the
V-t tables, clamps, C_comp, package) in ngspice, validated against the
model's own fixtures before it drives a line.

CI runs the hand-written ``tests/data/ibis/hw_cmos33.ibs`` (see
``test_ibis_2593.py``). The same checks run on public vendor files when
``KICAD_MCP_IBIS_SAMPLES`` names a directory of them; they skip without it.

The closed-form checks use what a lossless line does to *any* driver,
nonlinear or not:

* a line terminated in ``Z0`` to ground looks to the driver exactly like
  ``R_fixture = Z0`` to ``V_fixture = 0`` — so the far end must show that
  fixture's own V-t table, delayed by ``TD``;
* on an open line, until the reflection returns (``2·TD``) the pad again
  sees ``Z0`` to the resting level, so the pad shows the same table, and
  the open end shows twice it, delayed by ``TD``.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest

from kicad_mcp.analysis import ibis_buffer as B
from kicad_mcp.analysis import ibis_link as L
from kicad_mcp.analysis.ibis import IbisError, parse_ibis
from kicad_mcp.simulation import SpiceBackend

DATA = Path(__file__).parent / "data" / "ibis"
CMOS = DATA / "hw_cmos33.ibs"
MIXED = DATA / "hw_unsupported.ibs"
REPO = Path(__file__).resolve().parents[2]
SOLAR = REPO / "solar_charger" / "solar_charger.kicad_pcb"

requires_ngspice = pytest.mark.skipif(
    not SpiceBackend().available()["available"], reason="ngspice not on PATH")


@pytest.fixture(scope="module")
def cmos():
    return parse_ibis(CMOS)


def _fixture_table(model, edge, v_fix, corner="typ"):
    waves = model.rising_waveforms if edge == "rising" \
        else model.falling_waveforms
    for w in waves:
        if B.fixture_of(w, corner)["v"] == v_fix:
            return w.column(corner)
    msg = "no such fixture"
    raise AssertionError(msg)


# --- K(t) -------------------------------------------------------------------

def test_two_waveform_k_switches_between_the_states(cmos):
    m = cmos.models["IO33_8MA"]
    k = B.switching_coefficients(m, "typ", "rising")
    assert k["ok"] and k["method"] == "two-waveform"
    assert k["waveforms_used"] == [0, 1]
    # at rest before the edge the pull-down is on, after it the pull-up
    assert k["ku"][0] == pytest.approx(0.0, abs=0.02)
    assert k["kd"][0] == pytest.approx(1.0, abs=0.02)
    assert k["ku"][-1] == pytest.approx(1.0, abs=0.02)
    assert k["kd"][-1] == pytest.approx(0.0, abs=0.02)
    assert k["c_comp"] == pytest.approx(2.5e-12)


def test_one_table_falls_back_to_single_waveform_out_loud(cmos):
    # hw_cmos33 states one [Falling Waveform]
    k = B.switching_coefficients(cmos.models["IO33_8MA"], "typ", "falling")
    assert k["ok"] and k["method"] == "single-waveform"
    assert any("K_d = 1 - K_u" in w for w in k["warnings"])
    assert k["ku"][0] == pytest.approx(1.0, abs=0.02)
    assert k["ku"][-1] == pytest.approx(0.0, abs=0.02)


def test_no_table_falls_back_to_the_ramp_out_loud(cmos):
    k = B.switching_coefficients(cmos.models["IO33_8MA"], "typ", "rising",
                                 only=[])
    assert k["method"] == "ramp"
    assert k["t"] == pytest.approx([0.0, 0.225e-9 / 0.6])
    assert any("nothing validates it" in w for w in k["warnings"])


def test_composite_corner_is_refused(cmos):
    with pytest.raises(IbisError, match="composite corner has no V-t table"):
        B.buffer_tables(cmos.models["IO33_8MA"], "fast")


def test_k_pwl_sequences_edges_and_counts_cut_tables(cmos):
    m = cmos.models["IO33_8MA"]
    kr = B.switching_coefficients(m, "typ", "rising")
    kf = B.switching_coefficients(m, "typ", "falling")
    seq = B.k_pwl([(1e-9, "rising"), (5e-9, "falling")], kr, kf, 10e-9)
    ts = [t for t, _ in seq["ku"]]
    assert ts == sorted(ts) and seq["truncated_edges"] == 0
    assert B._interp_hold(seq["ku"], 0.5e-9) == pytest.approx(0.0, abs=0.02)
    assert B._interp_hold(seq["ku"], 4.9e-9) == pytest.approx(1.0, abs=0.02)
    assert B._interp_hold(seq["ku"], 9.9e-9) == pytest.approx(0.0, abs=0.02)
    short = B.k_pwl([(1e-9, "rising"), (1.2e-9, "falling")], kr, kf, 3e-9)
    assert short["truncated_edges"] == 1


def test_package_prefers_the_pins_own_values(cmos):
    comp = cmos.component()
    p3 = B.package_values(comp, "3", "typ")
    assert (p3["r"], p3["l"], p3["c"]) == pytest.approx(
        (0.11, 2.2e-9, 0.38e-12))
    assert p3["source"]["l"] == "[Pin] 3 L_pin"
    p4 = B.package_values(comp, "4", "max")       # R, L are NA on pin 4
    assert (p4["r"], p4["l"], p4["c"]) == pytest.approx(
        (0.16, 3.5e-9, 0.30e-12))
    assert p4["source"]["r"] == "[Package] R_pkg max"


# --- the fixture check ------------------------------------------------------

@requires_ngspice
@pytest.mark.parametrize("corner", ["typ", "min", "max"])
@pytest.mark.parametrize("name", ["IO33_8MA", "IO33_4MA"])
def test_buffer_reproduces_its_own_fixtures(cmos, name, corner):
    v = L.validate_fixtures(cmos.models[name], corner)
    assert v["ok"] and v["validated"] and v["passed"], v
    assert len(v["tables"]) == 3              # two rising, one falling
    for row in v["tables"]:
        assert row["in_k_solve"] and row["max_pct_of_swing"] < 0.5, row


@requires_ngspice
def test_a_tolerance_it_cannot_meet_refuses_the_line(monkeypatch):
    monkeypatch.setattr(L, "FIXTURE_TOLERANCE_PCT", 1e-6)
    r = L.analyze_ibis_link(driver_ibis={"path": str(CMOS), "pin": "3"},
                            z0_ohm=50.0, delay_ps=500.0)
    assert r["ok"] is False
    assert "does not reproduce its own V-t fixture" in r["error"]
    assert "not used on a line" in r["error"]
    assert "edges" not in r and r["validation"]["tables"]


@requires_ngspice
def test_refusal_names_the_fixture_that_failed(cmos):
    m = cmos.models["IO33_8MA"]
    v = L.validate_fixtures(m, "typ", tolerance_pct=1e-6)
    assert v["validated"] and not v["passed"]
    assert all(not r["within_tolerance"] for r in v["tables"])


# --- closed-form line checks -----------------------------------------------

def _shifted_error(raw_t, raw_v, table, shift, scale=1.0):
    pts = [(t, scale * v) for t, v in table]
    return B.sample_error(raw_t, raw_v, pts, t_offset=shift)


@requires_ngspice
def test_matched_line_shows_the_fixture_delayed(cmos):
    """A 50 Ω line into 50 Ω to ground is the 50 Ω-to-ground fixture, TD
    later. (hw_cmos33's one falling table is into 3.3 V; the falling edge
    is checked on the vendor files.)"""
    m = cmos.models["IO33_8MA"]
    td = 1e-9
    r = L.simulate_link(drv_model=m, drv_component=None, drv_pin=None,
                        z0_ohm=50.0, delay_ps=td * 1e12, edges=("rising",),
                        package=False, load_ohm=50.0, keep_raw=True)
    raw = r["edges"]["rising"]["raw"]
    err = _shifted_error(raw["t"], raw["v_rx"],
                         _fixture_table(m, "rising", 0.0), td + 1e-12)
    assert err["max_pct_of_swing"] < 1.0, err


@requires_ngspice
def test_open_line_doubles_the_launched_fixture(cmos):
    m = cmos.models["IO33_8MA"]
    td = 2e-9          # longer than the 1 ns table: the edge is complete
    r = L.simulate_link(drv_model=m, drv_component=None, drv_pin=None,
                        z0_ohm=50.0, delay_ps=td * 1e12, edges=("rising",),
                        package=False, keep_raw=True)
    raw = r["edges"]["rising"]["raw"]
    table = _fixture_table(m, "rising", 0.0)
    # the pad, before the reflection returns, is the 50 Ω-to-ground table
    pad = _shifted_error(raw["t"], raw["v_tx_pin"], table, 1e-12)
    assert pad["max_pct_of_swing"] < 1.0, pad
    # the open end: twice it, TD later (until 3·TD)
    far = _shifted_error(raw["t"], raw["v_rx"], table, td + 1e-12, scale=2.0)
    assert far["max_pct_of_swing"] < 1.0, far
    # and the line settles at the rail
    assert r["edges"]["rising"]["v_final"] == pytest.approx(3.3, abs=0.01)


@requires_ngspice
def test_receiver_clamps_hold_the_overshoot(cmos):
    m = cmos.models["IO33_8MA"]
    kw = {"drv_model": m, "drv_component": cmos.component(), "drv_pin": "3",
          "z0_ohm": 50.0, "delay_ps": 1500.0, "edges": ("rising", "falling")}
    bare = L.simulate_link(**kw)
    rx = L.simulate_link(**kw, rcv_model=cmos.models["IN33"],
                         rcv_component=cmos.component(), rcv_pin="4")
    assert bare["ok"] and rx["ok"]
    # an open line doubles a 2.05 V launch to ~4.1 V; the POWER clamp
    # (on from 0.4 V above the rail, 10 mA at 0.7 V) pulls the peak down
    # into its knee — measured 4.14 V bare, 3.88 V clamped
    assert bare["edges"]["rising"]["v_max"] > 4.0
    assert rx["edges"]["rising"]["v_max"] < 4.0
    assert rx["edges"]["rising"]["v_max"] < \
        bare["edges"]["rising"]["v_max"] - 0.2
    assert rx["edges"]["falling"]["v_min"] > \
        bare["edges"]["falling"]["v_min"] + 0.2
    th = rx["thresholds"]
    assert th["vinh"] == 2.0 and th["vinl"] == 0.8
    assert rx["edges"]["rising"]["crosses_threshold"]
    assert rx["edges"]["rising"]["threshold"]["source"].startswith("Vinh")


# --- the line from the board -----------------------------------------------

def test_line_from_board_uses_the_impedance_accessor():
    if not SOLAR.is_file():
        pytest.skip("solar_charger not in this checkout")
    line = L.line_from_board(str(SOLAR), "MCU_LPUART_TX")
    assert line["ok"], line
    assert line["net"].endswith("/MCU_LPUART_TX")
    from kicad_mcp.analysis.impedance import analyze_impedance
    rep = {r["net"]: r for r in analyze_impedance(str(SOLAR))["nets"]}
    want = rep[line["net"]]
    assert line["z0_ohm"] == want["z0_ohm"]
    assert line["delay_ps"] == want["delay_ps"]
    assert line["stackup_source"] == "board (stackup)"
    assert "analyze_impedance" in line["accessor"] and "SR-2554" not in \
        line["accessor"]
    bad = L.line_from_board(str(SOLAR), "NO_SUCH_NET")
    assert bad["ok"] is False and "no routed track" in bad["error"]


def test_line_arguments_are_one_source_or_the_other():
    r = L.resolve_line(z0_ohm=50.0, pcb_path="x.kicad_pcb", net="N")
    assert r["ok"] is False and "do not also pass z0_ohm" in r["error"]
    assert L.resolve_line(pcb_path="x.kicad_pcb")["ok"] is False
    assert "provide delay_ps" in L.resolve_line(z0_ohm=50.0)["error"]
    r = L.resolve_line(z0_ohm=50.0, length_mm=100.0, eps_eff=4.0)
    assert r["delay_ps"] == pytest.approx(667.128, abs=0.01)


# --- the tool ---------------------------------------------------------------

def _call(name: str, args: dict) -> dict:
    import kicad_mcp.server as server
    out = asyncio.run(server.mcp._tool_manager.call_tool(name, args))
    return out if isinstance(out, dict) else out[1]


@requires_ngspice
def test_mcp_seam_link_tool():
    r = _call("analyze_ibis_link_tool", {
        "driver_ibis": {"path": str(CMOS), "pin": "DOUT"},
        "receiver_ibis": {"path": str(CMOS), "pin": "DIN"},
        "z0_ohm": 50.0, "delay_ps": 800.0})
    assert r["ok"], r
    assert r["validation"]["passed"]
    assert r["driver"]["k_methods"] == {"rising": "two-waveform",
                                        "falling": "single-waveform"}
    assert r["driver"]["package"]["source"]["l"] == "[Pin] 3 L_pin"
    assert set(r["edges"]) == {"rising", "falling"}
    assert r["line"]["source"] == "caller"
    assert any("K_d = 1 - K_u" in w for w in r["warnings"])
    json.dumps(r)


@requires_ngspice
def test_mcp_seam_link_tool_on_a_board_net():
    if not SOLAR.is_file():
        pytest.skip("solar_charger not in this checkout")
    r = _call("analyze_ibis_link_tool", {
        "driver_ibis": {"path": str(CMOS), "model": "IO33_8MA"},
        "pcb_path": str(SOLAR), "net": "MCU_LPUART_TX", "edge": "rising"})
    assert r["ok"], r
    assert r["line"]["source"] == "board" and r["line"]["z0_ohm"] > 0
    assert list(r["edges"]) == ["rising"]


@pytest.mark.parametrize("args, needle", [
    ({"driver_ibis": {"path": str(MIXED), "model": "EXT_DRV"},
      "z0_ohm": 50.0, "delay_ps": 500.0}, "[External Model]"),
    ({"driver_ibis": {"path": str(CMOS), "pin": "4"},
      "z0_ohm": 50.0, "delay_ps": 500.0}, "it is an input"),
    ({"driver_ibis": {"path": str(CMOS), "pin": "3"}, "corner": "fast",
      "z0_ohm": 50.0, "delay_ps": 500.0}, "composite corner"),
    ({"driver_ibis": {"path": str(CMOS), "pin": "3"}, "edge": "up",
      "z0_ohm": 50.0, "delay_ps": 500.0}, "edge must be"),
    ({"driver_ibis": {"path": str(CMOS), "pin": "3"}},
     "give z0_ohm"),
    ({"driver_ibis": {"path": str(CMOS), "pin": "3", "corner": "typ"},
      "z0_ohm": 50.0, "delay_ps": 500.0}, "unknown key(s)"),
])
def test_link_tool_errors_are_named(args, needle):
    r = _call("analyze_ibis_link_tool", args)
    assert r["ok"] is False and needle in r["error"], r


def test_link_tool_is_registered_and_grouped():
    import kicad_mcp.server as server
    tools = {t.name: t for t in server.mcp._tool_manager.list_tools()}
    assert tools["analyze_ibis_link_tool"].parameters["required"] == \
        ["driver_ibis"]
    groups = json.loads(
        (REPO / "evals" / "tool_groups.json").read_text())["groups"]
    assert "analyze_ibis_link_tool" in groups["si_pi_rf"]["tools"]


# --- real vendor files ------------------------------------------------------

_SAMPLES = os.environ.get("KICAD_MCP_IBIS_SAMPLES")
_PUSH_PULL = ["hct1g08.ibs", "mux.ibs", "sn74lvc2t45.ibs",
              "stm32g031_041_ufqfpn32.ibs"]


def _real(name: str) -> Path:
    if not _SAMPLES:
        pytest.skip("KICAD_MCP_IBIS_SAMPLES not set (vendor IBIS files are "
                    "not redistributed with the repo)")
    path = Path(_SAMPLES) / name
    if not path.is_file():
        pytest.skip(f"{name} not in KICAD_MCP_IBIS_SAMPLES")
    return path


@requires_ngspice
@pytest.mark.parametrize("name", _PUSH_PULL)
def test_real_every_model_reproduces_its_fixtures(name):
    """Every model with V-t tables, every column, every table:
    within :data:`FIXTURE_TOLERANCE_PCT` (measured worst 0.49 %, stm32
    ``iols8p_sudq_ft_pu`` min, over 177 model-corners of the four files)."""
    f = parse_ibis(_real(name))
    n = 0
    for m in f.models.values():
        if not m.rising_waveforms:
            continue
        for corner in ("typ", "min", "max"):
            v = L.validate_fixtures(m, corner)
            assert v["ok"] and v["passed"], (m.name, corner, v["tables"])
            n += 1
    assert n >= 3


@requires_ngspice
@pytest.mark.parametrize("name,model", [
    ("hct1g08.ibs", "HCT1G08_OUTN_50"), ("mux.ibs", "IO_01"),
    ("sn74lvc2t45.ibs", "LVC2T45_IO_A_33")])
def test_real_one_table_does_not_predict_the_other(name, model):
    """Leave-one-out: K from one table (single-waveform method) predicting
    the held-out fixture misses by 4-44 % of the swing on these files — the
    reason the two-waveform method is the default and the single one is
    flagged."""
    m = parse_ibis(_real(name)).models[model]
    v = L.validate_fixtures(m, "typ", only=[0])
    held = [r for r in v["tables"] if r["held_out"]]
    assert held and max(r["max_pct_of_swing"] for r in held) > 4.0


@requires_ngspice
def test_real_matched_line_both_edges():
    f = parse_ibis(_real("hct1g08.ibs"))
    m = f.models["HCT1G08_OUTN_50"]
    td = 1e-9
    r = L.simulate_link(drv_model=m, drv_component=None, drv_pin=None,
                        z0_ohm=50.0, delay_ps=td * 1e12, package=False,
                        load_ohm=50.0, keep_raw=True)
    for edge in ("rising", "falling"):
        raw = r["edges"][edge]["raw"]
        err = _shifted_error(raw["t"], raw["v_rx"],
                             _fixture_table(m, edge, 0.0), td + 1e-12)
        assert err["max_pct_of_swing"] < 1.0, (edge, err)
