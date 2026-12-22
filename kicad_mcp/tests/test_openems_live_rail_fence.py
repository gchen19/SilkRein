"""Issue #244 — the live-rail via fence: a GND perimeter ring through VCC anti-pads.

The SR-91 fence study (``test_openems_via_fence.py``) ran on a *grounded*
cavity, where the ring shorts plate to plate. A PDN cavity's plates are VCC
and GND, and a GND ring only passes through the VCC plane on anti-pads. The
fixtures (``make_live_rail_fence.py``) put that ring on the SR-91 site twice —
the 2-layer VCC/GND pair the issue names and the GND/GND/VCC/GND stack
``build_pcb(generate_stitching=True)`` pours on a four-layer power board — each
with an unfenced control.

Fast tier: the boards are what the emitter writes, the anti-pad is the board
rule, the ring and site are SR-91's, and the 4-layer stack is the one
``build_pcb`` pours. Solver tier (``-m openems``): the fence does **not** turn
the VCC edge into an electric wall — the open-edge f10 survives. Numbers and
physics: ``design/openems_live_rail_fence_2026-12-16.md``.
"""
from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

from tests.conftest import requires_openems_bindings

REPO = Path(__file__).resolve().parents[2]
EX = REPO / "kicad_mcp" / "examples" / "phase_7c_openems"
EXPECTED = EX / "expected_live_rail_fence.json"

_VIA_RE = re.compile(
    r'\(via \(at ([\d.]+) ([\d.]+)\) \(size ([\d.]+)\) \(drill ([\d.]+)\) '
    r'\(layers "([^"]+)" "([^"]+)"\) \(net (\d+)\)')


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, EX / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def lrf():
    return _load("make_live_rail_fence")


@pytest.fixture(scope="module")
def expected():
    return json.loads(EXPECTED.read_text())


def test_boards_and_expected_are_what_the_emitter_writes(lrf, expected):
    for name in lrf.BOARDS:
        assert lrf.emit(name) == (EX / name).read_text(), name
    assert json.loads(json.dumps(lrf.expected(), ensure_ascii=False)) == expected


def test_antipad_is_the_build_pcb_pour_clearance(lrf):
    """build_pcb gives every pour ``default_clearance_mm`` of pad clearance —
    the anti-pad KiCad's filler cuts round a foreign via (board_emit.py)."""
    from kicad_mcp.authoring.board_spec import BoardSpec, resolve_design_rules
    rules = resolve_design_rules(BoardSpec())
    assert rules.default_clearance_mm == lrf.ANTIPAD_CLEARANCE_MM
    assert rules.default_via_diameter_mm == lrf.VIA_SIZE_MM
    assert rules.default_via_drill_mm == lrf.VIA_DRILL_MM


def test_ring_and_site_are_the_grounded_studys(lrf, expected):
    """Same 38 vias, same pitch/inset, same probe — the grounded study is the
    third arm of the A/B, so nothing but the plate nets may differ."""
    vf = _load("make_via_fence")
    ring = vf._fence_via_xy(vf.LX_MM, vf.LY_MM, vf.FENCE_PITCH_MM, vf.FENCE_INSET_MM)
    for name in ("live_rail_fence_2l.kicad_pcb", "live_rail_fence_4l.kicad_pcb"):
        vias = _VIA_RE.findall((EX / name).read_text())
        assert sorted((float(x), float(y)) for x, y, *_ in vias) == sorted(ring)
        assert {net for *_, net in vias} == {"2"}                 # GND
        assert {(a, b) for *_, a, b, _ in vias} == {("F.Cu", "B.Cu")}
    assert _VIA_RE.findall((EX / "live_rail_open_4l.kicad_pcb").read_text()) == []
    assert expected["fdtd_port"]["at_mm"] == pytest.approx(list(vf.PORT_XY_MM))
    assert expected["fence"]["via_count"] == len(ring) == 38


def test_four_layer_stack_is_what_generate_stitching_pours(lrf):
    """``assign_planes(4, want_power=True)`` puts the rail on In2.Cu, and
    ``generate_stitching`` pours GND on every other layer (placement_context)."""
    from kicad_mcp.authoring.board_spec import assign_planes
    plan = assign_planes(4, want_power=True)
    stack = {ly: net for ly, net, _ in lrf.STACK_4L}
    assert [ly for ly, net in stack.items() if net == "VCC"] == list(plan.power_layers)
    assert set(plan.gnd_layers) <= {ly for ly, net in stack.items() if net == "GND"}
    assert lrf.PORT_4L == {"signal_layer": "In2.Cu", "ref_layer": "B.Cu"}


def test_two_layer_control_is_the_plane_pair(lrf, expected):
    """The 2-layer leg's control is SR-91's own unfenced plane pair: VCC on
    F.Cu over GND on B.Cu, the same plates."""
    text = (EX / expected["legs"]["2l"]["control"]).read_text()
    assert '(net_name "VCC") (layer "F.Cu")' in text
    assert '(net_name "GND") (layer "B.Cu")' in text
    assert expected["legs"]["2l"]["stack"] == [["F.Cu", "VCC"], ["B.Cu", "GND"]]


