"""#967 — a named person can accept ONE check a project weakened, and nothing more.

Every surface that grades ERC or DRC is asked about the same project
(:func:`_everyone`) and they must say the same: the ``design_review`` row, ``verify``, the
``verify`` and ``fab`` commands' line, the fab package's DRC verdict, and the design record.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest
from silkrein.analysis import design_records as records
from silkrein.core import check_waivers as cw
from silkrein.core import ignored_checks as ic
from silkrein.core.erc_severity import erc_completeness
from silkrein.fab import fab_drc
from silkrein.server import design_review as dr
from silkrein.server import review_entry
from silkrein.server.command.verdict import judge
from silkrein.server.tools import core, fab

from tests.test_ignored_checks_838 import _Cli, _drc, _ignored, _stage, needs_kicad
from tests.test_lowered_checks_900 import OPEN_PINS, _rule, _set
from tests.test_lowered_checks_900 import _project as _rule_files

WHO = {"by": "Reviewer A", "reason": "the stub is a test structure"}
CLEARANCE = {"check": "clearance", **WHO}
RULE = {"check": "rule quiet", **WHO}
JUDGED = {"status": "no_findings", "checks": {}}
#: one word per surface -> what they all mean
WORDS = {"pass": "pass", "CLEAN": "pass", True: "pass",
         "waived": "waived", "pass_with_waivers": "waived", "PASS WITH WAIVERS": "waived",
         "partly_assessed": "open", "incomplete": "open", "INCOMPLETE": "open",
         "findings": "found", "fail": "found", "FINDINGS": "found"}



def _project(home: Path, **kw) -> Path:
    """The rule files of a board ``b``, and a board with one part on it: the review reads
    the file to tell a board with nothing placed from one that passed."""
    pcb = _rule_files(home, **kw)
    pcb.write_text('(kicad_pcb (footprint "R_0603" (at 10 10)))\n')
    return pcb


def _keep(pro: Path, kind: str, *rows: dict) -> None:
    """A review's record that accepts ``rows``, written without running one."""
    project = records.project_of(pro)
    records.put_entry(project, records.entry(
        project, "design_review", path=None, written_by="design_review",
        outcome={"verdict": "incomplete", cw.WAIVED: {kind: list(rows)}}))


def _held(waiver: dict, severity: str, **more) -> dict:
    return {**waiver, "severity": severity, **more}


# --- what one waiver covers, no KiCad ------------------------------------------------------

def test_a_waiver_covers_the_one_check_it_names_at_the_severity_it_was_given_for(tmp_path):
    pcb = _project(tmp_path, drc={"track_width": "warning"})
    _keep(pcb, "drc", _held(CLEARANCE, "ignore"))
    got = ic.ignored_fields(_drc("clearance", "creepage"), pcb)
    assert (got[ic.KEY], got[ic.LOWERED]) == (["creepage"], ["track_width"])
    assert got[cw.WAIVED] == [_held(CLEARANCE, "ignore")]
    assert "clearance" not in got["reason"]
    # turned down another way since: named again
    pcb = _project(tmp_path, drc={"clearance": "warning"})
    got = ic.ignored_fields(_drc(), pcb)
    assert (got[ic.LOWERED], cw.WAIVED in got) == (["clearance"], False)


def test_a_waiver_for_a_rule_holds_for_that_rules_text_and_not_for_a_check(tmp_path):
    pcb = _project(tmp_path, rules=_rule("ignore", name="clearance"))
    named = {"check": "rule clearance", **WHO}
    given = ic.ignored_fields(_drc(), pcb, [named])[cw.WAIVED]
    _keep(pcb, "drc", *given)
    assert set(ic.ignored_fields(_drc(), pcb)) == {cw.WAIVED}
    # the DRC check of the same name is another matter
    assert ic.ignored_fields(_drc("clearance"), pcb)[ic.KEY] == ["clearance"]
    dru = pcb.with_suffix(".kicad_dru")
    dru.write_text("# a note\n" + dru.read_text().replace("\n\t", "  "))
    assert set(ic.ignored_fields(_drc(), pcb)) == {cw.WAIVED}
    text = dru.read_text()
    for a, b in (("0.15mm", "0.05mm"), ("STAGE1", "*"), ("severity ignore", "severity warning")):
        dru.write_text(text.replace(a, b))
        assert set(ic.ignored_fields(_drc(), pcb)[ic.RULES]) == {"clearance"}, b
    dru.write_text(text + _rule("ignore", name="clearance"))        # a second of that name
    assert ic.RULES in ic.ignored_fields(_drc(), pcb)


