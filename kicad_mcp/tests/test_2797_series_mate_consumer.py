"""SR-2797 — a two-terminal mate in SERIES with a cap's rail is not its consumer.

``decoupler_snap._tiered_consumer``'s subsystem tier returned the first mate in
net-node order whatever it was. On bga100_stm32f103 the bulk caps C7 and C11
(no ``decouples``) shared a layout group with the ferrite bead L1, resolved to
it, and were drawn beside a header about 100 mm from U1.

The rule held here (``_past_a_series_mate``): a mate with two terminals, the
other one on a different non-ground net, only passes the rail through. It
yields to a chip that has a ``power_in`` pin on the rail, and to nothing else:

* a sibling cap is not in series (SR-2326's cap-only block is unchanged);
* a chip whose pin on the rail is an output or a sense input is not supplied
  by it (a regulator's own output rail keeps its caps by the inductor), which
  is what keeps the 101 emit goldens where they are;
* without a catalog there are no pin types and the mate stands;
* build_sch's placement-ranked picks never reach the rule.

The undeclared caps then join the row SR-2705 makes of the caps that name
adjacent pins, instead of landing in its lane.
"""
from __future__ import annotations

import itertools
import json
import warnings
from dataclasses import replace
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb.spec_model import PartSpec
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.placement.decoupler_snap import (
    DECLARED_BANK_LANE_MM,
    DECLARED_BANK_PITCH_MM,
    DECOUPLER_PROXIMITY_MM,
    _pin_count_per_ref,
    _resolve_consumer,
    _row_out_declared_bank,
    snap_decouplers_to_consumers,
)
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog

_BGA = (Path(__file__).resolve().parent / "datasets" / "bga_2549"
        / "bga100_stm32f103.spec.json")
_LDO = "Regulator_Linear:AMS1117-3.3"      # 1 GND, 2 VO (power_out), 3 VI (power_in)


class _Net:
    def __init__(self, name, nodes):
        self.name, self.nodes = name, nodes


def _part(ref, sub="blk", symbol="Device:R", at=(0.0, 0.0)):
    return PartSpec(ref=ref, value="x", footprint="fp", symbol=symbol,
                    at_mm=at, subsystem=sub)


def _catalog():
    cat = SymbolCatalog()
    try:
        cat.pin_type(_LDO, "3")
        cat.pin_local("MCU_ST_STM32F1:STM32F103VBHx", "D2")
    except Exception:
        pytest.skip("stock KiCad symbol library not installed")
    return cat


def _series(rail_pin):
    """C1 and the bead L1 in one block; the chip U1 (an LDO symbol) outside it,
    on the cap's rail by ``rail_pin``. L1's other end is a net of its own."""
    parts = {"U1": _part("U1", sub="chip", symbol=_LDO),
             "L1": _part("L1", symbol="Device:FerriteBead"),
             "C1": _part("C1", symbol="Device:C")}
    other = "2" if rail_pin == "3" else "3"
    nets = [_Net("RAIL", [("U1", rail_pin), ("C1", "1"), ("L1", "1")]),
            _Net("FILT", [("L1", "2"), ("U1", other)]),
            _Net("GND", [("U1", "1"), ("C1", "2")])]
    return parts, nets, _pin_count_per_ref(nets)


@pytest.mark.parametrize("kw", [{"stable_order": True},
                                {"stable_order": True, "prefer_ic": True},
                                {"prefer_ic": True}])
def test_a_series_mate_yields_to_the_chip_the_rail_supplies(kw):
    cat = _catalog()
    parts, nets, pc = _series("3")                       # RAIL is U1's VI
    assert _resolve_consumer("C1", "blk", nets, pc, parts, **kw) == "L1"      # main
    assert _resolve_consumer("C1", "blk", nets, pc, parts, catalog=cat, **kw) == "U1"


@pytest.mark.parametrize("kw", [{"stable_order": True},
                                {"stable_order": True, "prefer_ic": True}])
def test_a_chip_that_drives_the_rail_does_not_take_the_cap(kw):
    """RAIL is the regulator's OUTPUT: the cap stays with the series part, as
    an output cap stays with its inductor."""
    cat = _catalog()
    parts, nets, pc = _series("2")                       # RAIL is U1's VO
    assert _resolve_consumer("C1", "blk", nets, pc, parts, catalog=cat, **kw) == "L1"


def test_a_sibling_cap_is_not_a_series_mate():
    cat = _catalog()
    parts = {"U1": _part("U1", sub="chip", symbol=_LDO),
             "C1": _part("C1", symbol="Device:C"), "C2": _part("C2", symbol="Device:C")}
    nets = [_Net("RAIL", [("U1", "3"), ("C2", "1"), ("C1", "1")]),
            _Net("OUT", [("U1", "2")]),
            _Net("GND", [("U1", "1"), ("C1", "2"), ("C2", "2")])]
    pc = _pin_count_per_ref(nets)
    assert _resolve_consumer("C1", "blk", nets, pc, parts, catalog=cat,
                             stable_order=True) == "C2"


