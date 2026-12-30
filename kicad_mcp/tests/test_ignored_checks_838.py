"""#838 — a check the project set to ``ignore`` did not run, so it is not a pass.

``design_review``, ``verify`` and the fab package's DRC record read the list from
kicad-cli's own report. The kicad-cli half plants a real violation in a clean project
(``examples/phase_8/two_stage_lpf``), shows that it is a finding, then sets its check to
``ignore`` and asks all three again.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest
from silkrein.core import ignored_checks as ic
from silkrein.core.authoring import project_writer
from silkrein.core.erc_severity import erc_completeness
from silkrein.fab import fab_drc
from silkrein.route.rule_view import rules_view
from silkrein.server import design_review as dr
from silkrein.server import review_entry
from silkrein.server.tools import core, fab

LPF = Path(__file__).resolve().parents[1] / "examples/phase_8/two_stage_lpf.kicad_pcb"
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
#: a stub of STAGE1 that ends 0.1 mm from the GND track; its class wants 0.15 mm
STUB = ('(segment (start 108 50.767) (end 108 49.5) (width 0.2) (layer "F.Cu") (net "STAGE1")'
        ' (uuid "00000000-0000-0000-0000-0000000838aa"))')


def _ignored(*keys: str) -> list[dict]:
    return [{"key": k, "description": "prose"} for k in keys]


def _drc(*ignored: str, **lists) -> dict:
    return {"violations": [], "unconnected_items": [], "schematic_parity": [],
            "ignored_checks": _ignored(*ignored), **lists}


# --- the list, no KiCad ----------------------------------------------------------------

def test_what_the_writer_ignores_is_read_from_the_writers_own_tables(tmp_path):
    """Every override an emitted project carries is expected, and nothing else is."""
    project_writer.build_pro(tmp_path / "b.kicad_pro", sheet_uuid="u")
    doc = json.loads((tmp_path / "b.kicad_pro").read_text())
    drc = doc["board"]["design_settings"]["rule_severities"]
    erc = doc["erc"]["rule_severities"]
    assert set(drc.values()) == set(erc.values()) == {"ignore"}
    assert ic.project_ignored_checks(_drc(*drc)) == []
    assert ic.project_ignored_checks({"sheets": [], "ignored_checks": _ignored(*erc)}) == []
    assert ic.project_ignored_checks(_drc(*drc, "clearance")) == ["clearance"]


def test_an_erc_override_does_not_excuse_a_drc_check_and_no_report_names_nothing():
    assert ic.project_ignored_checks(_drc("lib_symbol_issues")) == ["lib_symbol_issues"]
    assert ic.project_ignored_checks({"violations": []}) == []
    assert ic.project_ignored_checks(None) == []


def test_kicads_own_defaults_are_one_table_with_the_rules_view():
    severities = rules_view({})["severities"]
    assert {k for k, v in severities.items() if v == "ignore"} == set(ic.KICAD_IGNORES["drc"])


def test_the_reason_is_one_line_and_the_list_is_whole():
    keys = [f"check_{i}" for i in range(9)]
    got = ic.ignored_fields(_drc(*keys))
    assert got["project_ignored_checks"] == keys
    assert "9 check(s)" in got["reason"]
    assert got["reason"].endswith("check_2 and 6 more")


def test_an_erc_report_with_a_check_off_is_not_clean():
    report = {"sheets": [{"violations": []}], "ignored_checks": _ignored("pin_not_connected")}
    got = erc_completeness(report)
    assert (got["errors"], got["clean"]) == (0, False)
    assert got["project_ignored_checks"] == ["pin_not_connected"]
    report["ignored_checks"] = _ignored("lib_symbol_issues", "single_global_label")
    clean = erc_completeness(report)
    assert clean["clean"] is True
    assert "project_ignored_checks" not in clean


# --- the review's row, no KiCad -----------------------------------------------------------

class _Cli:
    def __init__(self, report: dict):
        self.report = report

    def drc(self, _pcb, report_path=None, rules_from=None):
        return self


def _row(report: dict) -> tuple[dict, dict]:
    review = dr.Review(sch=None, pcb=LPF, cli=_Cli(report))
    table = review_entry.with_unlocks(dr.run(review), review)
    return table["checks"]["drc"], table


def test_a_clean_row_with_a_check_off_is_partly_assessed_and_says_how_to_unlock_it():
    row, table = _row(_drc("clearance"))
    assert row["status"] == "partly_assessed"
    assert "clearance" in table["partly_assessed"]["drc"]
    assert "Violation Severity" in row["unlock"]["input"]
    assert "drc" not in table["passed"]


def test_a_finding_stays_a_finding_and_still_names_the_check_that_is_off():
    row, _table = _row(_drc("clearance", violations=[
        {"type": "track_width", "severity": "error", "description": "d"}]))
    assert (row["status"], row["findings"]) == ("findings", 1)
    assert row["project_ignored_checks"] == ["clearance"]


# --- the fab package's record, no KiCad ------------------------------------------------------

def test_the_fab_record_is_incomplete_and_a_failure_stays_a_failure():
    rec = fab_drc.summarize_drc_report(_drc("clearance"))
    assert (rec["verdict"], rec["complete"]) == ("incomplete", True)
    assert ["clearance" in m for m in fab_drc.findings(rec)] == [True]
    error = [{"type": "track_width", "severity": "error"}]
    rec = fab_drc.summarize_drc_report(_drc("clearance", violations=error))
    assert rec["verdict"] == "fail"
    assert len(fab_drc.findings(rec)) == 2


def test_open_nets_nobody_looked_for_are_not_a_complete_board():
    rec = fab_drc.summarize_drc_report(_drc("unconnected_items"))
    assert (rec["verdict"], rec["complete"]) == ("incomplete", None)


# --- through kicad-cli -----------------------------------------------------------------------

def _stage(home: Path, *, drc: tuple = (), erc: tuple = (), stub: bool = False,
           cut_wires: bool = False) -> Path:
    home.mkdir()
    pcb = home / "b.kicad_pcb"
    for ext in (".kicad_pro", ".kicad_sch", ".kicad_pcb"):
        shutil.copy(LPF.with_suffix(ext), pcb.with_suffix(ext))
    if stub:
        text = pcb.read_text().rstrip()
        pcb.write_text(text[:-1] + STUB + ")\n")
    if cut_wires:
        sch = pcb.with_suffix(".kicad_sch")
        text, n = re.subn(r"\t\(wire\n(?:\t\t.*\n)*?\t\)\n", "", sch.read_text())
        assert n
        sch.write_text(text)
    pro = pcb.with_suffix(".kicad_pro")
    doc = json.loads(pro.read_text())
    doc["board"]["design_settings"]["rule_severities"].update(dict.fromkeys(drc, "ignore"))
    doc.setdefault("erc", {}).setdefault("rule_severities", {}).update(
        dict.fromkeys(erc, "ignore"))
    pro.write_text(json.dumps(doc))
    return pro


@needs_kicad
def test_an_untouched_project_names_nothing_in_any_of_the_three(tmp_path):
    """Also the guard on ``KICAD_IGNORES``: a KiCad with another default shows here."""
    pro = _stage(tmp_path / "p")
    rows = core.design_review(str(pro))["checks"]
    assert (rows["erc"]["status"], rows["drc"]["status"]) == ("pass", "pass")
    got = core.verify(str(pro))
    assert got["erc_completeness"]["clean"] is True
    assert "project_ignored_checks" not in got["erc_completeness"]
    assert "project_ignored_checks" not in got["drc"]
    assert "clean" not in got["drc"]
    assert fab.export_fab_package(str(pro), str(tmp_path / "fab"),
                                  include_3d=False)["drc"]["verdict"] == "pass"


@needs_kicad
def test_a_clearance_error_hidden_by_ignore_is_no_pass_in_any_of_the_three(tmp_path):
    shown = core.design_review(str(_stage(tmp_path / "shown", stub=True)))["checks"]["drc"]
    assert (shown["status"], shown["worst"][0]["type"]) == ("findings", "clearance")

    pro = _stage(tmp_path / "hidden", stub=True, drc=("clearance",))
    row = core.design_review(str(pro))["checks"]["drc"]
    assert (row["status"], row["findings"]) == ("partly_assessed", 0)
    assert row["project_ignored_checks"] == ["clearance"]

    drc = core.verify(str(pro))["drc"]
    assert drc["report"]["counts"]["violations"]["by_severity"].get("error") is None
    assert drc["project_ignored_checks"] == ["clearance"]
    assert drc["clean"] is False            # ``ok`` is the exit code: this refuses it

    got = fab.export_fab_package(str(pro), str(tmp_path / "fab"), include_3d=False,
                                 strict_drc=True)
    assert got["drc"]["verdict"] == "incomplete"
    assert got["drc"]["project_ignored_checks"] == ["clearance"]
    assert row["reason"] == drc["reason"] == got["drc"]["reason"]
    assert got["ok"] is False                               # strict: a finding is an error
    assert any("clearance" in e and "strict_drc" in e for e in got["errors"])
    assert "**INCOMPLETE**" in (tmp_path / "fab" / "README.md").read_text()


@needs_kicad
def test_an_open_pin_hidden_by_ignore_is_no_pass_in_the_review_or_verify(tmp_path):
    off = ("label_dangling", "pin_not_connected", "power_pin_not_driven")
    shown = core.design_review(str(_stage(tmp_path / "shown", cut_wires=True)))
    assert {w["type"] for w in shown["checks"]["erc"]["worst"]} == set(off)

    pro = _stage(tmp_path / "hidden", cut_wires=True, erc=off)
    got = core.design_review(str(pro))
    assert got["checks"]["erc"]["status"] == "partly_assessed"
    assert got["checks"]["erc"]["project_ignored_checks"] == list(off)
    completeness = core.verify(str(pro))["erc_completeness"]
    assert (completeness["errors"], completeness["clean"]) == (0, False)
    assert completeness["project_ignored_checks"] == list(off)


def test_the_design_record_of_a_drc_run_names_a_switched_off_check():
    from silkrein.server import design_record_hooks as hooks

    class _Run:
        def __init__(self, ignored):
            self.report = {"violations": [], "unconnected_items": [],
                           "schematic_parity": [], "ignored_checks": ignored}

    off = hooks._drc_outcome(_Run([{"key": "clearance"}]))
    assert (off["errors"], off["clean"], off["project_ignored_checks"]) == (0, False, ["clearance"])
    assert "clean" not in hooks._drc_outcome(_Run([]))