@pytest.mark.parametrize("row", [
    {"check": "clearance", "severity": "ignore"},
    {**CLEARANCE, "severity": "ignore", "by": " "},
    {**CLEARANCE, "severity": "ignore", "reason": None},
    CLEARANCE, "clearance", None])
def test_a_record_that_names_nobody_waives_nothing(tmp_path, row):
    pcb = _project(tmp_path)
    _keep(pcb, "drc", row)
    assert ic.ignored_fields(_drc("clearance"), pcb)[ic.KEY] == ["clearance"]


@pytest.mark.parametrize("text", ["", "[]", '{"outcome": 3}', '{"outcome": {"waived_checks": []}}'])
def test_a_record_nobody_can_read_waives_nothing(tmp_path, text):
    pcb = _project(tmp_path)
    _keep(pcb, "drc", _held(CLEARANCE, "ignore"))
    (records.project_of(pcb).index / "design_review.json").write_text(text)
    assert ic.ignored_fields(_drc("clearance"), pcb)[ic.KEY] == ["clearance"]


def test_an_erc_waiver_does_not_cover_the_drc_check_of_the_same_name(tmp_path):
    pcb = _project(tmp_path)
    row = _held({"check": "unresolved_variable", **WHO}, "ignore")
    _keep(pcb, "erc", row)
    assert ic.ignored_fields(_drc("unresolved_variable"), pcb)[ic.KEY] == ["unresolved_variable"]
    erc = {"sheets": [], "ignored_checks": _ignored("unresolved_variable")}
    assert erc_completeness(erc, pcb.with_suffix(".kicad_sch"))[cw.WAIVED] == [row]


ERROR = [{"type": "clearance", "severity": "error", "items": []}]


def test_a_real_error_stays_one_under_a_waiver(tmp_path):
    pcb = _project(tmp_path)
    _keep(pcb, "drc", _held({"check": "creepage", **WHO}, "ignore"))
    report = _drc("creepage", violations=ERROR)
    rec = fab_drc.summarize_drc_report(report, pcb)
    assert (rec["verdict"], len(fab_drc.findings(rec))) == ("fail", 1)
    assert "verdict" not in ic.unclean_fields(report, pcb)
    row = dr._drc(dr.Review(sch=None, pcb=pcb, cli=_Cli(report)))
    assert (row["status"], row["findings"]) == ("findings", 1)
    for more in ({"unconnected_items": [{"items": []}]},
                 {"schematic_parity": [{"type": "x", "severity": "error"}]}):
        bad = {**_drc("creepage"), **more}
        assert fab_drc.summarize_drc_report(bad, pcb)["verdict"] == "fail"
        assert "verdict" not in ic.unclean_fields(bad, pcb)


def test_an_accepted_unconnected_items_still_leaves_completeness_unknown(tmp_path):
    pcb = _project(tmp_path)
    _keep(pcb, "drc", _held({"check": "unconnected_items", **WHO}, "ignore"))
    rec = fab_drc.summarize_drc_report(_drc("unconnected_items"), pcb)
    assert (rec["verdict"], rec["complete"]) == ("pass_with_waivers", None)


def test_the_bundle_is_told_who_accepted_what_and_that_is_no_finding(tmp_path):
    pcb = _project(tmp_path)
    _keep(pcb, "drc", _held(CLEARANCE, "ignore"))
    rec = fab_drc.summarize_drc_report(_drc("clearance"), pcb)
    assert fab_drc.findings(rec) == []
    (note,) = fab_drc.waiver_notes(rec)
    assert all(word in note for word in ("clearance", "ignore", *WHO.values()))


# --- what a review refuses ------------------------------------------------------------------

def _sheet(pcb: Path) -> Path | None:
    sch = pcb.with_suffix(".kicad_sch")
    return sch if sch.is_file() else None


