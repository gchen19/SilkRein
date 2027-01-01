"""#1298: the spec says which way the supply goes at a connector, and the power map names the
source where the circuit does not show it: a fuse (#1159), a transistor or a switch (#1252)
between two connectors."""
from __future__ import annotations

import re

import pytest
from silkrein.authoring.authoring.flagged_nets import flag_rows
from silkrein.authoring.authoring.spec_check import check_spec
from silkrein.authoring.authoring.spec_check_supply import SymbolPins
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.block_sheets import Circuit
from silkrein.schematic.authoring.block_sheets.supply_notes import power_map

from kicad_mcp.authoring.pcb_writer import parse_spec
from tests._circuits_366 import written
from tests.test_power_map_source_1159 import _LDO, D2, F1, PASSES


@pytest.fixture(scope="module", autouse=True)
def _needs_the_libraries():
    if "Regulator_Linear:AP2112K-3.3" not in stock_index():
        pytest.skip("KiCad's symbol libraries are not installed")


def _spec(parts, nets, roles) -> dict:
    spec = written(re.sub(r"\n+", "\n", parts), nets)
    for part in spec["parts"]:
        if part["ref"] in roles:
            part["power_role"] = roles[part["ref"]]
    return spec


def _map(parts, nets, **roles) -> dict:
    """``{supply: its source as the map has it}``."""
    spec = _spec(parts, nets, roles)
    lines = power_map(Circuit(spec), {p["ref"]: "main" for p in spec["parts"]})[1:]
    return {name: who for name, _, who in
            (line.strip().removesuffix(": main").partition(" from ") for line in lines)}


def _between(which) -> tuple[str, str, str]:
    """J1, then the part, then +5V with a regulator and J3; no name says which is the input."""
    if which == "fuse":
        part, a, b, gate, gnd = F1[0] + "\n", F1[1], F1[2], "", ""
    else:
        part, a, b, gate, gnd = PASSES[which]
    return f"J1 | one | x2\nJ3 | other | x3\n{part}{_LDO}", f"""
VBUS: J1.1 {a}
+5V: {b} U1.1 U1.3 C1.1 J3.1
+3V3: U1.5 C2.1 J3.2
{gate}GND: J1.2 U1.2 C1.2 C2.2 J3.3 {gnd}
""", part.split()[0]


@pytest.mark.parametrize("which", ["fuse", *PASSES])
def test_the_mark_names_the_source(which):
    parts, nets, ref = _between(which)
    assert _map(parts, nets) == {"VBUS": "", "+5V": "", "+3V3": "U1"}
    from_j1 = {"VBUS": "J1", "+5V": ref, "+3V3": "U1"}
    assert _map(parts, nets, J1="input") == from_j1
    assert _map(parts, nets, J1="input", J3="load") == from_j1
    assert _map(parts, nets, J3="load") == from_j1           # one connector is left
    from_j3 = {"VBUS": ref, "+5V": "J3", "+3V3": "U1"}
    assert _map(parts, nets, J3="input") == from_j3
    assert _map(parts, nets, J1="load") == from_j3


def test_the_mark_outweighs_a_name():
    parts, nets, _ref = _between("fuse")
    got = _map(parts, nets.replace("VBUS:", "VIN:"), J3="input")
    assert got["VIN"] == "F1" and got["+5V"] == "J3"


def test_two_inputs_at_a_fuse_are_both_named():
    parts, nets, _ref = _between("fuse")
    assert _map(parts, nets, J1="input", J3="input") == {"VBUS": "J1", "+5V": "J3", "+3V3": "U1"}


def test_an_input_that_has_no_name_is_marked():
    parts, nets, _ref = _between("fuse")
    got = _map(parts, nets.replace("VBUS:", "Net-(J1-Pin_1):"), J1="input")
    assert got["+5V"] == "F1"


def test_a_load_is_never_the_source():
    """Two connectors on one supply, and a supply whose only connector is a load."""
    nets = "+5V: J1.1 U1.1 U1.3 C1.1 J3.1\n+3V3: U1.5 C2.1\nGND: J1.2 U1.2 C1.2 C2.2 J3.2"
    parts = f"J1 | one | x2\nJ3 | other | x2{_LDO}"
    assert _map(parts, nets)["+5V"] == "J1, J3"
    assert _map(parts, nets, J3="load")["+5V"] == "J1"
    assert _map(parts, nets, J1="input")["+5V"] == "J1"
    assert _map(parts, nets, J1="load", J3="load")["+5V"] == ""