def test_a_supplied_chip_in_the_caps_own_block_is_preferred():
    cat = _catalog()
    parts, nets, pc = _series("3")
    parts["U2"] = _part("U2", sub="blk", symbol=_LDO)
    nets[0].nodes.append(("U2", "3"))                    # after L1 in net order
    nets.append(_Net("O2", [("U2", "2")]))
    nets[2].nodes.append(("U2", "1"))
    pc = _pin_count_per_ref(nets)
    assert _resolve_consumer("C1", "blk", nets, pc, parts, catalog=cat,
                             stable_order=True) == "U2"


def test_the_placement_ranked_pick_is_unchanged():
    """build_sch's snap (``stable_order=False`` with positions) ranks the mates
    by distance and never reaches the rule."""
    cat = _catalog()
    parts, nets, pc = _series("3")
    positions = {"U1": [0.0, 0.0], "L1": [50.0, 0.0], "C1": [52.0, 0.0]}
    assert _resolve_consumer("C1", "blk", nets, pc, parts, positions=positions,
                             catalog=cat) == "L1"


# ---- on the real fixture -----------------------------------------------------

def _bga():
    """bga100 as the sch_gd pipeline hands it to the resolver (measured on a
    full build): the +3V3 caps, the bead L1 and the pull-up R5 in one layout
    group, U1 outside it, and every net's caps after its other parts, so L1 is
    the first mate of C7 and C11 in net-node order."""
    cat = _catalog()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        c = parse_spec(json.loads(_BGA.read_text()), strict=False)
    rail = {"L1", "R5", "C11", *(f"C{n}" for n in range(1, 8))}
    for net in c.nets:
        net.nodes.sort(key=lambda n: n[0].startswith("C"))
    parts = {}
    for i, p in enumerate(c.parts):
        at = (100.0, 150.0) if p.ref == "U1" else (300.0 + 10.16 * i, 40.0)
        parts[p.ref] = replace(p, at_mm=at, layout_group="rail" if p.ref in rail else None)
    return c.nets, parts, cat


def test_bga100_bulk_caps_resolve_to_the_mcu():
    nets, parts, cat = _bga()
    pc = _pin_count_per_ref(nets)
    for ref in ("C7", "C11"):
        assert _resolve_consumer(ref, "rail", nets, pc, parts,
                                 stable_order=True) == "L1"                    # main
        assert _resolve_consumer(ref, "rail", nets, pc, parts, stable_order=True,
                                 catalog=cat) == "U1"
        assert _resolve_consumer(ref, "rail", nets, pc, parts, prefer_ic=True,
                                 catalog=cat) == "U1"


def test_bga100_bulk_caps_join_the_row_of_declared_caps():
    """Eight caps in one row above U1's VDD balls: the six that name a ball in
    ball order, C7 and C11 after the cap whose ball the snap gave them."""
    from kicad_mcp.authoring.sch.geometry import pin_world_position
    nets, parts, cat = _bga()
    declared = {r: p.decouples.partition(".")[2] for r, p in parts.items() if p.decouples}
    positions = {r: [p.at_mm[0], p.at_mm[1]] for r, p in parts.items()}
    snap_decouplers_to_consumers(positions, list(parts), parts, nets, {},
                                 half_extents={}, catalog=cat, stable_order=True)
    caps = [*declared, "C7", "C11"]
    tip_y = pin_world_position(parts["U1"], "D2", cat)[1]
    assert [positions[r][1] for r in caps] == pytest.approx(
        [tip_y - DECOUPLER_PROXIMITY_MM - DECLARED_BANK_LANE_MM] * 8)
    row = sorted(caps, key=lambda r: positions[r][0])
    xs = [positions[r][0] for r in row]
    assert [b - a for a, b in itertools.pairwise(xs)] == pytest.approx(
        [DECLARED_BANK_PITCH_MM] * 7)
    ball_x = {r: pin_world_position(parts["U1"], b, cat)[0] for r, b in declared.items()}
    assert [r for r in row if r in declared] == sorted(declared, key=lambda r: ball_x[r])


def test_an_undeclared_cap_joins_only_a_row_on_its_own_edge():
    top = [((0.0, 50.0), (0.0, -1.0)), ((2.54, 50.0), (0.0, -1.0))]
    pins = [*top, ((-10.0, 60.0), (-1.0, 0.0))]
    positions = {"C1": [0.0, 44.0], "C2": [2.54, 44.0], "C3": [2.54, 39.0],
                 "C4": [-16.0, 60.0]}
    _row_out_declared_bank({"C1": 0, "C2": 1}, pins, positions, {},
                           {"C1": 0, "C2": 1, "C3": 1, "C4": 2})
    assert positions["C4"] == [-16.0, 60.0]                       # other edge
    y = 50.0 - DECOUPLER_PROXIMITY_MM - DECLARED_BANK_LANE_MM
    assert [positions[r] for r in ("C1", "C2", "C3")] == [
        pytest.approx([1.27 + k * DECLARED_BANK_PITCH_MM, y]) for k in (-1, 0, 1)]


def test_no_declared_row_no_join():
    """Without two declared caps closer than the pitch nothing is rowed."""
    pins = [((0.0, 50.0), (0.0, -1.0))]
    positions = {"C1": [0.0, 44.0], "C3": [5.0, 44.0]}
    before = {r: list(xy) for r, xy in positions.items()}
    _row_out_declared_bank({"C1": 0}, pins, positions, {}, {"C1": 0, "C3": 0})
    assert positions == before
