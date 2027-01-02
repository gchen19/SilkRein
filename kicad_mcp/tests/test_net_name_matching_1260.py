"""#1260 — where a rule file names nets, a name holds the nets KiCad says it holds, and an entry
for a net the board lost is named.

Measured on kicad-cli 10.0.9. A net class pattern: ``test_netclass_pattern_note_1244.py``. An
entry of ``netclass_assignments`` holds the net of exactly that name (letter case and
``{slash}`` included, no wildcard). A rule may name the net on either side of ``==``.
"""
from __future__ import annotations

import json
import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from silkrein.core.dru_load import unmatched_names
from silkrein.core.netclass_patterns import unmatched_patterns
from silkrein.layout.authoring.pcb import board_schematic_sync as bss
from silkrein.layout.authoring.pcb import schematic_parity_sync as sps
from silkrein.server.result_detail import summarize_verify

DATA = Path(__file__).parent / "datasets" / "net_dialects_1905"


@pytest.fixture
def board(tmp_path):
    """``board(rules, patterns=…, assigned=…)``: a board with nets W, Y and Z."""
    def make(rules: str = "", patterns=(), assigned=None) -> Path:
        pcb = tmp_path / "b.kicad_pcb"
        shutil.copy(DATA / "boxed_pad_routed.emitted.kicad_pcb", pcb)
        pcb.with_suffix(".kicad_sch").write_text("(kicad_sch)\n")
        pcb.with_suffix(".kicad_pro").write_text(json.dumps({"net_settings": {
            "classes": [{"name": n} for n in ("Default", "Y", "Mine")],
            "netclass_patterns": [{"pattern": p, "netclass": "Mine"} for p in patterns],
            "netclass_assignments": assigned}}))
        if rules:
            pcb.with_suffix(".kicad_dru").write_text(f"(version 1)\n{rules}\n")
        return pcb
    return make


def _rule(condition: str, name: str = "r") -> str:
    return f'(rule "{name}" (constraint clearance (min 0.3mm)) (condition "{condition}"))'


def _sync(monkeypatch, pcb: Path, names: dict[str, str], **kw) -> list[str]:
    """The warnings of a sync to a schematic with the board's nets, but for ``names``."""
    pins: dict[str, list] = {}
    for pin, nets in sps.read_board_pad_nets(pcb.read_text()).items():
        net = next(iter(nets))
        pins.setdefault(names.get(net, net), []).append(pin)
    root = ET.Element("export")
    for ref in sorted({r for on in pins.values() for r, _ in on}):
        ET.SubElement(root, "comp", ref=ref)
    for name, on in pins.items():
        net = ET.SubElement(root, "net", name=name)
        for ref, pin in on:
            ET.SubElement(net, "node", ref=ref, pin=pin)
    monkeypatch.setattr(sps, "export_netlist", lambda _sch: root)
    got = bss.sync_board_file(pcb, verify=False, **kw)
    assert got["ok"], got
    return got["warnings"]


# --- 1. a class test in the .kicad_dru -----------------------------------------------

@pytest.mark.parametrize(("pattern", "dead"), [
    ("w", True), ("w*", True),                     # KiCad heeds the letter case
    ("E", True), ("ZE", True), ("Q|E", True),      # ... and matches the whole name
    ("|Q", False),                                 # ^|Q$ holds every net (#1266, measured)
    ("W", False), ("W*", False), ("ZED", False), ("(W|Q)", False), ("[WQ]", False),
])
def test_a_class_only_a_dead_pattern_fills_is_named(board, pattern, dead):
    pcb = board(_rule("A.NetClass == 'Mine'"), [pattern])
    pcb.write_text(pcb.read_text().replace('"Z"', '"ZED"'))
    rows = unmatched_names(pcb, pcb.with_suffix(".kicad_dru"))
    assert [r["name"] for r in rows] == (["Mine"] if dead else [])
    assert ("netclass_unmatched" in unmatched_patterns(pcb)) is dead


@pytest.mark.parametrize("pattern", ["[[:digit:]]+", r"\QQ\E"])
def test_a_class_is_not_called_empty_for_a_pattern_that_was_not_read(board, pattern):
    pcb = board(_rule("A.NetClass == 'Mine'"), [pattern])
    assert unmatched_names(pcb, pcb.with_suffix(".kicad_dru")) == []
    assert unmatched_patterns(pcb)["netclass_not_checked"] == [pattern]


# --- 2. the class of a renamed net ---------------------------------------------------

def _class_said(said: list[str]) -> list[str]:
    return [w for w in said if "in net class" in w]


def test_a_class_lost_through_the_letter_case_is_named(board, monkeypatch):
    (said,) = _class_said(_sync(monkeypatch, board(patterns=["W*"]), {"W": "w_new"}))
    assert "w_new was in net class Mine as W and is in Default now" in said


def test_a_pattern_in_another_letter_case_gives_no_class(board, monkeypatch):
    assert not _class_said(_sync(monkeypatch, board(patterns=["w*"]), {"W": "HOT"}))


