"""The ``silkrein`` command (#875, #856): the same tools as the MCP server, one process each."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from silkrein.server.command import arguments, catalogue, entry, verdict

from kicad_mcp import server

REPO = Path(__file__).resolve().parents[2]
PLANTED = REPO / "evals/fixtures/planted_defects"
SCRIPT = "from kicad_mcp.command import main; main()"
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")


def silkrein(*words, cwd=None, stdin="", code=SCRIPT):
    env = {**os.environ, "PYTHONPATH": str(REPO / "kicad_mcp"), "KICAD_MCP_STALENESS": "0"}
    return subprocess.run([sys.executable, "-c", code, *map(str, words)],
                          cwd=cwd or REPO / "kicad_mcp", env=env, input=stdin,
                          capture_output=True, text=True, timeout=120, check=False)


def then_print(what):
    """The console script, then ``what`` as the last line of stderr."""
    return (f"from kicad_mcp.command import main\nimport sys\n"
            f"try: main()\nfinally: print({what}, file=sys.stderr)")


def registered():
    return {t.name: t for t in server.mcp._tool_manager.list_tools()}


# --- one list of tools, two doors

def test_the_catalogue_is_the_registry():
    live, read = registered(), catalogue.load()
    assert set(read) == set(live)
    # a tool may add to its docstring when it registers (move_symbol)
    assert [n for n, e in read.items() if not live[n].description.startswith(e.description)] == []


def test_every_tool_but_the_session_ones_can_be_found_and_called():
    live = registered()
    assert set(catalogue.SESSION_ONLY) <= set(live)
    assert {n for n in live if catalogue.module_of(n) is None} == set()
    for name, tool in live.items():
        need = tool.parameters.get("required", [])
        sample = {"integer": "3", "number": "1.5", "boolean": "true", "array": "[]", "object": "{}"}
        words = [w for k in need for w in (f"--{k}", sample.get(
            next(iter(arguments.types(tool.parameters["properties"][k]) - {"null"})), "x"))]
        assert set(arguments.parse(words, tool.parameters)) == set(need), name


def test_no_tool_has_a_parameter_the_command_keeps_for_itself():
    taken = {"json", "get", "help", "version"}
    assert {(n, k) for n, t in registered().items()
            for k in t.parameters.get("properties", {}) if k in taken} == set()


def test_a_session_tool_says_why_it_needs_the_server(capfd):
    assert entry.run(["ipc_begin_batch"]) == verdict.REFUSED
    assert "MCP server only" in capfd.readouterr().err


# --- the entry point: #856

@pytest.mark.parametrize("code", [SCRIPT, "from kicad_mcp.server import main; main()"])
def test_a_word_is_never_a_silent_server(code):
    unknown = silkrein("verfy", "board.kicad_pcb", code=code)
    assert unknown.returncode == 2
    assert unknown.stdout == ""
    assert "'verfy'" in unknown.stderr
    assert "verify" in unknown.stderr


def test_help_and_version_answer_without_loading_the_server():
    code = then_print("'mcp' in sys.modules")
    for word, wanted in (("--version", "silkrein "), ("--help", "Exit code"),
                         ("tools", "analysis:")):
        out = silkrein(word, code=code)
        assert out.returncode == 0
        assert wanted in out.stdout
        assert out.stderr.strip().endswith("False"), word


@pytest.mark.parametrize("words", [(), ("serve",)])
def test_with_no_word_the_mcp_server_starts(words):
    hello = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-03-26", "capabilities": {},
        "clientInfo": {"name": "t", "version": "0"}}}
    out = silkrein(*words, stdin=json.dumps(hello) + "\n")
    reply = json.loads(out.stdout.splitlines()[0])
    assert reply["result"]["serverInfo"]["name"] == "silkrein"
    assert "design_review" in reply["result"]["instructions"]


def test_a_tool_call_loads_its_own_module_only():
    code = then_print("[m for m in sys.modules if m in ('scipy', 'networkx')"
                      " or m.startswith('silkrein.server.tools.')]")
    out = silkrein("verify", "no_such.kicad_pcb", code=code)
    assert out.stderr.strip().endswith("['silkrein.server.tools.core']")


# --- the four exit codes, on `silkrein verify`

@needs_kicad
@pytest.mark.parametrize(("exit_code", "word"), [
    (0, "CLEAN"), (1, "FINDINGS"), (2, "REFUSED"), (3, "INCOMPLETE")])
def test_verify_exit_codes(tmp_path, exit_code, word):
    project = tmp_path / "p"
    shutil.copytree(PLANTED / "buck_5v_2a/project", project)
    board = project / "buck_5v.kicad_pcb"
    if exit_code == 1:
        text = board.read_text()
        start = text.index("\t(segment")
        board.write_text(text[:start] + text[text.index("\n\t)\n", start) + 4:])
    elif exit_code == 2:
        board = board.rename(project / "buck_5v.txt")
    elif exit_code == 3:
        # the sheet is still good; the cut board given by name is refused (#844)
        board.write_text(board.read_text()[:2000])
        assert silkrein("verify", board).returncode == 2
        board = board.with_suffix(".kicad_pro")
    out = silkrein("verify", board)
    first = out.stdout.splitlines()[0]
    assert (out.returncode, first.split(":")[0]) == (exit_code, word), out.stdout + out.stderr


# --- words into arguments

SCHEMA = {"required": ["pcb_path"], "properties": {
    "pcb_path": {"type": "string"},
    "nets": {"anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "null"}]},
    "currents": {"anyOf": [{"type": "object"}, {"type": "null"}], "default": None},
    "gap_mm": {"type": "number", "default": 0.2}, "rows": {"type": "integer", "default": 5},
    "refill": {"type": "boolean", "default": True},
    "variant": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None}}}


@pytest.mark.parametrize(("words", "expected"), [
    (["b.kicad_pcb"], {"pcb_path": "b.kicad_pcb"}),
    (["--pcb-path=b", "--gap_mm", "-0.5"], {"pcb_path": "b", "gap_mm": -0.5}),
    (["123", "--variant", "12"], {"pcb_path": "123", "variant": "12"}),
    (["b", "--nets", "VCC,GND"], {"pcb_path": "b", "nets": ["VCC", "GND"]}),
    (["b", "--nets", '["A,B"]', "--nets", "C"], {"pcb_path": "b", "nets": ["A,B", "C"]}),
    (["b", "--currents", '{"VCC": 1}'], {"pcb_path": "b", "currents": {"VCC": 1}}),
    (["--refill", "b"], {"pcb_path": "b", "refill": True}),
    (["b", "--no-refill", "--rows", "7"], {"pcb_path": "b", "refill": False, "rows": 7}),
    (["b", "--refill", "false"], {"pcb_path": "b", "refill": False}),
])
def test_words_become_arguments(words, expected):
    assert arguments.parse(words, SCHEMA) == expected


@pytest.mark.parametrize(("schema", "raw", "value"), [
    ({"type": "array", "items": {}}, "0,0,10.5,10", [0, 0, 10.5, 10]),
    ({"anyOf": [{"type": "array", "items": {}}, {"type": "null"}]}, "1,2", [1, 2]),
    ({"type": "array", "items": {}}, "VBUS,5", ["VBUS", "5"]),
    ({"type": "array", "items": {"type": "string"}}, "1,2", ["1", "2"]),
    ({"type": "array", "items": {"type": "string"}}, "61300311121", ["61300311121"]),
    ({"type": "array", "items": {}}, "5", [5]),
    ({"anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "null"}]}, "null", None),
    ({"anyOf": [{"type": "string"}, {"type": "object"}]}, "0603", "0603"),
    ({"anyOf": [{"type": "string"}, {"type": "object"}]}, "1206", "1206"),
])
def test_a_comma_list_of_numbers(schema, raw, value):
    from silkrein.server.command.arguments import convert
    assert convert("region", raw, schema) == value


def test_a_protection_part_is_not_a_compared_part(monkeypatch):
    from silkrein.analysis.analysis import checks
    from silkrein.server.verify_summary import supplied_parts

    monkeypatch.setattr(checks, "_primary_power_rail_per_component",
                        lambda _g: {"U1": {"rail": "+3V3"}, "D1": {"rail": "+5V"}})
    monkeypatch.setattr(checks, "_protection_parts", lambda _g: {"D1": ("esd", "name")})
    assert list(supplied_parts(None)) == ["U1"]


def test_a_structured_argument_from_a_file(tmp_path):
    (tmp_path / "c.json").write_text('{"VCC": 1}')
    got = arguments.parse(["b", "--currents", f"@{tmp_path / 'c.json'}"], SCHEMA)
    assert got["currents"] == {"VCC": 1}


@pytest.mark.parametrize(("words", "said"), [
    ([], "missing: pcb_path"),
    (["b", "c"], "'c' has no flag"),
    (["b", "--gap", "1"], "--gap_mm"),
    (["b", "--gap_mm"], "needs a value"),
    (["b", "--gap_mm", "wide"], "takes NUMBER, got 'wide'"),
    (["b", "--rows", "1.5"], "takes INT"),
    (["b", "--currents", "{VCC: 1}"], "takes JSON"),
    (["b", "--currents", "@nope.json"], "cannot read nope.json"),
])
def test_a_wrong_word_is_refused_by_name(words, said):
    with pytest.raises(arguments.UsageError, match=None) as exc:
        arguments.parse(words, SCHEMA)
    assert said in str(exc.value)


# --- the verdict says no more than the result

#: A route whose board KiCad's DRC likes; it cannot see a length.
CLEAN_ROUTE = {"ok": True, "drc_after": {"violations": [], "unconnected_items": []}}


@pytest.mark.parametrize(("name", "result", "expected"), [
    ("check_x", {"ok": True, "violations": []}, ("CLEAN", 0)),
    ("check_x", {"ok": True, "violations": [{"net": "A"}]}, ("FINDINGS", 1)),
    ("check_x", {"ok": True, "violations": [], "not_checked": ["VIN"]}, ("INCOMPLETE", 3)),
    ("check_x", {"error_count": 2}, ("FINDINGS", 1)),
    ("check_x", {"ok": True, "all_within_budget": False}, ("FINDINGS", 1)),
    ("check_x", {"ok": True, "errors": [], "degraded": True}, ("INCOMPLETE", 3)),
    ("check_x", {"ok": False}, ("FINDINGS", 1)),
    ("check_x", {"ok": True, "verdict": "not_assessed"}, ("INCOMPLETE", 3)),
    ("check_x", {"ok": True, "rows": []}, ("UNJUDGED", 3)),
    ("describe_x", {"ok": True, "rows": []}, ("DONE", 0)),
    ("check_x", {"ok": False, "reason": "no file", "error_type": "input"}, ("REFUSED", 2)),
    ("check_x", {"ok": False, "reason": "kicad-cli crashed"}, ("FAILED", 2)),
    ("list_unrouted_nets", {"ok": True, "net_count": 2}, ("FINDINGS", 1)),
    ("design_review", {"ok": True, "verdict": "incomplete", "failed": ["drc"]}, ("INCOMPLETE", 3)),
    ("design_review", {"ok": True, "verdict": "pass"}, ("PASS", 0)),
    ("design_review", {"ok": True, "verdict": "pass_with_waivers", "waived": {"em": {}},
                       "waived_items": {"connector_protection": [{"count": 2, "reason": "x"}]}},
     ("PASS WITH WAIVERS", 0)),
    ("autoroute", {"ok": True, "drc_after": None}, ("INCOMPLETE", 3)),
    ("autoroute", {"ok": True, "drc_after": {"unconnected_items": [{}], "violations": []}},
     ("FINDINGS", 1)),
    ("delete_tracks", {"ok": True, "drc_after": {"unconnected_items": [{}], "violations": []}},
     ("DONE", 0)),
    ("verify", {"erc_completeness": {"errors": None}, "drc": {}}, ("INCOMPLETE", 3)),
    ("check_x", {"violations": [], "undecided": [{"net": "A"}]}, ("INCOMPLETE", 3)),
    ("check_x", {"violation_count": 0, "waits_for_driver": [{"ref": "U1"}]}, ("INCOMPLETE", 3)),
    ("export", {"gerbers": {"ok": True}, "drill": {"ok": True}}, ("DONE", 0)),
    ("export", {"gerbers": {"ok": True}, "step": {"ok": False}}, ("FAILED", 2)),
    ("export", {"gerbers": {"ok": True}, "bom": {"skipped": "no source"}}, ("INCOMPLETE", 3)),
    ("export", {"gerbrs": {"skipped": "no source for gerbrs"}}, ("FAILED", 2)),
    ("check_x", {"ok": True, "all_matched": None, "groups": []}, ("INCOMPLETE", 3)),
    ("spice_worst_case", {"ok": True, "pass": False}, ("FINDINGS", 1)),
    ("check_power_cycles_tool", {"cycle_count": 1, "critical": [{"size": 2}]}, ("FINDINGS", 1)),
    ("export_fab_package", {"ok": True, "errors": [], "drc": {"checked": True, "verdict": "pass"}},
     ("CLEAN", 0)),
    ("export_fab_package", {"ok": True, "errors": [], "drc": {"checked": False, "reason": "x",
     "verdict": "unchecked"}}, ("INCOMPLETE", 3)),
    ("export_fab_package", {"ok": True, "errors": []}, ("INCOMPLETE", 3)),
    ("route_feedback", {"available": False, "reason": "no router"}, ("FAILED", 2)),
    ("route_feedback", {"available": True, "stopped_because": "converged"}, ("DONE", 0)),
    ("route_rf_chain", {"ok": True, "tracks": 3}, ("DONE", 0)),
    ("patch_route", {"ok": True, "open": 0, "new_errors": 0}, ("CLEAN", 0)),
    ("patch_route", {"ok": True, "open": 5, "new_errors": 0}, ("FINDINGS", 1)),
    ("patch_route", {"ok": True, "open": 0, "new_errors": 1}, ("FINDINGS", 1)),
    ("patch_route", {"ok": True, "open": None, "new_errors": None}, ("INCOMPLETE", 3)),
    ("patch_route", {"ok": False, "open": None, "new_errors": None}, ("FAILED", 2)),
    ("analyze_power_tree", {"rails": [], "rail_budget": {"status": "findings"}}, ("FINDINGS", 1)),
    ("analyze_power_tree", {"rail_budget": {"status": "not_assessed"}}, ("INCOMPLETE", 3)),
    ("analyze_power_tree", {"rail_budget": {"status": "no_findings"}}, ("CLEAN", 0)),
    ("analyze_enable_tree", {"floating": [], "contention": [{"net": "EN"}]}, ("FINDINGS", 1)),
    ("enhanced_erc_report", {"enable_tree": {"floating": [], "held_inactive": [{"ref": "U1"}]},
                             "i2c_pullups": {"status": "no_findings"}}, ("FINDINGS", 1)),
    ("check_connector_protection", {"ok": True, "unprotected": [], "external_count": 0},
     ("INCOMPLETE", 3)),
    ("check_isolation_topology_tool", {"ok": True, "checked": False}, ("INCOMPLETE", 3)),
    ("diff_gerbers_vs_pcb", {"ok": True, "checks": []}, ("CLEAN", 0)),
    ("diff_gerbers_vs_pcb", {"ok": False, "checks": []}, ("FINDINGS", 1)),
    ("rf_link_budget", {"ok": True, "link_closed": True, "findings": [{"severity": "info"}]},
     ("CLEAN", 0)),
    ("openems_rf_net_sparams", {"ok": True, "health": {"trusted": False}}, ("INCOMPLETE", 3)),
    ("tune_antenna_match", {"ok": True, "verdict": "match_short_of_bar"}, ("FINDINGS", 1)),
    ("compare_antenna_match", {"ok": True, "verdict": "match_short_of_bar"}, ("FINDINGS", 1)),
    ("compare_antenna_match", {"ok": True, "verdict": "match_meets_bar"}, ("CLEAN", 0)),
    ("antenna_estimate", {"ok": True, "decision": "too close to call, run x"}, ("INCOMPLETE", 3)),
    ("analyze_ibis_link_tool", {"ok": True, "edges": {"rising": {"verdict": "ring-back"}}},
     ("FINDINGS", 1)),
    ("analyze_ibis_link_tool", {"ok": True, "edges": {"rising": {"verdict": "ok"}}}, ("CLEAN", 0)),
    ("diagnose_routability", {"ok": True, "summary": {"nets_failed": 2}}, ("FINDINGS", 1)),
    ("synthesize_design", {"ok": True, "decision": "active"}, ("INCOMPLETE", 3)),
    ("synthesize_design", {"ok": True, "mask_check": {"ok": False}}, ("FINDINGS", 1)),
    ("build_project", {"ok": True, "netlist_partition": {"ok": False, "merged": [["A", "B"]]}},
     ("FINDINGS", 1)),
    ("build_project", {"ok": True, "netlist_partition": {"ok": True}}, ("DONE", 0)),
    ("build_project", {"ok": True, "netlist_partition": {"checked": False, "reason": "no netlist"}},
     ("INCOMPLETE", 3)),
    ("build_project", {"ok": True, "netlist_partition": {"checked": False, "reason":
                                                         "schematic=False — none"}}, ("DONE", 0)),
    ("build_project", {"ok": True, "schematic_erc": {"checked": True, "errors": 2}},
     ("FINDINGS", 1)),
    ("build_project", {"ok": True, "placement": {"legal": False}}, ("FINDINGS", 1)),
    ("build_pcb", {"ok": True, "board_load": {"checked": False, "unexpected": True}},
     ("INCOMPLETE", 3)),
    ("place_board", {"ok": True, "legality": {"legal": False}}, ("FINDINGS", 1)),
    ("place_by_rules", {"ok": True, "pad_short": True}, ("FINDINGS", 1)),
    ("place_by_rules", {"ok": True, "pad_short": False}, ("DONE", 0)),
    ("route_planes", {"ok": True, "drc_clean": True, "via_net_check": {"checked": False}},
     ("INCOMPLETE", 3)),
    ("route_planes", {"ok": True, "drc_clean": True, "via_net_check": {
        "checked": False, "skipped": True}}, ("CLEAN", 0)),
    ("route_length_matched", {**CLEAN_ROUTE, "match_report": {"all_matched": True}}, ("CLEAN", 0)),
    ("route_length_matched", {**CLEAN_ROUTE, "match_report": {"all_matched": False}},
     ("FINDINGS", 1)),
    ("route_length_matched", {**CLEAN_ROUTE, "match_report": {
        "all_matched": None, "not_checked": ["D1: open"]}}, ("INCOMPLETE", 3)),
    ("route_length_matched", {**CLEAN_ROUTE, "match_report": {
        "warnings": ["'auto' groups routed but not independently verified"]}}, ("INCOMPLETE", 3)),
    ("route_length_matched", CLEAN_ROUTE, ("INCOMPLETE", 3)),
    ("attach_3d_model", {"ok": True, "validation": {"status": "mismatch"}}, ("FINDINGS", 1)),
    ("attach_3d_model", {"ok": True, "validation": {"status": "unchecked"}}, ("INCOMPLETE", 3)),
    ("attach_3d_model", {"ok": True, "validation": {"status": "off"}}, ("DONE", 0)),
    ("generate_part", {"ok": True, "verification": {"status": "unconfirmed"}}, ("INCOMPLETE", 3)),
    ("generate_rf_fence", {"ok": True, "fence_check_before": {"status": "fail"},
                           "fence_check_after": {"status": "pass"}}, ("DONE", 0)),
    ("generate_rf_fence", {"ok": True, "fence_check_after": {"status": "fail"}},
     ("FINDINGS", 1)),
    ("openems_simulate", {"ok": True, "engine_health": {"verdict": "aborted"}},
     ("INCOMPLETE", 3)),
    ("openems_synthesize_antenna", {"ok": True, "met": False}, ("FINDINGS", 1)),
    ("export_fab_package", {"ok": True, "errors": [], "drc": {
        "checked": True, "verdict": "pass", "parity_skipped": "no sheet"}}, ("INCOMPLETE", 3)),
    ("build_pcb", {"ok": True, "skipped_parts": ["U1"]}, ("INCOMPLETE", 3)),
    ("build_project", {"ok": True, "omitted": ["placement"],
                       "full_report": {"not_written": "read-only"}}, ("INCOMPLETE", 3)),
    ("export_pin_map", {"ok": True, "check": {
        "checked": False, "check_error": {"type": "KeyError"}}}, ("INCOMPLETE", 3)),
    ("delete_tracks", {"ok": True, "drc_after": {"error": "no report"}}, ("INCOMPLETE", 3)),
    ("delete_tracks", {"ok": True, "check_error": {"type": "KeyError"}}, ("INCOMPLETE", 3)),
    ("ipc_delete_via", {"ok": True, "drc_after": None, "drc_delta": {
        "checked": False, "skipped": True, "reason": "run_drc=False"}}, ("DONE", 0)),
    ("generate_impedance_coupons", {"ok": True, "all_within_tolerance": True, "drc": {
        "checked": False, "reason": "no report"}}, ("INCOMPLETE", 3)),
    ("generate_impedance_coupons", {"ok": True, "all_within_tolerance": True, "drc": {
        "checked": False, "reason": "run_drc=False"}}, ("CLEAN", 0)),
    ("copper_balance_report", {"ok": True, "flags": [], "cross_check": {
        "gerber": {"checked": True, "agrees": False}}}, ("INCOMPLETE", 3)),
    ("copper_balance_report", {"ok": True, "flags": [], "cross_check": {
        "gerber": {"checked": False, "reason": "gerber plot failed"}}}, ("INCOMPLETE", 3)),
    ("copper_balance_report", {"ok": True, "flags": [], "cross_check": {
        "gerber": {"checked": True, "agrees": True}}}, ("CLEAN", 0)),
    ("build_project", {"ok": True, "isolation_topology": {
        "checked": False, "ok": True, "reason": "no isolation domains"}}, ("DONE", 0)),
    ("check_voltage_mismatch_tool", {"violations": [], "parts_compared": 2, "rail_voltages": {
        "applied": {}, "unmatched": ["VBTA"]}}, ("INCOMPLETE", 3)),
    ("check_voltage_mismatch_tool", {"violations": [], "parts_compared": 2,
                                     "datasheet_problems": ["not a directory"]},
     ("INCOMPLETE", 3)),
    ("check_voltage_mismatch_tool", {"violations": [], "parts_compared": 2, "rail_voltages": {
        "applied": {"VBAT": 7.4}, "unmatched": []}}, ("CLEAN", 0)),
    ("delete_tracks", {"ok": True, "unknown_nets": ["VBTA"]}, ("INCOMPLETE", 3)),
    ("generate_rf_fence", {"ok": True, "drc_before": {"violations": []}, "drc_after": {
        "violations": [{"severity": "error"}]}}, ("FINDINGS", 1)),
    ("generate_rf_fence", {"ok": True, "drc_before": {"violations": [{"severity": "error"}]},
                           "drc_after": {"violations": [{"severity": "error"}]}}, ("DONE", 0)),
    ("generate_part", {"ok": True, "compliance": {"status": "error"}}, ("INCOMPLETE", 3)),
    ("openems_antenna_in_product", {"ok": True, "enclosure": {"verdict": "too_close"}},
     ("FINDINGS", 1)),
    ("check_strap_conflicts_tool", {"violations": [], "straps": []}, ("INCOMPLETE", 3)),
    ("report_bga_escape", {"ok": True, "counts": {"area_arrays": 0, "blocked_parts": 0}},
     ("INCOMPLETE", 3)),
    ("some_new_tool", {"ok": True, "budget": [{"over": True}]}, ("UNJUDGED", 3)),
])
def test_the_verdict(name, result, expected):
    word, _, code = verdict.judge(name, result)
    assert (word, code) == expected


@pytest.mark.parametrize(("near", "said"), [
    ({"vdsmax": "vds_max"}, "Closest: vds_max."),                     # triage_parts
    ({"vdsmax": "vds_max", "idmax": "id_max"}, "Closest: vds_max, id_max."),
    ({"timeout_sec": ["timeout_s", "timeout"]}, "Closest: timeout_s, timeout."),
])
def test_a_did_you_mean_hint_is_names(near, said):
    result = {"ok": False, "error": "constraints name unknown fields", "did_you_mean": near}
    word, why, code = verdict.judge("triage_parts", result)
    assert (word, code) == ("FAILED", 2)
    assert why.endswith(said)


def test_the_hint_of_triage_parts_itself():
    from silkrein.parts.footprints.triage_model import Constraint, PartRequirement
    from silkrein.parts.footprints.triage_vocabulary import unknown_constraint_error

    req = PartRequirement(part_class="opamp", constraints=[
        Constraint(field="supply_current", op="<=", value=100)])
    assert "Closest: quiescent_current." in verdict.judge(
        "triage_parts", unknown_constraint_error(req, False))[1]


@pytest.mark.parametrize("name", [
    "check_strap_conflicts_tool", "check_voltage_mismatch_tool", "check_power_cycles_tool",
    "check_floating_pins", "derive_boot_sequence_tool", "analyze_enable_tree"])
def test_a_check_that_recognised_nothing_is_not_clean(monkeypatch, name):
    """They find pins and rails by name. On a board that names none, ``verify`` calls each
    ``not_assessed``, and so does the tool on its own."""
    from silkrein.server.command.verdict import judge
    from silkrein.server.tools import analysis

    board = {"components": [{"ref": "R1", "value": "10k"}, {"ref": "R2", "value": "10k"}],
             "nets": [{"name": "A", "nodes": [{"ref": "R1", "pin": "1"},
                                              {"ref": "R2", "pin": "1"}]}]}
    monkeypatch.setattr(analysis, "describe_project", lambda _path: board)
    assert judge(name, getattr(analysis, name)("b.kicad_sch"))[2] == 3


def _i2c_board(*more):
    """Two sensors on a bus with good pull-ups, and one capacitor; no enable pin, no regulator."""
    def pin(ref, number, name="~", kind="passive"):
        return {"ref": ref, "pin": number, "pinfunction": name, "pintype": kind}

    def line(name, r, number):
        return {"name": name, "nodes": [pin(r, "2")] + [
            pin(u, number, name, "bidirectional") for u in ("U1", "U2")]}
    supply = [pin("R1", "1"), pin("R2", "1"), pin("C1", "1"), *(pin(u, "1", "VDD", "power_in")
                                               for u in ("U1", "U2"))]
    return {"components": [{"ref": r, "value": v} for r, v in (
                ("R1", "10k"), ("R2", "10k"), ("U1", "SENSOR"), ("U2", "SENSOR"),
                ("C1", "100nF"))],
            "nets": [{"name": "+3V3", "nodes": supply},
                     {"name": "GND", "nodes": [pin("C1", "2")]}, line("SDA", "R1", "2"),
                     line("SCL", "R2", "3"),
                     *({"name": n, "nodes": [pin(*x) for x in nodes]} for n, nodes in more)]}


def test_the_bundle_and_its_two_checks_agree_that_nothing_was_looked_at(monkeypatch):
    """#936: the I2C part of ``enhanced_erc_report`` is clean, and the two others saw nothing."""
    from silkrein.server.tools import analysis

    monkeypatch.setattr(analysis, "describe_project", lambda _path: _i2c_board())
    bundle = analysis.enhanced_erc_report("b.kicad_sch", i2c_bus_speed_hz=1e5,
                                          i2c_bus_capacitance_pf=50)
    enable = analysis.analyze_enable_tree("b.kicad_sch")
    cycles = analysis.check_power_cycles_tool("b.kicad_sch")
    assert bundle["enable_tree"]["control_pins"] == enable["control_pins"] == 0
    assert bundle["cycles"]["dependencies"] == cycles["dependencies"] == 0
    assert bundle["i2c_pullups"]["status"] == "no_findings"
    said = {n: verdict.judge(n, r) for n, r in (
        ("enhanced_erc_report", bundle), ("analyze_enable_tree", enable),
        ("check_power_cycles_tool", cycles))}
    assert {n: v[2] for n, v in said.items()} == dict.fromkeys(said, 3)
    assert "control pins: none" in said["enhanced_erc_report"][1]
    assert "dependencies: none" in said["enhanced_erc_report"][1]


