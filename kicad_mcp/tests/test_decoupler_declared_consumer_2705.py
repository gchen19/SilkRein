"""SR-2705 — a cap's ``decouples`` field names its consumer for the sch_gd snap.

bga100_stm32f103's six 100 nF caps each carry ``decouples: "U1.<ball>"``. The
orientation and alignment passes read the field; the snap
(``decoupler_snap._resolve_consumer`` / ``_snap_pin_aware``) and the
de-collision's outward axis (``decoupler._decoupler_outward_axes``) did not, so
all six resolved to the ferrite bead L1 that shared their layout group and were
drawn as a row about 100 mm from U1's VDD pins.

Held here: the declared consumer wins over both tiers in every resolution mode,
the snap seats a declaring cap at the pin it names, caps naming a run of
adjacent pins become a row in pin order, and a declaration that cannot be drawn
falls back to the tiers unchanged.
"""
from __future__ import annotations

import itertools
import json
import warnings
from pathlib import Path
from types import SimpleNamespace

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
    declared_consumer,
    snap_decouplers_to_consumers,
)
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_gd.layer2_templates.decoupler import _decoupler_outward_axes

_MODES = [(True, False), (True, True), (False, True), (False, False)]
_BGA = (Path(__file__).resolve().parent / "datasets" / "bga_2549"
        / "bga100_stm32f103.spec.json")


class _Net:
    def __init__(self, name, nodes):
        self.name, self.nodes = name, nodes


def _part(ref, sub="blk", decouples=None, symbol="Device:R", at=(0.0, 0.0)):
    return PartSpec(ref=ref, value="x", footprint="fp", symbol=symbol,
                    at_mm=at, subsystem=sub, decouples=decouples)


def _bead_first(decouples):
    """The SR-2705 shape: the bead L1 shares C1's block and comes first in
    net-node order among its mates; the chip U1 is in another block."""
    parts = {"U1": _part("U1", sub="chip"), "L1": _part("L1"),
             "C1": _part("C1", decouples=decouples)}
    nets = [_Net("+3V3", [("U1", "D2"), ("U1", "F4"), ("C1", "1"), ("L1", "1")]),
            _Net("VDDA", [("L1", "2"), ("U1", "K1")]),
            _Net("GND", [("U1", "E2"), ("C1", "2")])]
    return parts, nets, _pin_count_per_ref(nets)


@pytest.mark.parametrize("stable_order,prefer_ic", _MODES)
def test_a_declared_consumer_beats_the_subsystem_mate(stable_order, prefer_ic):
    parts, nets, pc = _bead_first("U1.D2")
    assert _resolve_consumer("C1", "blk", nets, pc, parts, stable_order=stable_order,
                             prefer_ic=prefer_ic) == "U1"
    assert declared_consumer("C1", nets, parts) == ("U1", "D2")


def test_without_the_field_the_subsystem_mate_still_wins():
    """Part 2 of the issue (a 2-pin passive mate outranked by an IC) is not in
    this change; the undeclared pick is what it was."""
    parts, nets, pc = _bead_first(None)
    assert declared_consumer("C1", nets, parts) is None
    assert _resolve_consumer("C1", "blk", nets, pc, parts, stable_order=True) == "L1"


@pytest.mark.parametrize("decouples,want", [
    ("U1", ("U1", None)),          # no pin named
    ("U1.K1", ("U1", None)),       # a real U1 pin, but not on the shared rail
    ("U9.1", None),                # not on the sheet
    ("C1.1", None),                # itself
])
def test_a_declaration_is_used_only_as_far_as_it_can_be_drawn(decouples, want):
    parts, nets, pc = _bead_first(decouples)
    assert declared_consumer("C1", nets, parts) == want
    assert _resolve_consumer("C1", "blk", nets, pc, parts, stable_order=True) == (
        "U1" if want else "L1")


def test_a_declared_consumer_off_the_caps_rails_is_ignored():
    """``decouples`` names a part the cap shares no non-GND net with: there is
    no pin to draw the cap at, so the tiers decide."""
    parts, nets, _pc = _bead_first("U2.1")
    parts["U2"] = _part("U2", sub="chip")
    nets.append(_Net("VBUS", [("U2", "1"), ("U2", "3")]))
    nets[-2].nodes.append(("U2", "2"))
    assert declared_consumer("C1", nets, parts) is None
    assert _resolve_consumer("C1", "blk", nets, _pin_count_per_ref(nets), parts,
                             stable_order=True) == "L1"


# ---- the snap and the outward axis, on the real fixture ----------------------

def _bga():
    """bga100's parts with the layout group the issue traced: the +3V3 caps and
    the bead L1 in one block, U1 outside it. ``None`` without the stock libs."""
    cat = SymbolCatalog()
    try:
        cat.pin_local("MCU_ST_STM32F1:STM32F103VBHx", "D2")
    except Exception:
        return None
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        c = parse_spec(json.loads(_BGA.read_text()), strict=False)
    from dataclasses import replace
    parts = {}
    for i, p in enumerate(c.parts):
        grp = "rail" if (p.ref == "L1" or p.ref in {f"C{n}" for n in range(1, 8)}
                         or p.ref == "C11") else None
        at = (100.0, 150.0) if p.ref == "U1" else (300.0 + 10.16 * i, 40.0)
        parts[p.ref] = replace(p, at_mm=at, layout_group=grp)
    return SimpleNamespace(parts=list(parts.values()), nets=c.nets), parts, cat


