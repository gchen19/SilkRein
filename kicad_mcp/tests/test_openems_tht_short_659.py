"""#659 on the real engine: a plated pad's barrel shorts what it joins.

A 12 mm microstrip, grounded at its far end only. Shorter than a quarter wave it is an
inductor there and a capacitor when it is open, so the sign of its reactance says whether
the barrel is in the solve.
"""
from __future__ import annotations

import pytest

pytest.importorskip("CSXCAD")
from silkrein.em.openems.run_ports import simulate_ports

from tests._fdtd_gate_health import grade_every_run
from tests.test_openems_tht_pads_659 import _board, _pad, _pour

pytestmark = pytest.mark.openems

END = (16.0, 6.0)
LINE = '(segment (start 4 6) (end 16 6) (width 0.8) (layer "F.Cu") (net 2))'
VIA = f'(via (at {END[0]} {END[1]}) (size 1.2) (drill 0.6) (layers "F.Cu" "B.Cu") (net 2))'
GND = '(net 2 "GND")'


def _reactance(tmp_path, *items):
    """Im Zin at 2.45 GHz, ohm."""
    pcb = _board(tmp_path, LINE, _pour("B.Cu", filled=True), *items)
    r = simulate_ports(pcb, [{"at": [4.0, 6.0], "width_mm": 0.8, "axis": "x"}], draw_pads=True,
                       f_max_hz=5e9, resolution_mm=0.5, pin_via_lines=True)
    assert r["ok"], r
    z = r["z_in_freq_ohm"]
    return min(zip(z["freq_hz"], z["im"], strict=True), key=lambda p: abs(p[0] - 2.45e9))[1]


def test_a_line_grounded_through_a_plated_pad_is_shorted(tmp_path, monkeypatch):
    grade_every_run(monkeypatch)
    open_end = _reactance(tmp_path)
    via = _reactance(tmp_path, VIA)
    got = {}
    for name, pad in {
            "round": _pad("circle", at=END, size=(1.2, 1.2), net=GND),
            "square": _pad("rect", at=END, size=(1.2, 1.2), net=GND),
            "slot": _pad("oval", at=END, size=(1.2, 2.2), drill="oval 0.6 1.6", net=GND)}.items():
        got[name] = _reactance(tmp_path, pad)
    print("open", open_end, "via", via, got)
    assert open_end < 0 < via
    # the same primitives on the same mesh: what is left (0.06 %) is where the run stops,
    # which the engine decides on a wall-clock sample of the energy
    assert got["round"] == pytest.approx(via, rel=0.005)
    assert got["square"] == pytest.approx(via, rel=0.05)
    assert got["slot"] == pytest.approx(via, rel=0.1)      # 0.5 mm nearer the port
