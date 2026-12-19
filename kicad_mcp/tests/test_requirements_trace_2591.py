"""SR-2591 — requirements traceability: one JSON trace (requirement -> check ->
evidence), validated against a published schema, with coverage reported both
ways and CSV / HTML / ReqIF exports.

What these tests pin, in the issue's own terms:

* the verdict is READ from the tool result the caller passes — it cannot be
  asserted, and a non-boolean with no criterion is not a pass;
* evidence is files with the manifest's SHA-256 rows, and a file that changed
  on disk makes the evidence stale (including a file a fab manifest lists);
* the report names requirements with no verification and checks tied to no
  requirement, and only SUGGESTS a check for the former;
* ReqIF output round-trips through a parser (and validates against the OMG
  XSD when ``xmlschema`` and ``REQIF_XSD`` are available).
"""
from __future__ import annotations

import asyncio
import copy
import csv
import io
import json
import os
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from kicad_mcp import manufacturing
from kicad_mcp import traceability as tr
from kicad_mcp.traceability import model, reqif, suggest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
SOLAR = REPO / "solar_charger"
EXAMPLE = HERE.parent / "examples" / "requirements_trace_2591"

REQS = [
    {"id": "R-1", "text": "ERC shall be clean.", "verification_method": "analysis",
     "kind": "erc"},
    {"id": "R-2", "text": "USB D+/D- shall be a 90 ohm differential pair.",
     "verification_method": "analysis"},
    {"id": "R-3", "text": "The fab package shall be exported.",
     "verification_method": "inspection", "kind": "fab_output",
     "rationale": "release", "source": "checklist §2"},
]
VERSION = {"package": "kicad_mcp", "version": "0.1.0", "git_sha": "a" * 40,
           "dirty": False, "kicad_cli": "10.0.0"}


def _trace(tmp_path: Path, reqs=REQS) -> tuple[dict, Path]:
    trace = tr.new_trace("unit")
    tr.upsert_requirements(trace, copy.deepcopy(reqs))
    return trace, tmp_path / "unit.trace.json"


def _rec(trace, path, **kw) -> dict:
    kw.setdefault("tool", "verify")
    kw.setdefault("tool_version", VERSION)
    return tr.record_check(trace, path, **kw)


# --- the schema --------------------------------------------------------------

def test_schema_is_a_versioned_file_in_the_package():
    assert tr.SCHEMA_PATH.name == f"requirements_trace-{tr.SCHEMA_VERSION}.schema.json"
    assert tr.SCHEMA_PATH.is_file()
    # SR-3092: the traceability code, and its schema, live in silkroute-analysis.
    import silkroute.analysis.traceability as moved
    assert tr.SCHEMA_PATH.is_relative_to(Path(moved.__file__).parent)
    import jsonschema
    schema = json.loads(tr.SCHEMA_PATH.read_text())
    jsonschema.validators.validator_for(schema).check_schema(schema)
    assert schema["properties"]["schema"]["const"] == tr.SCHEMA_NAME
    assert schema["$defs"]["requirement"]["properties"]["verification_method"]["enum"] == [
        "test", "analysis", "inspection", "demonstration"]
    # The artifact row is the manifest.json row, key for key.
    row = manufacturing.FabArtifact("a", 1, "0" * 64, "file").to_dict()
    assert set(schema["$defs"]["artifact"]["required"]) == set(row)


def test_schema_ships_in_the_wheel():
    text = (REPO / "packages" / "silkroute-analysis" / "pyproject.toml").read_text()
    assert '"traceability/schema/*.json"' in text


def test_save_and_load_both_validate(tmp_path):
    trace, path = _trace(tmp_path)
    tr.save(trace, path)
    assert tr.load(path) == trace
    bad = copy.deepcopy(trace)
    bad["requirements"][0]["verification_method"] = "vibes"
    with pytest.raises(tr.TraceError, match="verification_method"):
        tr.save(bad, tmp_path / "bad.json")
    assert not (tmp_path / "bad.json").exists()
    path.write_text(json.dumps(bad))
    with pytest.raises(tr.TraceError, match="requirements/0/verification_method"):
        tr.load(path)
    path.write_text("{not json")
    with pytest.raises(tr.TraceError, match="not JSON"):
        tr.load(path)


@pytest.mark.parametrize("mutate, message", [
    (lambda t: t["requirements"].append(copy.deepcopy(t["requirements"][0])), "appears twice"),
    (lambda t: t["requirements"][0].update(parent="R-404"), "does not exist"),
    (lambda t: (t["requirements"][0].update(parent="R-2"),
                t["requirements"][1].update(parent="R-1")), "its own ancestor"),
    (lambda t: t["requirements"][0].update(text="ERC shall be mostly clean."),
     "text_sha256 does not match"),
    (lambda t: t.update(extra=1), "Additional properties"),
])
def test_cross_references_a_schema_cannot_express(tmp_path, mutate, message):
    trace, _ = _trace(tmp_path)
    mutate(trace)
    with pytest.raises(tr.TraceError, match=message):
        tr.validate(trace)


# --- requirements: stable ids ------------------------------------------------

