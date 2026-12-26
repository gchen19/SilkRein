"""#693 — the board nets the pads of pins stacked on a wired pin, and refuses a wired
pin that has no pad.

``RF_Module:ESP32-WROOM-32`` draws GND once: pins 15, 38 and 39 are hidden on pin 1. A
spec that wired ``U1.1`` built a board whose thermal pad and two more ground pads carried
no net. KiCad's own netlist of the emitted schematic is the oracle throughout.
"""
from __future__ import annotations

import shutil

import pytest
from silkrein.core.authoring.stacked_pin_numbers import expand_pin_number
from silkrein.core.sch_build_error import SchematicBuildError
from silkrein.layout.authoring.pcb.schematic_parity_sync import read_board_pad_nets
from silkrein.parts.authoring.library_footprint import resolve_library_footprint_path
from silkrein.parts.authoring.pcb.stacked_pins import pin_stacks

from kicad_mcp.authoring import netlist_partition as NP
from kicad_mcp.authoring import project_builder
from kicad_mcp.authoring.pcb_writer import build_pcb
from kicad_mcp.authoring.project_builder import build_project
from kicad_mcp.authoring.symbol_resolver import check_pin_pad_agreement

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                                 reason="kicad-cli not on PATH")
_SOT23 = "Package_TO_SOT_SMD:SOT-23"
_PHOTO_LAND = "OptoDevice:Hamamatsu_S14160-6050HS"            # pads A, K
pytestmark = pytest.mark.skipif(
    resolve_library_footprint_path("RF_Module:ESP32-WROOM-32")[0] is None
    or resolve_library_footprint_path(_PHOTO_LAND)[0] is None,
    reason="KiCad stock libraries not installed")


def _esp(name: str, gnd: str) -> dict:
    lib = f"RF_Module:{name}"
    return {"parts": [
        {"ref": "U1", "value": name, "symbol": lib, "footprint": lib, "at_mm": [100, 100]},
        {"ref": "C1", "value": "100n", "symbol": "Device:C", "at_mm": [70, 100],
         "footprint": "Capacitor_SMD:C_0603_1608Metric"}],
        "nets": [{"name": "+3V3", "nodes": [["U1", "2"], ["C1", "1"]]},
                 {"name": "GND", "nodes": [["U1", gnd], ["C1", "2"]]}]}


def _photodiode(**part) -> dict:
    return {"parts": [
        {"ref": "D1", "value": "PD", "symbol": "Device:D_Photo", "footprint": _PHOTO_LAND,
         "at_mm": [100, 100], **part},
        {"ref": "R1", "value": "1k", "symbol": "Device:R", "at_mm": [70, 100],
         "footprint": "Resistor_SMD:R_0603_1608Metric"}],
        "nets": [{"name": "ANODE", "nodes": [["D1", "2"], ["R1", "1"]]},
                 {"name": "CATHODE", "nodes": [["D1", "1"], ["R1", "2"]]}]}


def _symbol(*pins, units=None) -> str:
    """A symbol block: ``pins`` are ``(number, type, x[, hidden])`` of unit 1, ``units``
    more ``{unit: pins}``."""
    def body(rows):
        return " ".join(
            f'(pin {t} line (at {x} 0 0) (length 2.54) {"(hide yes)" if hid else ""} '
            f'(name "P{n}") (number "{n}"))' for n, t, x, *rest in rows
            for hid in [bool(rest and rest[0])])
    drawn = {1: pins, **(units or {})}
    return '(symbol "T:X" ' + " ".join(
        f'(symbol "X_{u}_1" {body(rows)})' for u, rows in drawn.items()) + ")"


# --- which pins KiCad joins --------------------------------------------------

def test_pins_at_one_point_are_a_stack_hidden_or_not():
    assert pin_stacks(_symbol(("1", "power_in", 0), ("2", "passive", 0, True),
                              ("3", "input", 0), ("4", "input", 5))) == [["1", "2", "3"]]
    assert pin_stacks(_symbol(("1", "passive", 0), ("2", "passive", 0.01))) == []


def test_a_no_connect_pin_is_never_in_a_stack():
    assert pin_stacks(_symbol(("1", "passive", 0), ("2", "no_connect", 0, True))) == []


def test_pins_of_two_units_at_one_point_are_not_a_stack():
    """Every unit is drawn around its own origin; pin 6 is drawn in both, as on
    ``Diode:BAT54SDW``."""
    assert pin_stacks(_symbol(("1", "passive", 5), ("6", "passive", 0),
                              units={2: [("2", "passive", 0), ("6", "passive", 5)]})) == []


def test_a_pin_common_to_all_units_stacks_with_each():
    assert pin_stacks(_symbol(("1", "passive", 0), units={
        0: [("9", "passive", 0)], 2: [("2", "passive", 5)]})) == [["1", "9"]]


