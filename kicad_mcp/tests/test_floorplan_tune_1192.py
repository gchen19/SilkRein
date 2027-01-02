"""#1192 — what the floorplan placer reads off a circuit: which capacitor serves which pin, what
belongs at a connector, what keeps apart, and which parts are the same channel several times."""

from __future__ import annotations

import random
from dataclasses import replace

import pytest
from silkrein.layout.authoring.pcb.floorplan import solve
from silkrein.layout.authoring.pcb.floorplan.brief import Brief
from silkrein.layout.authoring.pcb.floorplan.channels import find_channels
from silkrein.layout.authoring.pcb.floorplan.cost import (
    ISOLATION_MM,
    State,
    _between,
    isolation,
)
from silkrein.layout.authoring.pcb.floorplan.from_circuit import brief_warnings
from silkrein.layout.authoring.pcb.floorplan.intents import (
    Netlist,
    _shunts,
    all_links,
    bridge_pads,
    counted_pins,
    farads,
    half_bridges,
    isolated_sides,
    net_weights,
    noisy_and_quiet,
    pair_mate,
)
from silkrein.layout.authoring.pcb.floorplan.problem import Pad, Part, Problem
from silkrein.layout.authoring.pcb.pad_pieces import box_pieces, pieces_gap
from silkrein.layout.authoring.pcb.placement_plan import check_placement_plan


def two(ref, a, b, value="", at=(20, 15)):
    pads = [Pad("1", a, -0.8, 0, 0.8, 0.9, False), Pad("2", b, 0.8, 0, 0.8, 0.9, False)]
    return Part(ref, "R_0603", pads, (-1.5, -0.75, 1.5, 0.75), at, 0.0, value=value)


def chip(ref, *pins, at=(20, 15), footprint="SOIC-8", symbol=""):
    """``pins`` are ``"NET"``, ``"NET:kind"`` or ``"NET:kind:name"``, half of them on each side."""
    half, pads = (len(pins) + 1) // 2, []
    for n, pin in enumerate(pins):
        net, kind, name = (*pin.split(":"), "", "")[:3]
        x, y = (-2.7 if n < half else 2.7), (n % half) * 1.27 - (half - 1) * 0.635
        pads.append(Pad(str(n + 1), net, x, y, 1.5, 0.6, False, name=name, kind=kind))
    tall = half * 0.635 + 0.5
    return Part(ref, footprint, pads, (-3.7, -tall, 3.7, tall), at, 0.0, symbol=symbol)


def board(*parts, size=(50, 40), layers=2, grounds=()):
    w, h = size
    grounds = {p.net for q in parts for p in q.pads if p.net.startswith("GND")}.union(grounds)
    return Problem(
        list(parts), [(0, 0), (w, 0), (w, h), (0, h)], [], [], frozenset(grounds), layers
    )


def served(*parts):
    """``{part: {(ref it belongs to, kind)}}``, the ground legs left out."""
    out: dict[str, set] = {}
    for ln in all_links(Netlist(board(*parts))):
        if not ln.kind.endswith("return"):
            out.setdefault(ln.a[0], set()).add((ln.b[0], ln.kind))
    return out


@pytest.mark.parametrize(
    "text", ["10u/25V", "10uF 50V", "10uF 35V X7R", "10u", "10 uF 50V", "10 uF/25V", "10 u, X7R"]
)
def test_a_capacitance_is_read_with_its_voltage_beside_it(text):
    assert farads(two("C1", "A", "B", text)) == pytest.approx(10e-6)


@pytest.mark.parametrize("value", ["0.01 1%", "0.1/1W", "0.05", "10m 1%", "0R01"])
def test_a_shunt_is_known_by_its_value_however_it_is_written(value):
    assert [p.ref for p in _shunts(Netlist(board(two("R1", "A", "GND", value))))] == ["R1"]


@pytest.mark.parametrize("value", ["", "10 1%", "10k 1%", "DNP", "120/0.25W"])
def test_no_other_resistor_is_a_shunt(value):
    assert _shunts(Netlist(board(two("R1", "A", "GND", value)))) == []


def test_a_bare_number_with_more_behind_it_is_no_value():
    assert farads(two("C1", "A", "B", "100 50V")) is None
    assert farads(two("R1", "A", "B", "10 mOhm 1%")) == pytest.approx(0.01)
    assert farads(two("R1", "A", "B", "1 M 5%")) == pytest.approx(1e6)
    assert farads(two("R1", "A", "B", "10k 1%")) == pytest.approx(10e3)


def test_a_small_capacitor_written_with_a_space_stays_at_the_chip():
    got = served(
        chip("J1", "3V3", "GND", footprint="PinHeader"),
        chip("U1", "3V3:power_in", "GND:power_in"),
        two("C1", "3V3", "GND", "100 nF 50V"),
        two("C2", "3V3", "GND", "10uF"),
    )
    assert got["C1"] == {("U1", "decoupling")} and got["C2"] == {("J1", "bulk")}


@pytest.mark.parametrize(
    ("one", "other"), [("CANH", "CANL"), ("RS485_A", "RS485_B"), ("USB_DP", "USB_DM")]
)
def test_the_two_wires_of_a_bus_are_a_pair(one, other):
    assert pair_mate(one) == other and pair_mate(other) == one


BUCK = (
    chip(
        "U1", "GND:power_in", "SW:output:SW", "12V:power_in", "FB:input:FB", "", "BST:passive:BST"
    ),
    two("L1", "SW", "3V3", "10uH"),
    two("C3", "BST", "SW", "100nF"),
    two("R1", "3V3", "FB", "10k"),
    two("R2", "FB", "GND", "3k3"),
    chip("J1", "12V", "GND"),
)


