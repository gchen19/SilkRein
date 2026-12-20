"""SR-2644 — requirements trace follow-ups.

* **design staleness**: a check records the design files it ran against
  (``evidence.design_inputs``); editing, removing or adding a sheet afterwards
  makes the evidence ``stale`` with ``design_changed`` — and touching only the
  ``.kicad_pro``'s view state (KiCad rewrites it on open) does not;
* **ReqIF import**: our export → :func:`import_reqif` → a new trace has the
  same requirements (same ``text_sha256``), the same hierarchy and the same
  verifies links; a DOORS-shaped document (XHTML text, numeric ForeignID, no
  method) imports under the documented rules;
* **synthesize_design(trace_path=…)** writes requirements and the mask
  evidence in one call, through the same code paths.
"""
from __future__ import annotations

import asyncio
import copy
import json
import os
import shutil
from pathlib import Path

import pytest

from kicad_mcp import traceability as tr
from kicad_mcp.authoring.design_architect import validate_requirements
from kicad_mcp.traceability import design_inputs as DI
from kicad_mcp.traceability.synthesis_trace import record_synthesis

HERE = Path(__file__).resolve().parent
SOLAR = HERE.parents[1] / "solar_charger"
VERSION = {"package": "kicad_mcp", "version": "0.1.0"}
REQS = [
    {"id": "R-1", "text": "DRC shall be clean.", "verification_method": "analysis"},
    {"id": "R-2", "text": "ERC shall be clean.", "verification_method": "analysis",
     "rationale": "release", "source": "checklist §2", "kind": "erc"},
    {"id": "R-2.1", "text": "No <floating> & \"unnamed\" pins.",
     "verification_method": "test", "parent": "R-2", "parameters": {"limit": 0}},
]


def _call(name: str, args: dict) -> dict:
    import kicad_mcp.server as server
    out = asyncio.run(server.mcp._tool_manager.call_tool(name, args))
    return out if isinstance(out, dict) else out[1]


def _project(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "brd.kicad_pro").write_text('{"meta": {}}\n')
    (root / "brd.kicad_sch").write_text("(kicad_sch (version 20250114))\n")
    (root / "power.kicad_sch").write_text("(kicad_sch (version 20250114) power)\n")
    (root / "brd.kicad_pcb").write_text("(kicad_pcb (version 20241229))\n")
    return root


def _trace(tmp_path: Path, project: Path | None = None):
    trace = tr.new_trace("t", project={"name": "brd", "path": str(project)} if project
                         else None)
    tr.upsert_requirements(trace, copy.deepcopy(REQS))
    return trace, tmp_path / "t.trace.json"


def _rec(trace, path, **kw):
    kw.setdefault("tool", "verify")
    kw.setdefault("tool_version", VERSION)
    kw.setdefault("result", {"ok": True})
    kw.setdefault("verdict_field", "ok")
    kw.setdefault("requirement_ids", ["R-1"])
    return tr.record_check(trace, path, **kw)


# --- (1) design-file staleness ----------------------------------------------

def test_a_project_in_parameters_is_hashed_without_its_view_state(tmp_path):
    proj = _project(tmp_path / "brd")
    trace, path = _trace(tmp_path)
    check = _rec(trace, path, parameters={"project_path": str(proj / "brd.kicad_pro")})
    di = check["evidence"]["design_inputs"]
    assert di["source"] == "parameters" and di["roots"] == ["brd"]
    assert [f["path"] for f in di["files"]] == [
        "brd/brd.kicad_pcb", "brd/brd.kicad_pro", "brd/brd.kicad_sch",
        "brd/power.kicad_sch"]
    assert [f["category"] for f in di["files"]] == [
        "design", "design_rules", "design", "design"]
    assert trace["schema_version"] == "1.2"
    tr.save(trace, path)                                  # validates against 1.2
    rep = tr.evaluate(trace, path)
    assert rep["ok"] is False and rep["stale"] == [] and rep["design_changed"] == []
    assert rep["design_not_recorded"] == []

    (proj / "brd.kicad_pro").write_text('{"meta": {}, "board": {"zoom": 3}}\n')
    assert tr.evaluate(trace, path)["design_changed"] == []      # not a design edit


