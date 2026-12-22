"""#411 — a part is compared by the supply its signal pins swing to.

``check_voltage_mismatch`` read ONE supply per part, the first ``power_in``
pin on a rail of known voltage. An RP2040 (1.1 V core, 3.3 V I/O) was compared
by its core rail on 35 committed projects, and its flash lines were reported
as violations on correctly wired boards.
"""
from __future__ import annotations

import pytest
from silkroute.analysis.analysis.supply_domains import (
    io_domains,
    tightest_assignment,
)

from kicad_mcp.analysis import NetGraph, annotate, check_voltage_mismatch


def _described(nets: dict[str, list[str]]) -> dict:
    """``nets``: name -> ["U1.3 EN input", ...] (ref.pin, pin name, pin type)."""
    rows, refs = [], set()
    for i, (name, nodes) in enumerate(nets.items()):
        split = [n.replace(".", " ", 1).split() for n in nodes]
        refs.update(r for r, *_ in split)
        rows.append({"code": str(i), "name": name, "nodes": [
            {"ref": r, "pin": p, "pinfunction": f, "pintype": t} for r, p, f, t in split]})
    return {"components": [{"ref": r, "value": "X", "lib_id": "Lib:X", "description": ""}
                           for r in sorted(refs)], "nets": rows}


def _graph(nets) -> NetGraph:
    g = NetGraph.from_describe(_described(nets))
    annotate(g)
    return g


def _check(nets) -> dict:
    return check_voltage_mismatch(_graph(nets))


def _rp2040(core_first: bool, flash_rail: str = "+3V3") -> dict:
    core, io = "U1.23 DVDD power_in", "U1.1 IOVDD power_in"
    supplies = {"+1V1": [core], "+3V3": [io]}
    if not core_first:
        supplies = dict(reversed(supplies.items()))
    supplies.setdefault(flash_rail, []).append("U2.8 VCC power_in")
    return {**supplies, "GND": ["U1.57 GND power_in", "U2.4 GND power_in"],
            "FLASH_CLK": ["U1.52 QSPI_SCLK output", "U2.6 CLK input"]}


@pytest.mark.parametrize("core_first", [True, False])
def test_an_rp2040_flash_line_is_clean_whichever_supply_pin_comes_first(core_first):
    got = _check(_rp2040(core_first))
    assert (got["violation_count"], got["warning_count"], got["undecided_count"]) == (0, 0, 0)


@pytest.mark.parametrize("core_first", [True, False])
def test_a_3v3_output_into_a_1v8_only_input_is_still_a_violation(core_first):
    """The driver's CORE rail is 1.1 V, close to the 1.8 V receiver. Its pins
    swing to IOVDD, so this is 3.3 V into a 1.8 V part."""
    got = _check(_rp2040(core_first, flash_rail="+1V8"))
    assert got["violation_count"] == 1 and got["undecided_count"] == 0
    v = got["violations"][0]
    assert (v["net"], v["gap_v"]) == ("FLASH_CLK", 1.5)
    assert [d["voltage_v"] for d in v["voltage_domains"]] == [1.8, 3.3]


def test_analog_and_backup_supplies_are_not_the_io_domain():
    g = _graph({"+3V3": ["U1.1 VDD power_in"], "+2V5": ["U1.2 VDDA power_in"],
                "+1V8": ["U1.3 VBAT power_in"], "GND": ["U1.9 VSS power_in"]})
    assert io_domains(g)["U1"] == {"basis": "non_io_supplies_excluded",
                                   "rails": {3.3: "+3V3"}}


def _two_supply(net_rail: str) -> dict:
    rails = {"+1V8": ["U1.1 VDD1 power_in"], "+5V": ["U1.2 VDD2 power_in"]}
    rails.setdefault(net_rail, []).append("U2.1 VDD power_in")
    return {**rails, "GND": ["U1.9 GND power_in", "U2.9 GND power_in"],
            "INT": ["U1.5 IO5 output", "U2.5 INT input"]}


def test_supplies_with_no_hint_make_the_net_undecided_when_one_fits():
    got = _check(_two_supply("+5V"))
    assert (got["violation_count"], got["undecided_count"]) == (0, 1)
    u = got["undecided"][0]
    assert (u["net"], u["worst_gap_v"], u["unresolved_parts"]) == ("INT", 3.2, ["U1"])
    assert u["voltage_domains"][0]["endpoints"][0]["supply_candidates_v"] == [1.8, 5.0]


def test_supplies_with_no_hint_are_a_violation_when_none_fits():
    got = _check(_two_supply("+3V3"))
    assert (got["violation_count"], got["undecided_count"]) == (1, 0)
    assert got["violations"][0]["gap_v"] == 1.5      # the nearer supply, 1.8 V


def _translator(b_side_rail: str) -> dict:
    rails = {"+1V8": ["U1.1 VDD power_in", "U3.1 VCCA power_in"],
             "+3V3": ["U3.8 VCCB power_in"]}
    rails.setdefault(b_side_rail, []).append("U2.1 VDD power_in")
    return {**rails, "GND": ["U1.9 GND power_in", "U2.9 GND power_in", "U3.4 GND power_in"],
            "TX_A": ["U1.5 TX output", "U3.2 A1 bidirectional"],
            "TX_B": ["U3.7 B1 bidirectional", "U2.5 RX input"]}


def test_a_translator_is_read_per_side_with_kicad_clis_pad_suffixed_pin_names():
    """kicad-cli appends a pin's pad number to a name the symbol repeats
    (``VCCA_1``, ``A1_2``). The side rules matched bare names only, so on a real
    netlist a translator fell back to two candidate supplies (found on #464)."""
    nets = _translator("+3V3")
    renamed = {"U3.1 VCCA power_in": "U3.1 VCCA_1 power_in",
               "U3.8 VCCB power_in": "U3.8 VCCB_8 power_in",
               "U3.2 A1 bidirectional": "U3.2 A1_2 bidirectional",
               "U3.7 B1 bidirectional": "U3.7 B1_7 bidirectional"}
    nets = {net: [renamed.get(n, n) for n in nodes] for net, nodes in nets.items()}
    assert sum(n in renamed.values() for nodes in nets.values() for n in nodes) == 4
    got = _check(nets)
    assert (got["violation_count"], got["warning_count"], got["undecided_count"]) == (0, 0, 0)
    wrong = {net: [renamed.get(n, n) for n in nodes] for net, nodes in _translator("+5V").items()}
    assert [v["net"] for v in _check(wrong)["violations"]] == ["TX_B"]


def test_a_vcca_vccb_translator_is_read_per_side():
    got = _check(_translator("+3V3"))
    assert (got["violation_count"], got["warning_count"], got["undecided_count"]) == (0, 0, 0)


def test_a_translator_side_on_the_wrong_rail_is_a_violation():
    got = _check(_translator("+5V"))
    assert [v["net"] for v in got["violations"]] == ["TX_B"]
    assert got["undecided_count"] == 0


def test_tightest_assignment_takes_the_smallest_spread():
    assert tightest_assignment([[1.1, 3.3], [3.3]]) == [3.3, 3.3]
    assert tightest_assignment([[1.8, 5.0], [3.3]]) == [1.8, 3.3]
    assert tightest_assignment([[1.8, 5.0], [1.8, 3.3], [3.3, 5.0]]) == [1.8, 1.8, 3.3]