def test_the_parts_round_a_buck_regulator():
    got = served(*BUCK, two("C1", "12V", "GND", "10uF"), two("C2", "3V3", "GND", "22uF"))
    assert ("U1", "bulk") in got["C1"]  # where the current is chopped, before the plug
    assert ("L1", "bulk") in got["C2"]  # where the rail is made
    assert ("U1", "local") in got["C3"] and ("U1", "switching") in got["L1"]
    assert got["R1"] == got["R2"] == {("U1", "feedback")}


def test_the_largest_of_two_input_capacitors_is_at_the_plug():
    got = served(*BUCK, two("C1", "12V", "GND", "100uF"), two("C4", "12V", "GND", "10uF"))
    assert got["C1"] == {("J1", "bulk")} and got["C4"] == {("U1", "bulk")}


LDO = chip("U3", "5V:power_in", "GND:power_in", "3V3:power_out")


def test_a_lone_bulk_capacitor_is_at_the_regulator_not_the_plug():
    got = served(LDO, chip("J1", "5V", "GND"), two("C1", "5V", "GND", "4.7uF"))
    assert got["C1"] == {("U3", "bulk")}


def test_a_small_capacitor_goes_where_there_is_no_bulk():
    module = chip("PS1", "3V3:power_in", "GND:power_in", "", "5V:power_out")
    logic = chip("U1", "3V3:power_in", "GND:power_in", "A", "B")
    got = served(
        module,
        logic,
        chip("J1", "3V3", "GND"),
        two("C1", "3V3", "GND", "10uF"),
        two("C2", "3V3", "GND", "100nF"),
    )
    assert got["C1"] == {("PS1", "bulk")} and got["C2"] == {("U1", "decoupling")}


def test_every_chip_gets_a_small_capacitor_before_any_gets_two():
    big = chip("U1", "3V3:power_in", "3V3:power_in", "3V3:power_in", "GND:power_in")
    flash = chip("U2", "3V3:power_in", "GND:power_in", "A", "B")
    caps = [
        two("C1", "3V3", "GND", "100nF"),
        two("C2", "3V3", "GND", "100nF"),
        two("C3", "3V3", "GND", "10uF"),
    ]
    got = served(big, flash, *caps)
    assert {next(iter(got[c]))[0] for c in ("C1", "C2")} == {"U1", "U2"}


def test_supply_pins_drawn_on_one_another_all_count():
    mcu = chip(
        "U1",
        "3V3:power_in:IOVDD",
        "3V3:passive:IOVDD",
        "3V3:passive:IOVDD",
        "3V3:input:EN",
        "GND:power_in",
    )
    caps = [two(f"C{n}", "3V3", "GND", "100nF") for n in range(1, 4)]
    nl = Netlist(board(mcu, *caps))
    pins = {ln.b[1] for ln in all_links(nl) if ln.kind == "decoupling"}
    assert pins == {0, 1, 2}


def bridge(n):
    a, b = f"OUT{n}", f"HS{n}"
    return (
        chip(f"Q{n}1", "24V", "24V", f"HG{n}", a, a, a),
        chip(f"Q{n}2", a, a, f"LG{n}", b, b, b),
        two(f"R{n}", b, "GND", "10m"),
        two(f"C{n}", "24V", "GND", "4.7uF"),
    )


def test_each_half_bridge_gets_a_capacitor_of_its_rail():
    parts = (*bridge(1), *bridge(2), chip("J1", "24V", "GND"))
    nl = Netlist(board(*parts))
    assert {(at[0], net) for at, net in half_bridges(nl)} == {("Q11", "OUT1"), ("Q21", "OUT2")}
    got = served(*parts)
    assert got["C1"] == {("Q11", "bulk")} and got["C2"] == {("Q21", "bulk")}
    w = net_weights(nl)
    assert w["OUT1"] == w["HS1"] == w["OUT2"] == 2.0


def test_the_two_transistors_of_a_half_bridge_are_tied_together():
    """Their driver is on the net between them, so in the middle it would cost no track (h5)."""
    p = board(*bridge(1), *bridge(2), chip("J1", "24V", "GND"))
    kinds = ("half-bridge", "half-bridge return")
    got = {(ln.a[0], ln.b[0], ln.kind) for ln in all_links(Netlist(p)) if ln.kind in kinds}
    assert got == {
        ("Q11", "Q12", "half-bridge"),
        ("Q21", "Q22", "half-bridge"),
        ("R1", "Q11", "half-bridge return"),
        ("R2", "Q21", "half-bridge return"),
    }


def led_driver(sense="0R1"):
    """The switch of the chip goes to ground: the diode ends on the input."""
    return board(
        chip("J1", "VIN", "GND"),
        chip("U1", "LED:input", "GND:power_in", "SW:output", "VIN:power_in"),
        two("D1", "VIN", "SW", "B360"),
        two("L1", "SW", "LEDN", "47uH"),
        two("R1", "VIN", "LED", sense),
        two("C1", "VIN", "GND", "100uF"),
        two("C2", "VIN", "GND", "100nF"),
        chip("J2", "LED", "LEDN"),
    )


def test_a_transistor_that_drives_the_gate_of_another_is_no_half_bridge():
    """A load switch: the only bulk capacitor of the rail stays at the regulator behind it."""

    def parts(gate="", source="", drain=""):
        return (
            chip("J1", "12V", "GND"),
            chip("Q1", f"GATE::{gate}", f"12V::{source}", f"VLOAD::{drain}", footprint="SOT-23"),
            chip("Q2", f"CTRL::{gate}", f"GND::{source}", f"GATE::{drain}", footprint="SOT-23"),
            chip("U3", "12V:power_in", "GND:power_in", "3V3:power_out"),
            two("C1", "12V", "GND", "10uF"),
        )

    for names in ({}, {"gate": "G", "source": "S", "drain": "D"}):
        nl = Netlist(board(*parts(**names)))
        assert half_bridges(nl) == [] and net_weights(nl)["GATE"] == 1.0
        assert served(*parts(**names))["C1"] == {("U3", "bulk")}
    # nor is a motor with its switch
    motor = (two("M1", "12V", "OUT"), chip("Q1", "PWM", "GND", "OUT", footprint="SOT-23"))
    assert half_bridges(Netlist(board(chip("J1", "12V", "GND"), *motor))) == []


