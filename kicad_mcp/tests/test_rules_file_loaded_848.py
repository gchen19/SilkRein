"""#848 — a ``.kicad_dru`` KiCad does not load is refused, not passed over.

One typo and kicad-cli drops the whole rules file in silence, rc 0: the board below has
136 errors under its 3 mm rule and had none with ``clearence``.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.cli import KiCadCli
from kicad_mcp.drc import require_design_rules, run_drc, run_refill_zones

FIXTURE = (Path(__file__).resolve().parents[2]
           / "evals/fixtures/planted_defects/mcu_blink_swd/project")
RULE = "(rule \"hv\" (constraint clearance (min 3mm)) (condition \"A.NetName == 'SWDIO'\"))"
TYPO = RULE.replace("clearance", "clearence")
UNCLOSED = RULE[:-1]


@pytest.fixture
def project(tmp_path):
    """``project(rule)``: a copy of the mcu_blink board with ``rule`` on the last line of
    its rules file. Returns ``(board, that line's number)``."""
    def make(rule: str) -> tuple[Path, int]:
        out = tmp_path / "p"
        shutil.copytree(FIXTURE, out)
        dru = out / "mcu_blink.kicad_dru"
        dru.write_text(dru.read_text() + "\n" + rule + "\n")
        return out / "mcu_blink.kicad_pcb", len(dru.read_text().splitlines())
    return make


def _drc(pcb: Path):
    return run_drc(pcb, rules_from=pcb, report_path=pcb.parent / "r.json")


@pytest.mark.parametrize(("rule", "said"), [
    (TYPO, "unknown constraint 'clearence'; did you mean 'clearance'?"),
    (UNCLOSED, "rule 'hv' is not closed: a closing bracket is missing"),
])
def test_every_drc_surface_refuses_a_dropped_rules_file(project, rule, said):
    from silkrein.fab.fab_drc import board_drc_record, findings
    from silkrein.server.tools.core import design_review, verify

    pcb, line = project(rule)
    before = {p.name: p.read_bytes() for p in pcb.parent.iterdir()}
    want = f"mcu_blink.kicad_dru was NOT applied: KiCad rejects it at line {line} ({said})"

    with pytest.raises(RuntimeError) as exc:
        _drc(pcb)
    assert str(exc.value).startswith(want)
    with pytest.raises(RuntimeError, match="NOT applied"):
        run_refill_zones(pcb, rules_from=pcb)
    with pytest.raises(RuntimeError, match="NOT applied"):
        require_design_rules(pcb)               # autoroute's first step
    assert {p.name: p.read_bytes() for p in pcb.parent.iterdir()} == before

    drc = verify(str(pcb))["drc"]
    assert drc["ok"] is False and drc["error"] == "rules_file_not_loaded"
    assert drc["reason"].startswith(want)

    review = design_review(str(pcb))
    assert review["checks"]["drc"]["status"] == "failed"
    assert f"line {line}" in review["checks"]["drc"]["error"]
    assert "drc" not in review["passed"] and review["verdict"] != "pass"

    rec = board_drc_record(KiCadCli(), pcb, None, pcb.parent / "drc.json")
    assert rec["verdict"] == "unchecked" and rec["error"] == "rules_file_not_loaded"
    assert f"line {line}" in findings(rec)[0]


def test_a_strict_export_refuses_a_dropped_rules_file(project, tmp_path):
    from kicad_mcp.manufacturing import export_fab_package

    pcb, line = project(TYPO)
    pkg = export_fab_package(pcb.parent, tmp_path / "out", strict_drc=True, include_3d=False)
    assert pkg.ok is False and pkg.drc["verdict"] == "unchecked"
    assert any(f"line {line}" in e for e in pkg.errors)


def test_the_mcp_boundary_and_check_placement_name_the_refusal(project):
    from silkrein.server.mcp_app import _tool_error_result
    from silkrein.server.tools.placement import check_placement

    pcb, _line = project(TYPO)
    with pytest.raises(RuntimeError) as exc:
        _drc(pcb)
    out = _tool_error_result(exc.value)
    assert out["error"] == "rules_file_not_loaded" and ".kicad_dru" in out["fix"]
    drc = check_placement(str(pcb))["drc"]
    assert drc["ran"] is False and drc["error"] == "rules_file_not_loaded"


def test_a_good_rules_file_is_graded_as_before(project):
    pcb, _line = project(RULE)
    res = _drc(pcb)
    assert res.design_rules["dru_loaded"] is True
    assert "dru_warnings" not in res.design_rules
    assert sum(v["severity"] == "error" for v in res.report["violations"]) == 136
    assert not any("canary" in v["description"] for v in res.report["violations"])


def test_a_net_that_is_not_on_the_board_is_a_warning(project, monkeypatch):
    from silkrein.fab.fab_drc import board_drc_record
    from silkrein.server.tools.core import design_review, verify

    pcb, line = project(RULE.replace("SWDIO", "SWDI0"))
    with pytest.warns(UserWarning, match="names net 'SWDI0'"):
        drc = verify(str(pcb))["drc"]
    (row,) = drc["design_rules"]["dru_unmatched"]
    assert (row["rule"], row["line"], row["kind"]) == ("hv", line, "net")
    assert "did you mean 'SWDIO'?" in row["message"]
    with pytest.warns(UserWarning):
        rec = board_drc_record(KiCadCli(), pcb, pcb.with_suffix(".kicad_sch"),
                               pcb.parent / "drc.json")
    assert rec["verdict"] == "pass" and "SWDI0" in rec["rules_warnings"][0]
    with pytest.warns(UserWarning):                     # #1316: and so says the review
        got = design_review(str(pcb))["checks"]["drc"]
    assert got["dru_warnings"] == drc["design_rules"]["dru_warnings"]
    assert row["message"] in got["dru_warnings"][0]


@pytest.mark.parametrize(("condition", "bad"), [
    ("A.NetName == 'swdio' && B.NetName != 'SWD*'", []),      # KiCad: any case, wildcards
    ("A.NetClass == 'Default'", []),
    ("A.NetClass == 'HV' || A.hasNetclass('HV2')", ["HV", "HV2"]),
    ("A.NetName == 'SWDI?' || B.NetName == '*NOPE*'", ["*NOPE*"]),
])
def test_names_are_matched_as_kicad_matches_them(project, condition, bad):
    from silkrein.core.dru_load import unmatched_names

    pcb, _line = project(f'(rule "x" (constraint clearance (min 1mm)) (condition "{condition}"))')
    assert [r["name"] for r in unmatched_names(pcb, pcb.with_suffix(".kicad_dru"))] == bad


def test_a_condition_kicad_cannot_compile_names_its_rule(project):
    ok = '(rule "ok{}" (constraint clearance (min 0.1mm)))'
    pcb, last = project("\n".join([ok.format(1), ok.format(2),
                                   RULE.replace("NetName", "NetNam"), ok.format(3)]))
    with pytest.raises(RuntimeError, match=rf"at line {last - 1} \(KiCad does not take rule 'hv'"):
        _drc(pcb)


@pytest.mark.parametrize("rule", [
    '(rule "creep" (constraint creepage (min 0.1mm)))',        # crashes a board with no outline
    '# a (bracket and a "quote\n(rule plain (layer outer) (constraint disallow buried_via))',
    '(rule "v" (severity warning) (constraint via_count (max 900)))',
    '(rule "l" (layer "TopSide") (constraint clearance (min 0.1mm)))',
])
def test_rules_kicad_takes_are_not_refused(project, rule):
    from silkrein.core.dru_load import check_loaded, explain

    pcb, _line = project(rule)
    pcb.write_text(pcb.read_text().replace('"F.Cu" signal)', '"F.Cu" signal "TopSide")', 1))
    dru = pcb.with_suffix(".kicad_dru")
    assert explain(dru.read_text()) is None
    assert check_loaded(pcb, dru, KiCadCli()) == {"dru_loaded": True}


@pytest.mark.parametrize(("text", "line", "said"), [
    ("(rule r (constraint clearance (min 1mm)))", 1, "must start with (version 1)"),
    ("(version 1)\n(rule r\n (constrain clearance (min 1mm)))", 3, "did you mean 'constraint'?"),
    ("(version 1)\n(rule r (constraint clearance\n (min 1)))", 3, "write 1mm"),
    ("(version 1)\n(rule r (severity eror))", 2, "did you mean 'error'?"),
    ("(version 1)\n(rule r (constraint disallow vias))", 2, "did you mean 'via'?"),
    ("(version 1)\n(rule r))", 2, "no opening one"),
    ("(version 1)\n(rule a (constraint clearance (min 1mm))\n(rule b)", 2, "'a' is not closed"),
    ('(version 1)\n(rule "r\n (constraint clearance (min 1mm)))', 2, "not closed on its line"),
    ("\ufeff(version 1)\n", 1, "byte-order mark"),
])
def test_the_message_names_the_line(text, line, said):
    from silkrein.core.dru_load import explain

    at, why = explain(text)
    assert at == line and said in why


def test_no_answer_is_said_and_is_not_a_pass(project):
    """A DRC that never reports the canary, not even with an empty rules file, proves
    nothing about the user's file either way."""
    from silkrein.core import drc

    pcb, _line = project(TYPO)
    mute = SimpleNamespace(_drc_raw=lambda *_a, **_k: SimpleNamespace(report={"violations": []}))
    with pytest.warns(UserWarning, match="could not tell whether KiCad loads"):
        out = drc._check_rules_file(pcb, mute)
    assert out["dru_loaded"] is None and out["dru_not_checked"]


def test_a_file_already_checked_costs_no_second_run(project, monkeypatch):
    from silkrein.core import dru_load

    pcb, _line = project(RULE)
    dru = pcb.with_suffix(".kicad_dru")
    cli = KiCadCli()
    dru_load.check_loaded(pcb, dru, cli)
    monkeypatch.setattr(dru_load, "_ask", lambda *_a: pytest.fail("asked again"))
    assert dru_load.check_loaded(pcb, dru, cli) == {"dru_loaded": True}