@pytest.mark.parametrize("edit, change, file", [
    (lambda p: (p / "brd.kicad_pcb").write_text("(kicad_pcb moved)\n"), "modified",
     "brd/brd.kicad_pcb"),
    (lambda p: (p / "power.kicad_sch").unlink(), "missing", "brd/power.kicad_sch"),
    (lambda p: (p / "adc.kicad_sch").write_text("(kicad_sch adc)\n"), "added",
     "brd/adc.kicad_sch"),
])
def test_an_edited_removed_or_added_design_file_stales_the_check(tmp_path, edit, change,
                                                                 file):
    proj = _project(tmp_path / "brd")
    trace, path = _trace(tmp_path)
    _rec(trace, path, parameters={"project_path": str(proj)})
    edit(proj)
    rep = tr.evaluate(trace, path)
    row = {r["id"]: r for r in rep["requirements"]}["R-1"]
    assert row["status"] == "stale"
    (stale,) = rep["stale"]
    (problem,) = stale["problems"]
    assert problem["reason"] == "design_changed" and problem["change"] == change
    assert problem["design_file"] == file
    assert rep["summary"]["design_changed"] == 1
    assert rep["design_changed"][0]["check"] == "CHK-0001"
    # a re-run supersedes the stale record and verifies again
    _rec(trace, path, parameters={"project_path": str(proj)})
    again = tr.evaluate(trace, path)
    assert {r["id"]: r["status"] for r in again["requirements"]}["R-1"] == "verified"
    assert again["design_changed"] == []


def test_one_named_file_pins_that_file_only(tmp_path):
    proj = _project(tmp_path / "brd")
    trace, path = _trace(tmp_path)
    _rec(trace, path, parameters={"pcb_path": str(proj / "brd.kicad_pcb"),
                                  "options": {"layers": 4}})
    (proj / "brd.kicad_sch").write_text("(kicad_sch changed)\n")
    assert tr.evaluate(trace, path)["stale"] == []                # DRC ignores the sch
    (proj / "brd.kicad_pcb").write_text("(kicad_pcb changed)\n")
    assert tr.evaluate(trace, path)["stale"][0]["problems"][0]["change"] == "modified"


def test_trace_project_is_the_fallback_and_design_files_overrides(tmp_path):
    proj = _project(tmp_path / "brd")
    trace, path = _trace(tmp_path, project=proj)
    auto = _rec(trace, path, parameters={"threshold": 3})
    assert auto["evidence"]["design_inputs"]["source"] == "trace project"
    named = _rec(trace, path, tool="x", design_files=[str(proj / "brd.kicad_sch")])
    assert named["evidence"]["design_inputs"]["source"] == "design_files"
    assert [f["path"] for f in named["evidence"]["design_inputs"]["files"]] == [
        "brd/brd.kicad_pro", "brd/brd.kicad_sch"]
    none = _rec(trace, path, tool="y", design_inputs=None)
    assert "design_inputs" not in none["evidence"]
    assert tr.evaluate(trace, path)["design_not_recorded"] == ["CHK-0003"]


def test_a_bad_design_file_is_refused_before_anything_is_written(tmp_path):
    trace, path = _trace(tmp_path)
    with pytest.raises(tr.TraceError, match="design_files"):
        _rec(trace, path, design_files=[str(tmp_path / "nope.kicad_pcb")])
    assert trace["checks"] == [] and not (tmp_path / "t.evidence").exists()


def test_a_1_0_trace_still_loads_and_exports_name_the_design_change(tmp_path):
    proj = _project(tmp_path / "brd")
    trace, path = _trace(tmp_path)
    trace["schema_version"] = "1.0"
    tr.save(trace, path)
    assert tr.load(path)["schema_version"] == "1.0"
    _rec(trace, path, parameters={"project_path": str(proj)})
    (proj / "brd.kicad_pcb").write_text("(kicad_pcb changed)\n")
    tr.save(trace, path)
    rep = tr.evaluate(trace, path)
    rows = tr.write_exports(trace, rep, tmp_path / "out", "t")
    csv_text = Path(rows[0]["path"]).read_text()
    assert "design file brd/brd.kicad_pcb modified since this check" in csv_text
    back = tr.parse_reqif(Path(rows[2]["path"]).read_text())
    assert back["checks"][0]["evidence_problems"] == "brd/brd.kicad_pcb: design modified"


def test_the_mcp_seam_records_and_reports_a_design_change(tmp_path):
    proj = _project(tmp_path / "brd")
    path = str(tmp_path / "s.trace.json")
    _call("trace_requirements", {"trace_path": path, "requirements": REQS})
    rec = _call("record_trace_check", {
        "trace_path": path, "tool": "run_drc", "result": {"violations": []},
        "verdict_field": "violations.len()", "pass_when": {"op": "eq", "value": 0},
        "parameters": {"pcb_path": str(proj / "brd.kicad_pcb")}, "requirement_ids": ["R-1"]})
    assert rec["ok"] and rec["design_files"] == ["brd/brd.kicad_pcb", "brd/brd.kicad_pro"]
    assert not any("no design file" in w for w in rec["warnings"])
    (proj / "brd.kicad_pcb").write_text("(kicad_pcb rerouted)\n")
    rep = _call("report_requirements_trace", {"trace_path": path})
    assert rep["summary"]["design_changed"] == 1
    assert {r["id"]: r["status"] for r in rep["requirements"]}["R-1"] == "stale"