def test_a_buck_that_senses_its_own_output_is_no_boost():
    for pin in ("3V3:input:VOS", "3V3::VOUT", "3V3:passive:FB"):
        got = served(
            chip("J1", "VIN", "GND"),
            chip("U1", "VIN:power_in", "GND:power_in", "SW", pin),
            two("L1", "SW", "3V3", "2.2uH"),
            two("C1", "VIN", "GND", "10uF"),
            two("C2", "3V3", "GND", "22uF"),
            chip("U2", "3V3:power_in", "GND:power_in", "A", "B"),
        )
        assert got["C2"] == {("L1", "bulk")}, pin


def test_a_resistor_between_two_grounds_is_no_setting():
    p = board(
        chip("U1", "3V3:power_in", "GND_A:power_in", "A", "B"),
        two("R1", "GND_A", "GND", "0R"),
        chip("J1", "3V3", "GND"),
    )
    assert "R1" not in {ln.a[0] for ln in all_links(Netlist(p)) if ln.kind == "setting"}
    assert solve(p, moves=300, starts=1).legal


def test_the_analog_and_digital_ground_of_a_converter_are_no_barrier():
    def adc(symbol, one, other):
        return Netlist(
            board(
                chip("U1", "AVDD", one, "AIN", "DOUT", other, "DVDD", symbol=symbol),
                two("C1", "AVDD", one, "100nF"),
                two("C2", "DVDD", other, "100nF"),
                grounds=(one, other),
            )
        )

    assert isolated_sides(adc("Analog_ADC:ADS1256", "AGND", "DGND")) == {}
    assert isolated_sides(adc("Isolator:ADuM1201", "AGND", "DGND"))
    assert isolated_sides(adc("Interface:ISO3082", "GND", "GND_ISO"))


def test_the_ground_pins_of_an_isolator_tell_what_its_symbol_does_not():
    def transceiver(one, other, *more):
        pins = ("3V3", f"GND::{one}", "TX", "RX", "A", "B", f"PGND::{other}", "5V")
        return isolated_sides(
            Netlist(
                board(
                    chip("U1", *pins, symbol="Interface_CAN_LIN:ISO1050DUB"),
                    two("C1", "3V3", "GND", "100nF"),
                    two("C2", "5V", "PGND", "100nF"),
                    *more,
                    grounds=("GND", "PGND"),
                )
            )
        )

    for names in (("GND1", "GND2"), ("GND", "GNDISO"), ("GNDA", "GNDB")):
        side = transceiver(*names)
        assert side["C1"] != side["C2"], names
    assert transceiver("AGND", "PGND") == {}
    # one ground net is one side, whatever the pins on it are called: a motor driver's half-bridges
    assert transceiver("GND_A", "AGND", chip("U3", "GND::GND_B", "3V3", "OUT")) == {}
    # MISO, strapped to ground, is no isolated ground
    assert transceiver("MISO", "AGND") == {}
    # neither the capacitor between the grounds, its bleeder nor the far side's supply joins them
    across = (
        two("R2", "GND", "PGND", "1M"),
        two("C3", "GND", "PGND", "1nF"),
        chip("PS1", "3V3::VIN", "GND::GND", "5V::VOUT", "PGND::0V", symbol="Converter_DCDC:X"),
    )
    side = transceiver("GND1", "GND2", *across)
    assert side["C1"] != side["C2"] and not {"C3", "R2", "PS1", "U1"} & set(side)
    # a small resistor does: they are one ground
    assert transceiver("GND1", "GND2", two("R1", "GND", "PGND", "0R")) == {}


def test_the_half_bridges_of_a_motor_driver_are_no_isolator():
    driver = [f"PGND:power_in:GND_{x}" for x in "ABCD"]
    nl = Netlist(
        board(
            chip("U1", "12V", *driver, "AGND:power_in:AGND", "OUT_A", "OUT_B"),
            two("C1", "12V", "PGND", "10uF"),
            two("C2", "VREG", "AGND", "1uF"),
            grounds=("PGND", "AGND"),
        )
    )
    assert isolated_sides(nl) == {}


def test_a_buck_with_a_bias_pin_on_its_output_is_no_boost():
    def output_cap(*pins):
        return served(
            chip("J1", "12V", "GND"),
            chip("U1", *pins, "GND:power_in", "SW"),
            two("L1", "SW", "5V", "4.7uH"),
            two("C2", "5V", "GND", "47uF"),
            chip("U2", "5V:power_in", "GND:power_in", "A", "B"),
        )["C2"]

    for name in ("BIAS", "EXTVCC"):
        assert output_cap("12V:power_in:VIN", f"5V:power_in:{name}") == {("L1", "bulk")}
    # with no other supply it is one
    assert output_cap("EN", "5V:power_in:BIAS") != {("L1", "bulk")}


def test_a_catch_diode_on_the_input_is_no_output_to_put_the_bulk_at():
    links = all_links(Netlist(led_driver()))
    assert {ln.b[0] for ln in links if ln.a[0] in ("C1", "C2")} == {"U1"}
    [back] = [ln for ln in links if ln.kind == "switching return"]
    assert back.a == ("D1", 0) and back.b == ("U1", 3)