def test_upsert_is_by_id_and_never_deletes(tmp_path):
    trace, _ = _trace(tmp_path)
    assert [r["revision"] for r in trace["requirements"]] == [1, 1, 1]
    delta = tr.upsert_requirements(trace, [
        dict(REQS[0]),                                              # same
        {**REQS[1], "text": "USB D+/D- shall be 90 ohm ±10 %."},    # text -> revision
        {**REQS[2], "rationale": "release gate"},                   # rationale only
        {"id": "R-4", "text": "new", "verification_method": "test", "parent": "R-1"},
    ])
    assert delta == {"added": ["R-4"], "changed": ["R-3"], "revised": ["R-2"],
                     "unchanged": ["R-1"], "retired": [], "reactivated": []}
    by_id = {r["id"]: r for r in trace["requirements"]}
    assert (by_id["R-2"]["revision"], by_id["R-3"]["revision"]) == (2, 1)
    # A call that omits a requirement leaves it alone.
    assert tr.upsert_requirements(trace, [dict(REQS[0])])["unchanged"] == ["R-1"]
    assert len(trace["requirements"]) == 4
    assert tr.upsert_requirements(trace, retire=["R-4"])["retired"] == ["R-4"]
    assert by_id["R-4"]["status"] == "retired" and len(trace["requirements"]) == 4
    again = tr.upsert_requirements(trace, [
        {"id": "R-4", "text": "new", "verification_method": "test", "parent": "R-1"}])
    assert again["reactivated"] == ["R-4"] and by_id["R-4"]["revision"] == 1
    tr.validate(trace)


@pytest.mark.parametrize("req, message", [
    ({"id": "R-9", "text": "x"}, "needs 'verification_method'"),
    ({"id": "R-9", "text": "x", "verification_method": "hope"}, "is not one of"),
    ({"id": "R-9", "text": "x", "verification_method": "test", "verified": True},
     "unknown key"),
    ({"text": "x", "verification_method": "test"}, "needs 'id'"),
])
def test_requirement_intake_is_strict(tmp_path, req, message):
    trace, _ = _trace(tmp_path)
    with pytest.raises(tr.TraceError, match=message):
        tr.upsert_requirements(trace, [req])


def test_bad_id_is_refused_by_the_schema(tmp_path):
    trace, path = _trace(tmp_path)
    tr.upsert_requirements(trace, [{"id": "9 lives", "text": "x",
                                    "verification_method": "test"}])
    with pytest.raises(tr.TraceError, match="requirements/3/id"):
        tr.save(trace, path)


# --- recording: the verdict is read, never asserted --------------------------

def test_verdict_is_read_from_the_result(tmp_path):
    trace, path = _trace(tmp_path)
    result = {"erc": {"error_count": 0, "violations": [1, 2, 3]}, "clean": True}
    check = _rec(trace, path, result=result, verdict_field="clean",
                 requirement_ids=["R-1"], parameters={"project_path": "p.kicad_pro"},
                 key_fields=["erc.error_count", "erc.violations.len()", "erc.violations.1"])
    ev = check["evidence"]
    assert check["id"] == "CHK-0001" and check["requirement_revisions"] == {"R-1": 1}
    assert ev["verdict"] == {"field": "clean", "value": True, "outcome": "pass"}
    assert ev["key_numbers"] == {"erc.error_count": 0, "erc.violations.len()": 3,
                                 "erc.violations.1": 2}
    assert ev["result_sha256"] == model.sha256_json(result)
    assert ev["tool_version"] == VERSION
    tr.save(trace, path)                       # the record is schema-valid


@pytest.mark.parametrize("result", ["pass", "PASS — all good", True, None, ["pass"]])
def test_a_bare_pass_is_not_a_result(tmp_path, result):
    trace, path = _trace(tmp_path)
    with pytest.raises(tr.TraceError, match="never asserted"):
        _rec(trace, path, result=result, verdict_field="ok", requirement_ids=["R-1"])
    assert trace["checks"] == []


def test_a_field_that_is_not_in_the_result_is_an_error(tmp_path):
    trace, path = _trace(tmp_path)
    with pytest.raises(tr.TraceError, match=r"has no key 'ok' \(keys: \['erc'\]\)"):
        _rec(trace, path, result={"erc": {"n": 0}}, verdict_field="ok")
    with pytest.raises(tr.TraceError, match="not a scalar"):
        _rec(trace, path, result={"erc": {"n": 0}}, verdict_field="erc")
    with pytest.raises(tr.TraceError, match="not an index"):
        _rec(trace, path, result={"v": [1]}, verdict_field="v.4")
    assert trace["checks"] == [] and not model.evidence_dir(path).exists()


def test_a_non_boolean_without_a_criterion_is_inconclusive(tmp_path):
    """A status STRING in the result is still not a pass until the caller
    states what it must equal — and then the criterion is stored."""
    trace, path = _trace(tmp_path)
    result = {"verdict": "pass", "error_count": 0}
    a = _rec(trace, path, result=result, verdict_field="verdict", requirement_ids=["R-1"])
    assert a["evidence"]["verdict"]["outcome"] == "inconclusive"
    b = _rec(trace, path, result=result, verdict_field="error_count",
             requirement_ids=["R-2"])
    assert b["evidence"]["verdict"]["outcome"] == "inconclusive"
    c = _rec(trace, path, result=result, verdict_field="verdict", requirement_ids=["R-3"],
             pass_when={"op": "eq", "value": "pass"})
    assert c["evidence"]["verdict"] == {"field": "verdict", "value": "pass",
                                        "pass_when": {"op": "eq", "value": "pass"},
                                        "outcome": "pass"}
    status = {r["id"]: r["status"] for r in tr.evaluate(trace, path)["requirements"]}
    assert status == {"R-1": "inconclusive", "R-2": "inconclusive", "R-3": "verified"}