def _review(pcb: Path, report: dict, **waivers) -> dict:
    return dr.run(dr.Review(sch=_sheet(pcb), pcb=pcb, cli=_Cli(report), waivers=waivers))


@pytest.mark.parametrize(("waiver", "said"), [
    ({"check": "track_width", **WHO}, "'track_width' is not a check this project weakens"),
    ({"check": "quiet", **WHO}, "weakened now: 'clearance', 'rule quiet'"),
    ({"check": "clearance", "reason": "r"}, '"by": "<name>"'),
    ({"check": "clearance", "by": "A", "reason": " "}, '"reason": "<why>"'),
    ({"check": " ", **WHO}, "drc cannot be waived"),
    (WHO, "drc cannot be waived"),
    ("clearance", "drc cannot be waived"),
    (None, "drc cannot be waived"),
    ([CLEARANCE, WHO], "drc cannot be waived"),
])
def test_a_waiver_that_names_nothing_weakened_or_nobody_is_refused(tmp_path, waiver, said):
    pcb = _project(tmp_path, rules=_rule("ignore"))
    got = _review(pcb, _drc("clearance"), drc=waiver)
    assert (got["ok"], "verdict" in got) == (False, False)
    assert said in got["reason"]


def test_a_waiver_for_a_row_that_did_not_run_is_refused(tmp_path):
    got = _review(_project(tmp_path), _drc(), erc={"check": "pin_not_driven", **WHO})
    assert (got["ok"], "erc did not run" in got["reason"]) == (False, True)


def test_the_row_offers_the_waiver_in_the_form_the_review_takes(tmp_path):
    for report, rules in ((_drc("clearance"), None), (_drc(), _rule("ignore"))):
        pcb = _project(tmp_path, rules=rules or "")
        pcb.with_suffix(".kicad_sch").write_text("(kicad_sch)\n")   # compared with a sheet
        review = dr.Review(sch=_sheet(pcb), pcb=pcb, cli=_Cli(report))
        unlock = review_entry._unlock("drc", dr._drc(review), review_entry._Facts(review))
        given = json.loads(json.dumps(unlock["or_accept_each"]["waivers"]))
        got = _review(pcb, report, **given)
        assert got["checks"]["drc"]["status"] == "waived"
        assert given["drc"][0]["check"] in str(got["waived"]["drc"])


# --- every surface, through kicad-cli ----------------------------------------------------------

def _everyone(pro: Path, out: Path, kind: str = "drc") -> dict[str, tuple[str, list]]:
    """``{surface: (pass | waived | open | found, the accepted checks)}``."""
    records.project_of(pro).index.mkdir(parents=True, exist_ok=True)
    review = core.design_review(str(pro))
    row, said = review["checks"][kind], {}
    said["design_review"] = (row["status"],
                             (review.get("waived") or {}).get(kind) or row.get(cw.WAIVED))
    checked = core.verify(str(pro))
    block = checked["erc_completeness" if kind == "erc" else "drc"]
    if kind == "erc":
        word = "findings" if block["errors"] else block.get("verdict", block["clean"])
    else:
        failed = block["parity_findings"] or ic.drc_failed(
            {k: v for k, v in block["report"].items() if isinstance(v, list)})
        word = "findings" if failed else block.get("verdict", block.get("clean", True))
    said["verify"] = (word or "incomplete", block.get(cw.WAIVED))
    # the fixture's drawing and the other half of verify are not the subject
    other = {"erc_completeness": {"errors": 0}} if kind == "drc" else {
        "drc": {"ok": True, "report": {k: [] for k in (
            "violations", "unconnected_items", "schematic_parity")}}}
    alone = json.loads(json.dumps({**checked, "bring_up": JUDGED, "legibility": JUDGED, **other}))
    word, why, _code = judge("verify", alone)
    said["verify command"] = (word, _named_in(why, block))
    index = records.read_index(records.project_of(pro))[0]
    kept = index[kind]["outcome"]
    word = kept.get("verdict", kept.get("clean", True)) or "incomplete"
    if kept["errors"] or kept.get("unconnected") or kept.get("parity_findings"):
        word = "findings"
    said["design record"] = (word, kept.get(cw.WAIVED))
    if kind == "drc":
        got = fab.export_fab_package(str(pro), str(out), include_3d=False)
        said["fab package"] = (got["drc"]["verdict"], got["drc"].get(cw.WAIVED))
        word, why, _code = judge("export_fab_package", {**got, "gerber_layers": {}})
        said["fab command"] = (word, _named_in(why, got["drc"]))
        kept = records.read_index(records.project_of(pro))[0]["fab_package"]["outcome"]
        said["fab record"] = (kept["drc"], kept.get(cw.WAIVED))
    return {name: (WORDS[word], waived or []) for name, (word, waived) in said.items()}