def test_a_sense_resistor_belongs_to_the_chip_that_measures_across_it():
    [supply, sense] = sorted(
        (ln for ln in all_links(Netlist(led_driver())) if ln.kind == "sense"),
        key=lambda ln: ln.a,
    )
    assert (supply.b, sense.b) == (("U1", 3), ("U1", 0)) and sense.weight > supply.weight
    # ten kilohms across the same pins is a pull-up
    assert not [ln for ln in all_links(Netlist(led_driver("10k"))) if ln.kind == "sense"]


def test_what_protects_a_connector_belongs_to_it():
    got = served(
        chip("J1", "VIN", "GND", "DP", "DM", "CC1"),
        two("F1", "VIN", "5V", "1A"),
        chip("D1", "DP", "DM", "GND", footprint="SOT-23"),
        two("D2", "VIN", "GND", "SMAJ15A"),
        two("R1", "CC1", "GND", "5k1"),
        chip("U1", "5V:power_in", "GND:power_in", "DP", "DM", "A", "B", "C", "D"),
    )
    for ref in ("F1", "D1", "D2"):
        assert got[ref] == {("J1", "protection")}, ref
    assert got["R1"] == {("J1", "setting")}


def test_the_fuse_of_a_port_is_at_the_port_and_part_of_its_channel():
    parts = [chip("J1", "VBUS", "GND"), chip("U1", "VBUS:power_in", "GND:power_in", "A1", "A2")]
    for n in (1, 2):
        parts += [
            two(f"F{n}", "VBUS", f"5V_{n}", "500mA"),
            chip(f"J{n + 1}", f"5V_{n}", f"A{n}", "GND", footprint="USB_A"),
            two(f"C{n}", f"5V_{n}", "GND", "100uF"),
        ]
    got = served(*parts)
    assert got["F1"] == {("J2", "protection")} and got["F2"] == {("J3", "protection")}
    nl = Netlist(board(*parts))
    [group] = find_channels(nl, all_links(nl))
    assert sorted(sorted(ch) for ch in group) == [["C1", "F1", "J2"], ["C2", "F2", "J3"]]


def test_a_regulator_keeps_off_what_measures_the_air():
    parts = (
        *BUCK,
        chip("U2", "3V3:power_in", "GND:power_in", "SDA", "SCL", symbol="Sensor_Humidity:SHT40"),
        chip("U3", "3V3:power_in", "GND:power_in", "SDA", "SCL", symbol="Sensor_Current:INA219"),
    )
    far = {(a, b) for a, b, _ in noisy_and_quiet(Netlist(board(*parts)))}
    assert ("U1", "U2") in far and ("L1", "U2") in far
    assert not any("U3" in pair for pair in far)


def isolated():
    return (
        chip(
            "U1",
            "3V3:power_in",
            "GND1:power_in",
            "TX",
            "RX",
            "A",
            "B",
            "GND2:power_in",
            "5V:power_in",
        ),
        two("C1", "3V3", "GND1", "100nF", at=(10, 10)),
        two("C2", "5V", "GND2", "100nF", at=(40, 10)),
        two("R1", "A", "B", "120", at=(40, 20)),
    )


def barrier():
    outline = [(0, 0), (50, 0), (50, 40), (0, 40)]
    return Problem(list(isolated()), outline, [], [], frozenset({"GND1", "GND2"}), 2)


def test_the_two_sides_of_a_barrier_keep_apart():
    p = barrier()
    side = isolated_sides(Netlist(p))
    assert "U1" not in side and side["C1"] != side["C2"]
    got = solve(p, moves=3000, starts=2)
    s = State(p, Brief())
    s.try_move({s.index[r]: (*got.positions[r], got.rotations[r]) for r in got.positions})
    boxes = [s.rects[s.index[r]] for r in ("C1", "C2")]
    assert got.legal and _between(*boxes) >= ISOLATION_MM - 0.1
    assert got.report["isolation"]["met"] and not brief_warnings(got.report)


def test_a_barrier_that_is_too_narrow_is_said_so():
    """Held 2 mm apart: legal, for nobody asked for more, but not silent (review of #1201)."""
    held = {"C1": {"at_mm": [20, 5]}, "C2": {"at_mm": [25, 5]}}
    got = solve(barrier(), {"fixed": held}, moves=2000, starts=1)
    found = got.report["isolation"]
    assert found["between"] == ["C1", "C2"] and found["mm"] == 2.0 and not found["met"]
    (said,) = [w for w in brief_warnings(got.report) if w.startswith("isolation")]
    assert "C1 and C2" in said and "2 mm apart" in said


@pytest.mark.parametrize(
    ("symbol", "value"), [("Isolator:PC817", ""), ("", "PC817C"), ("", "6N137"), ("", "LTV-817S")]
)
def test_an_optocoupler_with_its_emitter_on_ground_is_a_barrier(symbol, value):
    """A mains or 24 V input: the LED is on no ground, the transistor on the board's own."""
    coupler = replace(chip("U2", "LED_A", "LED_K", "GND", "SENSE", symbol=symbol), value=value)
    parts = (
        chip("J1", "FIELD", "LED_K", footprint="Terminal"),
        two("R1", "FIELD", "LED_A", "2k2"),
        coupler,
        two("R2", "3V3", "SENSE", "10k"),
        chip("U1", "3V3:power_in", "GND:power_in", "SENSE", "X"),
    )
    side = isolated_sides(Netlist(board(*parts)))
    assert "U2" not in side and side["R1"] == side["J1"] != side["R2"] == side["U1"]
    got = solve(board(*parts), moves=3000, starts=2)
    assert got.report["isolation"]["met"]


