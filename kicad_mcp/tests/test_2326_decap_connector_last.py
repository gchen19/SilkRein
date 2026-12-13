"""SR-2326 — usb_front_end_c's VBUS cap snapped to the USB-C jack, and the fix's
selection drew the decaps upside down.

Two halves, both pinned here:

1. ``decoupler_snap._resolve_consumer``'s SUBSYSTEM tier returned the first
   subsystem-mate in net-node order. On usb_front_end_c VBUS reads
   J1, J1, J1, J1, U2, C2, so C2 (4.7 uF) resolved to the jack J1 and the snap
   seated it on J1's VBUS pin column: six HARD ``label_over_label``. A connector
   now yields to an IC-like (>=3-pin) non-connector mate in every branch. It
   does NOT yield to a sibling cap: with C1, C2 and J1 alone in a block that
   made the caps each other's consumer (SR-2352's merge, SR-1976's fixture).
2. ``connection_aware_orient`` pointed each decap's supply pad at its consumer
   pin. With C2 above U2 (and C1 above U1's top VDD pin) that is a rot-180 cap:
   GND glyph on top, rail underneath. The selector picked that build, and a
   blind judge preferred main in both orders. The chooser now never points a
   decap's supply pad DOWN; such a cap is stood rail-up instead.
"""
from __future__ import annotations

import warnings
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.pcb.spec_model import PartSpec, layout_group_of
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.placement.decoupler_snap import (
    _pin_count_per_ref,
    _resolve_consumer,
)
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_gd.layer1_geometry import orient as o
from kicad_mcp.authoring.sch_gd.verification import golden


def _picks(fixture: str, ref: str) -> list:
    """The consumer under every resolution mode a caller uses that needs no
    placement: sch_gd's stable order, the orientation pass's ``prefer_ic``,
    and ``prefer_ic`` on the legacy order."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        c = parse_spec(golden.load_spec(fixture), strict=False)
    pbr = {p.ref: p for p in c.parts}
    pc = _pin_count_per_ref(c.nets)
    g = layout_group_of(pbr[ref])
    return [
        _resolve_consumer(ref, g, c.nets, pc, pbr, stable_order=True),
        _resolve_consumer(ref, g, c.nets, pc, pbr, prefer_ic=True, stable_order=True),
        _resolve_consumer(ref, g, c.nets, pc, pbr, prefer_ic=True),
    ]


def test_usb_c_vbus_cap_resolves_to_the_esd_chip_not_the_jack():
    # main: ['J1', 'J1', 'J1']
    assert _picks("usb_front_end_c", "C2") == ["U2", "U2", "U2"]


def test_jack_alone_on_the_rail_is_still_the_consumer():
    # usb_front_end_micro's VBUS is J1 + C2 only: the last resort applies.
    assert _picks("usb_front_end_micro", "C2") == ["J1", "J1", "J1"]


def test_ldo_input_cap_resolves_to_the_regulator():
    # ldo_3v3_board C1 sits on the jack's rail with the LDO; main named J1 in
    # stable order. (Its emit golden is byte-identical either way.)
    assert _picks("ldo_3v3_board", "C1") == ["U1", "U1", "U1"]


class _Net:
    def __init__(self, name, nodes):
        self.name, self.nodes = name, nodes


def _part(ref, sub="blk", role=None):
    return PartSpec(ref=ref, value="x", footprint="fp", symbol="Device:R",
                    at_mm=(0.0, 0.0), subsystem=sub, role=role)


@pytest.mark.parametrize("stable_order,prefer_ic", [
    (True, False), (True, True), (False, True), (False, False)])
def test_connector_listed_first_loses_to_an_ic_mate(stable_order, prefer_ic):
    """The connector is FIRST in net-node order and has the most pins; it
    still loses, by ref prefix and by ``role="connector"`` alike."""
    for conn in (_part("J1"), _part("X1", role="connector")):
        parts = {conn.ref: conn, "U1": _part("U1"), "C1": _part("C1")}
        nets = [_Net("VIN", [(conn.ref, "1"), (conn.ref, "2"), (conn.ref, "3"),
                             ("U1", "1"), ("C1", "1")]),
                _Net("GND", [(conn.ref, "4"), ("U1", "2"), ("C1", "2")]),
                _Net("SIG", [(conn.ref, "5"), (conn.ref, "6"), ("U1", "3")])]
        pc = _pin_count_per_ref(nets)
        got = _resolve_consumer("C1", "blk", nets, pc, parts,
                                stable_order=stable_order, prefer_ic=prefer_ic)
        assert got == "U1", (conn.ref, got)


@pytest.mark.parametrize("stable_order,prefer_ic", [
    (True, False), (True, True), (False, True), (False, False)])
def test_connector_does_not_yield_to_a_sibling_cap(stable_order, prefer_ic):
    """C1, C2 and J1 share the rails in one block, the chip is in another, and
    the jack is first in net-node order: the jack stays C1's consumer.
    Demoting it to "any non-connector" picked C2, and C1/C2 then laid out
    round each other (decap_posed_held_1853, SR-1976)."""
    parts = {"J1": _part("J1"), "C1": _part("C1"), "C2": _part("C2"),
             "U1": _part("U1", sub="chip")}
    nets = [_Net("VDD", [("J1", "1"), ("U1", "2"), ("C1", "1"), ("C2", "1")]),
            _Net("GND", [("J1", "2"), ("U1", "4"), ("C1", "2"), ("C2", "2")])]
    pc = _pin_count_per_ref(nets)
    got = _resolve_consumer("C1", "blk", nets, pc, parts,
                            stable_order=stable_order, prefer_ic=prefer_ic)
    assert got == "J1", got


def _cap(rot=0.0):
    return PartSpec(ref="C1", value="100nF", footprint="0402",
                    symbol="Device:C", at_mm=(0.0, 0.0), rotation_deg=rot)


def test_orient_never_draws_a_decap_gnd_up():
    """Cap ABOVE its consumer pin (chip→cap axis points up, world y down):
    pointing the supply pad at the pin is rot 180 — GND on top. The chooser
    stands it rail-up (rot 0) instead."""
    cat = SymbolCatalog()
    cat.ensure("Device:C")
    assert o.choose_decap_rotation(
        "C1", {"C1": _cap(180.0)}, cat, outward_axis=(0.0, -1.0), supply_pad="1") == 0.0
    # ... and a cap already rail-up gets no proposal at all.
    assert o.choose_orientations(
        {"C1": _cap()}, cat, SimpleNamespace(nets=[]), cap_outward={"C1": (0.0, -1.0, "U1", "1")},
        cap_supply_pad={"C1": "1"}) == {}
    # The same cap below the chip still gets its rail-up rotation.
    assert o.choose_decap_rotation(
        "C1", {"C1": _cap(180.0)}, cat, outward_axis=(0.0, 1.0), supply_pad="1") == 0.0
