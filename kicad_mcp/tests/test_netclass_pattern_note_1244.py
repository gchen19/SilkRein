"""#1244: ``verify`` names a net class pattern that matches no net, as a note.

What a pattern matches is KiCad's own answer, measured on kicad-cli 10.0.9 with a rule per
class (``A.hasNetclass``): the whole name, letter case and ``{slash}`` included, as a wildcard or
a regular expression; ``D[0..3]`` and ``{A B}`` are one pattern per member.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from silkrein.core.netclass_patterns import unmatched_patterns
from silkrein.server.result_detail import summarize_verify

FIXTURE = (Path(__file__).resolve().parents[2]
           / "evals/fixtures/planted_defects/mcu_blink_swd/project")


@pytest.fixture
def project(tmp_path):
    """``project(*patterns)``: a copy of the mcu_blink board with those in class ``Mine``."""
    def make(*patterns: str) -> Path:
        out = tmp_path / "p"
        shutil.copytree(FIXTURE, out)
        pro = out / "mcu_blink.kicad_pro"
        doc = json.loads(pro.read_text())
        settings = doc["net_settings"]
        settings["classes"].append({**settings["classes"][0], "name": "Mine"})
        settings["netclass_patterns"] += [{"pattern": p, "netclass": "Mine"} for p in patterns]
        pro.write_text(json.dumps(doc))
        pcb = out / "mcu_blink.kicad_pcb"
        pcb.write_text(pcb.read_text().replace('"LED_A"', '"LED1"')
                       .replace('"NRST"', '"NC{slash}X"'))
        return pcb
    return make


HELD = ("SWDIO", "SWD*", "*WDIO", "SWDI?", "SWD.*", "SWDI[O]", "(SWDIO|SWCLK)", "^SWDIO$",
        "LED[0..3]", "LED[3..0]", "NC{slash}X", "NC*X", "{SWDIO SWCLK}", "X{NOPE SWDIO}",
        "(?i)swdio")
DEAD = ("NOSUCHNET", "swdio", "swd*", "WDI", "SWD", "/SWDIO", "*NOPE*", "LED[2..3]",
        "NC/X", "{NOPE NEIN}")
UNREAD = ("SWDI[[:alpha:]]", r"\QSWDIO\E")


def test_a_pattern_is_matched_as_kicad_matches_it(project):
    got = unmatched_patterns(project(*HELD, *DEAD, *UNREAD))
    assert [r["pattern"] for r in got["netclass_unmatched"]] == list(DEAD)
    assert {r["netclass"] for r in got["netclass_unmatched"]} == {"Mine"}
    assert got["netclass_not_checked"] == list(UNREAD)
    note = got["netclass_note"]
    assert "'NOSUCHNET' (class Mine)" in note and "did you mean 'SWDIO'" in note
    assert "7 more" in note and "not checked: 'SWDI[[:alpha:]]'" in note


def test_a_project_whose_patterns_all_hold_says_nothing(project):
    assert unmatched_patterns(project(*HELD)) == {}


def test_no_project_and_no_patterns_say_nothing(project):
    pcb = project()
    pro = pcb.with_suffix(".kicad_pro")
    pro.write_text('{"net_settings": {"netclass_patterns": null}}')
    assert unmatched_patterns(pcb) == {}
    pro.unlink()
    assert unmatched_patterns(pcb) == {}


def test_the_short_result_cuts_the_rows_and_keeps_the_note():
    rows = [{"pattern": f"N{i}", "netclass": "Mine"} for i in range(9)]
    whole = {"drc": {"report": {}, "design_rules": {
        "netclass_unmatched": rows, "netclass_note": "said"}}}
    got = summarize_verify(whole, 5)
    assert got["drc"]["design_rules"] == {"netclass_unmatched": rows[:5], "netclass_note": "said"}
    assert got["truncated"] == {"drc.design_rules.netclass_unmatched": 9}
    assert len(whole["drc"]["design_rules"]["netclass_unmatched"]) == 9


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
def test_verify_names_the_dead_pattern_and_the_verdict_stays(project):
    from silkrein.server.tools.core import verify

    pcb = project("NOSUCHNET")
    got = verify(str(pcb))
    rules = got["drc"]["design_rules"]
    assert rules["netclass_unmatched"] == [{"pattern": "NOSUCHNET", "netclass": "Mine"}]
    assert "NOSUCHNET" in rules["netclass_note"]
    pro = pcb.with_suffix(".kicad_pro")
    pro.write_text(pro.read_text().replace("NOSUCHNET", "SWDIO"))
    clean = verify(str(pcb))
    assert not [k for k in clean["drc"]["design_rules"] if k.startswith("netclass_")]
    assert clean["drc"]["ok"] == got["drc"]["ok"]
    assert clean["erc_completeness"]["clean"] == got["erc_completeness"]["clean"]