def test_a_coupler_whose_two_sides_share_a_ground_is_no_barrier():
    parts = (
        chip("U2", "LED_A", "GND", "GND", "SENSE", symbol="Isolator:PC817"),
        two("R1", "DRIVE", "LED_A", "2k2"),
        two("R2", "3V3", "SENSE", "10k"),
        chip("U1", "3V3:power_in", "GND:power_in", "SENSE", "DRIVE"),
    )
    assert isolated_sides(Netlist(board(*parts))) == {}


def test_a_regulator_without_a_ground_pin_is_on_its_side_of_the_barrier():
    """An LM317 has three nets and no ground, as an optocoupler might."""
    parts = (
        *isolated(),
        chip("U3", "VIN", "3V3", "ADJ", footprint="TO-220"),
        two("C3", "VIN", "GND1", "10uF"),
        two("R2", "3V3", "ADJ", "240"),
        two("R3", "ADJ", "GND1", "390"),
    )
    side = isolated_sides(Netlist(board(*parts, grounds=("GND1", "GND2"))))
    assert side["U3"] == side["C1"] != side["C2"]
    s = State(board(*parts, grounds=("GND1", "GND2")), Brief())
    s.try_move({s.index["U3"]: (10, 30, 0), s.index["C2"]: (16.2, 30, 0)})
    found = isolation(s)
    assert found["between"] in (["U3", "C2"], ["C2", "U3"]) and not found["met"]


def test_a_plan_somebody_has_edited_is_asked_about_its_barrier_again(tmp_path):
    def fp(ref, value, footprint, symbol, x, y):
        at = {"pcb_at_mm": [x, y]}
        return {"ref": ref, "value": value, "footprint": footprint, "symbol": symbol, **at}

    r = "Resistor_SMD:R_0603_1608Metric"
    spec = {
        "parts": [
            fp("U2", "PC817", "Package_DIP:DIP-4_W7.62mm", "Isolator:PC817", 20, 15),
            fp("R1", "2k2", r, "Device:R", 8, 10),
            fp("R2", "10k", r, "Device:R", 35, 10),
            fp("R3", "10k", r, "Device:R", 35, 20),
        ],
        "nets": [
            {"name": "LED_A", "nodes": [["U2", "1"], ["R1", "1"]]},
            {"name": "FIELD", "nodes": [["U2", "2"], ["R1", "2"]]},
            {"name": "GND", "nodes": [["U2", "3"], ["R3", "1"]]},
            {"name": "SENSE", "nodes": [["U2", "4"], ["R2", "1"]]},
            {"name": "3V3", "nodes": [["R2", "2"], ["R3", "2"]]},
        ],
        "board": {"size_mm": [40, 30]},
        "placement": {},
    }
    parts = {}
    for p in spec["parts"]:
        x, y = p["pcb_at_mm"]
        parts[p["ref"]] = {"x_mm": x, "y_mm": y, "rotation_deg": 0}

    def warned():
        out = check_placement_plan(spec, {"parts": parts}, tmp_path / "b.kicad_pcb")
        said = [w for w in out["build_warnings"] if w.startswith("isolation")]
        assert out["placement"]["isolation"]["met"] == (not said)
        return said

    assert not warned()
    parts["R1"]["x_mm"] = 31
    assert "R1 and R2" in warned()[0] or "R2 and R1" in warned()[0]


def two_relays():
    """Two relays as many are: the common contact lies between the pins of the coil."""
    pads = [("1", 0, 0), ("2", 2, 6), ("5", 2, -6), ("3", 14.2, 6), ("4", 14.2, -6)]
    parts = []
    for n in "12":
        nets = {"1": f"COM{n}", "2": f"DRIVE{n}", "3": f"NO{n}", "4": f"NC{n}", "5": "5V"}
        k = chip(f"K{n}", *nets.values(), symbol="Relay:SANYOU_SRD_Form_C")
        k = replace(
            k, pads=[Pad(p, nets[p], x, y, 2.5, 2.5, True) for p, x, y in pads], box=(-2, -8, 17, 8)
        )
        parts += [
            k,
            chip(f"J{n}", f"COM{n}", f"NO{n}", f"NC{n}", footprint="Terminal"),
            two(f"R{n}", "5V", f"LED{n}", "1k"),
            two(f"D{n}", f"LED{n}", f"DRIVE{n}", "red"),
        ]
    parts.append(chip("U1", "5V:power_in", "GND:power_in", "DRIVE1", "DRIVE2"))
    return Problem(parts, [(0, 0), (80, 0), (80, 70), (0, 70)], [], [], frozenset({"GND"}), 2)


def test_a_part_keeps_off_the_pins_a_relay_has_for_the_other_side():
    """Third review of #1201: the gap between the parts was 11.76 mm, and a 5 V resistor stood
    1 mm from the switched contact of a relay."""
    s = State(two_relays(), Brief())
    far = {"K1": (20, 20, 0), "K2": (20, 50, 0), "J1": (60, 20, 0), "J2": (60, 50, 0)}
    far |= {"U1": (6, 35, 0), "R2": (6, 45, 0), "D1": (6, 25, 0), "D2": (6, 55, 0)}
    s.try_move({s.index[r]: p for r, p in (far | {"R1": (15.5, 20, 0)}).items()})
    found = isolation(s)
    assert found["between"] == ["R1", "K1.1"] and not found["met"]
    assert 3 < found["wanted_mm"] < 4  # as far as the relay's own pins are from each other
    s.try_move({s.index["R1"]: (6, 15, 0)})
    assert isolation(s)["met"]
    got = solve(two_relays(), moves=4000, starts=2)
    assert got.legal and got.report["isolation"]["met"]


