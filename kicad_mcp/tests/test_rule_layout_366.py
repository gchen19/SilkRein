"""#366 — the rule layout as a package: ``draw(spec)`` gives a drawing and says what it did.

* the owner's two circuits are checked by composition (what stands over what, what is left of
  what, which nets carry a name), not by the bytes of the sheet;
* every fix that came with the port has one test on the spec that showed it;
* a chip on a header symbol gets KiCad's own symbol or a box with its pads, and both are said;
* no drawing is better than a wrong one: each reason to decline is seeded once.
"""
from __future__ import annotations

import copy
import functools
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw, edge_riders, sheet_text
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck, pieces
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.sch_gd.verification.netlist import (
    KICAD_CLI,
    _run_cli_netlist,
    compare,
    parse_kicad_netlist,
    spec_netlist,
)

REFERENCES = Path(__file__).parent / "datasets" / "hand_authored_references"
STRIPS = REFERENCES.parent / "strip_symbols_366"
UP, DOWN, LEFT, RIGHT = (0, -1), (0, 1), (-1, 0), (1, 0)
FAULTS = ("body_overlap", "wire_through_body", "wire_on_foreign_pin", "crossing", "glyph_on_body",
          "glyph_on_glyph", "text_on_text", "unplaced")
pytestmark = pytest.mark.skipif("Regulator_Linear:MCP1700x-330xxTT" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")


def _spec(name: str) -> dict:
    return json.loads((REFERENCES / name / "spec.json").read_text())


def _strip_spec(name: str) -> dict:
    """The same circuit with its chips on header strips, as the spec was before #366."""
    return json.loads((STRIPS / f"{name}.spec.json").read_text())


@functools.cache
def _drawn(name: str, load=_spec):
    """``(drawing, report)`` of a dataset spec."""
    result = draw(load(name))
    assert result.drawing is not None, result.report.declined
    return result.drawing, result.report


def _pin(d, ref: str, pad: str):
    return next(q for q in d.pins(ref) if q.num == pad)


def _x(d, ref: str) -> float:
    pins = [q.at[0] for q in d.pins(ref)]
    return (min(pins) + max(pins)) / 2


def _joined(d, *ends: tuple[str, str]) -> bool:
    """Do drawn wires alone join these pins?"""
    piece = pieces(d)[0]
    return len({piece[e] for e in ends}) == 1


def _clean(d) -> None:
    found = metrics(d)
    assert {k: found[k] for k in FAULTS if found.get(k)} == {}
    assert netcheck(d) == set()


# --- the owner's two circuits -------------------------------------------------


def test_the_ldo_chain_reads_from_left_to_right():
    d, report = _drawn("dual_ldo_power_tree")
    _clean(d)
    assert report.missed == ()
    assert [_x(d, r) for r in ("C1", "U1", "C3", "U2", "C5")] == sorted(
        _x(d, r) for r in ("C1", "U1", "C3", "U2", "C5"))
    for u in ("U1", "U2"):  # MCP1700: 1 = GND, 2 = VOUT, 3 = VIN
        assert [_pin(d, u, p).out for p in "321"] == [LEFT, RIGHT, DOWN]
    assert _pin(d, "U1", "3").at[1] == _pin(d, "U2", "3").at[1]  # one power line through both
    assert _joined(d, ("U1", "2"), ("U2", "3"), ("C3", "1"), ("C4", "1"))
    assert d.labels == []  # the supplies are named by their symbols, nothing leaves the sheet
    assert {n for n, *_ in d.powers} == {"VIN_5V", "VDD_3V3", "VDD_1V8", "GND"}
    for ref in ("C1", "C2", "C3", "C4", "C5", "C6"):  # upright, ground at the bottom
        live, ground = sorted(d.pins(ref), key=lambda q: q.at[1])
        assert live.at[0] == ground.at[0]
        assert ground.net == "GND"


def test_the_low_side_switch_has_its_load_in_one_column():
    d, report = _drawn("mosfet_gate_drive")
    _clean(d)
    assert report.missed == ()
    path = [_pin(d, *e) for e in (("Rs", "1"), ("Rs", "2"), ("D1", "2"), ("D1", "1"),
                                  ("Q1", "3"), ("Q1", "2"))]
    assert len({q.at[0] for q in path}) == 1
    assert [q.at[1] for q in path] == sorted(q.at[1] for q in path)  # supply over load over FET
    assert _pin(d, "Q1", "1").out == LEFT
    assert _x(d, "U1") < _x(d, "Rg") < _x(d, "Rpd") < _x(d, "Q1")  # the drive comes from the left
    assert _joined(d, ("Rg", "2"), ("Rpd", "1"), ("Q1", "1"))
    assert _joined(d, ("U1", "3"), ("Rg", "1"))
    assert _joined(d, ("Rpd", "2"), ("Q1", "2"))
    assert {n for n, *_ in d.labels} - d.named == {"SENSE"}  # the only net that leaves the sheet
    assert all(rot % 360 == 0 for _n, _at, rot in d.powers)  # supplies up, grounds down


# --- the rule fixes of the port -----------------------------------------------


def test_a_decoupling_capacitor_stands_beside_the_pin_it_serves():
    d, _report = _drawn("mosfet_gate_drive")
    supply, cap = _pin(d, "U1", "1"), _pin(d, "Cmcu", "1")
    assert _joined(d, ("U1", "1"), ("Cmcu", "1"))
    assert abs(supply.at[0] - cap.at[0]) <= 7.62
    assert abs(supply.at[1] - cap.at[1]) <= 12.7


def test_an_output_is_a_supply_only_where_a_regulator_makes_it():
    d = draw(_regulator()).drawing
    assert "VOUT" in {n for n, *_ in d.powers}
    spec = json.loads(json.dumps(_spec("source_follower"))
                      .replace('"VOUT"', '"SOURCE"').replace('"OUT"', '"VOUT"'))
    d, report = (r := draw(spec)).drawing, r.report
    assert "VOUT" not in {n for n, *_ in d.powers}
    assert "VOUT" in {n for n, *_ in d.labels}
    assert {r.id: r.met for r in report.rules}["O11"] is True


def _regulator() -> dict:
    """A fixed regulator with a capacitor on both sides, on a header symbol."""
    part = {"footprint": "Package_TO_SOT_SMD:SOT-223-3_TabPin2"}
    nodes = {"VIN": [["U1", "3"], ["C1", "1"]], "VOUT": [["U1", "2"], ["C2", "1"]],
             "GND": [["U1", "1"], ["C1", "2"], ["C2", "2"]]}
    return {"parts": [{"ref": "U1", "value": "AMS1117-3.3",
                       "symbol": "Connector_Generic:Conn_01x03", **part},
                      {"ref": "C1", "value": "10uF", "symbol": "Device:C",
                       "footprint": "Capacitor_SMD:C_0603_1608Metric"},
                      {"ref": "C2", "value": "22uF", "symbol": "Device:C",
                       "footprint": "Capacitor_SMD:C_0603_1608Metric"}],
            "nets": [{"name": n, "nodes": v} for n, v in nodes.items()]}


@pytest.mark.parametrize(("name", "part"), [("vdda_bead_filter", "FB1"), ("vdda_0r_filter", "R1")])
def test_a_filtered_supply_is_wired_to_the_pin_that_faces_the_filter(name, part):
    d, report = _drawn(name)
    _clean(d)
    pin = next(q for q in d.pins("U1") if q.net == "VDDA")
    source = next(q for q in d.pins(part) if q.net == "VDDA")
    assert pin.out == LEFT
    assert _x(d, part) < pin.at[0]
    assert _joined(d, ("U1", pin.num), (part, source.num))
    assert "VDDA" not in {n for n, *_ in d.powers}
    assert {r.id: r.met for r in report.rules}["O9"] is True


def test_a_shunt_reference_stands_upright():
    d, report = _drawn("tl431_shunt_ref")
    _clean(d)
    ref = next(r for r, k in report.kinds.items() if k == "shunt_reference")
    pins = {q.name: q for q in d.pins(ref)}
    assert pins["K"].at[0] == pins["A"].at[0]
    assert pins["K"].at[1] < pins["A"].at[1]
    assert pins["REF"].out in (LEFT, RIGHT)


def test_a_wire_along_a_body_is_found_and_the_arrows_of_an_led_are_no_body():
    d, _report = _drawn("led_single_sink")
    assert edge_riders(d) == []
    seeded = copy.copy(d)
    x0, y0, _x1, y1 = d.body("U1")
    seeded.wires = [*d.wires, ("PA9", (x0, y0), (x0, y1))]
    assert edge_riders(seeded) == [("PA9", "U1")]


# --- symbols ------------------------------------------------------------------


def test_a_chip_on_a_header_symbol_gets_its_own_symbol_and_keeps_its_pads():
    d, report = _drawn("dual_ldo_power_tree", _strip_spec)
    assert {(s.ref, s.old, s.new, s.how) for s in report.substitutions} == {
        ("U1", "Connector_Generic:Conn_01x03", "Regulator_Linear:MCP1700x-330xxTT", "stock"),
        ("U2", "Connector_Generic:Conn_01x03", "Regulator_Linear:MCP1700x-180xxTT", "stock")}
    right, _report = _drawn("dual_ldo_power_tree")
    assert d.parts == right.parts                    # drawn as if the spec had named them
    d, report = _drawn("mosfet_gate_drive", _strip_spec)
    assert {s.ref: s.how for s in report.substitutions} == {"U1": "box", "Q1": "stock"}
    assert {q.num: q.net for q in d.pins("U1")} == {"1": "VCC", "2": "GND", "3": "GPIO",
                                                   "4": "SENSE"}


def test_a_symbol_whose_pin_names_meet_is_a_box():
    """The spec's own three-pin supervisor writes VCC, GND and RESET over one another."""
    _d, report = _drawn("mcu_reset_supervisor")
    assert {s.ref: (s.how, s.why) for s in report.substitutions}["U2"] == (
        "box", "its pin names cannot be read")


def test_a_part_nobody_can_name_is_a_plain_box_and_is_reported():
    spec = _regulator()
    spec["parts"][0].update(ref="A1", value="XQZ-77", footprint="Module:XQZ")
    spec = json.loads(json.dumps(spec).replace('"U1"', '"A1"').replace('"VOUT"', '"NODE_A"')
                      .replace('"VIN"', '"NODE_B"').replace('"GND"', '"NODE_C"'))
    d, report = (r := draw(spec)).drawing, r.report
    assert set(report.unknown) == {"A1"}
    assert {s.ref: s.how for s in report.substitutions} == {"A1": "box"}
    assert d.parts["A1"].symbol.startswith("rule_layout:")
    assert {q.num: q.net for q in d.pins("A1")} == {"1": "NODE_C", "2": "NODE_A", "3": "NODE_B"}


def test_a_chip_without_a_symbol_keeps_every_wired_pad():
    """The spec names no symbol and the footprint tells nothing: the default is a resistor, with
    two of the isolator's four wired pads."""
    spec = {"parts": [{"ref": "U1", "value": "digital_isolator",
                       "footprint": "Package_DIP:DIP-8_W10.16mm"},
                      *({"ref": f"R{i}", "value": "1k", "symbol": "Device:R", "footprint": "0603"}
                        for i in (1, 2))],
            "nets": [{"name": n, "nodes": [["U1", pad], [r, p]]} for n, pad, r, p in (
                ("A", "1", "R1", "1"), ("B", "4", "R1", "2"),
                ("C", "5", "R2", "1"), ("D", "8", "R2", "2"))]}
    d, report = (r := draw(spec)).drawing, r.report
    assert [(s.ref, s.old, s.how, s.why) for s in report.substitutions] == [
        ("U1", "Device:R", "box", "nothing says which symbol it takes")]
    assert {q.num: q.net for q in d.pins("U1") if q.net} == {"1": "A", "4": "B", "5": "C", "8": "D"}


def test_a_wired_pad_that_the_symbol_marks_as_open_stays_on_its_net():
    """The spec grounds pad 4 of a TLV70033. KiCad takes a no-connect pin off every net, so its
    own symbol would open the net; the box keeps the pad on it."""
    d, report = _drawn("tlv70033")
    assert {s.ref: s.how for s in report.substitutions} == {"U1": "box"}
    assert "pad 4" in report.substitutions[0].why
    assert _pin(d, "U1", "4").type != "no_connect"
    assert _joined(d, ("U1", "2"), ("U1", "4"))


def test_a_header_stays_a_header_and_a_power_input_faces_right():
    spec = _regulator()
    spec["parts"].append({"ref": "J1", "value": "DC IN", "symbol": "Connector_Generic:Conn_01x02",
                          "footprint": "PinHeader_1x02"})
    spec["nets"][0]["nodes"].append(["J1", "1"])
    spec["nets"][2]["nodes"].append(["J1", "2"])
    d, report = (r := draw(spec)).drawing, r.report
    assert d.parts["J1"].symbol == "Connector_Generic:Conn_01x02"
    assert "J1" not in {s.ref for s in report.substitutions}
    assert {q.out for q in d.pins("J1")} == {RIGHT}
    assert _x(d, "J1") < _x(d, "U1")
    first, second = sorted(d.pins("J1"), key=lambda q: q.at[1])
    assert (first.num, second.num) == ("1", "2")


# --- the contract of draw() ---------------------------------------------------


def _reason(spec, **limits) -> str:
    result = draw(spec, **limits)
    assert result.drawing is None
    return result.report.declined


def test_every_reason_to_decline_is_said():
    spec = _regulator()
    assert "no parts" in _reason({"parts": [], "nets": []})
    assert "3 parts" in _reason(spec, max_parts=2)
    lost = copy.deepcopy(spec)
    lost["parts"][1]["symbol"] = "No_Such_Library:C"
    assert "symbol" in _reason(lost)
    assert os.sep not in _reason(lost)


def test_a_symbol_that_joins_two_nets_is_refused():
    """Pads A4 and A9 of KiCad's 16-pin USB-C symbol are one point; the spec has them apart."""
    spec = {"parts": [{"ref": "J1", "value": "USB", "footprint": "USB_C",
                       "symbol": "Connector:USB_C_Receptacle_USB2.0_16P"},
                      {"ref": "C1", "value": "1uF", "symbol": "Device:C",
                       "footprint": "Capacitor_SMD:C_0603_1608Metric"}],
            "nets": [{"name": "VBUS", "nodes": [["J1", "A4"], ["C1", "1"]]},
                     {"name": "GND", "nodes": [["J1", "A9"], ["C1", "2"]]}]}
    assert "joins the pads" in _reason(spec)
    spec["nets"][1]["nodes"][0][1] = "A1"                    # A9 open: it goes with A4 (#693)
    j1 = {q.num: q.net for q in draw(spec).drawing.pins("J1")}
    assert (j1["A4"], j1["A9"], j1["A1"]) == ("VBUS", "VBUS", "GND")


def test_the_input_and_the_catalog_stay_as_they_were():
    spec = _spec("mosfet_gate_drive")
    before, index = copy.deepcopy(spec), stock_index()
    first = draw(spec, max_evals=400)
    assert spec == before
    assert stock_index() is index
    assert sheet_text(draw(spec, max_evals=400).drawing) == sheet_text(first.drawing)


def test_the_drawing_does_not_depend_on_the_hash_seed():
    code = ("import hashlib, json, sys\n"
            "from silkrein.schematic.authoring.rule_layout import draw, sheet_text\n"
            "for f in sys.argv[1:]:\n"
            "    r = draw(json.load(open(f)), max_evals=600)\n"
            "    print(hashlib.sha256(sheet_text(r.drawing).encode()).hexdigest())\n")
    files = [str(REFERENCES / n / "spec.json") for n in ("mosfet_gate_drive", "i2c_pullup_pair",
                                                        "wheatstone_bridge")]
    said = {
        subprocess.run([sys.executable, "-c", code, *files], check=True, capture_output=True,
                       text=True, stdin=subprocess.DEVNULL,
                       env={**os.environ, "PYTHONHASHSEED": seed,
                            "PYTHONPATH": os.pathsep.join(filter(None, sys.path))}).stdout
        for seed in ("1", "2")
    }
    assert len(said) == 1
    assert len(said.pop().split()) == len(files)


def test_a_missed_rule_is_named_with_what_broke_it():
    """A regulator whose capacitors lost their drawn ground: the report must say so, not pass.

    The sheet was ``back_to_back_fet`` as the layout draws it: its ground is in two pieces, the
    divider's and the load's. Each has its symbol, and the owner calls that fine (2026-12-24)."""
    assert not _drawn("back_to_back_fet")[1].missed
    result = draw(_spec("ldo_3v3_board"))
    d = result.drawing
    assert "O2" not in {r.id for r in result.report.missed}
    d.wires[:] = [w for w in d.wires if w[0] != "GND"]
    d.powers[:] = [g for g in d.powers if g[0] != "GND"]
    for q in (q for r in d.parts for q in d.pins(r) if q.net == "GND"):
        d.power("GND", q.at)
    report = result.check(d)
    assert [r.id for r in report.missed] == ["O2"]
    (told,) = report.missed[0].findings
    assert told == ("GND has 6 symbols where one straight rail fits: D1 pin 1, J1 pin 2, "
                    "C1 pin 2, U1 pin 1, C2 pin 2, J2 pin 2")  # the LED and what stands beyond it
    assert [r.id for r in report.rules] == [f"O{i}" for i in range(1, 15)]
    assert next(r for r in report.rules if r.id == "O10").met is None


# --- KiCad's own reading of the sheet -----------------------------------------


@pytest.mark.skipif(not Path(KICAD_CLI).exists(), reason="kicad-cli is not installed")
@pytest.mark.parametrize("name", ["dual_ldo_power_tree", "mosfet_gate_drive", "tlv70033"])
def test_kicad_reads_the_nets_of_the_spec(name, tmp_path):
    d, report = _drawn(name)
    sheet = tmp_path / "sheet.kicad_sch"
    sheet.write_text(sheet_text(d))
    nets = parse_kicad_netlist(_run_cli_netlist(sheet)[0])
    assert compare(nets, spec_netlist(_spec(name))) == (True, {})
    shown = {re.sub(r"^/", "", n) for n in nets}
    assert {n["name"] for n in _spec(name)["nets"]} - set(report.unnamed) <= shown


def test_a_channel_that_only_the_bus_itself_passes_has_no_slant_to_choose():
    """Two strangers' boards lost their drawing to this: no entry, and a wire of another net."""
    from silkrein.schematic.authoring.rule_layout.paint import _entry_cost
    rows = [(10, 4.0, 1, None), (14, 8.0, -1, None)]
    assert _entry_cost(rows, [12], lambda _r, t: t, (-1, 1)) == 0