def test_the_bundle_counts_what_it_looked_at(monkeypatch):
    """A pin that an output drives is one enable pin and one dependency, and D1 has its
    resistor: clean."""
    from silkrein.server.tools import analysis

    board = _i2c_board(("EN_U2", [("U1", "4", "IO4", "output"), ("U2", "4", "EN", "input")]),
                       ("LED_A", [("R3", "2"), ("D1", "2", "A")]),
                       ("GND", [("D1", "1", "K"), ("U1", "9", "GND", "power_in")]))
    board["nets"][0]["nodes"].append(
        {"ref": "R3", "pin": "1", "pinfunction": "~", "pintype": "passive"})
    board["components"] += [{"ref": "R3", "value": "330"},
                            {"ref": "D1", "value": "RED", "lib_id": "Device:LED"}]
    monkeypatch.setattr(analysis, "describe_project", lambda _path: board)
    bundle = analysis.enhanced_erc_report("b.kicad_sch", i2c_bus_speed_hz=1e5,
                                          i2c_bus_capacitance_pf=50,
                                          i2c_addresses={"U1": 0x40, "U2": 0x41})
    assert bundle["enable_tree"]["control_pins"] == 1
    assert bundle["cycles"]["dependencies"] == 1
    assert bundle["bus_lines"]["compared"] == 4 and bundle["part_wiring"]["checked"] == 1
    word, why, code = verdict.judge("enhanced_erc_report", bundle)
    assert (word, code) == ("CLEAN", 0)
    # #876: no USB-C and no crystal here is said, and is no gap; two unknown addresses are one
    assert "nothing to judge: usb_c_cc, crystal_load" in why
    bundle = analysis.enhanced_erc_report("b.kicad_sch", i2c_bus_speed_hz=1e5,
                                          i2c_bus_capacitance_pf=50)
    assert verdict.judge("enhanced_erc_report", bundle)[::2] == ("INCOMPLETE", 3)