def test_the_pins_of_two_bridging_parts_keep_apart_too():
    s = State(two_relays(), Brief())
    away = {r: (70, 5 + 8 * k, 0) for k, r in enumerate(("U1", "R1", "R2", "D1", "D2"))}
    s.try_move({s.index[r]: p for r, p in away.items()})
    s.try_move({s.index[r]: (5, y, 0) for r, y in (("J1", 55), ("J2", 65))})
    s.try_move({s.index["K1"]: (20, 20, 0), s.index["K2"]: (37, 20, 0)})
    found = isolation(s)
    assert {n.partition(".")[0] for n in found["between"]} == {"K1", "K2"} and not found["met"]


def test_the_cost_of_moves_at_a_barrier_adds_up():
    """The search only ever counts what a move changes."""
    s, rng = State(two_relays(), Brief()), random.Random(5)
    for n in range(300):
        ids = rng.sample(range(s.n), 1 + n % 3)
        before = s.total()
        poses = {i: (rng.uniform(5, 75), rng.uniform(5, 65), rng.choice((0, 90, 180))) for i in ids}
        change, _ = s.try_move(poses)
        assert s.total() - before == pytest.approx(change, abs=1e-6)


def test_a_switch_goes_to_an_edge_unless_the_brief_has_a_place_for_it():
    parts = [chip("U1", "A", "B", "GND", "3V3"), chip("SW1", "A", "GND", at=(25, 20))]

    def off_edge(brief):
        x, y = solve(board(*parts), brief, moves=2000, starts=1).positions["SW1"]
        return min(x, y, 50 - x, 40 - y)

    assert off_edge({}) < 6
    assert off_edge({"regions": [{"rect_mm": [15, 12, 35, 28], "refs": ["SW1"]}]}) > 12


def test_a_round_pad_beside_a_custom_one_does_not_touch_it():
    """The core of a round pad is one point: as a polygon it held every other (#1194)."""
    square = box_pieces([(0, 0), (1, 0), (1, 1), (0, 1)], 0.0)
    assert pieces_gap(square, box_pieces([(3, 0.5)] * 4, 1.0)) == pytest.approx(1.0)


def test_a_part_across_a_barrier_stands_the_right_way_round():
    """Turned round, its isolated output is among the logic parts and both supplies cross (h3)."""
    s = State(barrier(), Brief())
    side = isolated_sides(s.nl)
    # TX and RX lead nowhere else, so they are on no side
    assert bridge_pads(s.nl, side) == {"U1": {side["C1"]: [0, 1], side["C2"]: [4, 5, 6, 7]}}
    everything, u1 = list(range(s.n)), s.index["U1"]
    s.try_move({s.index["C1"]: (10, 15, 0), s.index["C2"]: (32, 15, 0), s.index["R1"]: (32, 20, 0)})
    right, wrong = [], []
    for turn in (0, 180):
        s.try_move({u1: (21, 15, turn)})
        (wrong if s._turned_round(everything) else right).append(turn)
    assert right == [0] and wrong == [180]
    for variant in range(3):
        got = solve(barrier(), moves=3000, starts=2, variant=variant)
        s.try_move({s.index[r]: (*got.positions[r], got.rotations[r]) for r in got.positions})
        assert got.legal and s._turned_round(everything) < 0.5, variant


def test_a_board_with_one_ground_has_no_barrier():
    assert isolated_sides(Netlist(board(*BUCK))) == {}
    assert isolation(State(board(*BUCK), Brief())) is None


def relays(n):
    parts = [chip("U1", *[f"IN{k}" for k in range(n)], "GND:power_in", "5V:power_in")]
    for k in range(n):
        parts += [
            chip(f"K{k}", "5V", f"IN{k}", f"COM{k}", f"NO{k}", footprint="Relay"),
            two(f"D{k}", "5V", f"IN{k}", "1N4148"),
            chip(f"J{k}", f"COM{k}", f"NO{k}", footprint="Terminal"),
        ]
    return board(*parts, size=(80, 60))


def test_equal_channels_are_found_and_laid_out_alike():
    p = relays(3)
    nl = Netlist(p)
    [group] = find_channels(nl, all_links(nl))
    assert sorted(sorted(ch) for ch in group) == [[f"D{k}", f"J{k}", f"K{k}"] for k in range(3)]
    got = solve(p, moves=6000, starts=1)
    [row] = got.report["channels"]
    assert got.legal and row["alike"]
    # the same offset from relay to diode in each, whichever way the row runs
    off = [
        [got.positions[f"D{k}"][i] - got.positions[f"K{k}"][i] for i in (0, 1)] for k in range(3)
    ]
    assert off[1] == pytest.approx(off[0], abs=0.02) == off[2]


def test_parts_that_are_only_the_same_kind_are_no_channel():
    parts = (
        chip("U1", "A", "B", "C", "D"),
        two("R1", "A", "GND", "10k"),
        two("R2", "B", "3V3", "10k"),
    )
    nl = Netlist(board(*parts))
    assert find_channels(nl, all_links(nl)) == []


def header_board(fixed):
    header = "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"
    resistor = "Resistor_SMD:R_0603_1608Metric"
    return {
        "parts": [
            {
                "ref": "J1",
                "value": "",
                "symbol": "Connector_Generic:Conn_01x04",
                "footprint": header,
            },
            *(
                {"ref": r, "value": "1k", "symbol": "Device:R", "footprint": resistor}
                for r in ("R1", "R2")
            ),
        ],
        "nets": [
            {"name": "A", "nodes": [["J1", "1"], ["R1", "1"]]},
            {"name": "B", "nodes": [["J1", "2"], ["R1", "2"], ["R2", "1"]]},
            {"name": "GND", "nodes": [["J1", "4"], ["R2", "2"]]},
        ],
        "board": {"size_mm": [30, 25]},
        "placement": {"fixed": fixed},
    }


