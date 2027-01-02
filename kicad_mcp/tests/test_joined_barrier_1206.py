"""#1206 — a coupler or a transformer whose two sides other parts join is no barrier, and the
placement report and the build's warnings name it and what joins it."""

from __future__ import annotations

from dataclasses import replace

import pytest
from silkrein.layout.authoring.pcb.floorplan import solve
from silkrein.layout.authoring.pcb.floorplan.brief import Brief
from silkrein.layout.authoring.pcb.floorplan.cost import State, isolation
from silkrein.layout.authoring.pcb.floorplan.from_circuit import brief_warnings
from silkrein.layout.authoring.pcb.floorplan.intents import Netlist, isolated_sides
from silkrein.layout.authoring.pcb.floorplan.joined import joined_sides

from .test_floorplan_barrier_1206 import flyback
from .test_floorplan_tune_1192 import BUCK, board, chip, two

WOUND = {"symbol": "Transformer:TRANSF1"}


def joined(problem):
    nl = Netlist(problem)
    found = {row["part"]: row["by"] for row in joined_sides(nl)}
    assert not (found and isolated_sides(nl)), "one or the other"
    return found


def y_cap(ref="C9", one="HV", other="GND", value="2.2nF Y1"):
    return two(ref, one, other, value)


def test_a_y_capacitor_from_the_supply_to_the_far_ground_is_named():
    assert joined(flyback("GND", y_cap(), **WOUND)) == {"T1": ["C9"], "U2": ["C9"]}
    assert joined(flyback("GND", **WOUND)) == {}
    # between the two grounds it is known for what it is, and the barrier is there
    assert joined(flyback("GND", y_cap(one="PGND"), **WOUND)) == {}


def test_it_is_in_the_report_and_in_one_warning():
    got = solve(flyback("GND", y_cap(), **WOUND), moves=1500, starts=1)
    assert got.report["isolation"] == {
        "between": None, "mm": None, "wanted_mm": None, "met": None,
        "joined": [{"part": "T1", "by": ["C9"]}, {"part": "U2", "by": ["C9"]}],
    }
    (said,) = brief_warnings(got.report)
    assert said.startswith("isolation: T1, U2 are no barrier") and "joined by C9," in said


@pytest.mark.parametrize(
    ("more", "by"),
    [
        ((y_cap(), y_cap("C8", "HV", "VOUT")), ["C8", "C9"]),
        ((y_cap("C8", "HV", "MID"), y_cap("C9", "MID", "GND")), ["C9"]),
        ((y_cap("C8", "HV", "PE"), y_cap("C9", "PE", "GND"), chip("J3", "PE")), ["C8", "C9"]),
        ((two("R9", "HV", "GND", "4M7"),), ["R9"]),
        ((two("R9", "PGND", "GND", "0R"),), ["R9"]),
        ((two("L9", "PGND", "GND", "10uH"), y_cap()), ["L9", "C9"]),
        ((chip("J3", "PGND", "GND", "FB", footprint="PinHeader"),), ["J3"]),
    ],
    ids=["two", "in-series", "by-way-of-the-earth", "bleeder", "zero-ohm", "coil-and-capacitor",
         "connector"],
)
def test_whatever_joins_the_sides_is_named(more, by):
    assert joined(flyback("GND", *more, **WOUND)) == {"T1": by, "U2": by}


def test_a_regulator_without_a_ground_pin_joins_nothing_and_hides_nothing():
    """An LM317 behind the secondary: three nets and no ground, as an optocoupler might have."""
    more = (
        chip("U5", "VOUT", "3V3", "ADJ", footprint="TO-220"),
        two("R7", "3V3", "ADJ", "240"),
        two("R8", "ADJ", "GND", "390"),
    )
    for how in (y_cap(), two("R9", "PGND", "GND", "0R")):
        assert joined(flyback("GND", *more, how, **WOUND)) == {"T1": [how.ref], "U2": [how.ref]}


def test_an_optocoupler_of_an_unknown_number_is_not_to_blame():
    u2 = flyback().by_ref["U2"]
    p = flyback("GND", y_cap(), **WOUND)
    pads = [replace(q, net="K") if q.net == "GND" else q for q in u2.pads]
    pads = [replace(q, net="E") if q.net == "PGND" else q for q in pads]
    parts = [replace(u2, value="EL3H7", pads=pads) if q.ref == "U2" else q for q in p.parts]
    parts += [chip("U3", "K", "VOUT", "GND"), two("R4", "E", "PGND", "100")]
    assert joined(replace(p, parts=parts)) == {"T1": ["C9"]}