@pytest.mark.parametrize("which", ["fuse", *PASSES])
def test_a_battery_that_is_a_load_feeds_nothing(which):
    """A cell that is charged from J1. Without the mark the map takes the cell for the source."""
    parts, nets, ref = _between(which)
    parts = parts.replace("J3 | other | x3", "BT1 | 3.7V | Device:Battery_Cell | "
                          "Battery:BatteryHolder_Keystone_1042_1x18650")
    nets = nets.replace("J3.1", "BT1.1").replace(" J3.2", "").replace("J3.3", "BT1.2")
    assert _map(parts, nets)["VBUS"] == ref
    from_j1 = {"VBUS": "J1", "+5V": ref, "+3V3": "U1"}
    assert _map(parts, nets, BT1="load") == from_j1
    assert _map(parts, nets, BT1="load", J1="input") == from_j1


def test_an_input_beside_a_diode_is_named_with_it():
    """+5V comes over D2 from J1, or straight in at J3; a pin of the input on a supply that a
    regulator makes is no source of that one."""
    parts = f"J1 | one | x2\nJ3 | other | x3\n{D2[0]}{_LDO}"
    nets = f"""
VBUS: J1.1 {D2[1]}
+5V: {D2[2]} U1.1 U1.3 C1.1 J3.1
+3V3: U1.5 C2.1
GND: J1.2 U1.2 C1.2 C2.2 J3.2
"""
    assert _map(parts, nets)["+5V"] == "D2"
    assert _map(parts, nets, J3="input")["+5V"] == "D2, J3"
    got = _map(parts, nets.replace("+3V3: ", "+3V3: J3.3 "), J3="input")
    assert got["+3V3"] == "U1"


@pytest.mark.parametrize("value", ["output", "Input", "", True, ["input"]])
def test_another_value_is_refused_with_the_accepted_ones(value):
    parts, nets, _ref = _between("fuse")
    spec = _spec(parts, nets, {"J1": value})
    with pytest.raises(ValueError, match=r"power_role .* \(accepted: \['input', 'load'\]\)"):
        parse_spec(spec)
    (row,) = [f for f in check_spec(spec, forecast=False)["findings"]
              if f["rule"] == "structure.parse_error"]
    assert "power_role" in row["message"]


def _found(spec, rule) -> list[dict]:
    return [f for f in check_spec(spec, forecast=False)["findings"] if f["rule"] == rule]


def test_the_check_knows_the_field():
    parts, nets, _ref = _between("fuse")
    plain = check_spec(_spec(parts, nets, {}), forecast=False)["findings"]
    marked = _spec(parts, nets, {"J1": "input", "J3": "load"})
    assert check_spec(marked, forecast=False)["findings"] == plain


def test_a_mark_on_a_part_that_is_no_connector_is_a_warning():
    parts, nets, _ref = _between("fuse")
    (row,) = _found(_spec(parts, nets, {"J1": "input", "U1": "load"}), "parts.power_role_ignored")
    assert row["severity"] == "warning" and row["refs"] == ["U1"]
    got = _map(parts, nets, J1="input", U1="input")
    assert got == _map(parts, nets, J1="input")


def test_a_supply_whose_only_connector_is_a_load_has_no_source():
    """A plug may bring the supply in until the spec says that it does not."""
    parts = f"""J1 | one | x2
J3 | other | x2
U2 | AP2112K-3.3 | Regulator_Linear:AP2112K-3.3 | Package_TO_SOT_SMD:SOT-23-5{_LDO}"""
    nets = """
+12V: J1.1 U2.1 U2.3
+5V: U1.1 U1.3 C1.1 J3.1
+3V3: U1.5 C2.1
GND: J1.2 U1.2 U2.2 C1.2 C2.2 J3.2
"""
    rule = "netplan.rail_without_source"
    assert not _found(_spec(parts, nets, {}), rule)
    assert not _found(_spec(parts, nets, {"J3": "input"}), rule)
    (row,) = _found(_spec(parts, nets, {"J3": "load"}), rule)
    assert row["nets"] == ["+5V"] and "J3" in row["message"]


def test_a_load_is_no_entry_of_a_supply_but_the_ground_returns_over_it():
    """``pwr_flags`` of a build: ``external_pin`` says where a net comes onto the board."""
    parts = f"J1 | one | x2{_LDO}"
    nets = "+5V: J1.1 U1.1 U1.3 C1.1\n+3V3: U1.5 C2.1\nGND: J1.2 U1.2 C1.2 C2.2"
    for role, supply in ((None, "J1.1"), ("input", "J1.1"), ("load", None)):
        circuit = parse_spec(_spec(parts, nets, {"J1": role} if role else {}))
        rows = flag_rows(["+5V", "GND"], circuit, SymbolPins(circuit, None))
        assert [r["external_pin"] for r in rows] == [supply, "J1.2"], role