@pytest.mark.parametrize(("x", "ok"), [(1.8, True), (1.0, False)])
def test_a_reference_text_past_the_edge_is_no_part_past_the_edge(tmp_path, x, ok):
    """The header's courtyard reaches 1.77 mm to the left, the envelope with its text 2.05 mm."""
    from silkrein.authoring.authoring.project_builder import build_project

    spec = header_board({"J1": {"at_mm": [x, 5.0], "rotation_deg": 0}})
    got = build_project(
        spec, out_dir=str(tmp_path), project_name="edge", schematic=False, place_board=True
    )
    assert got["outline_ok"] is ok
    assert bool([w for w in got["warnings"] if "past the left edge" in w]) is not ok
    # the tool that only places the board says the same
    from silkrein.server.tools.placement import place_board

    got = place_board(spec, str(tmp_path / "placed.kicad_pcb"))
    assert got["ok"] and got["outline_ok"] is ok
    assert bool([w for w in got.get("warnings", ()) if "past the left edge" in w]) is not ok


@pytest.mark.parametrize(("bottom", "ok"), [(6.1, True), (6.5, False)])
def test_a_reference_text_in_an_area_of_the_board_is_no_part_in_it(tmp_path, bottom, ok):
    """The header's courtyard begins at 6.23 mm, the envelope with its text at 4.42 mm."""
    from silkrein.authoring.authoring.project_builder import build_project
    from silkrein.server.tools.placement import place_board

    spec = header_board({"J1": {"at_mm": [15, 8], "rotation_deg": 0}})
    area = {"rect_mm": [14, 3, 16, bottom], "footprints": "not_allowed", "layers": "F.Cu"}
    spec["board"]["keepouts"] = [{"name": "window", **area}]
    got = build_project(
        spec, out_dir=str(tmp_path), project_name="area", schematic=False, place_board=True
    )
    assert got["placement"]["legal"] is ok
    assert bool([w for w in got["warnings"] if "UNRESOLVED" in w]) is not ok
    got = place_board(spec, str(tmp_path / "placed.kicad_pcb"))
    assert got["legality"]["legal"] is ok


def supplies(layers, *more, poured=(), without=()):
    """12 V from the plug to the converter, 5 V from there to the regulator and its plug, and
    3.3 V to ten parts."""
    parts = (
        chip("J1", "12V", "GND"),
        chip("U1", "12V:power_in", "GND:power_in", "SW:output:SW", "5V:input:FB"),
        two("L1", "SW", "5V", "4.7uH"),
        chip("U2", "5V:power_in", "GND:power_in", "3V3:power_out", "5V:input:EN"),
        chip("J2", "5V", "GND"),
        two("C1", "5V", "GND", "10uF"),
        two("C2", "12V", "GND", "10uF"),
        *(chip(f"U{n}", "3V3:power_in", "GND:power_in", f"A{n}", f"B{n}") for n in range(3, 7)),
        *(two(f"C{n}", "3V3", "GND", "100nF") for n in range(3, 8)),
        *more,
    )
    parts = [q for q in parts if q.ref not in without]
    return replace(board(*parts, size=(110, 40), layers=layers), poured=frozenset(poured))


def caps(net, n, first=30):
    return [two(f"C{k}", net, "GND", "10uF") for k in range(first, first + n)]


@pytest.mark.parametrize("layers", [2, 4, 6])
def test_a_supply_costs_the_same_on_any_number_of_layers(layers):
    """A build makes no supply plane unless asked: the 12 V plug of daq_power was 105 mm from its
    converter, because on four layers the way there cost nothing (#1350)."""
    w = net_weights(Netlist(supplies(layers)))
    assert w["12V"] == 1.0 and w["5V"] == 0.35 and "GND" not in w


def test_a_supply_with_many_parts_is_a_rail_also_with_one_chip():
    assert net_weights(Netlist(supplies(4, *caps("12V", 2))))["12V"] == 1.0
    assert net_weights(Netlist(supplies(4, *caps("12V", 3))))["12V"] == 0.35


def test_only_the_rail_of_many_parts_has_the_spare_layer():
    assert net_weights(Netlist(supplies(2)))["3V3"] == 0.35
    assert "3V3" not in net_weights(Netlist(supplies(4)))
    # one part fewer, and it is routed like the others
    assert net_weights(Netlist(supplies(4, without=["C7"])))["3V3"] == 0.35


def test_the_way_into_a_converter_is_never_taken_for_a_plane():
    """However many capacitors are on it, and with two converters as well."""
    assert net_weights(Netlist(supplies(4, *caps("12V", 12))))["12V"] == 0.35
    second = chip("U9", "12V:power_in", "GND:power_in", "SW2:output:SW", "1V8:input:FB")
    more = [second, two("L9", "SW2", "1V8", "4.7uH"), *caps("12V", 12)]
    assert net_weights(Netlist(supplies(4, *more)))["12V"] == 0.35
    linear = chip("U9", "9V:power_in", "GND", "1V8:power_out", "1V8")
    users = chip("U10", "9V:power_in", "GND", "A1", "B1"), chip("U11", "1V8:power_in", "GND", "A2")
    assert net_weights(Netlist(supplies(4, linear, *users, *caps("9V", 12))))["9V"] == 0.35
    assert "9V" not in net_weights(
        Netlist(supplies(4, *users, chip("U12", "9V", "A1", "B1", "A2"), *caps("9V", 12)))
    )
    # a rail with one user only, and that one no converter
    alone = chip("U9", "VDDA:power_in", "GND:power_in", "A1", "B1")
    assert net_weights(Netlist(supplies(4, alone, *caps("VDDA", 12))))["VDDA"] == 0.35


