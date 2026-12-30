"""Allegro-style Pin Delay / relative propagation delay matching."""
from __future__ import annotations

import math
from pathlib import Path

import pytest
from silkrein.core.analysis.length_match import analyze_length_match
from silkrein.core.analysis.pdn_parse import _parse_pcb
from silkrein.server.tools.signal_integrity import analyze_length_match_tool

NETS = {"D_P": 1, "D_N": 2}


def _pad(ref, x, y, net):
    return (f'(footprint "t:P" (layer "F.Cu") (at {x} {y}) '
            f'(property "Reference" "{ref}" (at 0 0) (layer "F.Fab")) '
            f'(pad "1" smd rect (at 0 0) (size 0.6 0.6) (layers "F.Cu") '
            f'(net {NETS[net]} "{net}")))')


def _seg(x0, y0, x1, y1, net):
    return (f'(segment (start {x0} {y0}) (end {x1} {y1}) (width 0.2) '
            f'(layer "F.Cu") (net {NETS[net]}))')


def _board(tmp_path: Path, n_len: float = 10.0) -> Path:
    items = [
        _pad("J1", 10, 10, "D_P"), _pad("U1", 24, 10, "D_P"),
        _seg(10, 10, 24, 10, "D_P"),
        _pad("J2", 10, 14, "D_N"), _pad("U2", 10 + n_len, 14, "D_N"),
        _seg(10, 14, 10 + n_len, 14, "D_N"),
    ]
    path = tmp_path / "b.kicad_pcb"
    stack = ('(setup (stackup (layer "F.Cu" (type "copper") (thickness 0.04)) '
             '(layer "d1" (type "prepreg") (thickness 0.2) (epsilon_r 4.4)) '
             '(layer "B.Cu" (type "copper") (thickness 0.04))))')
    path.write_text("\n".join([
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))',
        '(layers (0 "F.Cu" signal) (31 "B.Cu" user))',
        stack,
        '(net 0 "")',
        *(f'(net {i} "{n}")' for n, i in NETS.items()),
        *items, ")"]), encoding="utf-8")
    return path


def test_pin_delay_compensates_a_shorter_board_trace(tmp_path):
    pcb = _board(tmp_path)
    groups = {"bus": ["D_P", "D_N"]}
    bare = analyze_length_match(pcb, groups, tolerance_ps=2.0)
    assert bare["all_matched"] is False
    skew = bare["groups"][0]["skew_ps"]
    assert skew > 10.0

    # The shorter net's package is slower by exactly the trace skew: total
    # relative propagation delay now matches even though mm lengths do not.
    compensated = analyze_length_match(pcb, groups, tolerance_ps=2.0,
                                       pin_delay_ps={"D_N": skew})
    assert compensated["all_matched"] is True
    leg = next(row for row in compensated["groups"][0]["legs"]
               if row["net"] == "D_N")
    assert leg["pin_delay_ps"] == skew
    assert compensated["groups"][0]["skew_ps"] <= 2.0


def test_unknown_and_invalid_pin_delays_are_reported(tmp_path):
    pcb = _board(tmp_path)
    got = analyze_length_match(pcb, {"bus": ["D_P", "D_N"]},
                               pin_delay_ps={"NOPE": 40.0, "D_N": -1.0})
    assert any("NOPE" in w for w in got["warnings"])
    assert any("non-negative" in n["why"] for n in got["not_checked"])
    assert all("pin_delay_ps" not in row for row in got["groups"][0]["legs"])


def test_pin_delay_on_solar_charger_usb_pair():
    """Real design + independent propagation calculation (not self-referential skew)."""
    pcb = Path(__file__).resolve().parents[2] / "solar_charger" / "solar_charger.kicad_pcb"
    if not pcb.is_file():
        pytest.skip("solar_charger board not present")
    groups = {"usb": ["Net-(J1-D+-PadA6)", "Net-(J1-D--PadA7)"]}
    base = analyze_length_match_tool(str(pcb), groups, tolerance_ps=2.0)
    got = analyze_length_match_tool(str(pcb), groups, tolerance_ps=2.0,
                                    pin_delay_ps={"Net-(J1-D--PadA7)": 20.0})
    assert base["groups"][0]["skew_ps"] == pytest.approx(0.2, abs=0.05)
    assert got["groups"][0]["skew_ps"] == pytest.approx(20.2, abs=0.05)
    leg = next(r for r in got["groups"][0]["legs"]
               if r["net"] == "Net-(J1-D--PadA7)")
    assert leg["pin_delay_ps"] == 20.0

    # Independent second source: KiCad's own parsed track lengths + elementary
    # Hammerstad microstrip propagation on F.Cu (w=0.2, h=0.1, t=0.035, er=4.5).
    parsed = _parse_pcb(pcb)
    lengths = {}
    for track in parsed["tracks"]:
        name = parsed["net_names"][track.net_id]
        if name in groups["usb"] and track.mid is None:
            lengths[name] = lengths.get(name, 0.0) + math.dist(
                track.start, track.end)
    u, er, t_h = 0.2 / 0.1, 4.5, 0.035 / 0.1
    eps_eff = ((er + 1) / 2 + (er - 1) / 2 * (1 + 12 / u) ** -0.5
               + (er - 1) / 2 * 0.02 * math.sqrt(t_h) / u)
    ps_per_mm = math.sqrt(eps_eff) / (299792458.0 / 1e9)
    manual = abs((lengths[groups["usb"][0]] - lengths[groups["usb"][1]]) * ps_per_mm) + 20.0
    assert got["groups"][0]["skew_ps"] == pytest.approx(manual, abs=0.05)


def test_tool_passes_pin_delay_through(tmp_path):
    pcb = _board(tmp_path)
    bare = analyze_length_match_tool(str(pcb), {"bus": ["D_P", "D_N"]},
                                     tolerance_ps=2.0)
    skew = bare["groups"][0]["skew_ps"]
    got = analyze_length_match_tool(str(pcb), {"bus": ["D_P", "D_N"]},
                                    tolerance_ps=2.0,
                                    pin_delay_ps={"D_N": skew})
    assert got["all_matched"] is True
