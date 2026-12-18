"""#191: motif PWR_FLAGs reconciled across a sheet (one per net, none on a driven net)."""
from __future__ import annotations

from dataclasses import dataclass

from silkroute.schematic.authoring.sch_gd.ir import PowerSym
from silkroute.schematic.authoring.sch_gd.motif_flag_reconcile import (
    PWR_FLAG,
    driven_nets,
    reconcile_motif_flags,
)


@dataclass
class _Net:
    name: str
    nodes: list


def _flag(net, x=0.0):
    return PowerSym(at=(x, 0.0), net=net, lib=PWR_FLAG)


# Two cascaded op-amp stages: U1's output drives ST1, U2's +IN hangs off it.
PIN_TYPES = {("U1", "1"): "output", ("U1", "3"): "input", ("U1", "8"): "power_in",
             ("U2", "1"): "output", ("U2", "3"): "input", ("U2", "8"): "power_in",
             ("R3", "1"): "passive", ("R1", "1"): "passive"}
NETS = [_Net("VCC", [("U1", "8"), ("U2", "8")]), _Net("IN", [("R1", "1")]),
        _Net("ST1", [("U1", "1"), ("R3", "1")]), _Net("OUT", [("U2", "1")])]


def _pin_type(ref, pad):
    return PIN_TYPES.get((ref, pad))


def test_driven_nets_are_the_ones_with_an_output_pin():
    assert driven_nets(NETS, _pin_type) == {"ST1", "OUT"}


def test_unknown_or_failing_pin_type_is_not_a_driver():
    def boom(ref, pad):
        raise KeyError(ref)
    assert driven_nets(NETS, boom) == set()


def test_cascade_keeps_one_rail_flag_and_drops_the_driven_input_flag():
    # Each stage's motif flags VCC and its own input: stage 2's input is ST1.
    syms = [_flag("VCC", 1), _flag("IN", 2), _flag("VCC", 3), _flag("ST1", 4)]
    kept, dropped = reconcile_motif_flags(syms, {"ST1", "OUT"})
    assert [(s.net, s.at[0]) for s in kept] == [("VCC", 1), ("IN", 2)]
    assert dropped == [{"net": "VCC", "reason": "duplicate"},
                       {"net": "ST1", "reason": "driven_net"}]


def test_sheet_without_either_defect_is_unchanged():
    gnd = PowerSym(at=(0.0, 0.0), net="GND")   # a rail glyph, not a flag
    syms = [_flag("VCC"), gnd, _flag("IN")]
    kept, dropped = reconcile_motif_flags(syms, {"OUT"})
    assert kept == syms and dropped == []


def test_non_flag_glyphs_are_never_dropped():
    gnds = [PowerSym(at=(0.0, 0.0), net="GND"), PowerSym(at=(1.0, 0.0), net="GND")]
    kept, dropped = reconcile_motif_flags(gnds, {"GND"})
    assert kept == gnds and dropped == []