@pytest.mark.skipif(not (SOLAR / "solar_charger.kicad_pro").exists(),
                    reason="solar_charger not present")
def test_solar_charger_copy_goes_stale_when_its_board_is_edited(tmp_path):
    proj = tmp_path / "solar_charger"
    proj.mkdir()
    for f in SOLAR.iterdir():
        if f.suffix in (".kicad_sch", ".kicad_pro", ".kicad_pcb"):
            shutil.copy(f, proj / f.name)
    trace, path = _trace(tmp_path, project=proj)
    check = _rec(trace, path, parameters={"project_path": str(proj / "solar_charger.kicad_pro")})
    names = sorted(Path(f["path"]).name for f in check["evidence"]["design_inputs"]["files"])
    assert names == sorted(f.name for f in proj.iterdir()
                           if f.suffix in (".kicad_sch", ".kicad_pcb", ".kicad_pro"))
    assert tr.evaluate(trace, path)["stale"] == []
    pcb = proj / "solar_charger.kicad_pcb"
    pcb.write_text(pcb.read_text().replace("(layers", "(layers ", 1))
    assert tr.evaluate(trace, path)["design_changed"][0]["files"][0]["design_file"] == \
        "solar_charger/solar_charger.kicad_pcb"


def test_collect_reads_one_level_into_parameters_only(tmp_path):
    proj = _project(tmp_path / "brd")
    trace, path = _trace(tmp_path)
    assert DI.collect(trace, path, {"a": {"b": {"c": str(proj)}}}) is None
    assert DI.collect(trace, path, {"a": [str(proj / "brd.kicad_sch")]})["files"][-1][
        "path"] == "brd/brd.kicad_sch"


# --- (2) ReqIF import ---------------------------------------------------------

def _exported(tmp_path):
    proj = _project(tmp_path / "brd")
    trace, path = _trace(tmp_path)
    tr.upsert_requirements(trace, [{"id": "R-OLD", "text": "Obsolete.",
                                    "verification_method": "inspection"}])
    tr.upsert_requirements(trace, [], retire=["R-OLD"])
    _rec(trace, path, parameters={"project_path": str(proj)}, requirement_ids=["R-1", "R-2.1"])
    _rec(trace, path, tool="check_floating_pins", result={"floating": 2},
         verdict_field="floating", pass_when={"op": "eq", "value": 0},
         requirement_ids=["R-2.1"])
    tr.save(trace, path)
    rep = tr.evaluate(trace, path)
    return trace, rep, tr.to_reqif(trace, rep)


def test_our_export_imports_back_to_an_equal_trace(tmp_path):
    trace, _rep, text = _exported(tmp_path)
    got = tr.import_reqif(text)
    assert got["title"] == "t"
    fresh = tr.new_trace("again")
    tr.upsert_requirements(fresh, got["requirements"])
    tr.upsert_requirements(fresh, [], retire=got["retired"])

    def content(t):
        return [{k: r.get(k) for k in ("id", "text", "rationale", "source", "kind", "parent",
                                        "parameters", "verification_method", "text_sha256",
                                        "status")} for r in t["requirements"]]

    assert content(fresh) == content(trace)
    assert got["revisions"] == {r["id"]: r["revision"] for r in trace["requirements"]}
    assert got["verifies"] == [(c["id"], rid) for c in trace["checks"]
                               for rid in c["requirement_ids"]]
    assert [(c["id"], c["tool"], c["parameters"], c["verdict_value"], c["outcome"])
            for c in got["checks"]] == [
        (c["id"], c["tool"], c["parameters"], c["evidence"]["verdict"]["value"],
         c["evidence"]["verdict"]["outcome"]) for c in trace["checks"]]


# A hand-written document in the shape DOORS writes: an XHTML text, a numeric
# ForeignID, a chapter heading object, no verification method.
_DOORS = (HERE / "datasets" / "reqif_2644" / "doors_shaped.reqif").read_text(encoding="utf-8")