@pytest.mark.parametrize("value, pass_when, outcome", [
    (0, {"op": "eq", "value": 0}, "pass"),
    (3, {"op": "eq", "value": 0}, "fail"),
    (False, {"op": "eq", "value": 0}, "fail"),      # False is not the number 0
    (3, {"op": "ne", "value": 0}, "pass"),
    (4.9, {"op": "lt", "value": 5}, "pass"),
    (5, {"op": "lt", "value": 5}, "fail"),
    (5, {"op": "le", "value": 5}, "pass"),
    (12.5, {"op": "ge", "value": 10}, "pass"),
    (2, {"op": "gt", "value": 10}, "fail"),
    (None, {"op": "le", "value": 5}, "inconclusive"),   # a missing number
    ("5", {"op": "le", "value": 5}, "inconclusive"),
    ("ok", {"op": "in", "value": ["ok", "waived"]}, "pass"),
    ("no", {"op": "in", "value": ["ok", "waived"]}, "fail"),
    (1, {"op": "truthy"}, "pass"),
    (0, {"op": "falsy"}, "pass"),
])
def test_pass_when(value, pass_when, outcome):
    assert model.decide(value, pass_when) == outcome
    assert model.decide(True, None) == "pass" and model.decide(False, None) == "fail"


@pytest.mark.parametrize("pass_when", [{"op": "approx", "value": 1}, {"op": "eq"},
                                       {"op": "in", "value": 3}, "eq 0"])
def test_pass_when_is_validated(pass_when):
    with pytest.raises(tr.TraceError):
        model.decide(1, pass_when)


def test_evidence_files_use_the_manifest_hash(tmp_path):
    trace, path = _trace(tmp_path)
    report = tmp_path / "out" / "erc.json"
    report.parent.mkdir()
    report.write_text('{"violations": []}')
    outside = tmp_path.parent / f"{tmp_path.name}_outside.txt"
    outside.write_text("elsewhere")
    check = _rec(trace, path, result={"ok": True}, verdict_field="ok",
                 requirement_ids=["R-1"], artifacts=[report, outside])
    arts = check["evidence"]["artifacts"]
    assert [a["category"] for a in arts] == ["tool_result", "file", "file"]
    saved = tmp_path / arts[0]["path"]
    assert arts[0]["path"] == "unit.evidence/CHK-0001_verify.json"
    assert json.loads(saved.read_text()) == {"ok": True}
    assert arts[1] == {"path": "out/erc.json", "size_bytes": report.stat().st_size,
                       "sha256": manufacturing._sha256(report), "category": "file"}
    assert Path(arts[2]["path"]).is_absolute()          # not under the trace's dir
    outside.unlink()
    with pytest.raises(FileNotFoundError):
        _rec(trace, path, result={"ok": True}, verdict_field="ok",
             artifacts=[tmp_path / "nope.pdf"])
    assert len(trace["checks"]) == 1
    assert sorted(p.name for p in model.evidence_dir(path).iterdir()) == [
        "CHK-0001_verify.json"]


def test_unknown_or_retired_requirement_is_refused(tmp_path):
    trace, path = _trace(tmp_path)
    with pytest.raises(tr.TraceError, match="no requirement 'R-404'"):
        _rec(trace, path, result={"ok": True}, verdict_field="ok", requirement_ids=["R-404"])
    tr.upsert_requirements(trace, retire=["R-1"])
    with pytest.raises(tr.TraceError, match="is retired"):
        _rec(trace, path, result={"ok": True}, verdict_field="ok", requirement_ids=["R-1"])


# --- the report: coverage both ways, failed, stale ---------------------------

def _fab_package(root: Path) -> Path:
    """A two-file package with an export_fab_package-shaped manifest.json."""
    (root / "gerbers").mkdir(parents=True)
    rows = []
    for name, body in (("gerbers/top.gtl", "G04 top*\n"), ("drill.drl", "M48\n")):
        f = root / name
        f.write_text(body)
        rows.append(manufacturing.FabArtifact(
            name, f.stat().st_size, manufacturing._sha256(f),
            "gerbers" if "/" in name else "drill").to_dict())
    manifest = root / "manifest.json"
    manifest.write_text(json.dumps({"project_name": "p", "files": rows}))
    return manifest


def test_report_names_uncovered_and_orphan_and_failed(tmp_path):
    trace, path = _trace(tmp_path)
    _rec(trace, path, result={"errors": 2}, verdict_field="errors",
         pass_when={"op": "eq", "value": 0}, requirement_ids=["R-1"])
    _rec(trace, path, tool="board_summary", result={"layers": 4}, verdict_field="layers",
         pass_when={"op": "eq", "value": 4})
    rep = tr.evaluate(trace, path, registered_tools={"verify", "analyze_impedance_tool",
                                                     "export_fab_package"})
    assert rep["ok"] is False
    assert rep["summary"] == {"requirements": 3, "failed": 1, "stale": 0,
                              "inconclusive": 0, "unverified": 2, "verified": 0,
                              "retired": 0, "checks": 2, "current_checks": 2,
                              "orphan_checks": 1, "design_changed": 0}
    assert [u["id"] for u in rep["uncovered"]] == ["R-2", "R-3"]
    # R-2 declares no kind: the suggestion is a keyword guess, and says so.
    assert rep["uncovered"][0]["suggested_checks"] == {
        "kind": "impedance", "basis": "keyword",
        "tools": [{"tool": "analyze_impedance_tool",
                   "shows": suggest.KIND_CHECKS["impedance"][0][1]}]}
    assert rep["uncovered"][1]["suggested_checks"]["basis"] == "declared"
    assert [t["tool"] for t in rep["uncovered"][1]["suggested_checks"]["tools"]] == [
        "export_fab_package"]                  # diff_gerbers_vs_pcb not registered here
    assert [(f["check"], f["requirement_ids"]) for f in rep["failed"]] == [
        ("CHK-0001", ["R-1"])]
    assert [(o["check"], o["tool"]) for o in rep["orphan_checks"]] == [
        ("CHK-0002", "board_summary")]
    assert rep["unknown_tools"] == ["board_summary"]
    # A suggestion never changes a status.
    assert {r["id"]: r["status"] for r in rep["requirements"]} == {
        "R-1": "failed", "R-2": "unverified", "R-3": "unverified"}


