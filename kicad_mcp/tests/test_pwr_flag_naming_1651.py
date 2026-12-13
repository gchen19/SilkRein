"""SR-1651 follow-up — where the "flag needs a name" label goes.

A label bonded on the flag's own point at an op-amp power-pin tip lays its
2.54 mm connection pad back over the pin name (``label_over_pin_text`` on every
op-amp V+/V-), and a rot-0 label at a downward pin read UP into the pin. These
pin the anchor choice and the text direction (SR-192: direction comes from
``justify`` at vertical rotations too).
"""
from __future__ import annotations

from types import SimpleNamespace

from kicad_mcp.authoring.sch_gd.ir import LabelGlyph, PowerSym, WireSeg
from kicad_mcp.authoring.sch_gd.pwr_flag_naming import _orientations, name_flag_only_nets

FLAG = "power:PWR_FLAG"


def _geo(power_symbols, wires=(), labels=()):
    return SimpleNamespace(power_symbols=list(power_symbols), wires=list(wires),
                           labels=list(labels), flag_named_nets=frozenset())


def _circuit(**nets):
    return SimpleNamespace(nets=[SimpleNamespace(name=n, nodes=nodes)
                                 for n, nodes in nets.items()])


def _run(geo, circuit, pins, outward, ref_bboxes=None):
    name_flag_only_nets(geo, circuit, lambda r, p: pins.get((r, p)),
                        lambda r, p: outward[(r, p)], ref_bboxes=ref_bboxes)


def test_outward_text_direction_comes_from_justify():
    # KiCad draws rot 270 + justify left UPWARD (the old "V-" read into its own
    # pin); down needs justify right, left needs rot 180 + justify right.
    assert _orientations((0.0, 1.0))[0] == (270.0, "right")
    assert _orientations((0.0, -1.0))[0] == (90.0, "")
    assert _orientations((-1.0, 0.0))[0] == (180.0, "right")
    assert _orientations((1.0, 0.0))[0] == (0.0, "")
    assert len(set(_orientations((0.0, 1.0)))) == 4


def test_repair_labels_are_tagged_so_the_port_lever_still_sees_a_dropped_port():
    # SR-1651: _dropped_port_nets reads every label, so an untagged repair label
    # disarmed the port_labels lever on 3 op-amps and shipped a worse sheet.
    geo = _geo([PowerSym(at=(50.0, 50.0), net="V-", sym_at=(50.0, 50.0), lib=FLAG)])
    _run(geo, _circuit(**{"V-": [("U1", "4")]}), {("U1", "4"): (50.0, 50.0)},
         {("U1", "4"): (0.0, 1.0)})
    assert geo.flag_named_nets == frozenset({"V-"})


def test_already_named_net_gets_no_second_label():
    geo = _geo([PowerSym(at=(50.0, 50.0), net="VIN", sym_at=(50.0, 50.0), lib=FLAG)],
               labels=[LabelGlyph(at=(10.0, 10.0), net="VIN")])
    _run(geo, _circuit(VIN=[("U1", "3")]), {("U1", "3"): (50.0, 50.0)},
         {("U1", "3"): (-1.0, 0.0)})
    assert len(geo.labels) == 1


def test_blocked_flag_point_moves_the_label_to_a_clear_member_pin():
    # A body box swallows every orientation at the flag's pin tip; the net's
    # other pin (C1.1, far away) is clear, so the label goes there.
    geo = _geo([PowerSym(at=(50.0, 50.0), net="V-", sym_at=(50.0, 50.0), lib=FLAG)],
               wires=[WireSeg(a=(50.0, 50.0), b=(80.0, 50.0), net="V-")])
    pins = {("U1", "4"): (50.0, 50.0), ("C1", "1"): (80.0, 50.0)}
    outward = {("U1", "4"): (0.0, 1.0), ("C1", "1"): (1.0, 0.0)}
    _run(geo, _circuit(**{"V-": [("U1", "4"), ("C1", "1")]}), pins, outward,
         ref_bboxes={"U1": (40.0, 40.0, 60.0, 60.0)})
    (lab,) = geo.labels
    assert lab.at == (80.0, 50.0)
    assert (lab.rotation, lab.justify) == (0.0, "")       # text +X, off the body


def test_label_inside_a_wire_splits_it_so_the_anchor_is_a_wire_end():
    # Both ends are blocked (bodies at each end); only the inside of the wire is
    # clear — the label lands there and the wire is split at it.
    geo = _geo([PowerSym(at=(0.0, 0.0), net="N", sym_at=(0.0, 0.0), lib=FLAG)],
               wires=[WireSeg(a=(0.0, 0.0), b=(20.32, 0.0), net="N")])
    pins = {("A", "1"): (0.0, 0.0), ("B", "1"): (20.32, 0.0)}
    outward = {("A", "1"): (-1.0, 0.0), ("B", "1"): (1.0, 0.0)}
    _run(geo, _circuit(N=[("A", "1"), ("B", "1")]), pins, outward,
         ref_bboxes={"A": (-8.0, -8.0, 4.0, 8.0), "B": (16.0, -8.0, 28.0, 8.0)})
    (lab,) = geo.labels
    assert 4.0 < lab.at[0] < 16.0 and lab.at[1] == 0.0
    ends = {w.a for w in geo.wires} | {w.b for w in geo.wires}
    assert lab.at in ends and len(geo.wires) == 2
