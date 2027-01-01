"""#1206 — the floorplan placer sees the barrier of an isolated flyback, and names the domains that
only meet connectors, which it does not measure against each other."""

from __future__ import annotations

from dataclasses import replace

import pytest
from silkrein.layout.authoring.pcb.floorplan import solve
from silkrein.layout.authoring.pcb.floorplan.brief import Brief
from silkrein.layout.authoring.pcb.floorplan.cost import State, isolation
from silkrein.layout.authoring.pcb.floorplan.from_circuit import brief_warnings
from silkrein.layout.authoring.pcb.floorplan.intents import (
    Netlist,
    _shunts,
    bridge_pads,
    isolated_sides,
    unmeasured,
)

from .test_floorplan_tune_1192 import board, chip, two

PRIMARY = {"J1", "C1", "U1", "R1"}
SECONDARY = {"D1", "C2", "R2", "J2"}


def flyback(ground="GND", *more, **t1):
    """The primary on PGND, the secondary on a ground of its own, the feedback by a PC817."""
    windings = replace(chip("T1", "HV", "DRAIN", "VSEC", ground), **t1)
    return board(
        chip("J1", "HV", "PGND", footprint="Terminal"),
        two("C1", "HV", "PGND", "22uF"),
        chip("U1", "HV", "DRAIN", "FB", "PGND"),
        two("R1", "FB", "PGND", "10k"),
        windings,
        two("D1", "VOUT", "VSEC"),
        two("C2", "VOUT", ground, "470uF"),
        two("R2", "VOUT", "LED", "1k"),
        replace(chip("U2", "LED", ground, "PGND", "FB"), value="PC817"),
        chip("J2", "VOUT", ground, footprint="Terminal"),
        *more,
        grounds=("PGND", ground),
        size=(70, 50),
    )


def assert_two_sides(problem):
    nl = Netlist(problem)
    side = isolated_sides(nl)
    assert {side[r] for r in PRIMARY} != {side[r] for r in SECONDARY}
    assert len({side[r] for r in PRIMARY}) == len({side[r] for r in SECONDARY}) == 1
    return bridge_pads(nl, side)


@pytest.mark.parametrize("ground", ["GND", "GND_SEC", "SGND"])
def test_a_flyback_with_a_grounded_secondary_has_two_sides(ground):
    across = assert_two_sides(flyback(ground))
    assert set(across) == {"T1", "U2"}
    assert sorted(across["T1"].values()) == [[0, 1], [2, 3]]


def test_its_barrier_is_reported_and_kept():
    got = solve(flyback(), moves=4000, starts=2)
    assert got.legal and got.report["isolation"]["met"], got.report["isolation"]


def test_a_capacitor_across_the_barrier_does_not_join_its_sides():
    """A flyback has one between its two grounds, and with a TL431 at the coupler no part that
    bridges the barrier is on both of them."""
    p = flyback("GND", two("C9", "PGND", "GND", "2.2nF Y1"), two("R9", "PGND", "GND", "4M7"))
    u2 = p.by_ref["U2"]
    u2 = replace(u2, pads=[replace(q, net="K") if q.net == "GND" else q for q in u2.pads])
    parts = [u2 if q.ref == "U2" else q for q in p.parts]
    p = replace(p, parts=[*parts, chip("U3", "K", "VOUT", "GND")])
    assert {"C9", "R9"} <= set(assert_two_sides(p))


def test_a_winding_on_no_ground_is_on_its_own_side():
    """A mains transformer with two grounded secondaries: the mains is on the side of neither."""
    parts = (
        chip("J1", "L", "N", footprint="Terminal"),
        two("RV1", "L", "N"),
        chip("T1", "L", "N", "A", "GND", "B", "GND2"),
        two("C1", "A", "GND"),
        two("C2", "B", "GND2"),
    )
    side = isolated_sides(Netlist(board(*parts)))
    assert len({side["RV1"], side["C1"], side["C2"]}) == 3 and side["J1"] == side["RV1"]