@pytest.mark.parametrize(("number", "pads"), [
    ("7", ["7"]), ("[1,15,38-40]", ["1", "15", "38", "39", "40"]),
    ("[A1-A3, B2]", ["A1", "A2", "A3", "B2"]),
    ("[3-1]", ["[3-1]"]), ("[A1-B3]", ["[A1-B3]"]), ("[]", ["[]"]), ("[1,]", ["[1,]"])])
def test_the_stacked_notation(number, pads):
    assert expand_pin_number(number) == pads


def _about(ref: str, warnings: list[str]) -> list[str]:
    """Warnings that name ``ref``, apart from two a spec draws whatever its pins do:
    0.2 mm thermal holes on the default profile (#548), and a legacy ``at_mm`` pose
    not being kept on the sheet (#716)."""
    return [w for w in warnings
            if ref in w and "pad hole" not in w and "the sheet does not keep" not in w]


# --- the board ---------------------------------------------------------------

@needs_kicad
@pytest.mark.parametrize(("name", "gnd"), [
    ("ESP32-WROOM-32", "1"),                  # hidden pins at pin 1
    ("ESP32-WROOM-32E", "[1,15,38,39]")])     # one pin in stacked notation
def test_every_ground_pad_of_the_module_is_on_gnd(tmp_path, name, gnd):
    res = build_project(_esp(name, gnd), tmp_path, project_name="t")
    pads = read_board_pad_nets((tmp_path / "t.kicad_pcb").read_text())
    assert {p: pads["U1", p] for p in ("1", "15", "38", "39")} == dict.fromkeys(
        ("1", "15", "38", "39"), frozenset({"GND"}))
    kicad = NP._export_netlist(tmp_path / "t.kicad_sch")["GND"]
    assert {pin for pin, nets in pads.items() if nets == {"GND"}} == kicad
    part = res["netlist_partition"]
    assert part["ok"] and part["renamed"] == [] and part["unverified_pins"] == 0
    assert not _about("U1", res["warnings"])


def test_a_board_only_build_nets_them_too_and_names_them(tmp_path):
    res = build_pcb(_esp("ESP32-WROOM-32", "1"), tmp_path / "b.kicad_pcb")
    assert res["pin_pad_map"]["stacked"] == [
        {"ref": "U1", "pin": p, "pad": p, "net": "GND", "stacked_on": "1"}
        for p in ("15", "38", "39")]
    assert res["pin_pad_map"]["unresolved"] == []


def test_a_pin_the_spec_wires_itself_keeps_its_net(tmp_path):
    """Two nets on one stack is a short in the schematic; the board does not guess."""
    spec = _esp("ESP32-WROOM-32", "1")
    spec["nets"].append({"name": "AGND", "nodes": [["U1", "39"]]})
    build_pcb(spec, tmp_path / "b.kicad_pcb")
    pads = read_board_pad_nets((tmp_path / "b.kicad_pcb").read_text())
    assert [pads["U1", p] for p in ("1", "15", "39")] == [{"GND"}, {""}, {"AGND"}]


def test_a_symbol_the_spec_carries_is_read(tmp_path):
    spec = {"_lib_symbols": {"T:X": _symbol(("1", "passive", 0), ("2", "passive", 0, True),
                                            ("3", "no_connect", 0, True))},
            "parts": [{"ref": "Q1", "value": "X", "symbol": "T:X", "footprint": _SOT23}],
            "nets": [{"name": "N", "nodes": [["Q1", "1"]]}]}
    build_pcb(spec, tmp_path / "b.kicad_pcb")
    pads = read_board_pad_nets((tmp_path / "b.kicad_pcb").read_text())
    assert [pads["Q1", p] for p in "123"] == [{"N"}, {"N"}, {""}]


def test_a_stacked_pin_follows_the_pin_map_and_never_takes_a_netted_pad(tmp_path):
    spec = {"_lib_symbols": {"T:X": _symbol(("A", "passive", 0), ("B", "passive", 0, True),
                                            ("C", "passive", 0, True), ("D", "passive", 5))},
            "parts": [{"ref": "Q1", "value": "X", "symbol": "T:X", "footprint": _SOT23,
                       "pin_map": {"A": "1", "B": "2", "C": "3", "D": "3"}}],
            "nets": [{"name": "N", "nodes": [["Q1", "A"]]},
                     {"name": "M", "nodes": [["Q1", "D"]]}]}
    build_pcb(spec, tmp_path / "b.kicad_pcb")
    pads = read_board_pad_nets((tmp_path / "b.kicad_pcb").read_text())
    assert [pads["Q1", p] for p in "123"] == [{"N"}, {"N"}, {"M"}]


# --- a wired pin with no pad -------------------------------------------------

