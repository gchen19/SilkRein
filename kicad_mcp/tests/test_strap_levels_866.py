"""#866 — a boot strap at the level that stops a normal boot, or at none, is a finding.
Hand-written netlists, no KiCad.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from silkrein.analysis.analysis import NetGraph, check_strap_conflicts
from silkrein.server import verify_summary as vs

from tests.test_verify_bring_up_402 import _described

CHIPS = {"ESP32": ("ESP32-WROOM-32E", "RF_Module:ESP32-WROOM-32E"),
         "WROVER": ("ESP32-WROVER", "RF_Module:ESP32-WROVER"),
         "S3": ("ESP32-S3-WROOM-1", "RF_Module:ESP32-S3-WROOM-1"),
         "C3": ("ESP32-C3-WROOM-02", "RF_Module:ESP32-C3-WROOM-02"),
         "STM32": ("STM32F030F4P6", "MCU_ST_STM32F0:STM32F030F4Px"),
         "G0": ("STM32G030F6P6", "MCU_ST_STM32G0:STM32G030F6Px"),
         "RP2040": ("RP2040", "MCU_RaspberryPi:RP2040")}
PARTS = {"R1": ("10k", "Device:R"), "R2": ("1k", "Device:R"),
         "R3": ("10k", "Device:R"), "SW1": ("BOOT", "Switch:SW_Push"),
         "J1": ("SEL", "Connector_Generic:Conn_01x02"),
         "U2": ("74LVC1G04", "74xGxx:74LVC1G04")}


def _board(chip: str, pin: str, *strap: str, net: str = "STRAP", dnp: tuple[str, ...] = (),
           **extra: list[str]) -> dict:
    nets = {"+3V3": ["U1.2 VDD power_in"], "GND": ["U1.1 GND power_in"]}
    for name, nodes in extra.items():
        nets[name] = nets.get(name, []) + nodes
    nets[net] = [f"U1.9 {pin} bidirectional", *strap, *nets.get(net, [])]
    used = {n.split(".")[0] for nodes in nets.values() for n in nodes}
    got = _described({"U1": CHIPS[chip], **{k: v for k, v in PARTS.items() if k in used}},
                     nets)
    for comp in got["components"]:
        if comp["ref"] in dnp:
            comp["properties"] = {"dnp": ""}
    return got


def _check(*args, **kw) -> dict:
    return check_strap_conflicts(NetGraph.from_describe(_board(*args, **kw)))


def _strap(rep: dict) -> dict:
    (row,) = rep["straps"]
    return row


R1 = "R1.1 ~ passive"
TO_GND, TO_3V3 = {"GND": ["R1.2 ~ passive"]}, {"+3V3": ["R1.2 ~ passive"]}

WRONG = {
    "ESP32 GPIO0 tied to GND": (("ESP32", "IO0"), {"net": "GND"}, "download mode"),
    "ESP32 GPIO0 pulled to GND": (("ESP32", "IO0", R1), TO_GND, "download mode"),
    "ESP32 MTDI tied to +3V3": (("ESP32", "IO12"), {"net": "+3V3"}, "1.8 V"),
    "ESP32 MTDI pulled to +3V3": (("ESP32", "MTDI/IO12", R1), TO_3V3, "1.8 V"),
    "STM32 BOOT0 pulled to +3V3": (("STM32", "BOOT0", R1), TO_3V3, "bootloader"),
    "S3 GPIO0 pulled to GND": (("S3", "IO0", R1), TO_GND, "download mode"),
    "C3 GPIO9 tied to GND": (("C3", "IO9"), {"net": "GND"}, "download mode"),
    "RP2040 chip select pulled to GND": (("RP2040", "~{QSPI_SS}", R1), TO_GND, "USB bootloader"),
}


@pytest.mark.parametrize("case", WRONG)
def test_a_strap_at_the_wrong_level_is_an_error(case):
    args, kw, says = WRONG[case]
    rep = _check(*args, **kw)
    (found,) = rep["violations"]
    assert (found["kind"], found["severity"]) == ("strap_wrong_level", "error")
    assert says in found["reason"]
    row = _strap(rep)
    assert row["level"] != row["boot_level"] and row["status"] == "wrong_level"
    assert row["set_by"] in ("tied to GND", "tied to +3V3", "R1 to GND", "R1 to +3V3")
    assert vs.bring_up(Path("b.kicad_sch"), lambda _p: _board(*args, **kw))[
        "checks"]["strap_conflicts"]["status"] == "findings"


@pytest.mark.parametrize("kw", [{}, {"strap": (R1,), **TO_GND, "dnp": ("R1",)}],
                         ids=["no pull", "pull not fitted"])
def test_a_floating_boot0_is_a_finding(kw):
    kw = dict(kw)
    rep = _check("STM32", "BOOT0", *kw.pop("strap", ()), **kw)
    (found,) = rep["violations"]
    assert (found["kind"], _strap(rep)["level"]) == ("strap_floating", "floating")
    if kw:
        assert "R1" in found["reason"]
        assert _strap(rep)["members"] == [] and _strap(rep)["not_fitted"] == ["R1"]


BUTTON = {"strap": (R1, "SW1.1 1 passive"), "+3V3": ["R1.2 ~ passive"], "GND": ["SW1.2 2 passive"]}


@pytest.mark.parametrize(("chip", "pin", "kw", "level", "set_by"), [
    ("ESP32", "IO0", BUTTON, "high", "R1 to +3V3"),
    ("S3", "IO0", BUTTON, "high", "R1 to +3V3"),
    ("ESP32", "IO0", {}, "high", "internal pull"),
    ("ESP32", "IO12", {}, "low", "internal pull"),
    ("WROVER", "IO12", {}, "low", "internal pull"),
    ("C3", "IO9", {}, "high", "internal pull"),
    ("STM32", "BOOT0", {"strap": (R1,), **TO_GND}, "low", "R1 to GND"),
    ("STM32", "BOOT0", {"net": "GND"}, "low", "tied to GND"),
    # through a series resistor
    ("STM32", "BOOT0", {"strap": ("R2.1 ~ passive",), "MID": ["R2.2 ~ passive", R1], **TO_GND},
     "low", "R2 to GND"),
    ("RP2040", "~{QSPI_SS}", {"strap": ("SW1.1 1 passive",), "GND": ["SW1.2 2 passive"]},
     "high", "internal pull"),
    # read only when another strap is low: either level boots
    ("ESP32", "IO2", {"net": "+3V3"}, "high", "tied to +3V3"),
])
def test_a_strap_that_boots_is_clean_and_says_what_sets_it(chip, pin, kw, level, set_by):
    kw = dict(kw)
    rep = _check(chip, pin, *kw.pop("strap", ()), **kw)
    assert rep["violations"] == [] and rep["undecided_count"] == 0
    row = _strap(rep)
    assert (row["status"], row["level"], row["set_by"]) == ("ok", level, set_by)


@pytest.mark.parametrize(("chip", "pin", "kw"), [
    ("G0", "BOOT0", {"strap": (R1,), **TO_3V3}),            # an option bit ignores the pin
    ("WROVER", "IO12", {"net": "+3V3"}),                    # some carry 1.8 V parts
    ("STM32", "BOOT0", {"strap": ("J1.1 1 passive",), "+3V3": ["J1.2 2 passive"]}),
    # equal pulls both ways
    ("STM32", "BOOT0", {"strap": (R1, "R3.1 ~ passive"), "+3V3": ["R1.2 ~ passive"],
                        "GND": ["R3.2 ~ passive"]}),
])
def test_a_strap_nobody_can_judge_is_undecided_not_a_finding(chip, pin, kw):
    kw = dict(kw)
    described = _board(chip, pin, *kw.pop("strap", ()), **kw)
    rep = check_strap_conflicts(NetGraph.from_describe(described))
    assert rep["violations"] == [] and rep["undecided_count"] == 1
    assert _strap(rep)["reason"]
    row = vs.bring_up(Path("b.kicad_sch"), lambda _p: described)["checks"]["strap_conflicts"]
    assert (row["status"], row["undecided"]) == ("partly_assessed", 1)


@pytest.mark.parametrize(("net", "ground"), [("0V", True), ("0V_ISO", True), ("GND", True),
                                             ("0V9", False), ("0V85", False)])
def test_a_sub_one_volt_rail_is_not_ground(net, ground):
    """`0V9` is a 0.9 V rail: a strap pulled up to it is not pulled to ground."""
    from silkrein.analysis.analysis.strap_levels import _GROUND_RE
    assert bool(_GROUND_RE.match(net)) is ground


@pytest.mark.parametrize("pintype", ["output", "bidirectional", "tri_state",
                                     "open_collector", "open_emitter"])
def test_an_internal_pull_does_not_beat_a_part_that_drives_the_net(pintype):
    """#986: GPIO0 on another chip's output is whatever that output says at reset."""
    rep = _check("ESP32", "IO0", f"U2.4 Y {pintype}")
    row = _strap(rep)
    assert (row["status"], row["level"]) == ("undecided", None)
    assert "U2" in row["reason"] and "internal pull" in row["reason"]
    assert rep["violations"] == [] and rep["undecided_count"] == 1