@pytest.mark.parametrize(
    "t1",
    [
        {"symbol": "Transistor_FET:IRF7343PBF"},
        {"symbol": "Device:L_Coupled"},
        {"footprint": "RF_Converter:Balun_Johanson_0896BM15A0001"},
    ],
)
def test_not_every_t1_is_a_transformer(t1):
    assert isolated_sides(Netlist(flyback(**t1))) == {}


def test_a_dual_transistor_without_a_symbol_is_told_by_its_gates():
    pins = ("G1", "D1", "D2", "S2")
    pads = [replace(p, name=n) for p, n in zip(chip("T1", *"HDVG").pads, pins, strict=True)]
    nets = ("HV", "DRAIN", "VSEC", "GND")
    pads = [replace(p, net=n) for p, n in zip(pads, nets, strict=True)]
    assert isolated_sides(Netlist(flyback(pads=pads))) == {}


def test_a_transformer_whose_windings_meet_elsewhere_is_no_barrier():
    parts = (
        chip("T1", "A", "GND", "B", "GND"),
        two("R1", "A", "GND", "50"),
        two("R2", "B", "GND", "50"),
    )
    assert isolated_sides(Netlist(board(*parts))) == {}


def field_and_relay(*logic):
    """The LED of a coupler on one terminal, the contacts of a relay on another."""
    return board(
        chip("J1", "LED_A", "LED_K", footprint="Terminal"),
        replace(chip("U2", "LED_A", "LED_K", "GND", "SENSE"), value="PC817"),
        chip("K1", "5V", "DRIVE", "COM", "NO", symbol="Relay:G5LE-1"),
        chip("J2", "COM", "NO", footprint="Terminal"),
        *logic,
        size=(80, 60),
    )


def test_two_domains_of_connectors_only_are_named_as_not_measured():
    p = field_and_relay(chip("U1", "5V:power_in", "GND:power_in", "DRIVE", "SENSE"))
    side = isolated_sides(Netlist(p))
    assert side == {"J1": 0, "J2": 0, "U1": 1}
    s = State(p, Brief())
    at = {"J1": (60, 10, 0), "J2": (60, 11, 0), "U1": (8, 30, 0), "U2": (30, 10, 0)}
    at["K1"] = (30, 45, 0)
    s.try_move({s.index[r]: pose for r, pose in at.items()})
    found = isolation(s)
    assert found["not_measured"] == [["J1"], ["J2"]]
    # the terminals overlap, and that they are not measured is all it says of the two
    assert set(found["between"]) != {"J1", "J2"}


def test_with_nothing_but_connectors_there_is_still_an_answer():
    """``null`` says that the placer saw no barrier, and here it saw one."""
    p = board(
        chip("J1", "LED_A", "LED_K", footprint="Terminal"),
        replace(chip("U2", "LED_A", "LED_K", "E", "C"), value="PC817"),
        chip("J2", "E", "C", footprint="Terminal"),
    )
    got = solve(p, moves=1500, starts=1)
    assert got.report["isolation"] == {
        "between": None, "mm": None, "wanted_mm": None, "met": None,
        "not_measured": [["J1"], ["J2"]],
    }
    assert brief_warnings(got.report) == []


def test_a_single_such_domain_is_measured_and_nothing_is_left_out():
    p = board(
        chip("J2", "COM", "NO", footprint="Terminal"),
        chip("K1", "5V", "DRIVE", "COM", "NO", symbol="Relay:G5LE-1"),
        chip("U1", "5V:power_in", "GND:power_in", "DRIVE", "X"),
    )
    assert unmeasured(Netlist(p)) == []
    assert "not_measured" not in isolation(State(p, Brief()))


@pytest.mark.parametrize("value", ["R010", "R005", "R010 1%", "R010/2512"])
def test_a_shunt_by_its_marking(value):
    assert [p.ref for p in _shunts(Netlist(board(two("R1", "A", "GND", value))))] == ["R1"]