@pytest.mark.parametrize("mains", [chip("J1", "L", "N"), two("RV1", "L", "N")], ids=lambda p: p.ref)
def test_two_secondaries_on_one_ground_are_no_lost_barrier(mains):
    p = (
        mains,
        chip("T1", "L", "N", "A", "GND", "B", "GND2", symbol="Transformer:TRANSF2"),
        two("R1", "A", "GND", "10k"),
        two("R2", "B", "GND2", "10k"),
        two("R3", "GND", "GND2", "0R"),
    )
    nl = Netlist(board(*p))
    assert isolated_sides(nl) and joined_sides(nl) == []


def test_no_part_is_blamed_for_what_the_placer_took_to_be_one_side():
    """The chip with two grounds draws the mains, which has none, to the nearer of them."""
    p = (
        chip("J1", "L", "N", footprint="Terminal"),
        chip("T1", "L", "N", "VSEC", "GND", symbol="Transformer:TRANSF1"),
        two("R1", "VSEC", "GND", "10k"),
        chip("U1", "L", "GND", "X", "GND2"),
        two("R2", "X", "GND2", "10k"),
    )
    assert joined_sides(Netlist(board(*p))) == []


def test_a_resonant_primary_is_one_side():
    """The far end of the winding is held by the resonant capacitor alone."""
    p = (
        chip("J1", "HV", "PGND", footprint="Terminal"),
        two("Q1", "HV", "SW"),
        two("Q2", "SW", "PGND"),
        two("C1", "RES", "PGND", "22nF"),
        chip("T1", "SW", "RES", "VSEC", "GND", symbol="Transformer:TRANSF1"),
        two("D1", "VSEC", "VOUT"),
        chip("J2", "VOUT", "GND", footprint="Terminal"),
        two("R2", "VSEC", "VOUT", "1k"),
    )
    assert joined(board(*p, grounds=("PGND",))) == {}
    assert joined(board(*p, y_cap(), grounds=("PGND",))) == {"T1": ["C9"]}


def test_a_coupler_whose_ground_alone_is_bridged():
    """An isolated bus: what its ground pins are called tells the isolator."""
    def bus(*more):
        pins = ("3V3", "GND::GND1", "TX", "RX", "A", "B", "GND_B::GND2", "5V")
        return board(
            chip("U1", *pins, symbol="Interface_CAN_LIN:ISO1050DUB"),
            chip("J1", "3V3", "GND", "TX", "RX", footprint="PinHeader"),
            chip("J2", "5V", "GND_B", "A", "B", footprint="PinHeader"),
            *more,
        )

    assert joined(bus(two("C1", "3V3", "GND", "100nF"))) == {}
    assert joined(bus(two("R1", "GND", "GND_B", "0R"))) == {"U1": ["R1"]}


def test_a_transformer_by_its_reference_alone_goes_with_a_known_coupler():
    """``T1`` with no word of what it is may be a choke: it is not named by itself."""
    assert joined(flyback("GND", y_cap())) == {"T1": ["C9"], "U2": ["C9"]}
    choke = (
        chip("J1", "IN_P", "IN_N", footprint="Terminal"),
        chip("T1", "IN_P", "IN_N", "24V", "GND"),
        two("C1", "24V", "GND", "10uF"),
        two("C2", "IN_P", "GND", "4.7nF"),
        chip("U1", "24V:power_in", "GND:power_in", "A", "B"),
    )
    assert joined(board(*choke)) == {}
    # nor beside a coupler that something else joins, or nothing
    filtered = (
        chip("J3", "IN_P", "IN_N", footprint="Terminal"),
        chip("T2", "IN_P", "IN_N", "HV", "PGND"),
        two("C8", "IN_P", "PGND", "4.7nF"),
    )
    assert joined_sides(Netlist(flyback("GND", *filtered, **WOUND))) == []
    assert set(joined(flyback("GND", *filtered, y_cap(), **WOUND))) == {"T1", "U2"}


