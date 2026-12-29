"""#846 — a check's result says how much it judged, and a flag arrives as a flag.

``silkrein/server/assessment.py`` adds one block to every checking tool's result; no other
field changes meaning. ``test_tool_replay_903.py`` holds that.
"""
from __future__ import annotations

import asyncio
import json
import re
import shutil
from pathlib import Path

import numpy as np
import pytest
from mcp.server.fastmcp import FastMCP
from silkrein.server import assessment, json_types
from silkrein.server.command import verdict

from tests.test_command_line_tool_rules_875 import CASES
from tests.util.product_tree import product_files

SEEDS = Path(__file__).resolve().parents[2] / "evals" / "fixtures" / "planted_defects"
PASSES = ("clean", "pass_with_waivers")


def registered() -> set[str]:
    import silkrein.server.server  # noqa: F401  registers every tool
    from silkrein.server.mcp_app import mcp
    return {t.name for t in mcp._tool_manager.list_tools()}


def call(server, tool: str, args: dict):
    """The result as a client gets it: through the JSON on the wire."""
    got = asyncio.run(server.call_tool(tool, args))
    blocks = got[0] if isinstance(got, tuple) else got
    return json.loads(blocks[0].text)


def ask(tool: str, **args):
    registered()
    from silkrein.server.mcp_app import mcp
    return call(mcp, tool, args)


# --- the registry ---------------------------------------------------------------------

def test_every_checking_tool_says_where_its_count_is():
    """A new tool that finds faults needs a row, or a reason why it is no check."""
    checks = {n for n in registered() if not verdict.only_does(n)}
    assert checks == set(assessment.COUNTED) | set(assessment.NOT_A_CHECK)
    assert not set(assessment.COUNTED) & set(assessment.NOT_A_CHECK)


@pytest.mark.parametrize("tool", sorted(assessment.COUNTED))
def test_no_check_is_clean_with_nothing_judged(tool):
    good = {"ok": True, "verdict": "pass", "status": "clean", "all_within_budget": True,
            "passed": True, "legal": True, "findings": [], "violations": []}
    for result in ({}, {"ok": True}, good):
        got = assessment.attach(tool, result).get("assessment")
        assert got is None or got["judged"] or got["verdict"] not in PASSES, (result, got)


@pytest.mark.parametrize(("tool", "result"), [(n, r) for n, r, _code in CASES
                                              if n in assessment.COUNTED])
def test_no_recorded_shape_is_clean_with_nothing_judged(tool, result):
    got = assessment.assess(tool, result)
    assert got is None or got["judged"] or got["verdict"] not in PASSES


def test_a_path_names_keys_that_exist():
    """A renamed key would turn its count into null in silence."""
    source = "\n".join(p.read_text(encoding="utf-8") for p in product_files().values()
                       if "server/assessment" not in p.as_posix())
    words = {w for pair in re.findall(r"""["'](\w+)["']|\b(\w+)(?::[^=\n]+)?=""", source)
             for w in pair}
    gone = {(tool, key) for tool, where in assessment.COUNTED.items()
            for term in where.judged + where.not_judged
            for key in re.split(r"[=!]", term.lstrip("-"))[0].replace("[]", "").split(".")
            if key not in words}
    assert gone == set()


# --- the block ------------------------------------------------------------------------