def test_a_doors_shaped_document_imports_by_the_stated_rules():
    with pytest.raises(tr.TraceError, match="no verification method"):
        tr.import_reqif(_DOORS)
    got = tr.import_reqif(_DOORS, id_prefix="CUST", default_method="analysis")
    assert got["title"] == "Customer spec"
    assert got["requirements"] == [
        {"id": "CUST-101", "text": "The board shall run from 5 V.",
         "verification_method": "analysis"},
        {"id": "CUST-102", "text": "Ripple below 50 mV.", "verification_method": "analysis",
         "parent": "CUST-101"}]                 # the heading o1 is not a requirement
    with pytest.raises(tr.TraceError, match="not a ReqIF document"):
        tr.import_reqif("<x/>")


def test_trace_requirements_imports_reqif_through_the_seam(tmp_path):
    _trace_obj, _rep, text = _exported(tmp_path)
    src = tmp_path / "in.reqif"
    src.write_text(text)
    path = str(tmp_path / "imported.trace.json")
    out = _call("trace_requirements", {"trace_path": path, "reqif_path": str(src)})
    assert out["ok"] and out["delta"]["added"] == ["R-1", "R-2", "R-2.1", "R-OLD"]
    assert out["delta"]["retired"] == ["R-OLD"]
    doors = tmp_path / "doors.reqif"
    doors.write_text(_DOORS)
    refused = _call("trace_requirements", {"trace_path": path, "reqif_path": str(doors)})
    assert refused["ok"] is False
    assert "pass a default verification method" in json.dumps(refused)
    ok = _call("trace_requirements", {"trace_path": path, "reqif_path": str(doors),
                                      "reqif_default_method": "test", "id_prefix": "C"})
    assert ok["delta"]["added"] == ["C-101", "C-102"]


# --- (3) synthesize_design records itself -----------------------------------

INTAKE = {"bode_mask": {"kind": "lowpass", "cutoff_hz": 1000.0, "stopband_hz": 10000.0,
                        "stopband_atten_db": 40.0, "ripple_db": 1.0}, "gain_db": 0.0}


def test_record_synthesis_maps_the_intake_and_records_the_mask(tmp_path):
    proj = _project(tmp_path / "out")
    result = {"ok": True, "status": "verified",
              "files": {"sch": str(proj / "brd.kicad_sch"), "pcb": str(proj / "brd.kicad_pcb")},
              "mask_check": {"ok": True, "bands": [
                  {"band": "passband", "ok": True, "margin_db": 0.4},
                  {"band": "transition", "ok": None},
                  {"band": "stopband", "ok": True, "margin_db": 3.1}]}}
    path = tmp_path / "f.trace.json"
    out = record_synthesis(path, INTAKE, result, {"out_dir": str(proj)}, tool_version=VERSION,
                           validate=validate_requirements)
    assert out["created"] and out["recorded"] and out["outcome"] == "pass"
    assert out["delta"]["added"] == ["REQ-FILTER-MASK", "REQ-GAIN"]
    trace = tr.load(path)
    (check,) = trace["checks"]
    assert check["requirement_ids"] == ["REQ-FILTER-MASK"]
    assert check["evidence"]["key_numbers"] == {
        "mask_check.bands.0.ok": True, "mask_check.bands.0.margin_db": 0.4,
        "mask_check.bands.2.ok": True, "mask_check.bands.2.margin_db": 3.1}
    assert check["evidence"]["design_inputs"]["source"] == "design_files"
    rep = tr.evaluate(trace, path)
    status = {r["id"]: r["status"] for r in rep["requirements"]}
    assert status == {"REQ-FILTER-MASK": "verified", "REQ-GAIN": "unverified"}
    (proj / "brd.kicad_sch").write_text("(kicad_sch hand edit)\n")
    assert tr.evaluate(trace, path)["design_changed"][0]["check"] == "CHK-0001"


def test_no_mask_check_records_requirements_but_no_evidence(tmp_path):
    path = tmp_path / "f.trace.json"
    out = record_synthesis(path, INTAKE, {"ok": True, "status": "spec_only"}, {},
                           tool_version=VERSION, validate=validate_requirements)
    assert out["recorded"] is False and "no mask_check" in out["why"]
    assert tr.load(path)["checks"] == []


def test_synthesize_design_tool_writes_the_trace(tmp_path, monkeypatch):
    """Through the registered tool; the orchestrator is stubbed (this tests the
    recording seam, not the synthesis)."""
    from kicad_mcp.tools import synthesis
    proj = _project(tmp_path / "out")
    canned = {"ok": False, "status": "mask_failed",
              "files": {"sch": str(proj / "brd.kicad_sch")},
              "mask_check": {"ok": False, "bands": [{"band": "stopband", "ok": False,
                                                     "margin_db": -2.0}]}}
    monkeypatch.setattr(synthesis, "_synthesize_design", lambda *a, **k: dict(canned))
    path = str(tmp_path / "s.trace.json")
    res = _call("synthesize_design", {"requirements": INTAKE, "out_dir": str(proj),
                                      "trace_path": path})
    assert res["trace"]["recorded"] and res["trace"]["outcome"] == "fail"
    rep = _call("report_requirements_trace", {"trace_path": path})
    assert {r["id"]: r["status"] for r in rep["requirements"]}["REQ-FILTER-MASK"] == "failed"
    assert rep["failed"][0]["tool"] == "synthesize_design"
    assert tr.load(path)["checks"][0]["tool_registered"] is True