SUPPLY = (
    chip("J1", "12V", "GND", footprint="Terminal"),
    chip("U3", "12V:power_in", "GND:power_in", "5V"),
    two("C1", "12V", "GND", "10uF"),
    two("C2", "5V", "GND", "10uF"),
    chip("U1", "5V:power_in", "GND:power_in", "DRIVE", "SENSE"),
)
NOT_ISOLATED = {
    "relay": (chip("K1", "5V", "COIL", "12V", "LOAD", symbol="Relay:G5LE-1"),
              chip("Q1", "DRIVE", "GND", "COIL"), two("D1", "COIL", "5V"),
              chip("J2", "LOAD", "GND", footprint="Terminal")),
    "relay whose load is on the input connector": (
        chip("K1", "5V", "COIL", "12V", "LOAD", symbol="Relay:G5LE-1"),
        chip("Q1", "DRIVE", "GND", "COIL"),
        chip("J2", "12V", "LOAD", footprint="Terminal")),
    "solid-state relay": (
        chip("U2", "DRIVE", "GND", "12V", "LOAD", symbol="Relay_SolidState:ASSR-1218"),
        chip("J2", "LOAD", "GND", footprint="Terminal")),
    "common-mode choke": (
        chip("T1", "12V", "GND", "VF", "GND_F", footprint="Inductor_SMD:L_CommonMode_Wuerth"),
        two("C5", "VF", "GND", "4.7nF"), chip("J2", "VF", "GND_F", footprint="Terminal")),
    "transistor": (chip("T1", "DRIVE", "GND", "LOAD", symbol="Transistor_BJT:BC547"),
                   chip("J2", "LOAD", "12V", footprint="Terminal"),
                   two("D1", "LOAD", "12V")),
    "dual transistor": (
        chip("T1", "DRIVE", "GND", "LOAD", "12V", symbol="Transistor_FET:IRF7343PBF"),
        chip("J2", "LOAD", "GND", footprint="Terminal")),
    "coupled inductor": (chip("T1", "12V", "SW", "GND", "D"), chip("Q1", "SW", "GND", "DRIVE"),
                         two("C6", "SW", "D", "4.7uF"), two("D2", "D", "VOUT"),
                         chip("J2", "VOUT", "GND", footprint="Terminal")),
    "flyback on one ground": (
        chip("T1", "12V", "SW", "GND", "D", symbol="Transformer:TRANSF1"),
        chip("Q1", "SW", "GND", "DRIVE"), two("D2", "D", "VOUT"), y_cap("C7", "VOUT", "GND", "1uF"),
        two("C8", "SW", "GND", "1nF"), chip("J2", "VOUT", "GND", footprint="Terminal")),
    "gate transformer": (
        chip("U4", "12V:power_in", "GND:power_in", "OA", "OB"),
        chip("T1", "OA", "OB", "G", "SW", symbol="Transformer:TRANSF1"),
        two("R5", "OA", "OB", "1k"),
        chip("Q1", "G", "SW", "12V"), chip("Q2", "DRIVE", "GND", "SW"),
        chip("J2", "SW", "GND", footprint="Terminal")),
    "coupler on one supply": (
        replace(chip("U2", "LED_A", "DRIVE", "GND", "OUT"), value="PC817"),
        two("R1", "5V", "LED_A", "330"), two("R2", "12V", "OUT", "10k"),
        chip("J2", "OUT", "GND", footprint="Terminal")),
    "coupler ahead of an LM317": (
        replace(chip("U2", "LED_A", "LED_K", "GND", "SENSE"), value="PC817"),
        two("R1", "24V", "LED_A", "2k2"), chip("J2", "LED_K", "24V", footprint="Terminal"),
        chip("J3", "24V", "GND", footprint="Terminal"), two("R2", "5V", "SENSE", "10k"),
        chip("U5", "24V", "9V", "ADJ", footprint="TO-220"), two("R7", "9V", "ADJ", "240"),
        two("R8", "ADJ", "GND", "390")),
    "coupler with one ground on both sides": (
        replace(chip("U2", "LED_A", "GND", "GND", "SENSE"), value="PC817"),
        two("R1", "DRIVE", "LED_A", "330"), two("R2", "5V", "SENSE", "10k")),
}


@pytest.mark.parametrize("parts", NOT_ISOLATED.values(), ids=list(NOT_ISOLATED))
def test_a_board_that_is_not_isolated_has_no_such_warning(parts):
    p = board(*SUPPLY, *parts)
    assert joined(p) == {}
    found = isolation(State(p, Brief()))
    assert found is None or "joined" not in found


@pytest.mark.parametrize(
    "relay",
    [chip("K1", "5V", "COIL", "12V", "LOAD", symbol="Relay:G5LE-1"),
     chip("U2", "5V", "COIL", "12V", "LOAD", symbol="Relay_SolidState:ASSR-1218")],
    ids=["coil", "solid-state"],
)
def test_a_relay_is_not_named_where_one_connector_brings_both_supplies(relay):
    p = (
        chip("J1", "5V", "12V", "GND", footprint="Terminal"),
        relay,
        chip("Q1", "DRIVE", "GND", "COIL"),
        chip("U1", "5V:power_in", "GND:power_in", "DRIVE", "X"),
        chip("J2", "LOAD", "12V", footprint="Terminal"),
    )
    assert joined(board(*p)) == {}


def test_a_plain_board_is_as_it_was():
    assert isolation(State(board(*BUCK), Brief())) is None


def test_a_search_does_not_pay_for_the_report(monkeypatch):
    """It grows steeply with the parts of a board, and a search makes several states."""
    from silkrein.layout.authoring.pcb.floorplan import cost
    asked = []
    monkeypatch.setattr(cost, "joined_sides", lambda nl: asked.append(nl) or [])
    state = State(board(*BUCK), Brief())
    assert asked == []
    isolation(state), isolation(state)
    assert len(asked) == 1