def test_a_bus_pattern_holds_its_members(board, monkeypatch):
    pcb = board(patterns=["D[0..3]"])
    pcb.write_text(pcb.read_text().replace('"W"', '"D1"'))
    (said,) = _class_said(_sync(monkeypatch, pcb, {"D1": "D7"}))
    assert "D7 was in net class Mine as D1" in said


def test_a_pattern_that_was_not_read_is_said_when_a_net_is_renamed(board, monkeypatch):
    pcb = board(patterns=["[[:upper:]]"])
    said = _sync(monkeypatch, pcb, {"W": "HOT"})
    assert [w for w in said if "'[[:upper:]]'" in w and "not checked" in w and "b.kicad_pro" in w]
    assert not _sync(monkeypatch, pcb, {})


# --- 3. "still names Y" --------------------------------------------------------------

OTHER_THINGS = [_rule("A.NetClass == 'Y'"), _rule("'Y' == A.NetClass"),
                _rule("A.hasNetclass('Y') || B.hasExactNetclass('Y')"),
                _rule("A.Reference == 'Y'"), _rule("A.NetName == 'Z'", name="Y"),
                "# the net 'Y'\n" + _rule("A.NetName == 'Z'")]
A_NET = [_rule("'Y' == A.NetName"), _rule("A.inDiffPair('Y')"),
         _rule("A.NetName=='Y'", name="it's mine")]


def _still(said: list[str]) -> list[str]:
    return [w for w in said if "still names Y" in w]


@pytest.mark.parametrize("rule", OTHER_THINGS)
def test_something_else_called_like_the_net_is_no_dead_rule(board, monkeypatch, rule):
    assert not _still(_sync(monkeypatch, board(rule), {"Y": "/IO/Y"}))
    assert not _still(_sync(monkeypatch, board(rule), {"Y": "Z"}))      # merged


@pytest.mark.parametrize("rule", A_NET)
def test_a_rule_on_the_old_net_is_still_named(board, monkeypatch, rule):
    assert _still(_sync(monkeypatch, board(rule), {"Y": "Z"}))


def test_a_file_beside_the_copy_is_read_the_same_way(board, monkeypatch, tmp_path):
    out = tmp_path / "out" / "c.kicad_pcb"
    out.parent.mkdir()
    pcb = board()
    pro, dru = out.with_suffix(".kicad_pro"), out.with_suffix(".kicad_dru")
    shutil.copy(pcb.with_suffix(".kicad_pro"), pro)                     # has a class Y
    dru.write_text(_rule("A.NetClass == 'Y'"))
    assert not _still(_sync(monkeypatch, pcb, {"Y": "HOT"}, out_pcb=out))
    pro.write_text(json.dumps({"net_settings": {"netclass_assignments": {"Y": ["Mine"]}}}))
    dru.write_text(_rule("A.NetName == 'Y'"))
    out.unlink()
    assert len(_still(_sync(monkeypatch, pcb, {"Y": "HOT"}, out_pcb=out))) == 2


# --- 4. entries for a net the board does not have ------------------------------------

GONE = {"OLD": ["Mine"], "w": "Mine", "W*": ["Mine", "Y"]}


def test_an_assignment_to_no_net_is_named(board):
    got = unmatched_patterns(board(assigned={"W": ["Mine"], **GONE}))
    assert got["netclass_assignments_unmatched"] == [
        {"net": "OLD", "netclass": "Mine"}, {"net": "w", "netclass": "Mine"},
        {"net": "W*", "netclass": "Mine, Y"}]
    assert "'OLD' (class Mine" in got["netclass_note"]
    assert "netclass_unmatched" not in got


@pytest.mark.parametrize("assigned", [None, {}, {"W": ["Mine"], "Z": "Y"}, ["odd"]])
def test_a_project_whose_assignments_all_hold_says_nothing(board, assigned):
    assert unmatched_patterns(board(patterns=["W"], assigned=assigned)) == {}


def test_the_short_result_cuts_these_rows_too():
    rows = [{"net": f"N{i}", "netclass": "Mine"} for i in range(9)]
    got = summarize_verify({"drc": {"report": {}, "design_rules": {
        "netclass_assignments_unmatched": rows}}}, 5)
    assert got["drc"]["design_rules"] == {"netclass_assignments_unmatched": rows[:5]}
    assert got["truncated"] == {"drc.design_rules.netclass_assignments_unmatched": 9}


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
def test_kicad_gives_the_class_to_the_exact_name_alone(board):
    """The measurement behind 4, and that the note changes no verdict."""
    from silkrein.server.tools.core import verify

    probe = _rule("A.hasNetclass('Mine')", "held").replace(
        "clearance (min 0.3mm)", "track_width (min 50mm)")

    def held(net: str) -> tuple[bool, dict]:
        drc = verify(str(board(probe, assigned={net: ["Mine"]})), max_rows=0)["drc"]
        return bool([v for v in drc["report"]["violations"]
                     if re.search(r"rule 'held'", v["description"])]), drc["design_rules"]

    fires, rules = held("Y")
    assert fires and "netclass_note" not in rules
    for net in ("y", "Y*"):
        fires, rules = held(net)
        assert not fires and rules["netclass_assignments_unmatched"][0]["net"] == net