@pytest.mark.parametrize(("pins", "deps", "expected"), [(0, 4, 3), (4, 0, 3), (4, 4, 0)])
def test_either_count_at_zero_is_not_clean(pins, deps, expected):
    result = {"i2c_pullups": {"compared": 2, "violations": []},
              "enable_tree": {"contention": [], "floating": [], "control_pins": pins},
              "cycles": {"critical": [], "dependencies": deps}}
    assert verdict.judge("enhanced_erc_report", result)[2] == expected
    result["enable_tree"]["contention"] = [{"net": "EN"}]
    assert verdict.judge("enhanced_erc_report", result)[2] == 1


def test_an_edit_whose_drc_could_not_start(monkeypatch, tmp_path):
    from silkrein.route.autorouter import tools
    from silkrein.server.command.verdict import judge

    def missing():
        raise FileNotFoundError("kicad-cli")

    monkeypatch.setattr(tools, "KiCadCli", missing)
    result = {"ok": True}
    tools._verify_delete(tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb", result)
    assert judge("delete_tracks", result)[::2] == ("INCOMPLETE", 3)


def test_an_edit_whose_drc_gave_no_report():
    """The keys ``delete_tracks`` and ``generate_antenna_keepout`` return without a report."""
    from silkrein.route.autorouter.route_verdict import simple_drc_delta
    from silkrein.server.command.verdict import judge

    result = {"ok": True, "drc_before": None, "drc_after": None,
              "drc_delta": simple_drc_delta(None, None)}
    assert judge("delete_tracks", result)[::2] == ("INCOMPLETE", 3)


@pytest.mark.parametrize(("insulation", "enforced", "required", "expected"), [
    ("reinforced", False, None, 3), ("functional", False, None, 0),
    ("reinforced", True, None, 3),      # a rule for one of the two distances only
    ("reinforced", True, 8.0, 0),       # further apart than the probe reaches
])
def test_an_isolation_pair_without_a_rule_is_not_clean(insulation, enforced, required, expected):
    from silkrein.fab.authoring.spacing_evidence import Measurement, PairEvidence, SpacingEvidence
    from silkrein.server.command.verdict import judge

    row = Measurement("creepage", required, None, None, "unmeasured", None)
    pair = PairEvidence("MAINS", "SELV", enforced=enforced, inputs={"insulation": insulation},
                        measurements=[row] if enforced else [])
    evidence = SpacingEvidence("b.kicad_pcb", "0", "10", 2.0, True, pairs=[pair])
    _word, why, code = judge("safety_spacing_report", {"declared": True, **evidence.as_dict()})
    assert code == expected
    assert ("MAINS to SELV" in why) is (expected == 3)


def test_a_summary_is_judged_by_the_complete_result(tmp_path):
    """``--max_rows`` leaves the ``placement`` block out of the result, not out of the verdict."""
    from silkrein.server.command.verdict import judge
    from silkrein.server.result_detail import summarize_build

    built = {"ok": True, "files": {"pro": str(tmp_path / "b.kicad_pro")},
             "placement": {"legal": False}}
    short = summarize_build(built, 5)
    assert "placement" not in short
    assert judge("build_project", short) == judge("build_project", built)
    assert judge("build_project", short)[2] == 1


@pytest.mark.parametrize("name", ["graphic_shorts", "track_shorts", "chain_shorts", "legacy_npth"])
def test_verify_names_a_short_check_that_did_not_run(name):
    from silkrein.server.command.verdict import judge

    result = {"erc_completeness": {"errors": 0}, "bring_up": PASSED, "legibility": PASSED,
              "drc": {"report": {"violations": []}, name: {"checked": True}}}
    assert judge("verify", result)[2] == 0
    result["drc"][name] = {"checked": False, "reason": "OSError: x"}
    word, why, code = judge("verify", result)
    assert (word, code) == ("INCOMPLETE", 3)
    assert name.replace("_", " ") in why


def test_a_placement_with_two_locked_parts_on_one_spot_is_a_finding(tmp_path):
    from silkrein.server.command.verdict import judge
    from silkrein.server.tools.placement import place_board

    parts = [{"ref": f"R{n}", "value": "10k", "symbol": "Device:R",
              "footprint": "Resistor_SMD:R_0603_1608Metric"} for n in (1, 2)]
    nets = [{"name": "A", "nodes": [["R1", "1"], ["R2", "2"]]},
            {"name": "B", "nodes": [["R1", "2"], ["R2", "1"]]}]
    (tmp_path / "b.constraints.json").write_text(json.dumps({"version": 1, "fixed": [
        {"ref": ref, "x_mm": x, "y_mm": 50, "lock": True}
        for ref, x in (("R1", 50), ("R2", 50.8))]}))
    placed = place_board({"parts": parts, "nets": nets}, str(tmp_path / "b.kicad_pcb"))
    assert placed["ok"] is True
    word, why, code = judge("place_board", placed)
    assert (word, code) == ("FINDINGS", 1), why


@pytest.mark.parametrize(("words", "expected"), [
    (["b", "--out_png", "drop.png"], "drop.png"),
    (["b", "--out_png"], True),
    (["b", "--out_png", "false"], False),
    (["b", "--out_png", "--refill"], True),
])
def test_a_flag_that_is_a_switch_or_a_text_takes_the_word_after_it(words, expected):
    schema = {"properties": {
        "pcb_path": {"type": "string"}, "refill": {"type": "boolean"},
        "out_png": {"anyOf": [{"type": "string"}, {"type": "boolean"}, {"type": "null"}]}},
        "required": ["pcb_path"]}
    got = arguments.parse(words, schema)
    assert (got["pcb_path"], got["out_png"]) == ("b", expected)


def _derating(voltage_v):
    parts = [{"ref": "C1", "value": "100nF", "symbol": "Device:C",
              "footprint": "Capacitor_SMD:C_0603_1608Metric"}]
    if voltage_v:
        parts[0]["ratings"] = {"voltage_v": voltage_v}
    nets = [{"name": "+3V3", "nodes": [["C1", "1"]]}, {"name": "GND", "nodes": [["C1", "2"]]}]
    from silkrein.server.tools.analysis import check_derating_tool
    return check_derating_tool({"parts": parts, "nets": nets})


def test_derating_is_judged_by_its_severities_not_by_its_rows():
    """``findings`` has a row for every part it assessed, the good ones too."""
    from silkrein.server.command.verdict import judge

    assert judge("check_derating_tool", _derating(None))[2] == 3
    assert judge("check_derating_tool", _derating(2))[2] == 1
    inside = _derating(50)
    assert [f["severity"] for f in inside["findings"]] == ["ok"]
    assert judge("check_derating_tool", inside)[2] != 1
    whole = {**inside, "unassessed": [], "unassessed_count": 0}
    assert judge("check_derating_tool", whole)[2] == 0


def test_a_tool_that_finds_faults_never_ends_as_done():
    """An unreadable result gives exit code 0 only for a tool listed as judging nothing."""
    from silkrein.server.command.verdict import JUDGES_NOTHING

    finds = re.compile(r"^(check|verify|validate|audit|grade|analyze|enhanced_erc|dft|triage"
                       r"|inspect|report_(bga|req)|explain|diagnose|safety|copper_balance"
                       r"|openems_(antenna_(gate|self|setup)|check|chip))")
    listed = {n for n in registered() if JUDGES_NOTHING.match(n)}
    assert {n for n in listed if finds.match(n)} == {
        "analyze_reflection_tool", "inspect_checkpoint"}      # numbers; a saved file


def test_a_parity_difference_is_a_finding_of_verify():
    """An exchanged pad shows only in KiCad's comparison with the schematic (#847)."""
    fine = {"status": "no_findings"}
    result = {"erc_completeness": {"errors": 0}, "bring_up": fine, "legibility": fine, "drc": {
        "report": {"counts": {"violations": {"total": 0}, "unconnected_items": {"total": 0},
                              "schematic_parity": {"total": 2}}}}}
    word, why, code = verdict.judge("verify", result)
    assert (word, code) == ("FINDINGS", 1)
    assert "2 differences from the schematic" in why


@pytest.mark.parametrize("name", [
    "autoroute", "cooperative_route", "route_with_intent", "route_through_waypoints"])
@pytest.mark.parametrize(("grade", "expected"), [
    ({}, 3),                                                          # verify=False
    ({"drc_unrun": "KiCad gave no report"}, 3),
    ({"drc_errors_by_type": {}, "unconnected_after": 18}, 1),
    ({"drc_errors_by_type": {"clearance": 1}, "unconnected_after": 0}, 1),
    ({"drc_errors_by_type": {}, "unconnected_after": 0}, 0),
])
def test_a_router_is_judged_by_its_grade(name, grade, expected):
    """The routers that leave the DRC reports out carry ``drc_clean`` only."""
    from silkrein.route.autorouter.route_verdict import stamp_clean_verdict
    word, why, code = verdict.judge(name, stamp_clean_verdict({"ok": True, **grade}))
    assert code == expected, (word, why)


def test_a_router_nobody_graded_is_not_clean():
    """``route_diff_pairs --no-verify`` returns no field about DRC at all."""
    assert verdict.judge("route_diff_pairs", {"ok": True, "pcb_out": "b"})[2] == 3


def test_a_board_that_drc_likes_and_the_isolation_check_refused_is_a_finding():
    after = {"counts": {}, "violations": []}
    got = verdict.judge("autoroute", {"ok": True, "drc_after": after, "drc_clean": False,
                                      "not_clean_reasons": ["isolation gap 2 mm"]})
    assert got[2] == 1
    assert "isolation gap 2 mm" in got[1]


def test_no_difference_is_claimed_where_nothing_was_compared():
    after = {"schematic_parity": [], "violations": [], "unconnected_items": []}
    assert "not compared with the schematic" in verdict.judge("autoroute", {"drc_after": after})[1]
    _, why, code = verdict.judge("verify", {
        "erc_completeness": {"errors": 0}, "bring_up": PASSED, "legibility": PASSED,
        "drc": {"report": after, "parity_skipped": "a KiCad 5 schematic"}})
    assert (code, "a KiCad 5 schematic" in why, "0 differences" in why) == (3, True, False)


@needs_kicad
def test_the_fab_package_of_an_unfinished_board_is_a_finding(tmp_path):
    project = tmp_path / "p"
    shutil.copytree(PLANTED / "buck_5v_2a/project", project)
    board = project / "buck_5v.kicad_pcb"
    text = board.read_text()
    start = text.index("\t(segment")
    board.write_text(text[:start] + text[text.index("\n\t)\n", start) + 4:])
    out = silkrein("export_fab_package", project / "buck_5v.kicad_pro", tmp_path / "fab")
    assert out.returncode == 1, out.stdout + out.stderr


PASSED = {"status": "no_findings"}


@pytest.mark.parametrize(("bring_up", "legibility", "expected", "named"), [
    ({"checks": {"straps": PASSED}, "not_assessed": ["support_pins"]}, PASSED, 0, "support_pins"),
    ({"status": "not_assessed", "checks": {"straps": {"status": "not_assessed"}},
      "not_assessed": ["straps"]}, PASSED, 0, "nothing to judge: straps"),
    ({"status": "failed", "error": "no netlist"}, PASSED, 3, "bring_up (no netlist)"),
    ({"checks": {"straps": {"status": "failed", "error": "KeyError"}}},
     PASSED, 3, "straps (KeyError)"),
    ({"checks": {"voltage": {"status": "partly_assessed", "reason": "1 net"}}},
     PASSED, 3, "voltage (1 net)"),
    ({}, {"status": "partly_assessed", "not_scored": {"b.kicad_sch": "too big"}},
     3, "b.kicad_sch (too big)"),
])
def test_verify_is_not_clean_when_something_was_left_out(bring_up, legibility, expected, named):
    counts = {k: {"total": 0} for k in ("violations", "unconnected_items", "schematic_parity")}
    _, why, code = verdict.judge("verify", {
        "erc_completeness": {"errors": 0}, "drc": {"report": {"counts": counts}},
        "bring_up": {"status": "partly_assessed", **bring_up}, "legibility": legibility})
    assert (code, named in why) == (expected, True), why


def test_the_short_result_fits_and_names_what_it_cut():
    big = {"violations": [{"net": f"N{i}", "text": "x" * 500} for i in range(300)],
           "stdout": "noise", "none": None}
    out = verdict.short("check_x", big, lambda v: len(json.dumps(v)))
    assert len(json.dumps(out)) <= 4000
    assert "stdout" not in out
    assert out["violations"][-1].startswith("... ")


# --- what lands on stdout

def _tool(monkeypatch, body):
    class Tool:
        def __init__(self):
            self.parameters = {"properties": {"n": {"type": "integer"}}, "required": []}

        async def run(self, args):
            return body(**args)

    monkeypatch.setattr(entry, "_registered", lambda name: Tool())


def test_json_get_and_the_full_file(monkeypatch, capfd):
    def body(n=60):
        os.write(1, b"engine chatter\n")
        print("more chatter")
        rows = [{"i": i, "text": "y" * 100} for i in range(n)]
        return {"ok": True, "violations": [], "rows": rows}

    _tool(monkeypatch, body)
    assert entry.run(["check_x", "--json"]) == 0
    out, err = capfd.readouterr()
    assert len(json.loads(out)["rows"]) == 60
    assert "engine chatter" in err
    assert "more chatter" in err
    assert entry.run(["check_x", "--get", "rows.3.i"]) == 0
    assert capfd.readouterr().out == "3\n"
    assert entry.run(["check_x", "--get", "nope"]) == 2
    assert "there is ok, violations, rows" in capfd.readouterr().err
    assert entry.run(["check_x"]) == 0
    lines = capfd.readouterr().out.splitlines()
    assert lines[0] == "CLEAN: nothing wrong reported"
    path = Path(lines[-1].removeprefix("full result: "))
    assert len(json.loads(path.read_text())["rows"]) == 60
    path.unlink()


def test_a_crash_is_not_the_exit_code_of_a_finding(monkeypatch, capfd):
    """Python leaves with 1 on an uncaught exception, and 1 says that a check found something."""
    _tool(monkeypatch, lambda: {"ok": True})
    monkeypatch.setattr(verdict, "judge", lambda *_: 1 / 0)
    assert entry.run(["probe"]) == 2
    assert "FAILED: ZeroDivisionError" in capfd.readouterr().err


def test_an_argument_pydantic_refuses_reads_as_one_line(capfd):
    assert entry.run(["generate_footprint_soic", "--pins", "8", "--body_w_mm", "null"]) == 2
    out, err = capfd.readouterr()
    assert "Traceback" not in out + err


def test_search_puts_the_name_first():
    found = catalogue.search(["impedance"], catalogue.load())
    assert found[0].name.startswith("analyze_impedance")
    assert catalogue.search(["zzzz"], catalogue.load()) == []


# --- #1012: ``warnings`` is a list of texts in most results, and a count in some
@pytest.mark.parametrize("name", ["check_placement", "check_placement_plan", "plan_placement"])
@pytest.mark.parametrize("warnings", [0, 1, 7])
def test_a_warning_count_is_judged_1012(name, warnings):
    result = {"ok": True, "legal": True, "errors": 0, "warnings": warnings, "counts": {}}
    word, why, code = verdict.judge(name, result)
    assert (word, code) == ("CLEAN", 0)
    assert (f"{warnings} warnings" in why) == bool(warnings)


def test_a_skipped_check_is_still_read_from_a_list_of_warnings_1012():
    result = {"ok": True, "deleted": 1, "warnings": ["verify skipped: no kicad-cli"]}
    word, why, code = verdict.judge("delete_tracks", result)
    assert (word, code) == ("INCOMPLETE", 3) and "verify skipped" in why


@needs_kicad
def test_check_placement_prints_its_result_with_a_warning_1012(tmp_path):
    """From the shell: a capacitor far from its pin is a warning, and the result survives it."""
    part = {"symbol": "Device:C", "footprint": "Capacitor_SMD:C_0603_1608Metric"}
    spec = {
        "parts": [
            {"ref": "U1", "value": "LMC555", "symbol": "Timer:LMC555xM",
             "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "pcb_at_mm": [10, 10]},
            {"ref": "C1", "value": "100nF", **part, "decouples": "U1.8", "pcb_at_mm": [30, 10]}],
        "nets": [{"name": "+5V", "nodes": [["U1", "8"], ["C1", "1"]]},
                 {"name": "GND", "nodes": [["U1", "1"], ["C1", "2"]]}],
        "board": {"size_mm": [40, 20]}}
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec))
    built = silkrein("build_project", f"@{path}", tmp_path / "out", "--project_name", "t",
                     "--place_board", "false", "--schematic", "false", cwd=tmp_path)
    board = tmp_path / "out/t.kicad_pcb"
    assert board.is_file(), built.stderr
    run = silkrein("check_placement", board, "--spec", f"@{path}", "--json", cwd=tmp_path)
    assert "TypeError" not in run.stderr
    assert json.loads(run.stdout)["warnings"] == 1, run.stderr
    said = silkrein("check_placement", board, "--spec", f"@{path}", cwd=tmp_path)
    assert said.returncode == run.returncode != 2
    assert "1 warnings" in said.stdout, said.stdout + said.stderr
