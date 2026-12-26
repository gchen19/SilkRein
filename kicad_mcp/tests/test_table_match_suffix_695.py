"""#695 — a datasheet table is a part's own only when its number adds an order code.

The matcher serves ``triage_parts`` (electrical characteristics, curves) and the
pin-voltage checks (pin limits). What it cannot vouch for must show in the result.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from silkrein.core.mpn_suffix import order_suffix

from kicad_mcp import pin_limits as PL

TABLES = Path(__file__).parent / "data" / "pin_limits"
SOLAR = Path(__file__).resolve().parents[2] / "solar_charger" / "solar_charger.kicad_pro"


def _keyed(*mpns: str) -> dict[str, PL.PinLimitTable]:
    return {PL.normalize_mpn(m): PL.PinLimitTable(mpn=m, pins=[]) for m in mpns}


# --- the matcher ------------------------------------------------------------

@pytest.mark.parametrize(("base", "part"), [
    # TI: the short base numbers, grades, reels, finishes
    ("LM358", "LM358DR"), ("LM358", "LM358P"), ("LM358", "LM358DGKR"), ("LM358", "LM358DRG4"),
    ("TL072", "TL072CP"), ("TL072", "TL072IDR"), ("TL072", "TL072CDT"),
    ("LM317", "LM317DCYR"), ("LM317", "LM317KCSE3"), ("LM317", "LM317T"), ("LM317", "LM317D2T-TR"),
    ("NE555", "NE555DR"), ("NE555", "NE555PWR"), ("TPS5430", "TPS5430DDAR"),
    ("TPS25810", "TPS25810RVCT"), ("TPS25810RVC", "TPS25810RVCR"), ("TPS61235P", "TPS61235PRWLR"),
    ("LMV321", "LMV321IDBVR"), ("OPA333", "OPA333AIDBVR"), ("TPS2553", "TPS2553DBVR"),
    # National, onsemi, ST, Microchip, Atmel
    ("LM358", "LM358MX/NOPB"), ("LM358", "LM358DR2G"), ("LM317", "LM317TG"),
    ("MMBT3904", "MMBT3904LT1G"), ("TS321", "TS321ILT"), ("STM32G030F6", "STM32G030F6P6TR"),
    ("MCP6002", "MCP6002T-I/SN"), ("ATMEGA328P", "ATmega328P-AUR"),
    # Analog Devices, Linear, Maxim, NXP, tape codes of anybody
    ("AD8605", "AD8605ARTZ-REEL7"), ("LT3080", "LT3080EQ#PBF"), ("LTC4412", "LTC4412ES6#TRMPBF"),
    ("MAX3232", "MAX3232ESE+T"), ("74HC595", "74HC595D,118"), ("SENSORX100", "SENSORX100-TR"),
    ("BAT54S", "BAT54S-7-F"), ("IRLML6402", "IRLML6402TRPBF"),
])
def test_an_order_code_keeps_its_base_part(base, part):
    table, how = PL.match_table([part], _keyed(base))
    assert (table.mpn, how) == (base, "prefix")
    assert PL.near_table([part], _keyed(base)) is None


@pytest.mark.parametrize(("base", "part", "suffix"), [
    ("LMV321", "LMV321AIDBVR", "AIDBVR"), ("LM358", "LM358BIDR", "BIDR"),
    ("LM358", "LM358ADR", "ADR"), ("LM317", "LM317LDR2G", "LDR2G"),
    ("LM317", "LM317MDCYR", "MDCYR"), ("LM317", "LM317M", "M"), ("LM317", "LM317MTG", "MTG"),
    ("TPS61235", "TPS61235P", "P"), ("TPS2553", "TPS2553D", "D"),
    ("TPS2553D", "TPS2553DBVR", "BVR"), ("LMV321", "LMV321IDBVRQ1", "IDBVRQ1"),
    ("TL431", "TL431LIBQDBZR", "LIBQDBZR"), ("LM2904", "LM2904-N", "-N"),
    ("LT1763", "LT1763-5", "-5"), ("AMS1117", "AMS1117-3.3", "-3.3"),
    ("MAX809", "MAX809MTR", "MTR"), ("MAX3232", "MAX3232ECPE", "ECPE"), ("BAT54", "BAT54S", "S"),
    ("STM32G030", "STM32G030F6P6", "F6P6"), ("STM32G071G8", "STM32G071G8U6N", "U6N"),
    ("ATMEGA328", "ATMEGA328P-AU", "P-AU"), ("INA180", "INA180A1IDBVR", "A1IDBVR"),
])
def test_an_unknown_suffix_is_near_and_no_match(base, part, suffix):
    assert PL.match_table([part], _keyed(base)) is None
    near = PL.near_table([part], _keyed(base))
    assert (near.table.mpn, near.name, near.suffix) == (base, part, suffix)
    assert repr(suffix) in near.why() and "aliases" in near.why()


@pytest.mark.parametrize(("base", "part"), [
    ("TPS5430", "TPS54302"), ("TPS5430", "TPS54302DDCR"), ("LMV321", "LMV3210XYZ"),
    ("LM35", "LM358"), ("LT17635", "LT1763-5.0"), ("SMBJ5", "SMBJ5.0A")])
def test_a_longer_number_is_another_part(base, part):
    assert PL.match_table([part], _keyed(base)) is None
    assert PL.near_table([part], _keyed(base)) is None


def test_the_longest_confirmed_name_wins_over_a_longer_unknown_one():
    tables = _keyed("NE555", "NE555P", "NE555PW")
    assert PL.match_table(["NE555PWR"], tables)[0].mpn == "NE555PW"
    del tables["NE555PW"]
    assert PL.match_table(["NE555PWR"], tables)[0].mpn == "NE555"      # not NE555P + WR
    assert PL.match_table(["LMV321AIDBVR"], _keyed("LMV321", "LMV321A"))[0].mpn == "LMV321A"


def test_an_alias_confirms_a_part():
    tables = {"LMV321": PL.PinLimitTable(mpn="LMV321", pins=[], aliases=["LMV321AIDBVR"])}
    assert PL.match_table(["LMV321AIDBVR"], tables)[1] == "exact"


def test_the_vendor_is_named():
    assert order_suffix("LM358", "DR2G") == "onsemi"
    assert order_suffix("SENSORX100", "-TR") == "any"
    assert order_suffix("SENSORX100", "DBVR") is None       # nobody's number we know


# --- triage_parts -----------------------------------------------------------

SPEC = {"part_class": "opamp", "constraints": [
    {"field": "input_offset_voltage", "op": "<=", "value": 3, "unit": "mV"}]}


def _ec(mpn: str, vos_max: float = 3.0, **more) -> dict:
    return {"format": "kicad_mcp.electrical_characteristics/1", "mpn": mpn, "reviewed": True,
            "parameters": [{"parameter": "Input offset voltage", "typ": 1.0, "max": vos_max,
                            "quantity": "input_offset_voltage", "unit": "mV", "page": 5}], **more}


def _triage(tables: list[dict], *mpns: str, listed: str = "2 mV") -> dict:
    from kicad_mcp.footprints.triage import triage_parts
    got = triage_parts(SPEC, [{"mpn": m, "stock": 100, "parameters": {
        "Voltage - Input Offset": listed}} for m in mpns], electrical_characteristics=tables)
    assert got["ok"], got
    return _about_tables(got)


def _about_tables(got: dict) -> dict:
    """Drop the warning that SPEC states no operating point: these tests are about
    which table reached which part, and SPEC leaves the operating point out on purpose."""
    kept = [w for w in got.get("warnings", []) if not w.startswith("no operating_point is given")]
    got = {k: v for k, v in got.items() if k != "warnings"}
    return {**got, "warnings": kept} if kept else got


def test_a_short_base_number_reaches_its_order_code():
    """The LM358's 7 mV was passed over for the listing's typical 2 mV."""
    got = _triage([_ec("LM358", 7.0)], "LM358DR")
    assert got["counts"]["fails"] == 1 and got["selection_ok"] is False
    assert got["datasheet"]["fields_by_candidate"] == {"LM358DR": ["input_offset_voltage"]}
    assert "warnings" not in got


def test_an_unconfirmed_table_makes_a_pass_marginal_and_is_named():
    got = _triage([_ec("LMV321")], "LMV321AIDBVR")
    (entry,) = got["marginal"]
    assert got["selection_ok"] is False
    # none of the other die's numbers is on the part
    assert entry["field_sources"]["input_offset_voltage"]["source"] == "distributor"
    assert "datasheet table of LMV321" in entry["evaluation"]["checks"][0]["note"]
    (line,) = got["warnings"]
    assert "LMV321AIDBVR" in line and "'AIDBVR'" in line


def test_an_unconfirmed_table_does_not_excuse_a_miss():
    got = _triage([_ec("LMV321", 1.0)], "LMV321AIDBVR", listed="9 mV")
    assert got["counts"]["fails"] == 1


def test_an_unconfirmed_table_leaves_what_it_does_not_state_alone():
    other = _ec("LMV321")
    other["parameters"][0].update(parameter="Slew rate", quantity="slew_rate_v_per_us",
                                  unit="V/us")
    got = _triage([other], "LMV321AIDBVR")
    assert got["counts"]["meets"] == 1 and len(got["warnings"]) == 1


def test_a_table_that_matched_nobody_is_named():
    got = _triage([_ec("LMV321"), _ec("LM358"), _ec("TPS5430")], "LMV3210XYZ", "LM358DR")
    assert got["counts"]["meets"] == 2
    (line,) = got["warnings"]
    assert "LMV321, TPS5430" in line and "LM358" not in line


def test_two_tables_of_one_part_are_both_used():
    """A reviewed and an unreviewed table, and one under a longer number."""
    got = _triage([_ec("LM358"), _ec("LM358", reviewed=False), _ec("LM358D")], "LM358DR")
    assert "warnings" not in got


def test_curves_that_match_nobody_are_named():
    from silkrein.parts.extraction.characteristic_curves import CurveTable

    from kicad_mcp.footprints.triage import triage_parts
    got = triage_parts(SPEC, [{"mpn": "LMV321AIDBVR", "stock": 1, "parameters": {
        "Voltage - Input Offset": "2 mV"}}],
        curves=[CurveTable("LMV321", []), CurveTable("TPS5430", [])])
    near, idle = _about_tables(got)["warnings"]
    assert "curve file of LMV321" in near and "curve file of TPS5430" in idle


def test_an_extraction_says_why_a_near_table_is_not_the_cached_one(tmp_path):
    from silkrein.parts.extraction import ec_table_tool as T
    (tmp_path / "LMV321.electrical_characteristics.json").write_text(json.dumps(_ec("LMV321")))
    assert T._held("LMV321IDBVR", tmp_path)["match"] == "prefix"
    assert T._held("LMV321AIDBVR", tmp_path) is None
    (line,) = T._near_held("LMV321AIDBVR", tmp_path)
    assert "LMV321 is not used" in line


# --- the pin-voltage checks -------------------------------------------------

def _graph(value: str, en_rail: str = "+5V"):
    """U1 on +3V3 with its EN pin strapped to ``en_rail``."""
    pytest.importorskip("networkx")
    from kicad_mcp.analysis import NetGraph, annotate
    g = NetGraph.from_describe({
        "components": [{"ref": "U1", "value": value, "properties": {}}],
        "nets": [{"name": n, "code": str(i), "nodes": [
            {"ref": "U1", "pin": p, "pinfunction": f"{f}_{p}", "pintype": t}]}
            for i, (n, p, f, t) in enumerate([
                ("+3V3", "1", "VDD", "power_in"), (en_rail, "3", "EN", "input"),
                ("GND", "2", "GND", "power_in")])]})
    annotate(g)
    return g


def _check(value: str, en_max: float, mpn: str = "SENSORX100") -> tuple[dict, dict, set]:
    from kicad_mcp.analysis import pin_voltage as PV
    g, report = _graph(value), {}
    table = PL.PinLimitTable(mpn=mpn, pins=[
        {"name": "EN", "abs_max": {"min": -0.3, "max": en_max}}])
    overlay = PV.build_pin_voltage_overlay(g, pin_limits=[table], report=report)
    return overlay["U1", "3"], report, {
        v["pin"] for v in PV.check_pin_voltage_tolerance(g, overlay)["violations"]}


def test_pin_limits_of_a_confirmed_part_apply_without_a_note():
    entry, report, hit = _check("SENSORX100-TR", 3.6)
    assert (entry["v_max"], entry["datasheet"]["match"], hit) == (3.6, "prefix", {"3"})
    assert report["notes"] == []


def test_an_unconfirmed_pin_limit_still_finds_the_fault_and_is_named():
    """A stricter matcher must not lose a finding the table gave before."""
    entry, report, hit = _check("SENSORX100B", 3.6)
    assert (entry["v_max"], entry["datasheet"]["match"], hit) == (3.6, "unconfirmed", {"3"})
    (note,) = report["notes"]
    assert note.startswith("U1: the pin-limit table of SENSORX100") and "'B'" in note


@pytest.mark.parametrize(("value", "source", "flagged"), [
    ("SENSORX100-TR", "datasheet", set()), ("SENSORX100B", "structural", {"3"})])
def test_only_a_confirmed_pin_limit_clears_a_finding(value, source, flagged):
    """A pin of a 3.3 V part pulled up to 5 V is flagged, and the table calls it 5.5 V
    tolerant."""
    from kicad_mcp.analysis import pin_voltage as PV
    g = _graph(value, en_rail="SIG")
    g.net_tags["SIG"].effective_voltage_v = 5.0
    report: dict = {}
    overlay = PV.build_pin_voltage_overlay(g, report=report, pin_limits=[PL.PinLimitTable(
        mpn="SENSORX100", pins=[{"name": "EN", "abs_max": {"min": -0.3, "max": 5.5}}])])
    assert overlay["U1", "3"]["source"] == source
    assert {v["pin"] for v in PV.check_pin_voltage_tolerance(g, overlay)["violations"]} == flagged
    assert any("clears a finding" in s["reason"] for s in report["skipped"]) == bool(flagged)
    assert len(report["notes"]) == len(flagged)


def test_an_unconfirmed_pin_limit_that_clears_nothing_is_used():
    entry, report, _ = _check("SENSORX100B", 7.0)
    assert (entry["v_max"], entry["datasheet"]["match"]) == (7.0, "unconfirmed")
    assert len(report["notes"]) == 1


def test_a_pin_limit_table_of_another_number_is_named():
    entry, report, hit = _check("TPS54302DDCR", 3.6, mpn="TPS5430")
    assert (entry["source"], hit) == ("structural", set())
    assert report["notes"] == [
        "no part matches the pin-limit table of TPS5430: nothing was read from it"]


def test_the_mismatch_check_names_a_table_that_decides_nothing():
    from kicad_mcp.analysis import check_voltage_mismatch
    table = PL.PinLimitTable(mpn="SENSORX100", pins=[{"name": "EN", "io_supply": "VDD"}])
    sure = check_voltage_mismatch(_graph("SENSORX100-TR"), pin_limits=[table])
    assert [p["pin"] for p in sure["datasheet_pins"]] == ["3"]
    assert sure["datasheet_warnings"] == []
    unsure = check_voltage_mismatch(_graph("SENSORX100B"), pin_limits=[table])
    assert unsure["datasheet_pins"] == [] and "U1" in unsure["datasheet_warnings"][0]


@pytest.mark.parametrize(("part", "how"), [
    ("TPS25810RVCR", "exact"), ("TPS25810", "exact"), ("TPS25810RVCT", "prefix"),
    ("TPS25810ARVCR", None)])
def test_the_tps25810_table_keeps_its_part(part, how):
    tables, problems = PL.load_cache_dir(TABLES)
    got = PL.match_table([part], tables)
    assert problems == [] and (got and got[1]) == how
    assert (PL.near_table([part], tables) is None) == (how is not None)


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_the_tools_say_what_became_of_a_table(tmp_path):
    from kicad_mcp.server import check_pin_voltage_tolerance_tool, check_voltage_mismatch_tool
    for f in TABLES.glob("*.json"):
        shutil.copy(f, tmp_path)
    PL.save_limits(PL.PinLimitTable(mpn="NOSUCH99", pins=[{"name": "EN"}]), tmp_path)
    for tool in (check_voltage_mismatch_tool, check_pin_voltage_tolerance_tool):
        got = tool(str(SOLAR), pin_limits_dir=str(tmp_path))
        assert got["datasheet_problems"] == []
        (line,) = got["datasheet_warnings"]
        assert "NOSUCH99" in line and "TPS25810" not in line