def test_modified_and_missing_evidence_is_stale(tmp_path):
    trace, path = _trace(tmp_path)
    manifest = _fab_package(tmp_path / "fab")
    pdf = tmp_path / "board.pdf"
    pdf.write_text("%PDF")
    _rec(trace, path, result={"ok": True}, verdict_field="ok", requirement_ids=["R-1"],
         artifacts=[pdf])
    check = _rec(trace, path, tool="export_fab_package", result={"ok": True},
                 verdict_field="ok", requirement_ids=["R-3"], artifacts=[manifest])
    art = check["evidence"]["artifacts"][1]
    assert (art["category"], art["manifest_files"]) == ("fab_manifest", 2)
    tr.save(trace, path)
    fresh = tr.evaluate(tr.load(path), path)
    assert fresh["stale"] == [] and fresh["summary"]["verified"] == 2

    # A file the MANIFEST lists changes; the manifest itself is untouched.
    (tmp_path / "fab/gerbers/top.gtl").write_text("G04 top, edited*\n")
    (tmp_path / "fab/drill.drl").unlink()
    pdf.write_text("%PDF edited")
    rep = tr.evaluate(tr.load(path), path)
    assert rep["summary"]["stale"] == 2 and rep["summary"]["verified"] == 0
    by_check = {s["check"]: s["problems"] for s in rep["stale"]}
    assert [(p["reason"], p["artifact"]) for p in by_check["CHK-0001"]] == [
        ("modified", "board.pdf")]
    assert [(p["reason"], p["artifact"], p["listed_in"]) for p in by_check["CHK-0002"]] == [
        ("modified", "fab/gerbers/top.gtl", "fab/manifest.json"),
        ("missing", "fab/drill.drl", "fab/manifest.json")]
    assert by_check["CHK-0001"][0]["expected_sha256"] != by_check["CHK-0001"][0]["actual_sha256"]

    # The saved tool result is evidence too.
    saved = tmp_path / check["evidence"]["artifacts"][0]["path"]
    saved.write_text('{"ok": true, "note": "trust me"}')
    rep = tr.evaluate(tr.load(path), path)
    assert ("modified", "unit.evidence/CHK-0002_export_fab_package.json") in [
        (p["reason"], p["artifact"]) for s in rep["stale"] for p in s["problems"]]


def test_revising_a_requirement_stales_its_evidence(tmp_path):
    trace, path = _trace(tmp_path)
    _rec(trace, path, result={"ok": True}, verdict_field="ok", requirement_ids=["R-1", "R-2"])
    assert tr.evaluate(trace, path)["summary"]["verified"] == 2
    tr.upsert_requirements(trace, [{**REQS[1], "text": "USB shall be 85 ohm."}])
    rep = tr.evaluate(trace, path)
    assert {r["id"]: r["status"] for r in rep["requirements"]}["R-2"] == "stale"
    assert rep["stale"][0]["problems"] == [
        {"reason": "requirement_changed", "requirement": "R-2",
         "recorded_revision": 1, "current_revision": 2}]
    # Re-running the same check against the new revision clears it — for R-2 only
    # via the new record; R-1 keeps its original, still-fresh one.
    _rec(trace, path, result={"ok": True}, verdict_field="ok", requirement_ids=["R-2"])
    rep = tr.evaluate(trace, path)
    assert rep["stale"] == [] and rep["summary"]["verified"] == 2
    assert rep["check_states"]["CHK-0001"]["current"] is True
    assert {r["id"]: r["checks"] for r in rep["requirements"]} == {
        "R-1": ["CHK-0001"], "R-2": ["CHK-0002"], "R-3": []}


def test_a_rerun_supersedes_but_a_different_run_does_not(tmp_path):
    trace, path = _trace(tmp_path)
    crit = {"op": "eq", "value": 0}
    _rec(trace, path, result={"n": 4}, verdict_field="n", pass_when=crit,
         requirement_ids=["R-1"], parameters={"p": 1})
    _rec(trace, path, result={"n": 0}, verdict_field="n", pass_when=crit,
         requirement_ids=["R-1"], parameters={"p": 1})
    rep = tr.evaluate(trace, path)
    assert rep["failed"] == [] and rep["requirements"][0]["status"] == "verified"
    assert rep["check_states"]["CHK-0001"] == {
        "state": "failed", "outcome": "fail", "problems": [], "retained": True,
        "current": False, "superseded_by": ["CHK-0002"]}
    assert len(trace["checks"]) == 2            # history is kept
    # Same tool, other parameters: both count, and the worst one wins.
    _rec(trace, path, result={"n": 1}, verdict_field="n", pass_when=crit,
         requirement_ids=["R-1"], parameters={"p": 2})
    rep = tr.evaluate(trace, path)
    assert rep["requirements"][0]["status"] == "failed"
    assert rep["requirements"][0]["checks"] == ["CHK-0002", "CHK-0003"]