def test_a_rail_that_is_poured_takes_the_spare_layer():
    w = net_weights(Netlist(supplies(4, poured=("GND", "5V"))))
    assert "5V" not in w and w["3V3"] == 0.35 and w["12V"] == 1.0
    assert "3V3" not in net_weights(Netlist(supplies(4, poured=("GND",))))


def counted(net, *more, layers=4):
    nl = Netlist(supplies(layers, *more))
    return sorted({r for r, _ in counted_pins(nl, net, {ln.a[0] for ln in all_links(nl)})})


def test_only_the_parts_the_current_goes_through_count_on_four_layers():
    """Charged as well, pull-ups and capacitors left the pins they serve (c_tps546c23, #1350)."""
    hung = [
        two("C9", "12V", "GND", "100nF"),
        two("R1", "12V", "A3", "100k"),
        two("R4", "12V", "B3"),  # no value given
        two("D1", "GND", "12V", "SMBJ15A"),
        chip("D2", "12V", "12V", "GND", footprint="SOT-23"),
        chip("D4", "GND", "12V", "A4", footprint="SOT-23"),
        chip("RN1", "12V", "A5", "12V", "B5", footprint="R_Array"),
        two("D3", "12V", "K3", "green"),
        two("R5", "K3", "GND", "1k"),
        two("LED1", "12V", "K1"),
        two("R6", "K1", "GND", "1k"),
    ]
    assert counted("12V", *hung) == ["J1", "U1"]
    assert counted("5V") == ["J2", "L1", "U1", "U2"]  # U1 measures it
    # on two layers, and of a signal, every pin does
    assert counted("12V", layers=2) == ["C2", "J1", "U1"]
    assert counted("A3", two("C9", "A3", "GND")) == ["C9", "U3"]


@pytest.mark.parametrize(
    "part",
    [
        two("D2", "12V", "VX"),
        two("F1", "12V", "VF"),
        two("R2", "12V", "A3", "0R05"),
        two("R2", "12V", "A3", "0"),
        two("R2", "12V", "VDDA", "10"),  # a filter
        two("R2", "VBAT", "12V", "R010"),  # a shunt whose value is not read
        chip("LED1", "12V:power_in", "GND", "A3", "B3"),  # with its controller inside
    ],
)
def test_what_is_in_the_way_of_the_current_counts(part):
    away = chip("U9", "VX", "VF", "VDDA", "VBAT")
    assert counted("12V", part, away) == sorted(["J1", "U1", part.ref])


def test_a_part_that_nothing_else_holds_is_counted():
    """A bleeder, a divider on a supply's name, a capacitor between two supplies, a test point:
    without a link or a signal they ended up anywhere."""
    assert counted("12V", two("R1", "12V", "GND", "100k")) == ["J1", "R1", "U1"]
    assert counted("12V", two("C9", "12V", "5V", "100nF")) == ["C9", "J1", "U1"]
    assert counted("12V", two("TP1", "12V", "12V")) == ["J1", "TP1", "U1"]
    divider = [
        two("R1", "12V", "VBAT_SENSE", "100k"),
        two("R2", "VBAT_SENSE", "GND", "10k"),
        chip("U9", "VBAT_SENSE:input", "A3", "B3"),
    ]
    assert counted("VBAT_SENSE", *divider) == ["R1", "R2", "U9"]


def test_two_headers_with_the_same_supply_are_not_drawn_together():
    """Nothing on daq_mcu uses the 5 V of its two headers, and the processor sat between them."""
    headers = [chip("J3", "VEXT", "GND"), chip("J4", "VEXT", "GND")]
    assert counted("VEXT", *headers) == []
    assert counted("VEXT", *headers, chip("U9", "VEXT:power_in", "GND")) == ["J3", "J4", "U9"]
    # a plug keeps its pull where the way on looks like a pull-up
    assert counted("VEXT", headers[0], two("R1", "VEXT", "A3", "10")) == ["J3", "R1"]
    # a chip that has its supply to itself is not pulled towards its own capacitor
    alone = chip("U9", "VDDCORE:power_in", "VDDCORE", "GND")
    assert counted("VDDCORE", alone, two("C9", "VDDCORE", "GND", "100nF")) == []


@pytest.mark.parametrize("name", ["PWR_GOOD", "POWER_OK", "/PWRGD", "PWR_GOOD1", "PWR_GOOD_3V3"])
def test_power_good_is_a_signal(name):
    """Its pull-up was left in the middle of the board: as a supply it cost nothing."""
    nl = Netlist(supplies(4, chip("U9", name), two("R9", "3V3", name, "10k")))
    assert name not in nl.supply and net_weights(nl)[name] == 1.0
    assert "PWR_IN" in Netlist(board(two("R1", "PWR_IN", "GND"))).supply


def test_the_placer_measures_a_supply_between_the_counted_pins():
    for layers, nets in ((4, set()), (2, {"12V"})):
        s = State(supplies(layers), Brief())
        assert {s.net_names[k] for k in s.of_part[s.index["C2"]]} == nets
        assert {s.net_names[k] for k in s.of_part[s.index["J1"]]} == {"12V"}


def test_the_plug_goes_to_its_converter_on_four_layers():
    """The placer itself, on a long board whose plug may sit at any edge: also with an inrush
    resistor in the way, and with a row of input capacitors."""
    thermistor = [two("RT1", "VIN", "12V", "5D-9"), chip("J9", "VIN", "GND")]
    for more, without in (((), ()), (caps("12V", 9), ()), (thermistor, ["J1"])):
        p = supplies(4, *more, without=without)
        got = solve(p, Brief(fixed={"U3": {"at_mm": [100, 20]}}))
        (ax, ay), (bx, by) = got.positions["J9" if without else "J1"], got.positions["U1"]
        assert abs(ax - bx) + abs(ay - by) < 30, [q.ref for q in more]
