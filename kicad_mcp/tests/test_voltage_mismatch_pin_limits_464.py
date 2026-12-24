"""#464 — a pin-limit table that names a pin's supply decides its domain.

``check_voltage_mismatch`` reads a part's I/O domain from its supply-pin names
and lists a net as ``undecided`` when the names do not settle it. A
``kicad_mcp.pin_limits/1`` entry with ``io_supply`` settles it.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp import pin_limits as PL
from kicad_mcp.analysis import NetGraph, annotate, check_voltage_mismatch
from kicad_mcp.analysis.pin_voltage import build_pin_voltage_overlay, check_pin_voltage_tolerance

REPO = Path(__file__).resolve().parents[2]
TABLES = Path(__file__).parent / "data" / "pin_limits"


def _graph(nets: dict[str, list[str]]) -> NetGraph:
    """``nets``: name -> ["U1.3 EN input", ...]; every part's value is its ref + 'PART'.
    Pin names carry the ``_<number>`` suffix kicad-cli's netlist gives them."""
    rows, refs = [], set()
    for i, (name, nodes) in enumerate(nets.items()):
        split = [n.replace(".", " ", 1).split() for n in nodes]
        refs.update(r for r, *_ in split)
        rows.append({"code": str(i), "name": name, "nodes": [
            {"ref": r, "pin": p, "pinfunction": f"{f}_{p}", "pintype": t}
            for r, p, f, t in split]})
    g = NetGraph.from_describe({"components": [
        {"ref": r, "value": f"{r}PART", "lib_id": "Lib:X", "description": ""}
        for r in sorted(refs)], "nets": rows})
    annotate(g)
    return g


def _two_banks() -> NetGraph:
    """U1: 1.8 V and 5 V supplies with no hint in the names. Both signals go to
    a 5 V part, so the VDD1 bank is wrong and the VDD2 bank is right."""
    return _graph({
        "+1V8": ["U1.1 VDD1 power_in"], "+5V": ["U1.2 VDD2 power_in", "U2.1 VDD power_in"],
        "GND": ["U1.9 GND power_in", "U2.9 GND power_in"],
        "SIG_A": ["U1.5 IO5 output", "U2.5 INA input"],
        "SIG_B": ["U1.6 IO6 output", "U2.6 INB input"]})


def _table(*pins: dict, mpn: str = "U1PART") -> PL.PinLimitTable:
    return PL.PinLimitTable(mpn=mpn, pins=list(pins))


def _counts(got: dict) -> tuple[int, int, int]:
    return got["violation_count"], got["warning_count"], got["undecided_count"]


def test_a_table_turns_undecided_into_a_violation_on_one_bank_only():
    g = _two_banks()
    before = check_voltage_mismatch(g)
    assert _counts(before) == (0, 0, 2)
    assert "datasheet_pins" not in before

    got = check_voltage_mismatch(g, pin_limits=[_table(
        {"name": "IO5", "io_supply": "VDD1"}, {"name": "IO6", "io_supply": "VDD2"})])
    assert _counts(got) == (1, 0, 0)
    v = got["violations"][0]
    assert (v["net"], v["gap_v"]) == ("SIG_A", 3.2)
    low = v["voltage_domains"][0]["endpoints"][0]
    assert (low["ref"], low["rail"], low["basis"]) == ("U1", "+1V8", "datasheet")
    assert [(p["pin"], p["io_supply"]) for p in got["datasheet_pins"]] == [
        ("5", "VDD1"), ("6", "VDD2")]


def test_a_table_directory_is_read(tmp_path):
    PL.save_limits(_table({"name": "IO5", "io_supply": "VDD1"},
                          {"name": "IO6", "io_supply": "VDD2"}), tmp_path)
    assert _counts(check_voltage_mismatch(_two_banks(), pin_limits_dir=tmp_path)) == (1, 0, 0)


def test_a_missing_directory_is_reported(tmp_path):
    got = check_voltage_mismatch(_two_banks(), pin_limits_dir=tmp_path / "typo")
    assert _counts(got) == (0, 0, 2)
    assert len(got["datasheet_problems"]) == 1


def test_a_limit_relative_to_a_supply_is_not_a_domain():
    got = check_voltage_mismatch(_two_banks(), pin_limits=[_table(
        {"name": "IO5", "abs_max": {"min": -0.3, "max": {"ref": "VDD1", "offset": 0.3}}})])
    assert _counts(got) == (0, 0, 2) and got["datasheet_pins"] == []


def test_a_supply_with_no_known_rail_keeps_the_net_undecided():
    got = check_voltage_mismatch(
        _two_banks(), pin_limits=[_table({"name": "IO5", "io_supply": "VDD9"})])
    assert _counts(got) == (0, 0, 2)
    assert [s["io_supply"] for s in got["datasheet_skipped"]] == ["VDD9"]