def test_parent_takes_the_worst_of_its_children(tmp_path):
    reqs = [{"id": "P", "text": "parent", "verification_method": "analysis"},
            {"id": "P.1", "text": "a", "verification_method": "test", "parent": "P"},
            {"id": "P.2", "text": "b", "verification_method": "test", "parent": "P"}]
    trace, path = _trace(tmp_path, reqs)
    _rec(trace, path, result={"ok": True}, verdict_field="ok", requirement_ids=["P.1"])
    rep = tr.evaluate(trace, path)
    parent = rep["requirements"][0]
    assert (parent["status"], parent["basis"], parent["children"]) == (
        "unverified", "children", ["P.1", "P.2"])
    assert [u["id"] for u in rep["uncovered"]] == ["P.2"]     # the leaf, not the parent
    _rec(trace, path, result={"ok": True}, verdict_field="ok", requirement_ids=["P.2"])
    rep = tr.evaluate(trace, path)
    assert rep["ok"] is True and rep["requirements"][0]["status"] == "verified"


def test_an_empty_trace_is_not_ok(tmp_path):
    trace = tr.new_trace("empty")
    assert tr.evaluate(trace, tmp_path / "e.trace.json")["ok"] is False


# --- the kind table: suggestions only ----------------------------------------

def test_kind_table_names_the_checks_the_issue_asked_for():
    def first(kind):
        return suggest.KIND_CHECKS[kind][0][0]
    assert first("impedance") == "analyze_impedance_tool"
    assert first("isolation") == "safety_spacing_report"
    assert first("tolerance") == "spice_worst_case"
    assert first("esd") == "check_connector_protection"


def test_every_kind_has_a_tool_this_server_registers():
    """The table may not name a tool that does not exist."""
    import kicad_mcp.server as server
    registered = {t.name for t in server.mcp._tool_manager.list_tools()}
    unknown = {tool for row in suggest.KIND_CHECKS.values() for tool, _ in row} - registered
    assert unknown == set()
    for kind in suggest.KIND_CHECKS:
        hint = suggest.suggest_checks({"kind": kind, "text": ""}, registered)
        assert hint and hint["tools"], kind
        assert all(t["tool"] in registered for t in hint["tools"])


@pytest.mark.parametrize("text, kind", [
    ("Creepage across the barrier shall be 8 mm.", "isolation"),
    ("USB shall be 90 Ω differential.", "impedance"),
    ("The connector shall survive 8 kV ESD.", "esd"),
    ("Output shall stay in range over component tolerance.", "tolerance"),
    ("The enclosure shall be blue.", "mechanical"),
    ("The product shall delight.", None),
])
def test_keyword_kind(text, kind):
    assert suggest.infer_kind(text) == kind


# --- the synthesize_design intake -------------------------------------------

INTAKE = {
    "bode_mask": {"kind": "lowpass", "cutoff_hz": 1000.0, "stopband_hz": 10000.0,
                  "stopband_atten_db": 40.0, "ripple_db": 1.0},
    "gain_db": 6.0, "snr_db": 70.0,
    "constraints": {"supplies_v": [5.0], "power_budget_w": 0.05,
                    "cost_sensitivity": "high", "tunable": True},
}


def test_design_intake_maps_to_requirements_with_stable_ids(tmp_path):
    from kicad_mcp.authoring.design_architect import validate_requirements
    mapped = tr.requirements_from_design_intake(INTAKE, prefix="FLT",
                                                validate=validate_requirements)
    assert [r["id"] for r in mapped["requirements"]] == [
        "FLT-FILTER-MASK", "FLT-GAIN", "FLT-SNR", "FLT-SUPPLIES", "FLT-POWER-BUDGET",
        "FLT-TUNABLE"]
    assert mapped == tr.requirements_from_design_intake(
        copy.deepcopy(INTAKE), prefix="FLT", validate=validate_requirements)
    mask = mapped["requirements"][0]
    assert mask["source"] == "synthesize_design.requirements.bode_mask"
    assert mask["kind"] == "frequency_response" and mask["verification_method"] == "analysis"
    # The requirement carries the intake's own (normalized) value, not a copy of ours.
    assert mask["parameters"] == validate_requirements(INTAKE)["bode_mask"]
    assert "cutoff at 1 kHz" in mask["text"] and "40 dB" in mask["text"]
    assert [s["key"] for s in mapped["skipped"]] == ["constraints.cost_sensitivity"]
    trace = tr.new_trace("filter")
    tr.upsert_requirements(trace, mapped["requirements"])
    tr.save(trace, tmp_path / "f.trace.json")
    with pytest.raises(ValueError):             # decide_architecture's own refusal
        tr.requirements_from_design_intake({"gain_db": 1.0},
                                          validate=validate_requirements)


# --- exports -----------------------------------------------------------------

@pytest.fixture()
def exported(tmp_path) -> dict:
    reqs = [*REQS, {"id": "R-1.1", "text": 'No <script>alert("x")</script> & "quotes".',
                    "verification_method": "test", "parent": "R-1",
                    "parameters": {"limit": 3}}]
    trace, path = _trace(tmp_path, reqs)
    manifest = _fab_package(tmp_path / "fab")
    _rec(trace, path, result={"errors": 2, "detail": "a\nb"}, verdict_field="errors",
         pass_when={"op": "eq", "value": 0}, requirement_ids=["R-1", "R-1.1"],
         parameters={"project_path": "p.kicad_pro"}, key_fields=["detail"],
         note="first run")
    _rec(trace, path, tool="export_fab_package", result={"ok": True}, verdict_field="ok",
         requirement_ids=["R-3"], artifacts=[manifest])
    _rec(trace, path, tool="board_summary", result={"layers": 4}, verdict_field="layers",
         save_result=False)
    (tmp_path / "fab/drill.drl").write_text("M48 edited\n")
    tr.save(trace, path)
    evaluation = tr.evaluate(trace, path)
    rows = tr.write_exports(trace, evaluation, tmp_path / "out", "unit")
    return {"trace": trace, "evaluation": evaluation, "rows": rows, "dir": tmp_path / "out"}


