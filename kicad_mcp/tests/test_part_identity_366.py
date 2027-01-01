"""#366 — what each part of a spec is, and whether its symbol says so (owner rules O13, O14).

* the evidence is weighed in the documented order, and a weak or contradicted fact is
  ``unknown``: a transistor's pins are never read off their numbers;
* each symbol rule is seeded once and cleared by its own advice;
* a stock symbol whose pins disagree with the nets is named and never offered;
* over the dataset specs the rules find exactly the parts listed in ``KNOWN``.
"""
from __future__ import annotations

import copy
import json
from collections import Counter
from pathlib import Path

import pytest
from silkrein.authoring.authoring.spec_check import RULES, check_spec
from silkrein.parts.authoring import symbol_lib
from silkrein.parts.authoring.stock_symbols import (
    part_numbers,
    same_package,
    stock_index,
    stock_roots,
    voltage_variants,
)
from silkrein.schematic.authoring.part_identity import (
    CONNECTOR,
    CONVENTIONS,
    identify_parts,
    pin_sides,
)
from silkrein.schematic.authoring.part_identity import RULES as SYMBOL_RULES
from silkrein.schematic.authoring.part_identity.kinds import KINDS
from silkrein.schematic.authoring.part_identity.pin_names import ROLES
from silkrein.schematic.authoring.part_identity.rails import (
    is_ground_name,
    is_lower,
    is_positive_supply,
)

from tests._circuits_366 import written

DATASETS = Path(__file__).parent / "datasets"
CORPUS = sorted({*DATASETS.rglob("spec.json"), *DATASETS.rglob("*.spec.json")})
needs_stock = pytest.mark.skipif("Regulator_Linear:MCP1700x-330xxTT" not in stock_index(),
                                 reason="KiCad's symbol libraries are not installed")


#: Every list of library folders starts from this one.
LISTED = symbol_lib._fixed_stock_library_roots


def _own_symbols() -> Path:
    """The folder a user fills with vendor symbols; SilkRein reads it after KiCad's own."""
    return Path.home() / ".local/share/kicad_mcp/symbols"


@pytest.fixture(autouse=True)
def _only_what_kicad_ships(monkeypatch):
    """#1280: what is offered here, and how often, may not depend on that folder."""
    monkeypatch.setattr(symbol_lib, "_fixed_stock_library_roots",
                        lambda: [r for r in LISTED() if r != _own_symbols()])


