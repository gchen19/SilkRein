"""#402 — ``verify`` summarises the bring-up checks and the LETHAL / HARD legibility
counts beside ERC and DRC.

The first half feeds hand-written netlists and needs no KiCad: what each check says
when it found something, found nothing, had nothing to look at, or raised. The
second half runs ``verify`` on boards in the repo and compares every count with the
tool the block names.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from silkrein.server import result_detail, tool_profiles
from silkrein.server import verify_summary as vs
from silkrein.server.tools import analysis, authoring, core

REPO = Path(__file__).resolve().parents[2]
SOLAR = REPO / "solar_charger"
BQ = Path(__file__).parent / "datasets/hand_authored_references/bq25622/good_placement.kicad_sch"
RP2040 = REPO / "experiments/authoring_ab_1792/runs_r7/rp2040_min/E_fable/rp2040_min.kicad_sch"
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")

ROOT = Path("board.kicad_sch")          # never opened: ``describe`` is injected


def _described(parts: dict, nets: dict) -> dict:
    """``parts``: ref -> (value, lib_id); ``nets``: name -> ["U1.3 EN input", ...]."""
    rows = []
    for i, (name, nodes) in enumerate(nets.items()):
        split = [n.replace(".", " ", 1).split() for n in nodes]
        rows.append({"code": str(i), "name": name, "nodes": [
            {"ref": r, "pin": p, "pinfunction": f, "pintype": t} for r, p, f, t in split]})
    return {"components": [{"ref": r, "value": v, "lib_id": lib, "description": ""}
                           for r, (v, lib) in parts.items()], "nets": rows}


def _up(parts, nets) -> dict:
    return vs.bring_up(ROOT, lambda _path: _described(parts, nets))


ESP = {"U1": ("ESP32-S3-WROOM-1", "RF_Module:ESP32-S3-WROOM-1"),
       "SW1": ("BOOT", "Switch:SW_Push")}
ESP_NETS = {"+3V3": ["U1.2 3V3 power_in"], "GND": ["U1.1 GND power_in", "SW1.2 2 passive"],
            "BOOT": ["U1.27 IO0 bidirectional", "SW1.1 1 passive"],
            "unconnected-(U1-EN-Pad3)": ["U1.3 EN input"]}


def test_findings_are_counted_and_the_worst_are_listed():
    got = _up(ESP, ESP_NETS)
    assert got["status"] == "findings"
    assert got["with_findings"] == ["strap_conflicts", "floating_control_pins"]
    strap = got["checks"]["strap_conflicts"]
    assert (strap["findings"], strap["strap_pins"], strap["parts"]) == (1, 1, ["U1"])
    assert strap["worst"] == [{"kind": "strap_floating_button", "ref": "U1",
                               "pinfunction": "IO0", "net": "BOOT", "member": "SW1"}]
    floating = got["checks"]["floating_control_pins"]
    assert floating["findings"] == floating["control_pins"] == 1
    assert floating["worst"][0]["ref"] == "U1"


def test_a_board_whose_pins_have_no_names_is_not_assessed_and_not_clean():
    nets = {k: [n.split()[0] + " ~ passive" for n in v] for k, v in ESP_NETS.items()}
    got = _up(ESP, nets)
    assert got["status"] == "not_assessed"
    assert got["with_findings"] == got["assessed"] == []
    assert got["not_assessed"] == list(vs.CHECKS)
    for check in got["checks"].values():
        assert check["status"] == "not_assessed" and check["reason"]
        assert "findings" not in check                 # no zero that could read as a pass


def test_one_check_assessed_is_never_the_whole_board_clean():
    nets = {"+3V3": ["U1.2 3V3 power_in", "U1.3 EN input"], "GND": ESP_NETS["GND"],
            "BOOT": ["U1.27 IO9 bidirectional", "SW1.1 1 passive"]}
    got = _up(ESP, nets)
    assert got["status"] == "partly_assessed"
    assert got["checks"]["strap_conflicts"]["status"] == "not_assessed"
    assert got["checks"]["floating_control_pins"]["status"] == "no_findings"


MIXED = {"U1": ("MCU", "X:MCU"), "U2": ("SENSOR", "X:SENSOR")}


def _mixed(**extra) -> dict:
    return {"+1V8": ["U2.1 VDD power_in"], "GND": ["U1.9 GND power_in", "U2.9 GND power_in"],
            "INT": ["U1.5 IO5 output", "U2.5 INT input"], **extra}


def test_a_mixed_voltage_net_is_a_finding():
    got = _up(MIXED, _mixed(**{"+3V3": ["U1.1 VDD power_in"]}))["checks"]["voltage_mismatches"]
    assert got["status"] == "findings" and got["findings"] == 1
    assert got["worst"] == [{"net": "INT", "gap_v": 1.5,
                             "domains": {"1.8V": ["U2"], "3.3V": ["U1"]}}]


def test_a_part_with_a_named_io_supply_is_compared_by_it():
    """An RP2040 has a 1.1 V core and 3.3 V I/O. Since #411 the check reads the
    I/O supply by its pin name, so a 3.3 V flash line is no finding at all."""
    got = _up(MIXED, _mixed(**{"+1V8": ["U1.1 DVDD power_in"], "+3V3": [
        "U1.2 IOVDD power_in", "U2.1 VDD power_in"]}))["checks"]["voltage_mismatches"]
    assert got["status"] == "no_findings" and "undecided" not in got


def test_a_part_whose_supplies_carry_no_hint_is_undecided_not_a_finding():
    got = _up(MIXED, _mixed(**{"+1V8": ["U1.1 VDD1 power_in"], "+3V3": [
        "U1.2 VDD2 power_in", "U2.1 VDD power_in"]}))["checks"]["voltage_mismatches"]
    assert got["status"] == "partly_assessed"
    assert (got["findings"], got["undecided"]) == (0, 1)
    assert "several supplies" in got["reason"] and "worst" not in got


def test_the_graph_is_described_once():
    calls = []

    def describe(path):
        calls.append(path)
        return _described(ESP, ESP_NETS)
    vs.bring_up(ROOT, describe)
    assert calls == [ROOT]


def test_one_check_that_raises_leaves_the_others(monkeypatch):
    def boom(_board):
        raise RuntimeError("broken")
    monkeypatch.setitem(vs.CHECKS, "power_cycles", ("check_power_cycles_tool", boom))
    got = _up(ESP, ESP_NETS)
    assert got["failed"] == ["power_cycles"]
    assert got["checks"]["power_cycles"] == {
        "status": "failed", "error": "RuntimeError: broken",
        "tool": "check_power_cycles_tool"}
    assert got["checks"]["floating_control_pins"]["status"] == "findings"
    assert "power_cycles" not in got["assessed"] + got["not_assessed"]


def test_a_tool_the_profile_withholds_is_not_offered(monkeypatch):
    monkeypatch.setattr(tool_profiles, "ACTIVE", tool_profiles.Selection(
        profiles=("fab",), allowed=frozenset({"verify", "check_floating_pins"})))
    checks = _up(ESP, ESP_NETS)["checks"]
    assert checks["floating_control_pins"]["tool"] == "check_floating_pins"
    assert "tool" not in checks["strap_conflicts"]
    assert checks["strap_conflicts"]["tool_not_served"] == "check_strap_conflicts_tool"


@pytest.mark.parametrize("legacy, said", [(False, "no schematic found"), (True, "KiCad 5")])
def test_no_schematic_is_not_assessed(legacy, said):
    for got in (vs.bring_up(None, None, legacy=legacy), vs.legibility(None, legacy=legacy)):
        assert got["status"] == "not_assessed" and said in got["reason"]


# --- legibility: coverage --------------------------------------------------------

def _sheet(path: Path, *subs: str, name="Sheetname", file="Sheetfile") -> Path:
    body = "".join(
        f'\n\t(sheet (at 20 20) (size 20 20) (uuid "{i}")\n\t\t(property "{name}" "s{i}" '
        f'(at 0 0 0))\n\t\t(property "{file}" "{sub}" (at 0 0 0)))' for i, sub in enumerate(subs))
    path.write_text(f'(kicad_sch (version 20250114) (generator "t") (uuid "r{path.stem}") '
                    f'(paper "A4") (lib_symbols){body})\n')
    return path


def test_every_sheet_is_scored_once_and_a_missing_one_is_named(tmp_path):
    root = _sheet(tmp_path / "root.kicad_sch", "a.kicad_sch", "a.kicad_sch", "gone.kicad_sch")
    _sheet(tmp_path / "a.kicad_sch")
    got = vs.legibility(root)
    assert got["sheets_scored"] == 2 and list(got["not_scored"]) == ["gone.kicad_sch"]
    assert got["status"] == "partly_assessed"           # 0 / 0, and not "no_findings"


def test_kicad_6_sub_sheets_are_reported_as_not_followed(tmp_path):
    root = _sheet(tmp_path / "root.kicad_sch", "a.kicad_sch", name="Sheet name",
                  file="Sheet file")
    got = vs.legibility(root)
    assert got["status"] == "partly_assessed"
    assert "sub-sheets of root.kicad_sch" in got["not_scored"]


def test_the_time_and_size_bounds_say_what_they_skipped(tmp_path, monkeypatch):
    root = _sheet(tmp_path / "root.kicad_sch", "a.kicad_sch")
    _sheet(tmp_path / "a.kicad_sch")
    monkeypatch.setattr(vs, "LEGIBILITY_BUDGET_S", -1.0)
    got = vs.legibility(root)
    assert got["sheets_scored"] == 1 and "time budget" in got["not_scored"]["a.kicad_sch"]
    monkeypatch.setattr(vs, "LEGIBILITY_MAX_SHEET_BYTES", 10)
    got = vs.legibility(root)
    assert got["status"] == "not_assessed" and len(got["not_scored"]) == 2


# --- verify itself ---------------------------------------------------------------

@pytest.fixture
def bq(tmp_path) -> Path:
    for f in BQ.parent.glob("good_placement.kicad_*"):
        shutil.copy(f, tmp_path / f.name)
    return tmp_path / BQ.name


@needs_kicad
def test_a_failure_in_an_added_block_hides_neither_erc_nor_drc(bq, monkeypatch):
    before = core.verify(str(bq))

    def boom(*_a, **_k):
        raise RuntimeError("no_graph")
    monkeypatch.setattr(core, "describe_project", boom)
    monkeypatch.setattr("silkrein.schematic.schematic_inspect.score_schematic_report", boom)
    got = core.verify(str(bq))
    assert got["bring_up"] == {"status": "failed", "error": "RuntimeError: no_graph"}
    assert got["legibility"]["status"] == "not_assessed"
    assert "no_graph" in json.dumps(got["legibility"]["not_scored"])
    for key in ("erc_completeness", "truncated", "omitted"):
        assert got[key] == before[key]
    assert got["erc"]["report"]["counts"] == before["erc"]["report"]["counts"]
    assert set(before) == {"erc", "erc_completeness", "bring_up", "legibility", "drc",
                           result_detail.TRUNCATED, "omitted", "full_report"}


@needs_kicad
@pytest.mark.parametrize("source", [BQ, RP2040, SOLAR / "solar_charger.kicad_sch"],
                         ids=["bq25622", "rp2040", "solar_charger"])
def test_the_counts_are_the_ones_the_named_tools_report(source):
    """One graph, shared and annotated, must give what fresh graphs give."""
    sch = str(source)
    got = vs.bring_up(source, core.describe_project)["checks"]
    floating = analysis.check_floating_pins(sch)
    assert got["floating_control_pins"].get("findings", 0) == floating["violation_count"]
    strap = got["strap_conflicts"]
    full = analysis.check_strap_conflicts_tool(sch)
    assert strap.get("findings", 0) == full["violation_count"]
    assert strap.get("strap_pins", 0) == len(full["straps"])
    cycles = analysis.check_power_cycles_tool(sch)
    assert got["power_cycles"].get("findings", 0) == len(cycles["critical"])
    boot = analysis.derive_boot_sequence_tool(sch)
    if got["boot_sequence"]["status"] != "not_assessed":
        assert got["boot_sequence"]["steps"] == len(boot["steps"])
    volts = got["voltage_mismatches"]
    if volts["status"] != "not_assessed":
        full = analysis.check_voltage_mismatch_tool(sch)
        assert volts["findings"] == full["violation_count"]
        assert volts.get("undecided", 0) == full["undecided_count"]
    support = analysis.enhanced_erc_report(sch)["support_pins"]
    assert got["support_pins"].get("findings", 0) == support["violation_count"]
    assert got["support_pins"].get("pins", 0) == len(support["support_pins"])


def test_solar_chargers_sub_sheets_are_scored_as_score_schematic_scores_them():
    got = vs.legibility(SOLAR / "solar_charger.kicad_sch")
    sheets = ["solar_charger", "charger_and_usb_pd", "mcu_touch_display"]
    want = [authoring.score_schematic(str(SOLAR / f"{s}.kicad_sch"), lens="eyeball")["summary"]
            for s in sheets]
    assert got["sheets_scored"] == 3 and "not_scored" not in got
    assert got["lethal"] == sum(w["lethal"] for w in want) > 0
    assert got["hard"] == sum(w["hard"] for w in want) > 0
    assert sum(got["kinds"]["lethal"].values()) == got["lethal"]
    assert len(got["worst"]) == vs.WORST_ROWS
    assert all(r["tier"] == "lethal" and r["sheet"] != "solar_charger.kicad_sch"
               for r in got["worst"])


@needs_kicad
def test_the_two_blocks_stay_compact():
    sch = SOLAR / "solar_charger.kicad_sch"
    blocks = {"bring_up": vs.bring_up(sch, core.describe_project),
              "legibility": vs.legibility(sch)}
    assert len(json.dumps(blocks)) < 2800      # 2661 on the largest board here, seven checks