def test_exports_are_written_with_hashes(exported):
    assert [r["format"] for r in exported["rows"]] == ["csv", "html", "reqif", "reqifz"]
    for row in exported["rows"]:
        p = Path(row["path"])
        assert p.name == f"unit.{row['format']}" and p.stat().st_size == row["size_bytes"]
        assert manufacturing._sha256(p) == row["sha256"]
    with pytest.raises(tr.TraceError, match="unknown export format"):
        tr.write_exports(exported["trace"], exported["evaluation"], exported["dir"], "u",
                         ("docx",))          # xlsx exists since SR-2674


def test_csv_matrix(exported):
    rows = list(csv.DictReader(io.StringIO((exported["dir"] / "unit.csv").read_text())))
    assert [(r["requirement_id"], r["check_id"], r["requirement_status"]) for r in rows] == [
        ("R-1", "CHK-0001", "failed"), ("R-2", "", "unverified"),
        ("R-3", "CHK-0002", "stale"), ("R-1.1", "CHK-0001", "failed"),
        ("", "CHK-0003", "")]
    assert rows[0]["verdict_value"] == "2" and rows[0]["outcome"] == "fail"
    assert json.loads(rows[0]["pass_when"]) == {"op": "eq", "value": 0}
    assert rows[2]["evidence_problems"] == (
        "fab/drill.drl: modified (listed in fab/manifest.json)")
    assert "fab/manifest.json sha256:" in rows[2]["artifacts"]
    assert rows[3]["parent"] == "R-1"
    assert rows[4]["tool"] == "board_summary" and rows[4]["outcome"] == "inconclusive"


def test_html_is_self_contained_and_escaped(exported):
    page = (exported["dir"] / "unit.html").read_text()
    assert page.startswith("<!doctype html>")
    assert "<script" not in page and "&lt;script&gt;alert" in page
    assert "http://" not in page and "https://" not in page and "<link" not in page
    for needle in ("R-1.1", "CHK-0002", "No verification", "Stale", "Failed",
                   "Checks tied to no requirement", "fab/drill.drl: modified",
                   "analyze_impedance_tool", "nothing was run"):
        assert needle in page, needle
    # Well-formed enough to parse as XML once the doctype is dropped.
    ET.fromstring(page.split("\n", 1)[1])


def test_reqif_round_trips_through_a_parser(exported):
    trace, evaluation = exported["trace"], exported["evaluation"]
    text = (exported["dir"] / "unit.reqif").read_text()
    assert text == tr.to_reqif(trace, evaluation)            # deterministic
    root = ET.fromstring(text)
    assert root.tag == f"{{{reqif.NS}}}REQ-IF"
    back = tr.parse_reqif(text)
    assert back["title"] == "unit"
    status = {r["id"]: r["status"] for r in evaluation["requirements"]}
    assert len(back["requirements"]) == len(trace["requirements"])
    for req, got in zip(trace["requirements"], back["requirements"], strict=True):
        assert got["id"] == req["id"] and got["text"] == req["text"]
        assert got["verification_method"] == req["verification_method"]
        assert got["status"] == status[req["id"]]
        assert got["revision"] == str(req["revision"])
        assert got.get("rationale") == req.get("rationale")
        assert got.get("source") == req.get("source")
        assert json.loads(got["parameters"]) == req["parameters"] if "parameters" in req \
            else "parameters" not in got
    assert back["hierarchy"] == {r["id"]: r.get("parent") for r in trace["requirements"]}
    assert back["verifies"] == [(c["id"], rid) for c in trace["checks"]
                                for rid in c["requirement_ids"]]
    for check, got in zip(trace["checks"], back["checks"], strict=True):
        ev = check["evidence"]
        assert (got["id"], got["tool"]) == (check["id"], check["tool"])
        assert json.loads(got["parameters"]) == check["parameters"]
        assert json.loads(got["verdict_value"]) == ev["verdict"]["value"]
        assert got["outcome"] == ev["verdict"]["outcome"]
        assert got["result_sha256"] == ev["result_sha256"]
        assert got["recorded_at"] == ev["recorded_at"]
        for art in ev["artifacts"]:
            assert f"{art['path']} sha256:{art['sha256']}" in got["artifacts"].split("\n")
    assert json.loads(back["checks"][0]["key_numbers"]) == {"detail": "a\nb"}
    assert back["checks"][1]["evidence_state"] == "stale"
    assert back["checks"][1]["evidence_problems"] == "fab/drill.drl: modified"
    # Every identifier is a unique XML ID and every *-REF resolves.
    ids = [el.get("IDENTIFIER") for el in root.iter() if el.get("IDENTIFIER")]
    assert len(ids) == len(set(ids))
    refs = {el.text for el in root.iter() if el.tag.endswith("-REF")}
    assert refs <= set(ids)


