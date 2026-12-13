"""SR-1710 — the flag-naming label grazed a foreign wire 1.27 mm beside V-.

On opamp_noninverting and opamp_sallen_key the V- net is an op-amp pin's
3.81 mm dog-leg plus a vertical run down to a cap, and a FOREIGN wire runs
parallel one grid step (1.27 mm) beside that vertical run. Every candidate on
the run grazes the foreign wire; the one clear anchor is one grid step along
the dog-leg, which the 2.54 mm interior pitch never sampled — and, when it was
offered, the cost priced the label's text beside the net's OWN vertical wire,
which the scorer never does (``pair_classify._wire_x_label``: same-net is
legitimate). The geometry below is the sallen-key V- net in the candidate
frame, measured on main.
"""
from __future__ import annotations

from types import SimpleNamespace

from kicad_mcp.authoring.sch_gd.ir import PowerSym, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import _label_bbox
from kicad_mcp.authoring.sch_gd.pwr_flag_naming import (
    _grid_half_up,
    _half_step_points,
    _overlap,
    _wire_boxes,
    name_flag_only_nets,
)

FLAG = "power:PWR_FLAG"
FOREIGN = WireSeg(a=(149.86, 121.92), b=(149.86, 153.67), net="INV")


def _sallen_key_v_minus():
    geo = SimpleNamespace(
        power_symbols=[PowerSym(at=(154.94, 127.0), net="V-", sym_at=(154.94, 127.0),
                                lib=FLAG)],
        wires=[WireSeg(a=(154.94, 127.0), b=(151.13, 127.0), net="V-"),
               WireSeg(a=(151.13, 127.0), b=(151.13, 133.35), net="V-"),
               FOREIGN],
        labels=[], flag_named_nets=frozenset())
    circuit = SimpleNamespace(nets=[SimpleNamespace(
        name="V-", nodes=[("U1", "4"), ("Cvn", "1")])])
    pins = {("U1", "4"): (154.94, 127.0), ("Cvn", "1"): (151.13, 133.35)}
    outward = {("U1", "4"): (0.0, 1.0), ("Cvn", "1"): (-1.0, 0.0)}
    bodies = {"U1": (144.78, 104.14, 165.1, 124.46), "Cvn": (152.4, 131.45, 156.21, 135.25)}
    return geo, circuit, pins, outward, bodies


def test_v_minus_label_clears_the_foreign_wire_one_grid_step_along_the_dog_leg():
    geo, circuit, pins, outward, bodies = _sallen_key_v_minus()
    name_flag_only_nets(geo, circuit, lambda r, p: pins.get((r, p)),
                        lambda r, p: outward[(r, p)], ref_bboxes=bodies)
    (lab,) = geo.labels
    assert lab.at == (152.4, 127.0)
    bb = _label_bbox("V-", lab.at, round(lab.rotation), lab.justify or "left")
    (foreign_box,) = _wire_boxes(SimpleNamespace(wires=[FOREIGN]), lab.at)
    assert _overlap(bb, foreign_box) == 0.0
    # the anchor is a wire END (the dog-leg was split there), so it bonds
    ends = {w.a for w in geo.wires} | {w.b for w in geo.wires}
    assert lab.at in ends


def test_own_net_wires_are_not_priced_but_foreign_ones_are():
    geo, *_ = _sallen_key_v_minus()
    at = (152.4, 127.0)
    own_excluded = _wire_boxes(geo, at, "V-")
    assert len(own_excluded) == 1                      # only the foreign wire
    assert len(_wire_boxes(geo, at)) == 2              # the legacy, net-blind call


def test_half_steps_are_on_grid_and_skip_points_already_offered():
    geo, *_ = _sallen_key_v_minus()
    pts = [p for p, _ow in _half_step_points(geo, "V-", taken=[(151.13, 129.54)])]
    assert (152.4, 127.0) in pts and (153.67, 127.0) in pts
    assert (151.13, 129.54) not in pts                 # already a 2.54 mm candidate
    assert (151.13, 128.27) in pts
    for x, y in pts:
        assert abs(x / 1.27 - round(x / 1.27)) < 1e-6
        assert abs(y / 1.27 - round(y / 1.27)) < 1e-6


def test_grid_snap_rounds_a_half_step_up_not_to_even():
    # SR-1531: 86.5 grid steps must not be banker's-rounded down to 86.
    assert _grid_half_up(109.855) == round(87 * 1.27, 4)
    assert _grid_half_up(0.635) == 1.27
    assert _grid_half_up(152.4) == 152.4


# --- window_comparator VREF: one pin, flag on its tip (the stub lever) --------

def _one_pin_flag_net(foreign=()):
    """window_comparator's VREF in the candidate frame: R1.1's tip faces up,
    the flag stands on it already turned outward (rot 0, diamond above)."""
    tip = (116.84, 93.98)
    geo = SimpleNamespace(
        power_symbols=[PowerSym(at=tip, net="VREF", sym_at=tip, outward=(0.0, -1.0),
                                rotation=0.0, lib=FLAG)],
        wires=list(foreign), labels=[], flag_named_nets=frozenset())
    circuit = SimpleNamespace(nets=[SimpleNamespace(name="VREF", nodes=[("R1", "1")])])
    pins = {("R1", "1"): tip}
    bodies = {"R1": (115.84, 95.25, 117.84, 102.87)}
    return geo, circuit, pins, bodies, tip


def _name(geo, circuit, pins, bodies):
    name_flag_only_nets(geo, circuit, lambda r, p: pins.get((r, p)),
                        lambda r, p: (0.0, -1.0), ref_bboxes=bodies)


def test_one_pin_flag_moves_out_on_a_stub_and_the_label_clears_it():
    from kicad_mcp.authoring.sch.label_geometry import bboxes_for_power_symbol_rotations
    geo, circuit, pins, bodies, tip = _one_pin_flag_net()
    _name(geo, circuit, pins, bodies)
    (ps,) = geo.power_symbols
    end = (116.84, 91.44)                        # two grid steps out, on grid
    assert ps.sym_at == end and ps.stub[0] == tip and ps.stub[-1] == end
    assert ps.rotation == 0.0                    # diamond stands away from R1
    (lab,) = geo.labels
    assert lab.at in ps.stub                     # bonded on the stub
    flag_box = bboxes_for_power_symbol_rotations("VREF", end,
                                                 lib_id=FLAG)[int(ps.rotation)]
    bb = _label_bbox("VREF", lab.at, round(lab.rotation), lab.justify or "left")
    assert _overlap(bb, flag_box) == 0.0


def test_stub_is_refused_when_it_would_land_on_a_foreign_wire():
    # a foreign wire across the stub's path: the flag stays coincident
    foreign = WireSeg(a=(110.0, 92.71), b=(125.0, 92.71), net="OTHER")
    geo, circuit, pins, bodies, tip = _one_pin_flag_net([foreign])
    _name(geo, circuit, pins, bodies)
    (ps,) = geo.power_symbols
    assert ps.sym_at == tip and not ps.stub