@pytest.mark.parametrize(("tool", "result", "expected"), [
    ("check_ampacity_tool",
     {"ok": True, "all_within_budget": True, "nets": [{"all_within_budget": True}] * 2},
     ("clean", 2, 0)),
    ("check_ampacity_tool",
     {"ok": True, "all_within_budget": False, "nets": [{"all_within_budget": False}]},
     ("findings", 1, 0)),
    ("check_ampacity_tool",
     {"ok": True, "all_within_budget": None, "nets": [{"all_within_budget": True}],
      "not_checked": [{"net": "GND", "why": "x"}]}, ("incomplete", 1, 1)),
    # no limit to hold the spread against: the runs are a description
    ("spice_worst_case", {"ok": True, "limits": None, "pass": None}, ("not_assessed", 0, 1)),
    ("spice_worst_case", {"ok": True, "limits": {"max": 5.0}, "pass": True}, ("clean", 1, 0)),
    ("check_isolation_topology_tool", {"ok": True, "checked": False, "reason": "no domains"},
     ("incomplete", None, 0)),
    ("autoroute", {"ok": True, "drc_clean": True}, ("clean", 1, 0)),
    ("autoroute", {"ok": True, "drc_clean": None}, ("not_assessed", 0, 1)),
    ("design_review",
     {"ok": True, "verdict": "pass_with_waivers", "passed": ["drc"], "with_findings": [],
      "not_assessed": {}, "partly_assessed": {}, "checks": {}}, ("pass_with_waivers", 1, 0)),
    ("openems_check_connectivity",
     {"ok": True, "passed": False, "ports_connected": True, "ref_isolated": {"GND": None}},
     ("findings", 1, 1)),
    # a pin whose net names no signal was read, and not judged (#868)
    ("check_pinmux",
     {"ok": True, "verdict": "not_assessed", "reason": "no net name says it", "mcus": [],
      "unchecked": [], "summary": {"pins_checked": 0, "not_named": 3, "undetermined": 0}},
     ("not_assessed", 0, 3)),
    ("check_pinmux",
     {"ok": True, "verdict": "clean", "mcus": [], "unchecked": [],
      "summary": {"pins_checked": 2, "not_named": 1, "undetermined": 0}}, ("clean", 2, 1)),
    # ``pins_checked`` counts an undetermined pin, which nobody judged (#1065)
    ("check_pinmux",
     {"ok": True, "verdict": "incomplete", "unchecked": [], "mcus": [{"undetermined": [{}] * 3}],
      "summary": {"pins_checked": 3, "ok": 0, "not_named": 0, "undetermined": 3}},
     ("not_assessed", 0, 3)),
    ("check_pinmux",
     {"ok": True, "verdict": "incomplete", "unchecked": [],
      "mcus": [{"undetermined": [{}]}, {"undetermined": [{}] * 2}],
      "summary": {"pins_checked": 5, "ok": 2, "not_named": 1, "undetermined": 3}},
     ("incomplete", 2, 4)),
])
def test_the_block(tool, result, expected):
    got = assessment.assess(tool, result)
    assert (got["verdict"], got["judged"], got["not_judged"]) == expected
    assert got["unit"] == assessment.COUNTED[tool].unit
    assert ("why" in got) is (got["verdict"] != "clean")


def test_the_bundle_counts_the_bus_lines_and_the_leds():
    """An LED left open is in ``checked`` too, and was not judged (#868)."""
    where = assessment.COUNTED["enhanced_erc_report"]
    result = {"bus_lines": {"compared": 4, "not_assessed": [{}]},
              "part_wiring": {"checked": 3, "not_assessed": [{}, {}]}}
    assert assessment.count(where.judged, result) == 4 + 3 - 2
    assert assessment.count(where.not_judged, result) == 1 + 2


def test_a_refusal_and_a_tool_that_judges_nothing_have_no_block():
    refusal = {"ok": False, "error_type": "input", "reason": "no such file"}
    assert assessment.attach("check_ampacity_tool", refusal) is refusal
    pins = {"ok": True, "mcus": []}
    assert assessment.attach("export_pin_map", pins) is pins


def test_a_failure_in_the_reading_does_not_lose_the_result(monkeypatch):
    def broken(*_args):
        raise KeyError("x")
    monkeypatch.setattr(verdict, "judge", broken)
    result = {"ok": True, "straps": [1]}
    got = assessment.attach("check_strap_conflicts_tool", result)
    assert got["straps"] == [1]
    assert got["assessment"]["verdict"] == "not_assessed"
    assert "assessment" not in result


@pytest.mark.parametrize(("tool", "result"), [(n, r) for n, r, _code in CASES])
def test_the_command_line_reads_the_same_with_and_without_the_block(tool, result):
    assert verdict.judge(tool, assessment.attach(tool, result)) == verdict.judge(tool, result)


def test_the_short_result_leaves_the_block_to_the_first_line():
    got = assessment.attach("autoroute", {"ok": True, "drc_clean": True})
    assert "assessment" not in verdict.short("autoroute", got, lambda v: len(str(v)))


# --- planted faults, through the server -----------------------------------------------

@pytest.fixture
def buck(tmp_path):
    shutil.copytree(SEEDS / "buck_5v_2a" / "project", tmp_path / "p")
    return next((tmp_path / "p").glob("*.kicad_pcb"))


def test_verify_says_its_verdict_beside_an_ok_that_only_ran(buck):
    """The issue's case: ``erc.ok`` and ``drc.ok`` are true on a board with faults."""
    text = buck.read_text(encoding="utf-8")
    cut = re.sub(r"\n\t\(segment\n.*?\n\t\)", "", text, flags=re.DOTALL)
    cut = re.sub(r"\n\s*\(segment [^\n]*\)", "", cut)
    assert cut != text
    buck.write_text(cut, encoding="utf-8")
    got = ask("verify", project_path=str(buck.with_suffix(".kicad_pro")))
    assert got["erc"]["ok"] is True
    assert got["drc"]["ok"] is True
    assert got["assessment"]["verdict"] == "findings"
    assert "unconnected" in got["assessment"]["why"]


def test_verify_without_a_board_counts_the_drc_as_not_judged(buck):
    buck.unlink()
    got = ask("verify", project_path=str(buck.with_suffix(".kicad_pro")))["assessment"]
    assert got["verdict"] == "incomplete"
    assert got["not_judged"] >= 1
    assert "DRC" in got["why"]


