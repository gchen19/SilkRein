"""#900 — a check lowered to ``warning``, or turned down by a custom rule, is no pass.

#838 named the checks a project set to ``ignore``. Two neighbours read as a pass: an error
the project's severities call a warning, and a ``.kicad_dru`` rule with ``(severity ignore)``
or ``(severity warning)``. The kicad-cli half plants the same violations as
``test_ignored_checks_838`` and hides them these two ways.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from silkrein.core import ignored_checks as ic
from silkrein.core.authoring import project_writer
from silkrein.core.erc_severity import erc_completeness
from silkrein.route.rule_view import rules_view
from silkrein.server import design_record_hooks as hooks
from silkrein.server import design_record_writers as writers
from silkrein.server import design_review as dr
from silkrein.server import review_entry
from silkrein.server.command.verdict import judge
from silkrein.server.tools import core, fab

from tests.test_ignored_checks_838 import LPF, _Cli, _drc, _ignored, _stage, needs_kicad
from tests.test_stale_build_rules_798 import CI, _build, _spec

DEFAULTS = json.loads((Path(__file__).parent / "datasets/kicad_default_severities.json")
                      .read_text())
OPEN_PINS = ("label_dangling", "pin_not_connected", "power_pin_not_driven")


def _rule(severity: str, constraint: str = "clearance (min 0.15mm)", name: str = '"quiet"') -> str:
    return (f"(rule {name}\n\t(severity {severity})\n\t(condition \"A.NetName == 'STAGE1'\")\n"
            f"\t(constraint {constraint}))\n")


def _project(home: Path, *, drc: dict | None = None, erc: dict | None = None,
             rules: str | None = None) -> Path:
    """The rule files of a board ``b`` that is not there itself."""
    pcb = home / "b.kicad_pcb"
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({
        "board": {"design_settings": {"rule_severities": drc or {}}},
        "erc": {"rule_severities": erc or {}}}))
    if rules is not None:
        pcb.with_suffix(".kicad_dru").write_text("(version 1)\n" + rules)
    return pcb


# --- KiCad's defaults -------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["drc", "erc"])
def test_the_tables_are_what_kicad_wrote_into_an_empty_project(kind):
    for level, table in (("error", ic.KICAD_ERRORS), ("ignore", ic.KICAD_IGNORES)):
        assert {k for k, v in DEFAULTS[kind].items() if v == level} == set(table[kind])
    if kind == "drc":
        assert rules_view({})["severities"] == DEFAULTS["drc"]


def test_the_installed_kicad_still_writes_those_drc_defaults(tmp_path):
    python = "/usr/bin/python3"
    if not Path(python).exists() or subprocess.run(
            [python, "-c", "import pcbnew"], capture_output=True, stdin=subprocess.DEVNULL,
            check=False).returncode:
        pytest.skip("no pcbnew")
    pcb = tmp_path / "b.kicad_pcb"
    shutil.copy(LPF, pcb)
    pcb.with_suffix(".kicad_pro").write_text("{}")
    save = ("import pcbnew, sys; b = pcbnew.LoadBoard(sys.argv[1]); "
            "pcbnew.GetSettingsManager().SaveProject()")
    subprocess.run([python, "-c", save, str(pcb)], check=True, capture_output=True,
                   stdin=subprocess.DEVNULL)
    got = json.loads(pcb.with_suffix(".kicad_pro").read_text())
    assert got["board"]["design_settings"]["rule_severities"] == DEFAULTS["drc"]


def test_a_project_kicad_saved_with_its_defaults_names_nothing(tmp_path):
    pcb = _project(tmp_path, drc=DEFAULTS["drc"], erc=DEFAULTS["erc"])
    assert ic.ignored_fields(_drc(), pcb) == {}
    assert ic.ignored_fields({"sheets": []}, pcb.with_suffix(".kicad_sch")) == {}


# --- lowered in the project's severities, no KiCad ----------------------------------------

def test_only_an_error_called_a_warning_is_lowered(tmp_path):
    pcb = _project(tmp_path, drc={"clearance": "warning", "track_width": "error",
                                  "silk_overlap": "warning", "creepage": "ignore",
                                  "hole_clearance": "Warning"},      # KiCad reads an error
                   erc={"pin_not_driven": "warning", "pin_to_pin": "warning"})
    assert ic.project_lowered_checks(pcb, "drc") == ["clearance"]
    assert ic.project_lowered_checks(pcb, "erc") == ["pin_not_driven"]


def test_a_check_the_project_writer_lowers_is_expected(tmp_path, monkeypatch):
    pcb = _project(tmp_path, drc={"clearance": "warning", "track_width": "warning"})
    monkeypatch.setitem(project_writer.IGNORED_DRC_RULES, "clearance", "warning")
    assert ic.project_lowered_checks(pcb, "drc") == ["track_width"]
    # the writer turned it down, not off: switched off, it is the project's doing
    assert ic.project_ignored_checks(_drc("clearance")) == ["clearance"]


@pytest.mark.parametrize("text", [None, "", "[]", '{"board": null, "erc": 3}'])
def test_a_project_that_sets_no_severities_lowers_none(tmp_path, text):
    if text is not None:
        (tmp_path / "b.kicad_pro").write_text(text)
    assert ic.ignored_fields(_drc(), tmp_path / "b.kicad_pcb") == {}
    assert ic.ignored_fields({"sheets": []}, tmp_path / "b.kicad_sch") == {}


# --- custom rules, no KiCad ---------------------------------------------------------------

@pytest.mark.parametrize(("rules", "named"), [
    (_rule("ignore"), {"quiet": "ignore"}),
    (_rule("warning"), {"quiet": "warning"}),
    (_rule("ignore", name="bare"), {"bare": "ignore"}),
    (_rule("error"), {}),
    (_rule("exclusion"), {}),                       # kicad-cli still reports an error
    ("#" + _rule("ignore").replace("\n", "\n#"), {}),
    ('(rule "note (severity ignore)" (constraint clearance (min 1mm)))\n', {}),
    (_rule("warning", "silk_clearance (min 0.1mm)"), {}),      # a warning already
    (_rule("ignore", "silk_clearance (min 0.1mm)"), {"quiet": "ignore"}),
    (_rule("warning", "hole_to_hole (min 0.5mm)"), {}),
    (_rule("warning") + _rule("ignore") + _rule("warning"), {"quiet": "ignore"}),
])
def test_which_rules_turn_an_error_down(tmp_path, rules, named):
    assert ic.project_weakening_rules(_project(tmp_path, rules=rules)) == named


def test_a_warning_rule_counts_where_the_project_made_the_check_an_error(tmp_path):
    pcb = _project(tmp_path, drc={"hole_to_hole": "error"},
                   rules=_rule("warning", "hole_to_hole (min 0.5mm)"))
    assert ic.project_weakening_rules(pcb) == {"quiet": "warning"}


def test_the_builds_own_warning_rule_is_not_the_projects_nor_on_a_routed_copy(tmp_path):
    """A build with a differential pair writes ``pair_gap_*`` as a warning on purpose."""
    _build(tmp_path, _spec({"USB_D+": {"diff_pair_with": "USB_D-", "impedance_ohm": 90},
                            "USB_D-": {}}, **CI))
    pcb, dru = tmp_path / "p.kicad_pcb", tmp_path / "p.kicad_dru"
    text = dru.read_text()
    assert "(severity warning)" in text
    assert ic.project_weakening_rules(pcb) == {}
    routed = tmp_path / "p.routed.kicad_pcb"
    shutil.copy(dru, routed.with_suffix(".kicad_dru"))
    assert ic.project_weakening_rules(routed) == {}

    dru.write_text(text + _rule("ignore"))
    assert ic.project_weakening_rules(pcb) == {"quiet": "ignore"}
    dru.write_text(text.replace("(severity warning)", "(severity ignore)"))
    assert ic.project_weakening_rules(pcb) == {"pair_gap_DiffPair_USB_D_USB_D": "ignore"}


# --- one answer for every reader, no KiCad ------------------------------------------------

def test_the_reason_says_each_of_the_three_in_one_line(tmp_path):
    pcb = _project(tmp_path, drc=dict.fromkeys(ic.KICAD_ERRORS["drc"], "warning"),
                   rules="".join(_rule("ignore", name=f'"r{i}{"x" * 200}"') for i in range(9)))
    got = ic.ignored_fields(_drc("creepage"), pcb)
    assert set(got) == {*ic.WEAKENED, "reason"}
    assert len(got[ic.LOWERED]) == len(ic.KICAD_ERRORS["drc"])
    assert len(got[ic.RULES]) == 9
    assert "\n" not in got["reason"]
    assert len(got["reason"]) < 600
    assert ic.unclean_fields(_drc(), pcb)["clean"] is False


def test_the_row_says_how_to_undo_each(tmp_path):
    pcb = _project(tmp_path, drc={"clearance": "warning"}, rules=_rule("ignore"))
    pcb.write_text('(kicad_pcb (footprint "R"))')       # an empty board is not assessed
    review = dr.Review(sch=None, pcb=pcb, cli=_Cli(_drc("creepage")))
    facts = review_entry._Facts(review)
    row = dr._drc(review)
    assert row["status"] == "partly_assessed"
    told = review_entry._unlock("drc", row, facts)["input"]
    assert all(key in told for key in (ic.KEY, ic.LOWERED, ic.RULES, ".kicad_dru"))


def test_the_design_record_of_an_erc_run_says_why_it_is_not_clean(tmp_path):
    """``verify`` and the tools that rewrite its report file keep the same entry."""
    sch = _project(tmp_path, erc={"pin_not_driven": "warning"}).with_suffix(".kicad_sch")
    report = {"sheets": [{"violations": []}], "ignored_checks": _ignored("pin_not_connected")}
    out = hooks._erc_outcome(erc_completeness(report, sch))
    assert (out["errors"], out["clean"]) == (0, False)
    assert out[ic.KEY] == ["pin_not_connected"]
    assert out[ic.LOWERED] == ["pin_not_driven"]
    assert "pin_not_connected" in out["reason"]
    assert writers._outcome("erc", report, sch, parity=True) == out
    clean = hooks._erc_outcome(erc_completeness({"sheets": []}))
    assert clean == {"errors": 0, "clean": True}


def test_the_design_record_of_a_drc_run_names_what_was_lowered(tmp_path):
    pcb = _project(tmp_path, drc={"clearance": "warning"})
    out = writers._outcome("drc", _drc(), pcb, parity=True)
    assert (out["errors"], out["clean"], out[ic.LOWERED]) == (0, False, ["clearance"])


@pytest.mark.parametrize("weakened", [{ic.KEY: ["clearance"]}, {ic.LOWERED: ["clearance"]},
                                      {ic.RULES: {"quiet": "ignore"}}])
@pytest.mark.parametrize("where", ["erc_completeness", "drc"])
def test_the_verify_command_does_not_print_clean(where, weakened):
    judged = {"status": "no_findings", "checks": {}}
    result = {"erc_completeness": {"errors": 0, "clean": True}, "bring_up": judged,
              "legibility": judged, "drc": {"ok": True, "report": {
                  "violations": [], "unconnected_items": [], "schematic_parity": []}}}
    assert judge("verify", result)[0] == "CLEAN"
    result[where] |= {**weakened, "clean": False, "reason": "why it is no pass"}
    word, why, code = judge("verify", result)
    assert (word, code) == ("INCOMPLETE", 3)
    assert "why it is no pass" in why


# --- through kicad-cli --------------------------------------------------------------------

def _set(pro: Path, kind: str, severities: dict) -> None:
    doc = json.loads(pro.read_text())
    block = doc["erc"] if kind == "erc" else doc["board"]["design_settings"]
    block["rule_severities"].update(severities)
    pro.write_text(json.dumps(doc))


@needs_kicad
@pytest.mark.parametrize("how", ["lowered", "ignore", "warning"])
def test_a_clearance_error_turned_down_is_no_pass_in_any_of_the_three(tmp_path, how):
    pro = _stage(tmp_path / "p", stub=True)
    if how == "lowered":
        _set(pro, "drc", {"clearance": "warning"})
        key, named = ic.LOWERED, ["clearance"]
    else:
        pro.with_suffix(".kicad_dru").write_text("(version 1)\n" + _rule(how))
        key, named = ic.RULES, {"quiet": how}

    row = core.design_review(str(pro))["checks"]["drc"]
    assert (row["status"], row["findings"], row[key]) == ("partly_assessed", 0, named)

    drc = core.verify(str(pro))["drc"]
    assert drc["report"]["counts"]["violations"]["by_severity"].get("error") is None
    assert (drc["clean"], drc[key]) == (False, named)

    got = fab.export_fab_package(str(pro), str(tmp_path / "fab"), include_3d=False,
                                 strict_drc=True)
    assert (got["drc"]["verdict"], got["drc"][key], got["ok"]) == ("incomplete", named, False)
    assert row["reason"] == drc["reason"] == got["drc"]["reason"]
    assert any(row["reason"] in e for e in got["errors"])


@needs_kicad
def test_a_rule_with_severity_exclusion_is_still_a_finding(tmp_path):
    pro = _stage(tmp_path / "p", stub=True)
    pro.with_suffix(".kicad_dru").write_text("(version 1)\n" + _rule("exclusion"))
    assert core.design_review(str(pro))["checks"]["drc"]["status"] == "findings"


@needs_kicad
def test_an_open_pin_lowered_to_a_warning_is_no_pass_in_the_review_or_verify(tmp_path):
    pro = _stage(tmp_path / "p", cut_wires=True)
    _set(pro, "erc", dict.fromkeys(OPEN_PINS, "warning"))
    row = core.design_review(str(pro))["checks"]["erc"]
    assert (row["status"], row[ic.LOWERED]) == ("partly_assessed", list(OPEN_PINS))
    completeness = core.verify(str(pro))["erc_completeness"]
    assert (completeness["errors"], completeness["clean"]) == (0, False)
    assert completeness[ic.LOWERED] == list(OPEN_PINS)
