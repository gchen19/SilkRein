"""SR-2674 — requirements trace extras: JUnit XML, XLSX, Doorstop input.

* **JUnit XML** (:mod:`kicad_mcp.traceability.junit`): a suite per active
  requirement, a case per current check judged for THAT requirement, failed
  and stale evidence as ``<failure>``, inconclusive and uncovered as
  ``<skipped>``, evidence hashes in the suite's ``<properties>``. Opt-in:
  validated against Jenkins' ``junit-10.xsd`` (``JUNIT_XSD`` + ``xmlschema``)
  and parsed by ``junitparser`` — neither is a dependency.
* **XLSX** (:mod:`kicad_mcp.traceability.xlsx`): the CSV matrix as a workbook
  written with the standard library only; the sheet's cells equal the CSV's.
  Opt-in: ``openpyxl`` and LibreOffice (``soffice``) read it back equal.
* **Doorstop** (:mod:`kicad_mcp.traceability.doorstop_import`): the tree under
  ``datasets/doorstop_2674`` was written by Doorstop 3.2's own API
  (``make_tree.py``; the opt-in ``DOORSTOP_PYTHON`` test re-runs it and
  compares). Doorstop → trace → ReqIF → import keeps ids, text hashes and
  hierarchy.
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import os
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

from kicad_mcp import traceability as tr
from kicad_mcp.traceability import xlsx as XL
from kicad_mcp.traceability.junit import ORPHAN_SUITE

HERE = Path(__file__).resolve().parent
DOORSTOP = HERE / "datasets" / "doorstop_2674"
VERSION = {"package": "kicad_mcp", "version": "0.1.0"}
REQS = [
    {"id": "R-1", "text": "DRC shall be clean.", "verification_method": "analysis"},
    {"id": "R-2", "text": "ERC shall be clean.", "verification_method": "analysis",
     "kind": "erc", "source": "checklist §2"},
    {"id": "R-2.1", "text": 'No <floating> & "unnamed" pins.',
     "verification_method": "test", "parent": "R-2"},
    {"id": "R-3", "text": "Ripple below 50 mV.", "verification_method": "analysis"},
    {"id": "R-4", "text": "Four layers.", "verification_method": "inspection"},
    {"id": "R-5", "text": "Nobody checked this.", "verification_method": "test"},
    {"id": "R-OLD", "text": "Retired.", "verification_method": "test"},
]


def _call(name: str, args: dict) -> dict:
    import kicad_mcp.server as server
    out = asyncio.run(server.mcp._tool_manager.call_tool(name, args))
    return out if isinstance(out, dict) else out[1]


def _rec(trace, path, **kw):
    kw.setdefault("tool_version", VERSION)
    return tr.record_check(trace, path, **kw)


@pytest.fixture
def traced(tmp_path):
    """One check of every state: pass (R-1), fail (R-2.1), stale (R-3: its
    evidence file edited), inconclusive (R-4), uncovered (R-5), an orphan, a
    retired requirement and one verified only through its child (R-2)."""
    trace = tr.new_trace("unit")
    tr.upsert_requirements(trace, [dict(r) for r in REQS])
    tr.upsert_requirements(trace, [], retire=["R-OLD"])
    path = tmp_path / "unit.trace.json"
    _rec(trace, path, tool="verify", result={"ok": True}, verdict_field="ok",
         requirement_ids=["R-1"])
    _rec(trace, path, tool="enhanced_erc_report", result={"floating": 2},
         verdict_field="floating", pass_when={"op": "eq", "value": 0},
         requirement_ids=["R-2.1"])
    stale = _rec(trace, path, tool="analyze_pdn_tool", result={"ripple_mv": 12},
                 verdict_field="ripple_mv", pass_when={"op": "lt", "value": 50},
                 requirement_ids=["R-3"])
    _rec(trace, path, tool="board_summary", result={"layers": 4}, verdict_field="layers",
         requirement_ids=["R-4"])
    _rec(trace, path, tool="check_floating_pins", result={"ok": True}, verdict_field="ok")
    evidence = tr.model.resolve_path(stale["evidence"]["artifacts"][0]["path"], tmp_path)
    evidence.write_text(evidence.read_text() + " ")
    tr.save(trace, path)
    return trace, path, tr.evaluate(trace, path)


# --- JUnit ------------------------------------------------------------------

def _suites(text: str) -> dict[str, ET.Element]:
    root = ET.fromstring(text)
    assert root.tag == "testsuites"
    return {s.get("name"): s for s in root.findall("testsuite")}


def _props(suite: ET.Element) -> dict[str, str]:
    return {p.get("name"): p.get("value") for p in suite.iter("property")}


def test_junit_has_a_suite_per_active_requirement_and_a_case_per_check(traced):
    trace, _path, rep = traced
    text = tr.to_junit(trace, rep)
    root = ET.fromstring(text)
    suites = _suites(text)
    assert list(suites) == ["R-1", "R-2", "R-2.1", "R-3", "R-4", "R-5", ORPHAN_SUITE]
    assert "R-OLD" not in suites                                    # retired: no test

    def outcome(rid):
        (case,) = suites[rid].findall("testcase")
        bad = [c for c in case if c.tag in ("failure", "skipped", "error")]
        return case.get("name"), [(b.tag, b.get("type")) for b in bad]

    assert outcome("R-1") == ("CHK-0001 verify", [])
    assert outcome("R-2.1") == ("CHK-0002 enhanced_erc_report", [("failure", "failed")])
    assert outcome("R-3") == ("CHK-0003 analyze_pdn_tool", [("failure", "stale")])
    assert outcome("R-4") == ("CHK-0004 board_summary", [("skipped", "inconclusive")])
    assert outcome("R-5") == ("no check recorded", [("skipped", "uncovered")])
    assert outcome(ORPHAN_SUITE) == ("CHK-0005 check_floating_pins", [])
    # R-2 is verified only through R-2.1: no case of its own (no double count)
    assert suites["R-2"].findall("testcase") == []
    assert _props(suites["R-2"])["requirement.children"] == "R-2.1"
    assert (root.get("tests"), root.get("failures"), root.get("errors")) == ("6", "2", "0")
    assert root.get("skipped") is None                    # junit-10.xsd has none there
    assert [(s.get("tests"), s.get("failures"), s.get("skipped"))
            for s in suites.values()] == [("1", "0", "0"), ("0", "0", "0"), ("1", "1", "0"),
                                          ("1", "1", "0"), ("1", "0", "1"), ("1", "0", "1"),
                                          ("1", "0", "0")]
    stale = suites["R-3"].find("testcase/failure")
    assert "modified" in stale.get("message")
    assert suites["R-2.1"].find("testcase/failure").get("message") == \
        'floating = 2 (pass when {"op": "eq", "value": 0})'


def test_junit_properties_carry_the_evidence_hashes(traced):
    trace, _path, rep = traced
    suites = _suites(tr.to_junit(trace, rep))
    reqs = {r["id"]: r for r in trace["requirements"]}
    checks = {c["id"]: c for c in trace["checks"]}
    props = _props(suites["R-2.1"])
    assert props["requirement.text"] == 'No <floating> & "unnamed" pins.'
    assert props["requirement.text_sha256"] == reqs["R-2.1"]["text_sha256"]
    assert props["requirement.parent"] == "R-2"
    assert props["requirement.revision"] == "1"
    ev = checks["CHK-0002"]["evidence"]
    assert props["CHK-0002.result_sha256"] == ev["result_sha256"]
    assert props["CHK-0002.artifact.1.path"] == ev["artifacts"][0]["path"]
    assert props["CHK-0002.artifact.1.sha256"] == ev["artifacts"][0]["sha256"]
    assert props["CHK-0002.evidence_state"] == "failed"
    assert _props(suites["R-2"])["requirement.source"] == "checklist §2"
    out = suites["R-2.1"].find("testcase/system-out").text
    assert f"result sha256: {ev['result_sha256']}" in out


def test_junit_judges_a_shared_check_per_requirement(tmp_path):
    trace = tr.new_trace("t")
    tr.upsert_requirements(trace, [dict(r) for r in REQS[:2]])
    path = tmp_path / "t.trace.json"
    _rec(trace, path, tool="verify", result={"ok": True}, verdict_field="ok",
         requirement_ids=["R-1", "R-2"])
    tr.upsert_requirements(trace, [{**REQS[1], "text": "ERC shall be clean, really."}])
    rep = tr.evaluate(trace, path)
    suites = _suites(tr.to_junit(trace, rep))
    assert suites["R-1"].find("testcase/failure") is None       # not revised: passes
    stale = suites["R-2"].find("testcase/failure")
    assert stale.get("type") == "stale" and "r1 → r2" in stale.get("message")


def test_junit_escapes_and_drops_control_characters(tmp_path):
    trace = tr.new_trace("t")
    tr.upsert_requirements(trace, [{"id": "R-1", "text": "a\x01b <&> ]]>",
                                    "verification_method": "test"}])
    rep = tr.evaluate(trace, tmp_path / "t.trace.json")
    props = _props(_suites(tr.to_junit(trace, rep))["R-1"])
    assert props["requirement.text"] == "a�b <&> ]]>"


@pytest.mark.parametrize("bad", ["\x01", "\x0b", "\x1f", "\ud800", "\udfff", "\ufffe", "\uffff"])
def test_every_export_writes_a_character_xml_cannot_hold_as_valid_utf8(tmp_path, bad):
    """#744: a lone surrogate, which a trace file can carry as a JSON escape,
    raised ``UnicodeEncodeError`` in each export. (In a requirement's text it is
    refused earlier, when the text is hashed.)"""
    dirty, clean = f"a{bad}b\t\U0001f600", "a\ufffdb\t\U0001f600"
    trace = tr.new_trace(dirty)
    tr.upsert_requirements(trace, [{"id": "R-1", "text": "t", "kind": dirty, "source": dirty,
                                    "verification_method": "test"}])
    rep = tr.evaluate(trace, tmp_path / "t.trace.json")
    junit = ET.fromstring(tr.to_junit(trace, rep).encode("utf-8"))
    assert clean in {v for el in junit.iter() for v in el.attrib.values()}
    with zipfile.ZipFile(io.BytesIO(tr.to_xlsx(trace, rep))) as zf:
        sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
    assert clean in {t.text for t in sheet.iter(f"{{{_NS['m']}}}t")}
    reqif = ET.fromstring(tr.to_reqif(trace, rep).encode("utf-8"))
    assert "ab\t\U0001f600" in {v for el in reqif.iter() for v in el.attrib.values()}


def test_report_tool_writes_junit_and_xlsx_only_when_asked(traced, tmp_path):
    _trace, path, _rep = traced
    default = _call("report_requirements_trace", {"trace_path": str(path),
                                                  "out_dir": str(tmp_path / "d")})
    assert [e["format"] for e in default["exports"]] == ["csv", "html", "reqif", "reqifz"]
    out = _call("report_requirements_trace", {"trace_path": str(path),
                                              "out_dir": str(tmp_path / "o"),
                                              "formats": ["junit", "xlsx"]})
    names = [Path(e["path"]).name for e in out["exports"]]
    assert names == ["unit.junit.xml", "unit.xlsx"]
    assert ET.parse(out["exports"][0]["path"]).getroot().tag == "testsuites"
    assert zipfile.is_zipfile(out["exports"][1]["path"])


_JUNIT_XSD = os.environ.get("JUNIT_XSD")


@pytest.mark.skipif(not (_JUNIT_XSD and Path(_JUNIT_XSD).is_file()),
                    reason="set JUNIT_XSD to Jenkins' junit-10.xsd (and pip install xmlschema)")
def test_junit_validates_against_jenkins_junit_10_xsd(traced):
    """Opt-in. ``junit-10.xsd`` from jenkinsci/xunit-plugin
    (``src/main/resources/org/jenkinsci/plugins/xunit/types/model/xsd/``,
    MIT). Passed on 2026-11-15 with xmlschema 4.3.2; the first run caught a
    ``skipped`` attribute on ``<testsuites>`` that the schema does not allow."""
    xmlschema = pytest.importorskip("xmlschema")
    trace, _path, rep = traced
    xmlschema.XMLSchema(_JUNIT_XSD).validate(tr.to_junit(trace, rep))


def test_junitparser_reads_the_cases(traced, tmp_path):
    """Opt-in on ``junitparser`` being importable (not a dependency): a real
    JUnit consumer sees the same cases and verdicts. Run with 5.0.3."""
    junitparser = pytest.importorskip("junitparser")
    trace, _path, rep = traced
    f = tmp_path / "t.junit.xml"
    f.write_text(tr.to_junit(trace, rep), encoding="utf-8")
    got = {(s.name, c.name): [type(r).__name__ for r in c.result]
           for s in junitparser.JUnitXml.fromfile(str(f)) for c in s}
    assert got == {("R-1", "CHK-0001 verify"): [],
                   ("R-2.1", "CHK-0002 enhanced_erc_report"): ["Failure"],
                   ("R-3", "CHK-0003 analyze_pdn_tool"): ["Failure"],
                   ("R-4", "CHK-0004 board_summary"): ["Skipped"],
                   ("R-5", "no check recorded"): ["Skipped"],
                   (ORPHAN_SUITE, "CHK-0005 check_floating_pins"): []}


# --- XLSX -------------------------------------------------------------------

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _sheet_rows(data: bytes) -> list[list[str]]:
    """Read our own sheet back with the standard library (cells by reference,
    so a skipped empty cell lands in its column)."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        root = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
    width = len(tr.exports.CSV_COLUMNS)
    rows = []
    for row in root.find("m:sheetData", _NS):
        line = [""] * width
        for c in row:
            letters = "".join(ch for ch in c.get("r") if ch.isalpha())
            col = 0
            for ch in letters:
                col = col * 26 + ord(ch) - 64
            line[col - 1] = "".join(t.text or "" for t in c.iter(f"{{{_NS['m']}}}t"))
        rows.append(line)
    return rows