@pytest.mark.parametrize(("limits", "counts"), [
    ({"recommended": {"min": 0, "max": 5.5}}, (0, 0, 1)),   # tolerant: SIG_A is settled
    ({"recommended": {"min": 0, "max": 3.6}}, (1, 0, 1)),   # 5 V into a 3.6 V pin
    ({"abs_max": {"min": -0.3, "max": 3.6}}, (1, 0, 1)),
    ({}, (0, 0, 2)),                                        # no rating: nothing settled
])
def test_a_pin_that_follows_no_supply_is_held_to_its_rating(limits, counts):
    got = check_voltage_mismatch(
        _two_banks(), pin_limits=[_table({"name": "IO5", "io_supply": "none", **limits})])
    assert _counts(got) == counts
    if counts[0]:
        low = got["violations"][0]["voltage_domains"][0]
        assert (low["voltage_v"], low["endpoints"][0]["accepts_up_to_v"]) == (3.6, 3.6)


def test_a_table_can_flag_a_pin_the_names_called_clean():
    """U1 runs from 5 V only, so by name its pin fits a 5 V driver; the pin is
    rated 3.6 V."""
    g = _graph({"+5V": ["U1.1 VIN power_in", "U2.1 VDD power_in"],
                "GND": ["U1.9 GND power_in", "U2.9 GND power_in"],
                "SIG": ["U1.5 MODE input", "U2.5 OUT output"]})
    assert _counts(check_voltage_mismatch(g)) == (0, 0, 0)
    got = check_voltage_mismatch(g, pin_limits=[_table(
        {"name": "MODE", "io_supply": "none", "recommended": {"max": 3.6}})])
    assert _counts(got) == (1, 0, 0)


def test_an_unresolved_driver_stays_undecided_against_a_rated_pin():
    """U1's driver is 1.8 V or 5 V; U2's pin takes up to 3.6 V. It depends on U1,
    and only U1 is named as unresolved."""
    got = check_voltage_mismatch(_two_banks(), pin_limits=[_table(
        {"name": "INA", "io_supply": "none", "recommended": {"max": 3.6}}, mpn="U2PART")])
    assert _counts(got) == (0, 0, 2)
    assert [u["unresolved_parts"] for u in got["undecided"]] == [["U1"], ["U1"]]


def test_io_supply_survives_a_round_trip_and_is_checked(tmp_path):
    path = PL.save_limits(_table({"name": "IO5", "io_supply": "VDD1"},
                                 {"name": "EN", "io_supply": "None"}), tmp_path)
    assert [p["io_supply"] for p in PL.load_limits_json(path).pins] == ["VDD1", "none"]
    data = json.loads(path.read_text())
    for bad in ("", "GND", 3.3):
        data["pins"][0]["io_supply"] = bad
        path.write_text(json.dumps(data))
        with pytest.raises(PL.PinLimitError, match="io_supply"):
            PL.load_limits_json(path)


@pytest.mark.parametrize(("rail", "flagged"), [("+5V", set()), ("+12V", {"6", "8"})])
def test_the_tps25810_table_reaches_the_pin_voltage_check(rail, flagged):
    """#670: with no abs-max in the table the pin-voltage check skipped every
    pin in it and passed 12 V on EN, rated 7 V (SLVSCR1C p. 4)."""
    g = _graph({"+3V0": ["TPS25810.5 AUX power_in"], "GND": ["TPS25810.9 REF_RTN input"],
                rail: ["TPS25810.6 EN input", "TPS25810.7 CHG input", "TPS25810.8 CHG_HI input"]})
    overlay = build_pin_voltage_overlay(g, pin_limits_dir=TABLES)
    for pin in ("6", "7", "8"):
        entry = overlay["TPS25810", pin]
        assert (entry["source"], entry["v_abs_min"], entry["v_max"]) == ("datasheet", -0.3, 7)
        assert (entry["v_rec_min"], entry["v_rec_max"]) == (0, 5.5)
        assert entry["datasheet"]["reviewed"] is True
    # internally grounded: the datasheet rates it with no voltage
    assert overlay["TPS25810", "9"]["source"] == "structural"
    # CHG is left out: annotate() tags a regulator's pin of that name as its
    # output, and the check does not hold an output to an input rating
    hit = {v["pin"] for v in check_pin_voltage_tolerance(g, overlay)["violations"]}
    assert hit - {"7"} == flagged


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_solar_charger_tps25810_nets_are_decided():
    from kicad_mcp.server import check_voltage_mismatch_tool
    project = str(REPO / "solar_charger" / "solar_charger.kicad_pro")
    before = check_voltage_mismatch_tool(project)
    assert {u["net"] for u in before["undecided"]} == {
        "Net-(U5-REF)", "TPS25810_CHG_EN", "TPS25810_CHG_HI_EN"}
    got = check_voltage_mismatch_tool(project, pin_limits_dir=str(TABLES))
    assert got["undecided"] == []
    assert got["violations"] == before["violations"] == []
    assert got["warnings"] == before["warnings"]
    assert {p["ref"] for p in got["datasheet_pins"]} == {"U5"}
