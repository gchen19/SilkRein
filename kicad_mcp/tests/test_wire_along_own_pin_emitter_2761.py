"""SR-2761 — the emitter stops drawing a net back along a part's own pin.

``sch.wire_along_own_pin`` (SR-2755) reports a wire run from a pin TIP back over the
pin line towards the body, the net turning away at the inner end. The emitter made
it at its corner choices: an L between a pin tip and a point "behind" it (nearer
the body along the pin axis) has one corner ON the pin line, and every consumer of
the orthogonal candidate fan broke the HV/VH tie by fan order. The common trigger
was a cap nudge dragging a wire end with its pin, which leaves a diagonal from the
new tip to the old corner — ``orthogonalize_wires`` then rebuilt the L through the
old tip, inside the moved pin (crystal_damping_r, crystal_lse_32k, i2c_pullup_pair,
dual_ldo_power_tree, adp5052).
``layer1_geometry.pin_retrace`` is the shared key term; these are its units. The
corpus ledger is ``test_wire_along_own_pin_2755._KNOWN``.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd.ir import Geometry, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry import pin_retrace
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_cleanup import orthogonalize_wires

# A horizontal cap pin (on the 1.27 mm grid): tip at TIP, body to its RIGHT, so
# outward is -x.
TIP = (101.6, 50.8)
OUT = (-1.0, 0.0)
# A net point behind the tip and below it — the crystal_damping_r Cl1 -> Cl2 shape.
FAR = (104.14, 58.42)


def _corners(wires):
    return {w.a for w in wires} | {w.b for w in wires}


# --- the key term -----------------------------------------------------------------

def test_retrace_count_names_the_end_that_runs_back_into_its_pin():
    hv = [TIP, (FAR[0], TIP[1]), FAR]          # along the pin first: the defect
    vh = [TIP, (TIP[0], FAR[1]), FAR]          # off the tip first: clean
    assert pin_retrace.retrace_count(hv, esc_a=OUT) == 1
    assert pin_retrace.retrace_count(vh, esc_a=OUT) == 0
    assert pin_retrace.retrace_count(hv, {TIP: OUT}) == 1
    assert pin_retrace.retrace_count(list(reversed(hv)), esc_b=OUT) == 1
    assert pin_retrace.retrace_count(hv) == 0  # no pin named: nothing to see


def test_a_one_grid_step_inside_the_tip_is_under_the_bar():
    """The reporter wants half the pin covered; a 1.27 mm step is not steered
    away from (max38641 grew a parallel same-net run when it was)."""
    step = [TIP, (TIP[0] + 1.27, TIP[1]), (TIP[0] + 1.27, FAR[1])]
    assert pin_retrace.retrace_count(step, esc_a=OUT) == 0
    assert pin_retrace.retrace_count([TIP, (FAR[0], TIP[1]), FAR], esc_a=OUT) == 1


# --- the consumers -----------------------------------------------------------------

def test_orthogonalize_turns_at_the_tip_when_told_the_pins():
    """The dragged-cap diagonal: without the map the L corners at (FAR.x, TIP.y) —
    2.54 mm inside the pin — and with it at (TIP.x, FAR.y)."""
    def run(pin_map):
        g = Geometry(part_poses={}, wires=[WireSeg(a=TIP, b=FAR, net="GND")],
                     labels=[], power_symbols=[], sheet=None)
        assert orthogonalize_wires(g, obstacles=[], pin_outward_at=pin_map) == 1
        return _corners(g.wires)
    assert (FAR[0], TIP[1]) in run(None)                     # the old, byte-identical pick
    assert (TIP[0], FAR[1]) in run({TIP: OUT})