def test_xlsx_cells_equal_the_csv(traced):
    trace, _path, rep = traced
    data = tr.to_xlsx(trace, rep)
    want = list(csv.reader(io.StringIO(tr.to_csv(trace, rep))))
    assert _sheet_rows(data) == want
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert sorted(zf.namelist()) == sorted([
            "[Content_Types].xml", "_rels/.rels", "xl/workbook.xml",
            "xl/_rels/workbook.xml.rels", "xl/styles.xml", "xl/worksheets/sheet1.xml"])
        for name in zf.namelist():
            ET.fromstring(zf.read(name))                        # every part is XML
    assert tr.to_xlsx(trace, rep) == data                      # deterministic bytes


def test_xlsx_cuts_an_over_long_cell_and_drops_control_characters():
    data = XL.xlsx_bytes(["a", "b"], [["x" * 40000, "p\x07q"]])
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        root = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
    cells = [("".join(t.text for t in c.iter(f"{{{_NS['m']}}}t")))
             for c in root.iter(f"{{{_NS['m']}}}c")]
    assert cells[0:2] == ["a", "b"]
    assert len(cells[2]) == XL.CELL_LIMIT and cells[2].endswith("…[truncated]")
    assert cells[3] == "p�q"
    assert XL._column(0) == "A" and XL._column(25) == "Z" and XL._column(26) == "AA"