def test_reqif_validates_against_the_omg_xsd(exported):
    """Opt-in: needs ``xmlschema`` (not a dependency) and ``REQIF_XSD`` pointing
    at a local copy of https://www.omg.org/spec/ReqIF/20110401/reqif.xsd (its
    XHTML imports are fetched by the validator)."""
    xmlschema = pytest.importorskip("xmlschema")
    xsd = os.environ.get("REQIF_XSD")
    if not xsd or not Path(xsd).is_file():
        pytest.skip("REQIF_XSD not set")
    schema = xmlschema.XMLSchema(xsd)
    errors = list(schema.iter_errors(str(exported["dir"] / "unit.reqif")))
    assert errors == [], [e.reason for e in errors[:5]]
    if (EXAMPLE / "solar_charger.reqif").is_file():
        assert list(schema.iter_errors(str(EXAMPLE / "solar_charger.reqif"))) == []


# --- the committed worked example -------------------------------------------

def test_committed_example_is_a_valid_trace_and_names_both_gaps():
    """``scripts/requirements_trace_example_2591.py`` on a solar_charger copy:
    real verify / check_floating_pins / check_connector_protection /
    export_fab_package runs, SC-REQ-006 left uncovered, one gerber edited."""
    trace = tr.load(EXAMPLE / "solar_charger.trace.json")
    assert len(trace["requirements"]) == 6
    assert {c["tool"] for c in trace["checks"]} == {
        "verify", "check_floating_pins", "check_connector_protection",
        "export_fab_package"}
    assert all(not Path(a["path"]).is_absolute()
               for c in trace["checks"] for a in c["evidence"]["artifacts"])
    report = json.loads((EXAMPLE / "report.json").read_text())
    assert [u["id"] for u in report["uncovered"]] == ["SC-REQ-006"]
    assert [t["tool"] for t in report["uncovered"][0]["suggested_checks"]["tools"]] == [
        "analyze_impedance_tool"]
    (stale,) = report["stale"]
    assert stale["requirement_ids"] == ["SC-REQ-005"]
    (problem,) = stale["problems"]
    assert problem["reason"] == "modified" and problem["listed_in"] == "fab/manifest.json"
    assert problem["artifact"].startswith("fab/gerbers/")
    assert len(report["orphan_checks"]) == 1
    back = tr.parse_reqif((EXAMPLE / "solar_charger.reqif").read_text())
    assert [r["id"] for r in back["requirements"]] == [r["id"] for r in trace["requirements"]]
    # The evidence files are not committed, so re-reading the trace here must
    # say so rather than report anything verified.
    here = tr.evaluate(trace, EXAMPLE / "solar_charger.trace.json")
    assert here["summary"]["verified"] == 0
    assert {p["reason"] for s in here["stale"] for p in s["problems"]} == {"missing"}


# --- the MCP seam ------------------------------------------------------------

TOOLS = ("trace_requirements", "record_trace_check", "report_requirements_trace")


def _call(name: str, args: dict) -> dict:
    import kicad_mcp.server as server
    out = asyncio.run(server.mcp._tool_manager.call_tool(name, args))
    return out if isinstance(out, dict) else out[1]


def test_tools_are_registered_and_grouped():
    import kicad_mcp.server as server
    registered = {t.name for t in server.mcp._tool_manager.list_tools()}
    groups = json.loads((REPO / "evals" / "tool_groups.json").read_text())["groups"]
    grouped = {t for g in groups.values() for t in g["tools"]}
    for name in TOOLS:
        assert name in registered and name in grouped
        assert getattr(server, name).__name__ == name


def test_trace_path_is_a_confined_path_argument():
    from kicad_mcp.mcp_app import _PATH_ARG_NAMES
    assert {"trace_path", "out_dir", "project_path"} <= _PATH_ARG_NAMES


def test_mcp_seam_end_to_end(tmp_path):
    path = str(tmp_path / "seam.trace.json")
    out = _call("trace_requirements", {"trace_path": path, "requirements": REQS,
                                       "design_requirements": INTAKE, "id_prefix": "FLT"})
    assert out["ok"] and out["created"] and out["schema_version"] == "1.2"
    assert Path(out["schema_path"]) == tr.SCHEMA_PATH
    assert out["delta"]["added"][:2] == ["FLT-FILTER-MASK", "FLT-GAIN"]
    assert out["skipped"][0]["key"] == "constraints.cost_sensitivity"
    again = _call("trace_requirements", {"trace_path": path, "requirements": REQS})
    assert not again["created"] and again["delta"]["unchanged"] == ["R-1", "R-2", "R-3"]

    refused = _call("record_trace_check", {
        "trace_path": path, "tool": "verify", "result": {"erc": {}},
        "verdict_field": "erc.error_count", "requirement_ids": ["R-1"]})
    assert refused["ok"] is False and refused["error"] == "TraceError"
    rec = _call("record_trace_check", {
        "trace_path": path, "tool": "verify", "parameters": {"project_path": "p"},
        "result": {"erc": {"error_count": 0}}, "verdict_field": "erc.error_count",
        "pass_when": {"op": "eq", "value": 0}, "requirement_ids": ["R-1"]})
    assert rec["ok"] and rec["check_id"] == "CHK-0001" and rec["outcome"] == "pass"
    # "p" is not a project on disk, so no design is pinned (SR-2644)
    assert rec["tool_registered"] is True and rec["warnings"] == [
        ("no design file named (parameters, design_files, trace project): a later "
         "design edit cannot stale this check")]
    vague = _call("record_trace_check", {
        "trace_path": path, "tool": "my_script", "result": {"status": "pass"},
        "verdict_field": "status", "save_result": False})
    assert vague["outcome"] == "inconclusive" and len(vague["warnings"]) == 5
    stored = tr.load(path)["checks"][0]["evidence"]["tool_version"]
    assert stored["package"] == "kicad_mcp" and "git_sha" in stored

    rep = _call("report_requirements_trace", {"trace_path": path,
                                              "out_dir": str(tmp_path / "x"),
                                              "formats": ["csv", "reqif"]})
    assert rep["ok"] is False and rep["summary"]["verified"] == 1
    assert rep["unknown_tools"] == ["my_script"] and rep["evidence_not_retained"] == ["CHK-0002"]
    assert "FLT-FILTER-MASK" in [u["id"] for u in rep["uncovered"]]
    assert [e["format"] for e in rep["exports"]] == ["csv", "reqif"]
    assert not (tmp_path / "x" / "seam.html").exists()
    bad = _call("report_requirements_trace", {"trace_path": str(tmp_path / "nope.json")})
    assert bad["ok"] is False and bad["error_type"] == "input"