def test_a_passive_pin_beside_an_internal_pull_changes_nothing():
    row = _strap(_check("ESP32", "IO0", "J1.1 1 passive"))
    assert (row["status"], row["level"], row["set_by"]) == ("ok", "high", "internal pull")


def _untyped(described: dict, *refs: str) -> dict:
    """The same netlist with no pin type on ``refs`` (on every part when none is named),
    as a graph built from a spec has it."""
    for net in described["nets"]:
        for node in net["nodes"]:
            if not refs or node["ref"] in refs:
                node["pintype"] = None
    return described


PULLED = [pytest.param((), {}, id="internal pull"), pytest.param((R1,), TO_3V3, id="fitted pull")]


@pytest.mark.parametrize(("strap", "nets"), PULLED)
@pytest.mark.parametrize("missing", [False, True], ids=["unspecified", "no type"])
def test_a_chip_pin_of_unknown_type_leaves_the_strap_undecided(strap, nets, missing):
    """#996: the type is unknown there, not passive."""
    got = _board("ESP32", "IO0", *strap, "U2.4 Y unspecified", **nets)
    rep = check_strap_conflicts(NetGraph.from_describe(_untyped(got) if missing else got))
    row = _strap(rep)
    assert (row["status"], row["level"]) == ("undecided", None)
    assert "U2.4" in row["reason"] and "pin type" in row["reason"]
    assert rep["violations"] == [] and rep["undecided_count"] == 1