def test_openpyxl_reads_the_workbook_back_equal(traced, tmp_path):
    """Opt-in on ``openpyxl`` (not a dependency). Run with 3.1.5."""
    openpyxl = pytest.importorskip("openpyxl")
    trace, _path, rep = traced
    f = tmp_path / "t.xlsx"
    f.write_bytes(tr.to_xlsx(trace, rep))
    ws = openpyxl.load_workbook(f).active
    got = [["" if v is None else v for v in r] for r in ws.iter_rows(values_only=True)]
    assert ws.title == XL.SHEET_NAME and ws.freeze_panes == "A2"
    assert got == list(csv.reader(io.StringIO(tr.to_csv(trace, rep))))


_SOFFICE = shutil.which("soffice") or shutil.which("libreoffice")


@pytest.mark.skipif(not _SOFFICE, reason="LibreOffice (soffice) is not installed")
def test_libreoffice_converts_the_workbook_to_the_same_csv(traced, tmp_path):
    trace, _path, rep = traced
    f = tmp_path / "t.xlsx"
    f.write_bytes(tr.to_xlsx(trace, rep))
    done = subprocess.run(
        [_SOFFICE, "--headless", f"-env:UserInstallation=file://{tmp_path / 'lo'}",
         "--convert-to", "csv:Text - txt - csv (StarCalc):44,34,76", "--outdir",
         str(tmp_path / "csv"), str(f)],
        capture_output=True, text=True, timeout=300, check=False, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done.stdout + done.stderr
    got = list(csv.reader(io.StringIO((tmp_path / "csv" / "t.csv").read_text("utf-8"))))
    assert got == list(csv.reader(io.StringIO(tr.to_csv(trace, rep))))


# --- Doorstop ---------------------------------------------------------------

def test_doorstop_tree_imports_by_the_stated_rules():
    with pytest.raises(tr.TraceError, match="HW002: no verification method"):
        tr.import_doorstop(DOORSTOP)
    got = tr.import_doorstop(DOORSTOP, default_method="test")
    assert got["requirements"] == [
        {"id": "SYS002", "text": "The board shall run from 5 V ± 5 %.",
         "rationale": "USB supply", "verification_method": "test"},
        {"id": "SYS003", "text": "Ripple shall stay below 50 mV\nat full load (§3).",
         "kind": "pdn", "parameters": {"ripple_mv": 50}, "verification_method": "analysis"},
        {"id": "SYS004", "text": "Old requirement.", "verification_method": "inspection"},
        {"id": "HW001", "text": "LDO output capacitor >= 10 uF.", "parent": "SYS002",
         "verification_method": "inspection"},
        {"id": "HW002", "text": "Bulk capacitor ESR below 20 mOhm.", "parent": "SYS002",
         "verification_method": "test"}]
    assert got["retired"] == ["SYS004"]
    assert got["skipped"] == [{"uid": "SYS001", "reason": "normative: false (heading or note)"}]
    assert got["extra_links"] == [{"id": "HW002", "parent": "SYS002", "not_kept": ["SYS003"]}]
    assert got["documents"] == [{"prefix": "SYS", "parent": None, "items": 4},
                                {"prefix": "HW", "parent": "SYS", "items": 2}]


def test_doorstop_to_trace_to_reqif_and_back_keeps_ids_hashes_and_hierarchy(tmp_path):
    got = tr.import_doorstop(DOORSTOP, default_method="test")
    trace = tr.new_trace("from doorstop")
    tr.upsert_requirements(trace, got["requirements"])
    tr.upsert_requirements(trace, [], retire=got["retired"])
    rep = tr.evaluate(trace, tmp_path / "d.trace.json")
    back = tr.import_reqif(tr.to_reqif(trace, rep))
    again = tr.new_trace("again")
    tr.upsert_requirements(again, back["requirements"])
    tr.upsert_requirements(again, [], retire=back["retired"])

    def shape(t):
        return [(r["id"], r["text_sha256"], r.get("parent"), r["status"])
                for r in t["requirements"]]

    assert shape(again) == shape(trace)
    assert [r["id"] for r in trace["requirements"]] == \
        ["SYS002", "SYS003", "SYS004", "HW001", "HW002"]
    assert {r["id"]: r.get("parent") for r in trace["requirements"]}["HW001"] == "SYS002"


def test_trace_requirements_reads_a_doorstop_tree_through_the_seam(tmp_path):
    path = str(tmp_path / "d.trace.json")
    refused = _call("trace_requirements", {"trace_path": path,
                                           "doorstop_dir": str(DOORSTOP)})
    assert refused["ok"] is False and "HW002: no verification method" in json.dumps(refused)
    out = _call("trace_requirements", {"trace_path": path, "doorstop_dir": str(DOORSTOP),
                                       "default_method": "test"})
    assert out["ok"] and out["delta"]["added"] == ["SYS002", "SYS003", "SYS004", "HW001",
                                                   "HW002"]
    assert out["delta"]["retired"] == ["SYS004"]
    assert out["skipped"] == [{"doorstop": "SYS001",
                               "reason": "normative: false (heading or note)"}]
    assert out["doorstop_extra_links"] == [{"id": "HW002", "parent": "SYS002",
                                            "not_kept": ["SYS003"]}]
    again = _call("trace_requirements", {"trace_path": path, "doorstop_dir": str(DOORSTOP),
                                         "default_method": "test"})
    # SYS004 is still inactive in the tree: unchanged, not "reactivated + retired"
    assert sorted(again["delta"]["unchanged"]) == ["HW001", "HW002", "SYS002", "SYS003",
                                                   "SYS004"]
    assert again["delta"]["reactivated"] == again["delta"]["retired"] == []
    assert [r["status"] for r in again["requirements"] if r["id"] == "SYS004"] == ["retired"]


def _tree(tmp_path: Path, items: dict[str, str], settings: str = "") -> Path:
    doc = tmp_path / "tree" / "reqs"
    doc.mkdir(parents=True)
    (doc / ".doorstop.yml").write_text(f"settings:\n  prefix: REQ\n  sep: ''\n{settings}")
    for uid, body in items.items():
        (doc / f"{uid}.yml").write_text(body, encoding="utf-8")
    return tmp_path / "tree"


def test_doorstop_refusals_name_the_problem(tmp_path):
    with pytest.raises(tr.TraceError, match="not a directory"):
        tr.import_doorstop(tmp_path / "nope")
    (tmp_path / "empty").mkdir()
    with pytest.raises(tr.TraceError, match=r"no Doorstop document \(\.doorstop\.yml\)"):
        tr.import_doorstop(tmp_path / "empty")
    md = _tree(tmp_path / "md", {}, "  itemformat: markdown\n")
    with pytest.raises(tr.TraceError, match="only itemformat: yaml"):
        tr.import_doorstop(md)
    dangling = _tree(tmp_path / "dl", {
        "REQ001": "text: Heading\nnormative: false\n",
        "REQ002": "text: Child\nlinks:\n- REQ001: null\nverification_method: test\n"})
    with pytest.raises(tr.TraceError, match="REQ002: links to REQ001, which is not a "
                                            "requirement"):
        tr.import_doorstop(dangling)
    with pytest.raises(tr.TraceError, match="default verification method 'x'"):
        tr.import_doorstop(dangling, default_method="x")


def test_doorstop_odd_uids_and_plain_string_links(tmp_path):
    tree = _tree(tmp_path, {
        "1-top": "text: Top\nverification_method: test\nlevel: 2\n",
        "REQ002": "text: '  Under  '\nlinks:\n- 1-top\nlevel: '1.10'\n"
                  "verification_method: analysis\nparameters: 3\n",
        "REQ003": "uid: Custom\ntext: Renamed in the file\nlevel: 1.2\n"
                  "verification_method: test\n"})
    got = tr.import_doorstop(tree, id_prefix="D")
    assert [(r["id"], r["text"], r.get("parent"), r.get("parameters"))
            for r in got["requirements"]] == [
        ("Custom", "Renamed in the file", None, None),          # level 1.2 < 1.10
        ("REQ002", "Under", "D-1-top", {"doorstop": 3}),
        ("D-1-top", "Top", None, None)]


_DOORSTOP_PY = os.environ.get("DOORSTOP_PYTHON")


@pytest.mark.skipif(not _DOORSTOP_PY, reason="set DOORSTOP_PYTHON to a python with doorstop")
def test_real_doorstop_writes_the_committed_tree(tmp_path):
    """Opt-in: Doorstop's own API (``make_tree.py``, run with Doorstop 3.2 on
    2026-11-15) writes byte-for-byte the item files committed here, and its
    ``tree.validate()`` accepts the tree — so the fixture is real Doorstop
    output, not a hand-written imitation."""
    out = tmp_path / "tree"
    done = subprocess.run([_DOORSTOP_PY, "-I", str(DOORSTOP / "make_tree.py"), str(out)],
                          capture_output=True, text=True, timeout=300, check=False,
                          stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "valid: True" in done.stdout
    mine = sorted(p.relative_to(DOORSTOP / "reqs") for p in (DOORSTOP / "reqs").rglob("*")
                  if p.is_file())
    theirs = sorted(p.relative_to(out / "reqs") for p in (out / "reqs").rglob("*")
                    if p.is_file())
    assert mine == theirs
    for rel in mine:
        assert (out / "reqs" / rel).read_bytes() == (DOORSTOP / "reqs" / rel).read_bytes()
    assert tr.import_doorstop(out, default_method="test") == \
        tr.import_doorstop(DOORSTOP, default_method="test")