def test_a_wired_pin_with_no_pad_refuses_before_the_search(tmp_path, monkeypatch):
    monkeypatch.setattr(project_builder, "_emit_all", lambda *_a, **_k: pytest.fail("searched"))
    with pytest.raises(SchematicBuildError, match="has no pad for symbol pin") as info:
        build_project(_photodiode(), tmp_path, project_name="t")
    exc = info.value
    assert exc.code == "node_without_pad" and exc.parts == ("D1",)
    assert exc.nets == ("ANODE", "CATHODE") and "pin_map" in exc.hint
    assert list(tmp_path.iterdir()) == []


@needs_kicad
def test_strict_off_builds_it_and_the_partition_is_not_ok(tmp_path):
    res = build_project(_photodiode(), tmp_path, project_name="t", strict_net_merge=False)
    part = res["netlist_partition"]
    assert part["ok"] is False and not (part["merged"] or part["split"] or part["renamed"])
    assert [(n["ref"], n["pin"], n["net"]) for n in part["nodes_without_pad"]] == [
        ("D1", "2", "ANODE"), ("D1", "1", "CATHODE")]


@needs_kicad
def test_a_pin_map_answers_it(tmp_path):
    res = build_project(_photodiode(pin_map={"1": "K", "2": "A"}), tmp_path, project_name="t")
    pads = read_board_pad_nets((tmp_path / "t.kicad_pcb").read_text())
    kicad = NP._export_netlist(tmp_path / "t.kicad_sch")          # it names a plain wire itself
    nets = {name: {pad for pad, on in pads.items() if on == {name}} for name in kicad}
    assert nets == kicad and {("D1", "A"), ("R1", "1")} in nets.values()
    assert res["netlist_partition"]["ok"] and "nodes_without_pad" not in res["netlist_partition"]
    assert not _about("D1", res["warnings"])


def test_a_node_without_a_pad_is_not_ok_even_when_names_were_not_compared():
    clean = {"checked": True, "ok": True, "merged": [], "split": []}
    row = {"ref": "D1", "pin": "1", "net": "A", "footprint": "F", "pads": ["K"]}
    names = NP.with_nodes_without_pad(NP.names_not_checked("no cli"), [row])
    rep = NP.with_net_names(clean, names)
    assert rep["ok"] is False
    assert rep["nodes_without_pad"] == [{"ref": "D1", "pin": "1", "net": "A", "footprint": "F"}]
    assert "ok" not in NP.with_net_names({"checked": False, "reason": "x"}, names)


def test_a_symbol_named_like_a_unit_keeps_its_pins():
    """``Connector:Raspberry_Pi_2_3`` read as body style 3 of a symbol, so pinless."""
    block = _symbol(("1", "passive", 0), ("2", "passive", 0)).replace(
        '"T:X"', '"T:X_2_3"').replace('"X_1_1"', '"X_2_3_1_1"')
    assert pin_stacks(block) == [["1", "2"]]


@needs_kicad
def test_a_pin_map_renumbers_a_symbol_whose_library_name_starts_with_its_own(tmp_path):
    """The library id ``X_SYM:X`` was rewritten too, and KiCad found no such symbol."""
    block = _symbol(("98", "passive", -5), ("99", "passive", 5)).replace('"T:X"', '"X_SYM:X"')
    spec = _photodiode(symbol="X_SYM:X", pin_map={"98": "K", "99": "A"})
    spec["_lib_symbols"] = {"X_SYM:X": block}
    for net, pin in zip(spec["nets"], ("99", "98"), strict=True):
        net["nodes"][0] = ["D1", pin]
    assert build_project(spec, tmp_path, project_name="t")["netlist_partition"]["ok"]


# --- the agreement check -----------------------------------------------------

def test_equal_counts_under_other_names_disagree():
    reason = check_pin_pad_agreement("Device:D_Photo", _PHOTO_LAND)
    assert "pins with no pad: 1,2" in reason and "pads with no pin: A,K" in reason
    assert check_pin_pad_agreement("Device:D_Photo", _PHOTO_LAND,
                                   pin_map={"1": "K", "2": "A"}) is None


def test_extra_pads_are_allowed_but_a_pin_with_no_pad_is_not():
    assert check_pin_pad_agreement("Device:D_Photo", _PHOTO_LAND, allow_extra_pads=2)


@pytest.mark.parametrize(("symbol", "land"), [
    ("Device:Q_NMOS", "Package_TO_SOT_SMD:SOT-23"),                 # the SOT-23 pinout
    ("RF_Module:ESP32-WROOM-32E", "RF_Module:ESP32-WROOM-32E")])    # stacked notation
def test_pins_are_compared_where_the_board_binds_them(symbol, land):
    assert check_pin_pad_agreement(symbol, land) is None
