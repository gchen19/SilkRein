"""#900 — a panel or a coupon takes a copy of its board's ``.kicad_dru``; the build's own
rules in it must not be taken for rules the project wrote.

A build writes ``pair_gap_*`` with ``(severity warning)`` on purpose. Beside the board its
record says so. A copy of the rules file with no record made the copy's DRC verdict
``incomplete``, blaming the project for a rule this tool wrote.
"""
from __future__ import annotations

from pathlib import Path

from silkrein.core.authoring.board_record import write_record
from silkrein.core.authoring.dru_build_rules import carry_build_rules, users_rules
from silkrein.core.authoring.dru_owned_rule import HEADER
from silkrein.fab.authoring.panel_project import copy_rules_file

_OURS = ('(rule "pair_gap_USB"\n\t(severity warning)\n\t(constraint diff_pair_gap (min 0.15mm))'
         '\n\t(condition "A.NetClass == \'USB\'"))')
_MINE = '(rule "mine"\n\t(severity ignore)\n\t(constraint clearance (min 0.3mm)))'


def _board(folder: Path, *rules: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    pcb = folder / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)\n")
    pcb.with_suffix(".kicad_dru").write_text(HEADER + "".join(r + "\n" for r in rules))
    write_record(pcb, {"dru_rules": [_OURS]})
    return pcb


def test_a_copy_without_the_record_takes_the_builds_rule_for_the_users(tmp_path):
    src = _board(tmp_path / "src", _OURS)
    assert "pair_gap_USB" not in users_rules(src)

    bare = tmp_path / "bare" / "panel.kicad_pcb"
    bare.parent.mkdir()
    bare.with_suffix(".kicad_dru").write_text(src.with_suffix(".kicad_dru").read_text())
    assert "pair_gap_USB" in users_rules(bare)          # the defect, shown

    carry_build_rules(src, bare)
    assert "pair_gap_USB" not in users_rules(bare)


def test_the_panel_and_coupon_copy_carries_it_and_keeps_the_users_rule(tmp_path):
    src = _board(tmp_path / "src", _OURS, _MINE)
    panel = tmp_path / "out" / "panel.kicad_pcb"
    panel.parent.mkdir()
    copy_rules_file(src, panel)
    left = users_rules(panel)
    assert "pair_gap_USB" not in left
    assert '"mine"' in left                             # theirs is still theirs


def test_a_board_with_no_rules_file_gets_no_record(tmp_path):
    src = tmp_path / "src" / "b.kicad_pcb"
    src.parent.mkdir()
    src.write_text("(kicad_pcb)\n")
    panel = tmp_path / "out" / "panel.kicad_pcb"
    panel.parent.mkdir()
    copy_rules_file(src, panel)
    assert sorted(p.name for p in panel.parent.iterdir()) == []