def _named_in(why: str, block: dict) -> list:
    """The accepted checks a command's line names, with who."""
    return [w for w in block.get(cw.WAIVED) or () if f"{w['check']} ({w['by']})" in why]


def _agree(pro: Path, out: Path, word: str, waived: list[str], kind: str = "drc") -> None:
    said = _everyone(pro, out, kind)
    assert {k: v[0] for k, v in said.items()} == dict.fromkeys(said, word)
    names = [(c, *WHO.values()) for c in waived]
    for surface, (_word, kept) in said.items():
        assert [(w["check"], w["by"], w["reason"]) for w in kept] == names, surface


@needs_kicad
@pytest.mark.parametrize("how", ["off", "lowered", "rule"])
def test_every_surface_says_the_same_before_with_and_without_the_waiver(tmp_path, how):
    pro = _stage(tmp_path / "p", stub=True, drc=("clearance",) if how == "off" else ())
    if how == "lowered":
        _set(pro, "drc", {"clearance": "warning"})
    if how == "rule":
        pro.with_suffix(".kicad_dru").write_text("(version 1)\n" + _rule("ignore"))
    waiver = RULE if how == "rule" else CLEARANCE
    _agree(pro, tmp_path / "a", "open", [])

    got = core.design_review(str(pro), waivers={"drc": waiver})
    assert (got["checks"]["drc"]["status"], got["design_records"]["recorded"]) == ("waived", True)
    index = records.read_index(records.project_of(pro))[0]          # before anybody else ran
    assert index["drc"]["outcome"]["verdict"] == "pass_with_waivers"
    assert index["design_review"]["outcome"]["waived"]["drc"] == got["waived"]["drc"]
    _agree(pro, tmp_path / "b", "waived", [waiver["check"]])        # nobody was told again

    core.design_review(str(pro), waivers={"drc": []})
    index = records.read_index(records.project_of(pro))[0]
    assert cw.WAIVED not in index["drc"]["outcome"]
    assert cw.WAIVED not in index["design_review"]["outcome"]
    _agree(pro, tmp_path / "c", "open", [])


@needs_kicad
@pytest.mark.parametrize("then", ["second", "error"])
def test_every_surface_sees_what_the_waiver_does_not_cover(tmp_path, then):
    pro = _stage(tmp_path / "p", stub=True)
    _set(pro, "drc", {"creepage": "ignore"} if then == "error" else {"clearance": "ignore"})
    waiver = {**CLEARANCE, "check": "creepage"} if then == "error" else CLEARANCE
    core.design_review(str(pro), waivers={"drc": waiver})
    if then == "second":
        _set(pro, "drc", {"track_width": "warning"})
    _agree(pro, tmp_path / "a", "open" if then == "second" else "found", [waiver["check"]])


@needs_kicad
def test_every_surface_agrees_about_a_board_that_differs_from_its_schematic(tmp_path):
    """#972: the ``verify`` command called each parity warning a finding, and nobody else did.
    The fixture's own ten (six renamed pads, four symbols that name no footprint) are none."""
    pro = _stage(tmp_path / "p")
    _agree(pro, tmp_path / "a", "pass", [])
    pcb = pro.with_suffix(".kicad_pcb")
    text = pcb.read_text()
    pcb.write_text(text.replace('"Value" "', '"Value" "not ', 1))            # a warning
    assert pcb.read_text() != text
    _agree(pro, tmp_path / "b", "found", [])
    pcb.write_text(text)
    _set(pro, "drc", {"net_conflict": "error"})       # a project that wants the names too
    _agree(pro, tmp_path / "c", "found", [])