def test_the_strapped_chips_own_untyped_pin_counts_with_the_internal_pull_alone():
    """#1030: cautious on purpose, as for its own driving pin since #986. Beside a fitted
    pull its own pins change nothing."""
    alone = _strap(_check("ESP32", "IO0", "U1.8 IO4 unspecified"))
    assert (alone["status"], alone["level"]) == ("undecided", None)
    assert "U1.8" in alone["reason"] and "pin type" in alone["reason"]
    pulled = _strap(_check("ESP32", "IO0", R1, "U1.8 IO4 unspecified", **TO_3V3))
    assert (pulled["status"], pulled["level"], pulled["set_by"]) == ("ok", "high", "R1 to +3V3")


#: value, symbol, number of connected pins
OTHER_PARTS = {"R9": ("10k", "Device:R", 2), "C1": ("100n", "Device:C", 2),
               "SW1": ("BOOT", "Switch:SW_Push", 2), "SW2": ("BOOT", "Parts:TS-1187A", 4),
               "J1": ("SEL", "Connector_Generic:Conn_01x02", 2), "J2": ("PROG", "Parts:HC-8P", 4),
               "TP1": ("TP", "Connector:TestPoint", 1), "Q1": ("S8050", "Parts:S8050", 3),
               "RN1": ("10k", "Device:R_Pack04", 4)}


@pytest.mark.parametrize("ref", OTHER_PARTS)
@pytest.mark.parametrize(("strap", "nets"), PULLED)
def test_a_part_that_is_no_chip_changes_nothing_without_a_pin_type(ref, strap, nets):
    value, lib_id, pins = OTHER_PARTS[ref]
    got = _board("ESP32", "IO0", *strap, f"{ref}.1 1 x", **nets,
                 MORE=[f"{ref}.{n} {n} x" for n in range(2, pins + 1)])
    got["components"].append({"ref": ref, "value": value, "lib_id": lib_id, "description": ""})
    row = _strap(check_strap_conflicts(NetGraph.from_describe(_untyped(got))))
    assert (row["status"], row["level"]) == ("ok", "high")


@pytest.mark.parametrize(("strap", "nets"), PULLED)
@pytest.mark.parametrize(("name", "status"), [("~{CS}", "ok"), ("~{CS}_4", "ok"),
                                              ("DO", "undecided")])
def test_the_flash_an_rp2040_selects_does_not_drive_its_own_chip_select(strap, nets, name, status):
    """The strap is the flash's chip select: that pin is an input, typed or not."""
    got = _board("RP2040", "~{QSPI_SS}", *strap, f"U2.4 {name} unspecified", **nets)
    assert _strap(check_strap_conflicts(NetGraph.from_describe(got)))["status"] == status


@pytest.mark.parametrize("pintype", ["output", "tri_state"])
def test_a_fitted_pull_does_not_beat_a_push_pull_output(pintype):
    """#996: a chip's output overrides 10k as it overrides the internal pull."""
    rep = _check("ESP32", "IO0", R1, f"U2.4 Y {pintype}", **TO_3V3)
    row = _strap(rep)
    assert (row["status"], row["level"]) == ("undecided", None)
    assert "U2" in row["reason"] and "R1 to +3V3" in row["reason"]
    assert rep["violations"] == [] and rep["undecided_count"] == 1


@pytest.mark.parametrize("node", ["U2.4 Y open_collector",      # released, the pull holds it
                                  "U2.4 Y open_emitter",
                                  "U2.4 IO bidirectional",      # an input until it is set up
                                  "U2.4 A input",
                                  "U1.8 IO4 output",            # the strapped chip's own pin
                                  "U1.8 IO4 unspecified"])
def test_a_fitted_pull_holds_a_net_nobody_drives_at_reset(node):
    row = _strap(_check("ESP32", "IO0", R1, node, **TO_3V3))
    assert (row["status"], row["level"], row["set_by"]) == ("ok", "high", "R1 to +3V3")


@pytest.mark.parametrize("pintype", ["output", "unspecified"])
def test_a_pull_to_the_wrong_level_stays_a_finding_beside_another_part(pintype):
    rep = _check("ESP32", "IO0", R1, f"U2.4 Y {pintype}", **TO_GND)
    assert [v["kind"] for v in rep["violations"]] == ["strap_wrong_level"]


def test_a_strap_that_boots_at_either_level_stays_ok_beside_a_driver():
    row = _strap(_check("ESP32", "IO5", R1, "U2.4 Y output", **TO_3V3))
    assert row["status"] == "ok"