# --- solar_charger: a real tool result ---------------------------------------

def test_solar_charger_verify_recorded_as_evidence(tmp_path):
    """``verify`` on a COPY of solar_charger, recorded through the seam. No
    absolute ERC count is asserted (SR-2616: it moves with the box's global
    symbol table) — only that the trace holds exactly what the result holds."""
    if not (SOLAR / "solar_charger.kicad_pro").exists():
        pytest.skip("solar_charger project not found")
    for f in SOLAR.iterdir():
        if f.suffix in (".kicad_sch", ".kicad_pro", ".kicad_pcb") or f.name in (
                "sym-lib-table", "fp-lib-table"):
            shutil.copy(f, tmp_path / f.name)
    project = str(tmp_path / "solar_charger.kicad_pro")
    result = _call("verify", {"project_path": project, "max_rows": 0})   # whole: len() below
    if not (result.get("erc") or {}).get("report") or not (result.get("drc") or {}).get("report"):
        pytest.skip(f"kicad-cli ERC/DRC unavailable: {str(result)[:200]}")
    path = str(tmp_path / "solar.trace.json")
    _call("trace_requirements", {"trace_path": path, "project_path": project, "requirements": [
        {"id": "SC-1", "text": "ERC shall be clean.", "verification_method": "analysis"},
        {"id": "SC-2", "text": "No unconnected items.", "verification_method": "analysis"}]})
    erc = _call("record_trace_check", {
        "trace_path": path, "tool": "verify",
        "parameters": {"project_path": project, "max_rows": 0},
        "result": result, "verdict_field": "erc_completeness.clean",
        "key_fields": ["erc_completeness.errors"], "requirement_ids": ["SC-1"]})
    drc = _call("record_trace_check", {
        "trace_path": path, "tool": "verify",
        "parameters": {"project_path": project, "max_rows": 0},
        "result": result, "verdict_field": "drc.report.unconnected_items.len()",
        "pass_when": {"op": "eq", "value": 0}, "requirement_ids": ["SC-2"]})
    clean = result["erc_completeness"]["clean"]
    unconnected = len(result["drc"]["report"]["unconnected_items"])
    assert erc["verdict"]["value"] is clean
    assert erc["outcome"] == ("pass" if clean else "fail")
    assert erc["key_numbers"] == {"erc_completeness.errors": result["erc_completeness"]["errors"]}
    assert drc["verdict"]["value"] == unconnected
    assert drc["outcome"] == ("pass" if unconnected == 0 else "fail")
    saved = tmp_path / erc["artifacts"][0]["path"]
    assert json.loads(saved.read_text()) == json.loads(json.dumps(result))
    rep = _call("report_requirements_trace", {"trace_path": path})
    assert rep["stale"] == []
    assert {r["id"]: r["status"] for r in rep["requirements"]} == {
        "SC-1": "verified" if clean else "failed",
        "SC-2": "verified" if unconnected == 0 else "failed"}
    assert tr.load(path)["project"]["name"] == "solar_charger"


def test_workspace_root_confines_the_trace_and_its_artifacts(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    root.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("not yours")
    monkeypatch.setenv("KICAD_MCP_WORKSPACE_ROOT", str(root))
    escaped = _call("trace_requirements", {"trace_path": str(tmp_path / "x.trace.json"),
                                           "requirements": REQS})
    assert escaped["ok"] is False and not (tmp_path / "x.trace.json").exists()
    inside = _call("trace_requirements", {"trace_path": "x.trace.json", "requirements": REQS})
    assert inside["ok"] and (root / "x.trace.json").is_file()
    leak = _call("record_trace_check", {
        "trace_path": "x.trace.json", "tool": "verify", "result": {"ok": True},
        "verdict_field": "ok", "requirement_ids": ["R-1"], "artifacts": [str(outside)]})
    assert leak["ok"] is False
    assert tr.load(root / "x.trace.json")["checks"] == []
    assert not (root / "x.evidence").exists()
    # A hand-edited trace pointing outside the workspace is not followed either.
    ok = _call("record_trace_check", {
        "trace_path": "x.trace.json", "tool": "verify", "result": {"ok": True},
        "verdict_field": "ok", "requirement_ids": ["R-1"]})
    assert ok["ok"] and _call("report_requirements_trace", {"trace_path": "x.trace.json"})[
        "summary"]["verified"] == 1
    edited = json.loads((root / "x.trace.json").read_text())
    edited["checks"][0]["evidence"]["artifacts"][0]["path"] = str(outside)
    (root / "x.trace.json").write_text(json.dumps(edited))
    refused = _call("report_requirements_trace", {"trace_path": "x.trace.json"})
    assert refused["ok"] is False and "summary" not in refused