def test_a_blank_sheet_is_not_a_clean_one(tmp_path):
    sch = tmp_path / "blank.kicad_sch"
    sch.write_text('(kicad_sch (version 20250114) (generator "t") (paper "A4") (lib_symbols)\n'
                   '\t(uuid "00000000-0000-4000-8000-000000000001"))\n', encoding="utf-8")
    got = ask("score_schematic", sch_path=str(sch))
    assert got["ok"] is True
    assert got["items_scored"] == 0
    assert got["assessment"]["verdict"] == "not_assessed"


def test_a_fab_check_names_the_rules_that_met_something(buck):
    args = {"fab_profile": "jlcpcb_2layer", "routed_pcb": str(buck)}
    full = ask("validate_against_fab", **args)
    assert "routed track width" in full["rules_checked"]
    assert full["assessment"]["judged"] == len(full["rules_checked"])
    bare = re.sub(r"\((segment|via)(?=\s)", r"(unknown_\1", buck.read_text(encoding="utf-8"))
    buck.write_text(bare, encoding="utf-8")
    from silkrein.core.authoring.board_spec import get_fab_profile
    from silkrein.core.authoring.fab_rules_checked import board_file_rules
    left = board_file_rules(buck, get_fab_profile("jlcpcb_2layer"))
    assert not [rule for rule in left if rule.startswith("routed")]


def test_impedance_names_the_nets_it_graded(buck):
    got = ask("analyze_impedance_tool", pcb_path=str(buck))
    measured = {r["net"] for r in got["nets"]}
    assert set(got["graded_nets"]) <= measured
    assert got["assessment"]["judged"] == len(got["graded_nets"])


# --- numpy at the boundary (AN-16) ----------------------------------------------------

def test_numpy_values_arrive_as_json_types():
    from silkrein.server.mcp_app import _install_structured_errors
    server = FastMCP("t")
    _install_structured_errors(server)

    @server.tool()
    def numbers() -> dict:
        """x"""
        return {"no": np.bool_(False), "yes": np.bool_(True), "f": np.float32(1.5),
                "d": np.float64(2.5), "i": np.int64(3), "a": np.array([1, 2]),
                "rows": [{"no": np.bool_(False)}], "t": (np.int32(4),), "s": "False"}

    assert call(server, "numbers", {}) == {
        "no": False, "yes": True, "f": 1.5, "d": 2.5, "i": 3, "a": [1, 2],
        "rows": [{"no": False}], "t": [4], "s": "False"}


def test_a_result_without_numpy_is_not_copied():
    result = {"a": [1, {"b": None}], "c": (1, 2), "p": Path("x")}
    assert json_types.plain(result) is result
    assert json.loads(json.dumps({"n": np.bool_(False), "p": Path("x")},
                                 default=json_types.fallback)) == {"n": False, "p": "x"}


def test_a_hot_track_on_its_own_pour_is_not_within_budget(tmp_path):
    """The solved current is numpy's, so the flag was the text ``"False"``, which is true."""
    def pad(ref, x):
        return (f'\t(footprint "t:R" (layer "F.Cu") (at {x} 50)\n'
                f'\t\t(property "Reference" "{ref}" (at 0 -1.5 0) (layer "F.SilkS"))\n'
                f'\t\t(pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu") (net 1 "VBUS")))')
    area = "(pts (xy 99 48) (xy 111 48) (xy 111 52) (xy 99 52))"
    pcb = tmp_path / "pour.kicad_pcb"
    pcb.write_text("\n".join([
        "(kicad_pcb", "\t(version 20241229)", '\t(generator "t")', "\t(general (thickness 1.6))",
        '\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))',
        '\t(net 0 "")', '\t(net 1 "VBUS")', pad("R1", 100), pad("R2", 110),
        '\t(segment (start 100 50) (end 110 50) (width 0.2) (layer "F.Cu") (net 1))',
        '\t(zone (net 1) (net_name "VBUS") (layer "F.Cu") (hatch edge 0.5)',
        "\t\t(connect_pads (clearance 0.2)) (min_thickness 0.2) (fill yes)",
        f'\t\t(polygon {area}) (filled_polygon (layer "F.Cu") {area}))', ")"]) + "\n",
        encoding="utf-8")
    load = {"source": {"ref": "R1", "pad": "1"},
            "sinks": [{"ref": "R2", "pad": "1", "current_a": 30.0}]}
    got = ask("check_ampacity_tool", pcb_path=str(pcb), loads={"VBUS": load})
    net = got["nets"][0]
    assert got["worst"]["within_budget"] is False
    assert net["hot_segments"]
    assert all(row["within_budget"] is False for row in net["hot_segments"])

    from silkrein.analysis.analysis.pdn_ampacity import check_ampacity
    direct = check_ampacity(pcb, loads={"VBUS": load})
    assert direct["worst"]["within_budget"] is False