# --- opt-in: a real ReqIF consumer -------------------------------------------

_STRICTDOC = os.environ.get("STRICTDOC_BIN") or shutil.which("strictdoc")


@pytest.mark.skipif(not _STRICTDOC, reason="set STRICTDOC_BIN (pip install strictdoc)")
def test_strictdoc_imports_our_reqif(tmp_path):
    """StrictDoc (``strictdoc convert x.reqif out --output-format sdoc``) reads
    the export: every requirement UID, the parent nesting, and each check's
    ``verifies`` relation come out in its SDoc. Run with StrictDoc 0.30.4 on
    2026-11-11 (see SR-2644)."""
    import subprocess
    _trace_obj, _rep, text = _exported(tmp_path)
    src = tmp_path / "t.reqif"
    src.write_text(text, encoding="utf-8")
    done = subprocess.run([_STRICTDOC, "convert", str(src), str(tmp_path / "sdoc"),
                           "--output-format", "sdoc"], capture_output=True, text=True,
                          timeout=300, check=False)
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
    reqs = (tmp_path / "sdoc" / "t_requirements.sdoc").read_text(encoding="utf-8")
    checks = (tmp_path / "sdoc" / "t_verification_checks.sdoc").read_text(encoding="utf-8")
    for uid in ("R-1", "R-2", "R-2.1", "R-OLD"):
        assert f"UID: {uid}\n" in reqs
    # R-2.1 is nested inside R-2: its block closes before R-2's does
    r2 = reqs.index("UID: R-2\n")
    assert r2 < reqs.index("UID: R-2.1\n") < reqs.index("[[/REQUIREMENT]]", reqs.index(
        "UID: R-2.1\n")) < reqs.index("UID: R-OLD\n")
    assert "VERIFICATIONSTATUS: retired" in reqs
    for cid, rid in (("CHK-0001", "R-1"), ("CHK-0001", "R-2.1"), ("CHK-0002", "R-2.1")):
        block = checks[checks.index(f"UID: {cid}\n"):]
        assert f"VALUE: {rid}\n  ROLE: verifies" in block.split("[VERIFICATION_CHECK]")[0]
    # ... and StrictDoc's own ReqIF export of that SDoc imports back here
    done = subprocess.run([_STRICTDOC, "export", str(tmp_path / "sdoc"), "--formats",
                           "reqif-sdoc", "--output-dir", str(tmp_path / "exp")],
                          capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
    (theirs,) = (tmp_path / "exp").rglob("*.reqif")
    got = tr.import_reqif(theirs.read_text(encoding="utf-8"))
    assert [(r["id"], r.get("parent"), r["verification_method"]) for r in got["requirements"]] \
        == [(r["id"], r.get("parent"), r["verification_method"])
            for r in _trace_obj["requirements"]]
    assert got["retired"] == ["R-OLD"]
    assert got["verifies"] == [("CHK-0001", "R-1"), ("CHK-0001", "R-2.1"),
                               ("CHK-0002", "R-2.1")]


def test_reqifz_is_a_zip_of_the_reqif_and_imports(tmp_path):
    import zipfile
    trace, rep, text = _exported(tmp_path)
    rows = tr.write_exports(trace, rep, tmp_path / "out", "t", ("reqifz",))
    z = Path(rows[0]["path"])
    assert z.name == "t.reqifz" and zipfile.is_zipfile(z)
    with zipfile.ZipFile(z) as zf:
        assert zf.namelist() == ["t.reqif"] and zf.read("t.reqif").decode() == text
    assert tr.write_exports(trace, rep, tmp_path / "o2", "t", ("reqifz",))[0]["sha256"] == \
        rows[0]["sha256"]                                    # deterministic bytes
    from kicad_mcp.traceability.reqif_import import read_reqif_file
    assert tr.import_reqif(read_reqif_file(z))["verifies"] == tr.import_reqif(text)["verifies"]
    out = _call("trace_requirements", {"trace_path": str(tmp_path / "z.trace.json"),
                                       "reqif_path": str(z)})
    assert out["ok"] and "R-2.1" in out["delta"]["added"]
