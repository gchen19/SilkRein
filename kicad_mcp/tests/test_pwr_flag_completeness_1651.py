"""SR-1651 — completeness must also cover INPUT-only nets, and a flag-only net
must be named.

kicad-cli ERC on the 101 routine corpus emits found 9 default sheets with an
ERROR: ``pin_not_driven`` on nets whose pins are all ``input`` (two comparator
inputs, two transistor bases), ``pin_not_connected`` on single-pin interface
nets whose only sheet item was a PWR_FLAG (a flag does not name a net), and
``pin_to_pin`` power shorts where the golden harness omitted the driven set the
ship path passes. These pin the classifier half.
"""
from __future__ import annotations

from types import SimpleNamespace

from kicad_mcp.authoring.sch.pwr_flag_completeness import (
    classify_pwr_flag_nets,
    net_signal_drive_counts,
)


def _net(name, nodes, **kw):
    return SimpleNamespace(name=name, nodes=nodes, **kw)


TYPES = {
    ("U1", "2"): "input", ("U2", "3"): "input", ("Q1", "B"): "input", ("Q2", "B"): "input",
    ("R1", "1"): "passive", ("U1", "1"): "output", ("U3", "8"): "power_in",
    ("U3", "2"): "power_out", ("C1", "1"): "passive", ("J1", "1"): "unspecified",
}


def _t(ref, pad):
    return TYPES.get((ref, pad))


def test_signal_drive_counts():
    assert net_signal_drive_counts([("U1", "2"), ("U2", "3")], _t) == (2, 0)
    assert net_signal_drive_counts([("U1", "2"), ("R1", "1")], _t) == (1, 1)   # passive drives
    assert net_signal_drive_counts([("U1", "2"), ("U1", "1")], _t) == (1, 1)
    # power_in is not a signal input
    assert net_signal_drive_counts([("U3", "8")], _t) == (0, 0)


def test_input_only_nets_need_a_flag():
    d = classify_pwr_flag_nets([
        _net("VIN", [("U1", "2"), ("U2", "3")]),          # window_comparator: two inputs
        _net("DRIVE", [("Q1", "B"), ("Q2", "B")]),        # push_pull_output: two bases
        _net("VSENSE", [("U1", "2")]),                    # single interface input
    ], _t)
    assert d.need == {"VIN", "DRIVE", "VSENSE"}


def test_driven_signal_nets_do_not():
    d = classify_pwr_flag_nets([
        _net("MID", [("U1", "2"), ("R1", "1")]),          # a resistor drives it
        _net("OUT", [("U1", "2"), ("U1", "1")]),          # an output drives it
        _net("X", [("U1", "2"), ("J1", "1")]),            # unspecified counts as a driver
    ], _t)
    assert d.need == set()


def test_power_rule_unchanged():
    d = classify_pwr_flag_nets([
        _net("VCC", [("U3", "8"), ("C1", "1")]),          # power_in + passive: still needs a flag
        _net("+3V3", [("U3", "8"), ("U3", "2")]),         # power_out drives it
        _net("FORCED", [("U3", "2")], pwr_flag=True),
        _net("NOFLAG", [("U3", "8")], pwr_flag=False),
    ], _t)
    assert d.need == {"VCC", "FORCED"}
    assert d.suppress == {"NOFLAG"}
    assert "+3V3" in d.driven