@requires_openems_bindings
def test_exporter_carves_every_antipad():
    """Bindings-gated (not solver): every ring via gets its VCC anti-pad
    and no fill path hides them (the zones carry no ``filled_polygon``)."""
    from kicad_mcp.openems.export import export_to_csxcad
    for name in ("live_rail_fence_2l.kicad_pcb", "live_rail_fence_4l.kicad_pcb"):
        s = export_to_csxcad(EX / name).summary
        assert s["vias"] == 38 and s["via_antipads"] == 38, name
        assert s["pour_geometry"]["mode"] == "outline", name


# --- solver tier: the live-rail ring is not an electric wall ------------------

@pytest.mark.openems
@requires_openems_bindings
@pytest.mark.parametrize("leg", ["2l", "4l"])
def test_live_rail_fence_keeps_the_open_edge_fundamental(expected, leg):
    """STUDY GATE (#244): a GND ring that only passes *through* the VCC plane
    cannot hold E_z = 0 at the VCC edge, so the open-edge f10 survives —
    the opposite of the grounded SR-91 result, where nothing modal resonated
    below 1.87× f10. The fenced fundamental sits near f10 (180 k, PEC box:
    2.4 % below on 4L, 0.8 % below on 2L; 2.4 % below on both in the study's
    MUR box; at 540 k, where the window's sidelobes no longer pull it, 2L
    reads 0.6 % above and 4L 0.8 % below); the bar is a modal peak within
    f10 ± 6 %.

    Settings are SR-91's fenced ones (f_max 4 GHz, λ/55, 2 mm of air above)
    but **180 k** timesteps, not 120 k: the anti-pad gap's fine cells
    stretch the excitation to ~52 k timesteps, and 120 k (2.3×) fails the
    health check's ≥3× rule (``under_integrated``). Solved in a closed PEC
    box, 2 mm above and below, since #522: the study's MUR 2/0.5 mm box
    diverges past ~230 k steps. ~10-15 min per leg.
    """
    from kicad_mcp.openems.cavity import run_cavity_point
    from tests._fdtd_gate_health import health_record, run_health_misses

    spec = expected["legs"][leg]
    f10 = expected["closed_form"]["open_edge_modes"][0]["f_hz"]
    run = run_cavity_point(EX / spec["fenced"], port_at_mm=expected["fdtd_port"]["at_mm"],
                           signal_layer=spec["port"]["signal_layer"],
                           ref_layer=spec["port"]["ref_layer"],
                           f_max_hz=4e9, n_freq=1001, n_peaks=6, lambda_frac=55,
                           nr_timesteps=180_000, search_lo_hz=1.0e9, search_hi_hz=3.4e9,
                           z_air_above_mm=2.0, z_air_below_mm=2.0,
                           boundary="PEC")
    assert run["ok"], run.get("error")
    # #522: PEC, not MUR. Under MUR in the 2/0.5 mm box the 2L leg is bounded
    # over 180 k steps but diverges past ~230 k (at 3x its energy ends 246 dB
    # over the excitation peak, as #431's cavity and the via fence run away).
    # In the PEC box both legs ring down (final -3.5 / -4.4 dB at 180 k,
    # -8.1 / -8.0 dB at 540 k, no growth on either) and
    # keep the same mode ladder: 4L's peaks match the MUR ones to the printed
    # digit, 2L's move up 1.2-2 % (f10 1.3948 -> 1.4182 GHz, 11.95 ohm) with
    # the lower lid 2 mm away instead of 0.5 mm.
    # Grade the run before reading a number off it (SR-3352's gate rule). One
    # reason is set aside: a lossless closed cavity reads S11 about +1 dB at
    # its poles (energy left in the box at the window's end) while its poles
    # stay put — the resonator reading #283 grades cavity gates by, without
    # a passivity ceiling.
    misses = [m for m in run_health_misses(run["result"])
              if not m.startswith("non-passive S-parameters")]
    assert not misses, (misses, health_record(run["result"]))
    peaks = run["peaks"]
    assert peaks, "no |Z_in| peaks in [1, 3.4] GHz"
    # The open-edge fundamental is still there (it was deleted on the grounded
    # pair), and it is a modal peak, not one of the weak 2-3 ohm box/port
    # artefacts every run carries (1.07-1.11 / 1.96-2.04 GHz here, window
    # sidelobes of the real modes): at least half the height of the band's
    # strongest peak (PEC: 0.68 on 2L, 0.69 on 4L; MUR was 0.72 / 0.69).
    near = [p for p in peaks if abs(p["f_hz"] - f10) <= 0.06 * f10]
    assert near, peaks
    tallest = max(p["z_ohm"] for p in peaks)
    assert max(p["z_ohm"] for p in near) >= 0.5 * tallest, peaks