def test_the_users_own_symbols_are_not_read_here(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    _own_symbols().mkdir(parents=True)
    assert _own_symbols() in LISTED()
    assert _own_symbols() not in {*stock_roots(), *symbol_lib._fixed_stock_library_roots()}


def _strip(n: int) -> str:
    return f"Connector_Generic:Conn_01x{n:02d}"


def _spec(ref: str, pads: dict[str, str], *more: dict, **part) -> dict:
    """One part wired pad by pad, every net also on a header ``J9``."""
    nets: dict[str, list] = {}
    for pad, net in pads.items():
        nets.setdefault(net, []).append([ref, pad])
    for i, nodes in enumerate(nets.values(), 1):
        nodes.append(["J9", str(i)])
    return {"parts": [{"ref": ref, "at_mm": [60, 50], **part}, *more,
                      {"ref": "J9", "value": "IO", "footprint": "PinHeader_1x8",
                       "symbol": _strip(8), "at_mm": [30, 50]}],
            "nets": [{"name": n, "nodes": v} for n, v in nets.items()]}


def _part(spec: dict, ref: str):
    return identify_parts(spec).parts[ref]


def _roles(part) -> dict[str, str]:
    return {pad: pin.role for pad, pin in part.pins.items()}


FET = {"1": "GATE", "2": "GND", "3": "DRAIN"}
LDO = {"1": "GND", "2": "+3V3", "3": "+5V"}
MCP1700 = {"value": "MCP1700-3.3", "footprint": "SOT-23-3", "symbol": _strip(3)}


# --- kind ---------------------------------------------------------------------------

@pytest.mark.parametrize(("ref", "part", "kind"), [
    ("U1", {"symbol": "Regulator_Linear:AMS1117-3.3"}, "linear_regulator"),
    ("Q1", {"symbol": "Device:Q_PMOS"}, "pmos"),
    ("Q1", {"symbol": "Device:Q_NPN"}, "npn"),
    ("D1", {"symbol": "Device:LED"}, "led"),
    ("D1", {"symbol": "Device:D", "value": "RED LED"}, "led"),
    ("U1", {"symbol": _strip(3), "value": "LDO_3V3"}, "linear_regulator"),
    ("U1", {"symbol": _strip(3), "value": "MCU"}, "mcu"),
    ("U1", {"symbol": _strip(3), "value": "LOAD"}, "ic"),
    ("Q1", {"symbol": _strip(3), "value": "XYZ"}, "transistor"),
    ("U1", {"symbol": _strip(3), "type": "op-amp"}, "opamp"),
    ("Cbulk", {"symbol": "Device:C", "footprint": "CP_Radial_D8.0mm_P5.00mm"},
     "polarized_capacitor"),
    ("ZZ1", {"symbol": _strip(3)}, "unknown")])
def test_the_kind_of_a_part(ref, part, kind):
    spec = _spec(ref, {"1": "A1", "2": "B1"}, **{"value": "", "footprint": "", **part})
    assert _part(spec, ref).kind == kind


@needs_stock
@pytest.mark.parametrize(("ref", "value", "footprint", "kind"), [
    ("Q1", "2N7002", "SOT-23", "nmos"), ("Q1", "AO3401A", "SOT-23", "pmos"),
    ("Q1", "MMBT3904", "SOT-23", "npn"), ("U1", "LM358", "SOIC-8", "opamp"),
    ("U1", "LM393", "SOIC-8", "comparator"), ("U1", "TL431", "", "shunt_reference"),
    ("U1", "LMR33630", "SOIC-8-EP", "switching_regulator"),
    ("U1", "STM32F103C8T6", "LQFP-48", "mcu")])
def test_the_value_names_the_kind_of_a_part_on_a_strip(ref, value, footprint, kind):
    spec = _spec(ref, {"1": "A1", "2": "B1"}, value=value, footprint=footprint,
                 symbol=_strip(3))
    part = _part(spec, ref)
    assert part.kind == kind and "KiCad's" in part.evidence


def test_the_nets_give_a_regulator_away():
    pads = {"1": "VIN", "2": "SW", "3": "GND", "4": "BOOT", "5": "FB"}
    spec = _spec("U1", pads, value="XR9", footprint="", symbol=_strip(5))
    assert _part(spec, "U1").kind == "switching_regulator"
    spec = _spec("U1", {**LDO, "4": "+5V"}, value="XR9", footprint="", symbol=_strip(5))
    part = _part(spec, "U1")
    assert part.kind == "linear_regulator" and _roles(part)["2"] == "output"
    assert _roles(part)["3"] == _roles(part)["4"] == "unknown"        # one may be the enable
    spec["nets"].append({"name": "SDA", "nodes": [["U1", "5"]]})      # a level shifter?
    assert _part(spec, "U1").kind == "ic"


@pytest.mark.parametrize(("net", "ground"), [
    ("0V", True), ("0V0", True), ("0.0V", True), ("+0V", True), ("0V_ISO", True), ("0VA", True),
    ("GND", True), ("0V9", False), ("0V85", False), ("10V", False), ("0V_SENSE", False),
    ("V0", False), ("", False), (None, False)])
def test_zero_volts_is_a_ground_and_no_supply(net, ground):
    assert is_ground_name(net) is ground
    assert not (ground and is_positive_supply(net))
    assert is_lower(net, "5V") or not ground


@needs_stock
def test_a_ground_pin_on_zero_volts_contradicts_nothing():
    """The spec check once said that the ground pin of the regulator was on a supply."""
    spec = _spec("U1", {"1": "0V", "2": "3V3", "3": "5V"}, value="MCP1700-3.3",
                 footprint="SOT-23-3", symbol="Regulator_Linear:MCP1700x-330xxTT")
    assert not identify_parts(spec).violations
    assert _roles(_part(spec, "U1"))["1"] == "ground"


def test_a_header_is_told_from_a_chip_drawn_as_one():
    spec = _spec("J1", LDO, value="MCP1700-3.3", footprint="PinHeader_1x3", symbol=_strip(3))
    found = identify_parts(spec)
    assert found.parts["J1"].kind == "connector" and not found.violations
    spec = _spec("M1", LDO, value="MODULE", footprint="PinHeader_1x03_P2.54mm_Vertical",
                 symbol=_strip(3))
    assert _part(spec, "M1").kind == "connector"


# --- pins ---------------------------------------------------------------------------

def test_a_transistor_nobody_names_keeps_its_pins_unknown():
    part = _part(_spec("Q1", {**FET, "1": "CTL"}, value="XYZ", footprint="SOT-23",
                       symbol=_strip(3)), "Q1")
    assert set(_roles(part).values()) == {"unknown"}
    assert all(pin.confidence == 0 for pin in part.pins.values())


@needs_stock
def test_stock_names_are_taken_only_when_the_nets_agree():
    spec = _spec("Q1", FET, value="2N7002", footprint="SOT-23", symbol=_strip(3))
    assert _roles(_part(spec, "Q1")) == {"1": "gate", "2": "source", "3": "drain"}
    other = _spec("Q1", {"1": "CTL", "2": "OUT", "3": "GND"}, value="2N7002",
                  footprint="SOT-23", symbol=_strip(3))            # drain on ground
    part = _part(other, "Q1")
    assert part.kind == "nmos" and set(_roles(part).values()) == {"unknown"}
    assert not part.stock.agrees and "drain" in part.stock.why


def test_declared_pins_come_first_and_a_written_list_next():
    spec = _spec("Q1", FET, value="XYZ", footprint="SOT-23", symbol=_strip(3),
                 purpose="N-MOSFET. Pin 1=G, 2=S, 3=D.")
    assert _roles(_part(spec, "Q1")) == {"1": "gate", "2": "source", "3": "drain"}
    spec["parts"][0]["pins"] = {"3": {"name": "S", "role": "source"}, "2": "D"}
    assert _roles(_part(spec, "Q1")) == {"1": "gate", "2": "drain", "3": "source"}


def test_a_written_list_the_nets_deny_is_not_believed():
    spec = _spec("U1", {"1": "+3V3", "2": "GND", "3": "+5V"}, value="LDO", footprint="",
                 symbol=_strip(3), purpose="Pin 1=GND, 2=VOUT, 3=VIN")
    assert _roles(_part(spec, "U1")) == {"1": "output", "2": "ground", "3": "input"}


def test_a_chip_on_vin_and_vout_turns_one_into_the_other():
    pads = {"1": "VIN", "2": "CAPP", "3": "GND", "4": "CAPM", "5": "VOUT"}
    pins = _part(_spec("U1", pads, value="PUMP", symbol=_strip(5)), "U1").pins
    assert (pins["1"].role, pins["5"].role) == ("input", "output")
    pads["1"] = "+5V"  # a load of VOUT, for all anybody can tell
    pins = _part(_spec("U1", pads, value="PUMP", symbol=_strip(5)), "U1").pins
    assert (pins["1"].role, pins["5"].role) == ("supply", "supply")


def test_a_remark_in_the_pin_list_says_which_end_of_a_net_a_chip_is():
    """A stand-in's pin is called after its net; ``(filtered input)`` tells who drives it."""
    said = "Radio IC. Pin 1=RF_OUT (filtered input), 2=GND"
    pads = {"1": "RF_OUT", "2": "GND"}
    part = _part(_spec("U1", pads, value="IC", symbol=_strip(2), purpose=said), "U1")
    assert part.pins["1"].role == "input"
    said = said.replace(" (filtered input)", "")
    part = _part(_spec("U1", pads, value="IC", symbol=_strip(2), purpose=said), "U1")
    assert part.pins["1"].role == "output"


def test_a_malformed_pins_key_is_ignored():
    spec = _spec("U1", LDO, value="LDO", footprint="", symbol=_strip(3), pins=["GND"])
    assert _roles(_part(spec, "U1")) == {"1": "ground", "2": "output", "3": "input"}


def test_every_kind_and_role_is_a_known_one_and_the_answer_is_stable():
    spec = json.loads((DATASETS / "held_out/tigard/spec.json").read_text())
    before = copy.deepcopy(spec)
    found = identify_parts(spec)
    assert spec == before and found == identify_parts(spec)
    for part in found.parts.values():
        assert part.kind in KINDS and set(_roles(part).values()) <= set(ROLES)


# --- the symbol rules ---------------------------------------------------------------

BOX = '(symbol "Mine:BOX" (symbol "BOX_1_1" (rectangle (start -1 1) (end 1 -1)){pins}))'
PIN = '(pin passive line (at 0 {n} 0) (length 1) (name "~") (number "{n}"))'
AMP = _spec("J1", {"1": "SIG", "2": "GND"}, value="IN", footprint="PinHeader_1x2",
            symbol="Amplifier_Operational:LM358")
SEEDED = {
    "parts.chip_as_connector": _spec("U1", LDO, **MCP1700),
    "parts.symbol_wrong_kind": _spec("D1", {"1": "GND", "2": "LED_A"}, value="LED",
                                     footprint="LED_0603", symbol="Device:D"),
    "parts.symbol_wrong_polarity": _spec(
        "Q1", {"G": "GATE", "D": "OUT", "S": "+12V"}, value="AO3401A", footprint="SOT-23",
        symbol="Device:Q_NMOS"),
    "parts.symbol_wrong_pins": _spec("Q1", FET, value="2N7002", footprint="SOT-23",
                                     symbol="Transistor_FET:Q_NMOS_GDS"),
    "parts.anonymous_symbol": {**_spec("Q1", FET, value="2N7002", footprint="SOT-23",
                                       symbol="Mine:BOX"),
                               "_lib_symbols": {"Mine:BOX": BOX.format(
                                   pins="".join(PIN.format(n=n) for n in (1, 2, 3)))}},
    "parts.unpolarised_symbol": _spec("C1", {"1": "+5V", "2": "GND"}, value="47uF",
                                      footprint="CP_Radial_D8.0mm_P5.00mm", symbol="Device:C"),
    "parts.connector_as_chip": AMP,
    "parts.strip_without_pin_names": _spec("U1", LDO, value="LOAD", footprint="SOIC-8",
                                           symbol=_strip(8)),
}
FIX = {"parts.chip_as_connector": "Regulator_Linear:MCP1700x-330xxTT",
       "parts.symbol_wrong_kind": "Device:LED", "parts.symbol_wrong_polarity": "Device:Q_PMOS",
       "parts.symbol_wrong_pins": "Transistor_FET:2N7002",
       "parts.anonymous_symbol": "Transistor_FET:2N7002",
       "parts.unpolarised_symbol": "Device:C_Polarized"}


def test_every_symbol_rule_is_registered_and_seeded():
    assert set(SEEDED) == set(SYMBOL_RULES)
    assert {r: RULES[r] for r in SYMBOL_RULES} == SYMBOL_RULES
    assert "error" not in SYMBOL_RULES.values()                    # none refuses a build


@needs_stock
@pytest.mark.parametrize("rule", sorted(SEEDED))
def test_a_seeded_symbol_is_found_once_and_its_replacement_clears_it(rule):
    spec = copy.deepcopy(SEEDED[rule])
    (hit,) = identify_parts(spec).violations
    ref = spec["parts"][0]["ref"]
    assert hit.rule == rule and hit.refs == (ref,) and hit.replacement == FIX.get(rule)
    rows = [f for f in check_spec(spec, forecast=False)["findings"] if ref in f["refs"]
            and f["rule"].startswith("parts.")]
    assert [(f["rule"], f["message"]) for f in rows] == [(rule, hit.message)]
    if hit.replacement:
        assert hit.replacement in hit.message
        spec["parts"][0]["symbol"] = hit.replacement
        assert not identify_parts(spec).violations


@needs_stock
def test_a_symbol_the_nets_contradict_is_named_and_not_offered():
    crossed = _spec("U1", {"1": "+3V3", "2": "GND", "3": "+5V"}, **MCP1700)
    (hit,) = identify_parts(crossed).violations
    assert hit.replacement is None and hit.rejected == "Regulator_Linear:MCP1700x-330xxTT"
    assert "Do not swap it in" in hit.message and '"symbol": "Reg' not in hit.message
    rules = [f["rule"] for f in check_spec(crossed, forecast=False)["findings"]
             if f["refs"] == ["U1"]]
    assert rules == ["parts.pinout_mismatch"]                      # one fault, one finding


@needs_stock
def test_no_swap_is_offered_without_a_symbol_for_the_package_and_the_voltage():
    for part in ({"footprint": "SOT-23-5"}, {"value": "MCP1700-9.9"}):
        (hit,) = identify_parts(_spec("U1", LDO, **{**MCP1700, **part})).violations
        assert hit.rule == "parts.chip_as_connector" and hit.replacement is None


def test_a_polarised_capacitor_wired_the_other_way_round_is_not_swapped():
    spec = _spec("C1", {"1": "GND", "2": "+5V"}, value="47uF",
                 footprint="CP_Radial_D8.0mm_P5.00mm", symbol="Device:C")
    (hit,) = identify_parts(spec).violations
    assert hit.replacement is None and "check which pad is +" in hit.message


def test_a_stand_in_gets_the_mild_rule_and_synthesis_silences_it():
    spec = copy.deepcopy(SEEDED["parts.strip_without_pin_names"])
    (hit,) = identify_parts(spec).violations
    assert "U1" in hit.message and "J9" not in hit.message
    assert not identify_parts({**spec, "synth_ic_symbols": True}).violations


# --- the stock lookup ---------------------------------------------------------------

def test_the_part_number_and_voltage_rules():
    assert part_numbers("MCP1700-3.3") == ["MCP1700-3.3", "MCP1700"]
    assert part_numbers("1k") == part_numbers("MCU") == part_numbers(None) == []
    ids = ["L:MCP1700x-250xxTT", "L:MCP1700x-330xxTT", "L:MCP1700x-500xxTT"]
    assert voltage_variants(ids, "MCP1700", "MCP1700-5.0") == ids[2:]     # not 2.50 V
    assert voltage_variants(ids, "MCP1700", "MCP1700-9.9") == []
    assert same_package("SOIC-8_3.9X4.9MM_P1.27MM", "SOIC-8")
    assert not same_package("SOIC-8-1EP_3.9X4.9MM", "SOIC-8")


@needs_stock
def test_the_quick_pad_list_is_that_of_the_parsed_pins():
    index = stock_index()
    for lib_id in ("Regulator_Linear:MCP1700x-330xxTT", "Amplifier_Operational:LM358",
                   "Device:Q_NMOS"):                               # LM358 extends LM2904
        assert index.pads(lib_id) == index.pins(lib_id).keys() != set()


# --- the conventions ----------------------------------------------------------------

def test_the_convention_table_speaks_of_known_kinds_roles_and_sides():
    assert set(CONVENTIONS) <= set(KINDS)
    for kind, rule in CONVENTIONS.items():
        assert set(rule.sides) <= set(ROLES) and set(rule.sides.values()) <= {
            "left", "right", "up", "down"}, kind
        assert rule.why and (rule.current is None or set(rule.current) <= set(rule.sides))
        if rule.down and rule.current:
            assert [rule.sides[r] for r in rule.current] == ["up", "down"], kind


@pytest.mark.parametrize(("kind", "role", "side"), [
    ("linear_regulator", "input", "left"), ("linear_regulator", "output", "right"),
    ("linear_regulator", "ground", "down"), ("linear_regulator", "enable", "left"),
    ("nmos", "gate", "left"), ("nmos", "drain", "up"), ("nmos", "source", "down"),
    ("pmos", "source", "up"), ("pmos", "drain", "down"), ("npn", "collector", "up"),
    ("pnp", "emitter", "up"), ("led", "anode", "up"), ("opamp", "inverting", "left"),
    ("opamp", "output", "right")])
def test_the_conventions_the_owner_and_the_textbooks_agree_on(kind, role, side):
    assert CONVENTIONS[kind].side_of(role) == side


def test_a_header_faces_its_circuit_with_its_pins_in_order():
    chip = {"ref": "U1", "value": "XR9", "symbol": "Regulator_Linear:AMS1117-3.3",
            "footprint": "SOT-223", "at_mm": [90, 50]}
    spec = _spec("J1", {"1": "RAW", "2": "GND"}, chip, value="PWR", footprint="PinHeader_1x2",
                 symbol=_strip(2))
    spec["parts"] = [p for p in spec["parts"] if p["ref"] != "J9"]
    spec["nets"] = [{"name": "RAW", "nodes": [["J1", "1"], ["U1", "3"]]},
                    {"name": "GND", "nodes": [["J1", "2"], ["U1", "1"]]}]
    part = _part(spec, "J1")
    assert part.flow == "input" and CONNECTOR.edge[part.flow] == "left"
    assert list(pin_sides(part)) == ["1", "2"] and set(pin_sides(part).values()) == {"right"}
    assert CONNECTOR.pin_order == "physical"


@pytest.mark.parametrize("flow", ["input", "output"])
@pytest.mark.parametrize("symbol", ["Device:FerriteBead", "Device:L", "Device:Fuse", "Device:D"])
def test_a_connector_is_followed_through_a_part_in_its_line(symbol, flow):
    """The net of the header has a name that says nothing. Only the pin of the chip behind the
    part in the line tells which way the power goes (O14)."""
    spec = {"parts": [{"ref": "J1", "value": "PWR", "symbol": _strip(2),
                       "footprint": "PinHeader_1x2"},
                      {"ref": "X1", "value": "", "symbol": symbol, "footprint": ""},
                      {"ref": "U1", "value": "XR9", "symbol": _strip(2), "footprint": "",
                       "pins": {"1": {"role": "ground"}, "2": {"role": flow}}}],
            "nets": [{"name": "RAW", "nodes": [["J1", "1"], ["X1", "1"]]},
                     {"name": "MID", "nodes": [["X1", "2"], ["U1", "2"]]},
                     {"name": "GND", "nodes": [["J1", "2"], ["U1", "1"]]}]}
    assert _part(spec, "J1").flow == flow


def test_a_pin_nobody_identifies_gets_no_side():
    part = _part(_spec("Q1", {**FET, "1": "CTL"}, value="XYZ", footprint="", symbol=_strip(3)),
                 "Q1")
    assert pin_sides(part) == {}


# --- the corpus ----------------------------------------------------------------------

_REF, _HELD = "hand_authored_references/", "held_out/"
#: Two references as they were before they got KiCad's own symbols.
_STRIP = "strip_symbols_366/"
#: Every part of the dataset specs drawn with a symbol that does not express it, each read
#: and right (2026-12-22): ``{spec: {rule: refs}}``.
KNOWN = {
    "dense_corpus/power_tree_3_ldos_8_consumers": {"chip_as_connector": "U1 U2 U3"},
    "label_placement/mcu_dense_left_bus": {"chip_as_connector": "U1"},
    "phase17_slot_ground": {"chip_as_connector": "U1"},
    "phase17_split_ground": {"chip_as_connector": "U1 U2"},
    **{_REF + name: {"chip_as_connector": "U1"} for name in (
        "adp5052", "ams1117", "compensation_network", "lmr33630", "lt3045", "lt8640", "lt8640s",
        "max38641", "opamp_inverter", "regulator_with_fb_and_indicator", "tlv70033",
        "tps546c23", "tps546c25", "tps61088", "tps65263", "tps7h4012")},
    _STRIP + "dual_ldo_power_tree": {"chip_as_connector": "U1 U2"},
    _STRIP + "mosfet_gate_drive": {"chip_as_connector": "Q1"},
    _REF + "tps59124": {"chip_as_connector": "Q1 Q2 Q3 Q4 U1"},
    _HELD + "bq25622_planes": {"chip_as_connector": "U1"},
    _HELD + "interf_u": {"symbol_wrong_kind": "D1 D2", "unpolarised_symbol": "C1 C4 C5 C6"},
    _HELD + "kit": {"chip_as_connector": "F201", "symbol_wrong_kind": "D301 D302",
                    "unpolarised_symbol": "C212 C215"},
    _HELD + "tigard": {
        "chip_as_connector": "Q1 RN1 RN2 RN3 RN4 RN5 RN6 RN7 RN8 SW1 SW2 U1 U2 U4 U5 U6 Y1",
        "symbol_wrong_kind": "D1 D2 D3 D4 D5"},
}


@needs_stock
def test_no_false_alarm_over_the_dataset_specs():
    """A new spec that adds a hit is either drawn wrong or shows a false alarm: look before
    you list it here."""
    assert len(CORPUS) > 200
    found: dict[str, dict[str, str]] = {}
    mild = 0
    offered: Counter = Counter()
    for path in CORPUS:
        by_rule: dict[str, list[str]] = {}
        for hit in identify_parts(json.loads(path.read_text())).violations:
            if hit.rule == "parts.strip_without_pin_names":
                mild += 1
                continue
            by_rule.setdefault(hit.rule.removeprefix("parts."), []).extend(hit.refs)
            offered[hit.rule.removeprefix("parts."), bool(hit.replacement)] += 1
            assert hit.rejected is None
        if by_rule:
            name = str(path.relative_to(DATASETS)).removesuffix("/spec.json")
            found[name.removesuffix(".spec.json")] = {
                rule: " ".join(sorted(refs)) for rule, refs in by_rule.items()}
    assert found == KNOWN
    assert mild == MILD
    assert offered == Counter(OFFERED)


#: Parts on a strip whose pins are not named, and ``{(rule, a replacement was proven): parts}``.
MILD = 58
OFFERED = {("chip_as_connector", True): 10, ("chip_as_connector", False): 40,
           ("symbol_wrong_kind", True): 9, ("unpolarised_symbol", True): 6}


def test_a_chip_is_no_connector_because_of_its_reference():
    """`USB1` is a socket, unless its value is a chip of KiCad's and it stands on a chip's pads."""
    strip = "Connector_Generic:Conn_01x08"
    chip = ("USB1 | CH9102F | " + strip + " | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "ic")
    plug = ("USB1 | USB_C | " + strip + " | Connector_USB:USB_C_Plug_X", "connector")
    for row, kind in (chip, plug):
        spec = written(row + "\nR1 | 1k", "GND: USB1.1 R1.2\nTXD: USB1.2 R1.1")
        assert identify_parts(spec).parts["USB1"].kind == kind