@needs_kicad
def test_every_surface_agrees_about_a_routed_copy(tmp_path):
    """Its records are those of the board it was routed from."""
    pro = _stage(tmp_path / "p", stub=True, drc=("clearance",))
    for ext in (".kicad_pro", ".kicad_pcb"):
        shutil.copy(pro.with_suffix(ext), pro.with_name(f"b.routed{ext}"))
    routed = pro.with_name("b.routed.kicad_pcb")
    core.design_review(str(routed), waivers={"drc": CLEARANCE})
    assert [p.name for p in pro.parent.glob("*.records")] == ["b.kicad_mcp.records"]
    _agree(routed, tmp_path / "a", "waived", ["clearance"])
    _agree(pro, tmp_path / "b", "waived", ["clearance"])


@needs_kicad
def test_every_surface_agrees_about_erc(tmp_path):
    pro = _stage(tmp_path / "p", cut_wires=True)
    _set(pro, "erc", dict.fromkeys(OPEN_PINS, "warning"))
    first, *rest = [{"check": c, **WHO} for c in OPEN_PINS]
    core.design_review(str(pro), waivers={"erc": first})
    _agree(pro, tmp_path / "a", "open", [first["check"]], "erc")
    core.design_review(str(pro), waivers={"erc": rest})      # joins the first
    _agree(pro, tmp_path / "b", "waived", list(OPEN_PINS), "erc")
    _set(pro, "erc", {"label_dangling": "error"})
    _agree(pro, tmp_path / "c", "found", [c for c in OPEN_PINS if c != "label_dangling"], "erc")


@needs_kicad
def test_strict_drc_takes_an_accepted_check_and_still_says_it(tmp_path):
    pro = _stage(tmp_path / "p", drc=("clearance",))
    core.design_review(str(pro), waivers={"drc": CLEARANCE})
    got = fab.export_fab_package(str(pro), str(tmp_path / "f"), include_3d=False, strict_drc=True)
    assert not [e for e in got["errors"] if "DRC" in e]
    assert any("Reviewer A" in w for w in got["warnings"])
    assert "**PASS_WITH_WAIVERS**" in (tmp_path / "f/README.md").read_text()
    manifest = json.loads((tmp_path / "f/manifest.json").read_text())
    assert manifest["drc"][cw.WAIVED][0]["reason"] == WHO["reason"]


@needs_kicad
def test_a_waiver_that_cannot_be_kept_is_refused(tmp_path, monkeypatch):
    """The review would else say ``waived`` and ``verify`` would not."""
    pro = _stage(tmp_path / "p", drc=("clearance",))
    monkeypatch.setattr(records, "_write_json", lambda *_a: (_ for _ in ()).throw(
        OSError("read-only")))
    got = core.design_review(str(pro), waivers={"drc": CLEARANCE})
    assert (got["ok"], "checks" in got) == (False, False)
    assert "read-only" in got["reason"]


@needs_kicad
def test_a_refused_waiver_starts_no_record_and_a_board_with_its_own_is_named(tmp_path):
    pro = _stage(tmp_path / "p", erc=("pin_not_connected",))
    waiver = {"check": "pin_not_connected", **WHO}
    core.design_review(str(pro), waivers={"erc": {**waiver, "check": "clearance"}})
    assert not list(pro.parent.glob("*.records"))
    for ext in (".kicad_pro", ".kicad_pcb"):
        shutil.copy(pro.with_suffix(ext), pro.with_name(f"b.routed{ext}"))
    routed = pro.with_name("b.routed.kicad_pcb")
    records.Project(pro.parent, "b.routed").index.mkdir(parents=True)
    got = core.design_review(str(routed), waivers={"erc": waiver})
    assert (got["ok"], bool(re.search("review b itself", got["reason"]))) == (False, True)


def test_a_waived_check_does_not_pass_a_board_that_was_compared_with_no_schematic(tmp_path):
    """The waiver is on record, and the row is still not a pass: the two gaps are separate."""
    pcb = _project(tmp_path, rules="")
    got = _review(pcb, _drc("clearance"), drc={"check": "clearance", **WHO})
    row = got["checks"]["drc"]
    assert (row["status"], got["verdict"]) == ("partly_assessed", "incomplete")
    assert "not compared with a schematic" in row["reason"]
    assert row["waiver"][0]["check"] == "clearance"