def test_caps_naming_adjacent_balls_become_a_row_in_ball_order():
    """The six VDD balls are 2.54 mm apart on U1's top edge. Seated one per
    ball the caps overlapped five deep, the de-collision scattered them, and
    the full build was refused with six LETHAL rakes of the VDD pin stubs. They
    are a row instead: ball order, one pitch apart, centred on the balls, a lane
    farther out than a lone cap."""
    from kicad_mcp.authoring.sch.geometry import pin_outward_unit, pin_world_position
    got = _bga()
    if got is None:
        pytest.skip("stock KiCad symbol library not installed")
    circuit, parts, cat = got
    declared = {r: p.decouples.partition(".")[2] for r, p in parts.items() if p.decouples}
    assert len(declared) == 6
    positions = {r: [p.at_mm[0], p.at_mm[1]] for r, p in parts.items()}
    snap_decouplers_to_consumers(positions, list(parts), parts, circuit.nets, {},
                                 half_extents={}, catalog=cat, stable_order=True)
    ball_x = {r: pin_world_position(parts["U1"], b, cat)[0] for r, b in declared.items()}
    tip_y = {pin_world_position(parts["U1"], b, cat)[1] for b in declared.values()}
    assert len(tip_y) == 1
    assert {pin_outward_unit(parts["U1"], b, cat) for b in declared.values()} == {(0.0, -1.0)}
    row = sorted(declared, key=lambda r: positions[r][0])
    assert row == sorted(declared, key=lambda r: ball_x[r])       # ball order
    xs = [positions[r][0] for r in row]
    assert [b - a for a, b in itertools.pairwise(xs)] == pytest.approx(
        [DECLARED_BANK_PITCH_MM] * 5)
    assert (xs[0] + xs[-1]) / 2 == pytest.approx(
        (min(ball_x.values()) + max(ball_x.values())) / 2)
    assert [positions[r][1] for r in row] == pytest.approx(
        [tip_y.pop() - DECOUPLER_PROXIMITY_MM - DECLARED_BANK_LANE_MM] * 6)


def _edge_pins(xs):
    """Pins on a top edge (outward up) at the given x."""
    return [((x, 50.0), (0.0, -1.0)) for x in xs]


def test_declared_pins_a_pitch_apart_keep_the_seat_the_snap_gave_them():
    pins = _edge_pins([0.0, DECLARED_BANK_PITCH_MM])
    positions = {"C1": [0.0, 44.0], "C2": [DECLARED_BANK_PITCH_MM, 44.0]}
    before = {r: list(xy) for r, xy in positions.items()}
    _row_out_declared_bank({"C1": 0, "C2": 1}, pins, positions, {})
    assert positions == before


def test_caps_on_different_edges_are_not_rowed_together():
    """four_sided_chip: one declared cap per chip side."""
    pins = [((0.0, 50.0), (0.0, -1.0)), ((1.0, 60.0), (0.0, 1.0)),
            ((-5.0, 55.0), (-1.0, 0.0)), ((5.0, 55.5), (1.0, 0.0))]
    positions = {f"C{i + 1}": [float(i), float(i)] for i in range(4)}
    before = {r: list(xy) for r, xy in positions.items()}
    _row_out_declared_bank({f"C{i + 1}": i for i in range(4)}, pins, positions, {})
    assert positions == before


def test_a_side_edge_bank_rows_along_y():
    pins = [((80.0, 10.0), (1.0, 0.0)), ((80.0, 12.54), (1.0, 0.0))]
    positions = {"C1": [0.0, 0.0], "C2": [0.0, 0.0]}
    _row_out_declared_bank({"C2": 0, "C1": 1}, pins, positions, {})
    x = 80.0 + DECOUPLER_PROXIMITY_MM + DECLARED_BANK_LANE_MM
    assert positions["C2"] == pytest.approx([x, 11.27 - DECLARED_BANK_PITCH_MM / 2])
    assert positions["C1"] == pytest.approx([x, 11.27 + DECLARED_BANK_PITCH_MM / 2])


def test_a_lone_declaring_cap_sits_at_the_pin_it_names():
    """Not the nearest pin and not the least-loaded one: the named one."""
    from kicad_mcp.authoring.sch.geometry import pin_outward_unit, pin_world_position
    got = _bga()
    if got is None:
        pytest.skip("stock KiCad symbol library not installed")
    circuit, parts, cat = got
    from dataclasses import replace
    parts = {r: (replace(p, decouples=None) if r != "C3" else p) for r, p in parts.items()}
    positions = {r: [p.at_mm[0], p.at_mm[1]] for r, p in parts.items()}
    snap_decouplers_to_consumers(positions, list(parts), parts, circuit.nets, {},
                                 half_extents={}, catalog=cat, stable_order=True)
    px, py = pin_world_position(parts["U1"], "F5", cat)
    ox, oy = pin_outward_unit(parts["U1"], "F5", cat)
    assert positions["C3"] == pytest.approx(
        [px + ox * DECOUPLER_PROXIMITY_MM, py + oy * DECOUPLER_PROXIMITY_MM])


def test_the_outward_axis_is_tagged_with_the_named_ball():
    got = _bga()
    if got is None:
        pytest.skip("stock KiCad symbol library not installed")
    circuit, parts, cat = got
    caps = sorted(r for r, p in parts.items() if p.decouples)
    axes = _decoupler_outward_axes(parts, caps, circuit, cat)
    # main: every one of them (-1, 0, 'L1', '1').
    assert {r: axes[r][2:] for r in caps} == {
        r: ("U1", parts[r].decouples.partition(".")[2]) for r in caps}
