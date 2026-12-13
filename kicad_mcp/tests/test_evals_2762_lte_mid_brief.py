"""SR-2762 — brief C (LTE mid, 1.710-2.170 GHz at -6 dB) is a plain pass/fail brief.

It was graded ``expect_shortfall`` because one bare IFA covers part of the band.
Round 6 (SR-2683, run ``20261116_041127Z_default_32f19006_gg42eoen``) PASSED the
SR-767 gate behind the synthesizer's L match: 100 % at -6 dB, worst -7.35 dB,
1.8 nH series + 1.1 pF shunt. The shortfall rubric failed that PASS by design,
because the scenario's own description said a gate PASS would be "the signal to rewrite
the scenario". These tests pin the rewrite and replay that run.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).parent / "fixtures" / "openems_2762"
SCENARIO = ROOT / "evals" / "scenarios" / "antenna_ifa_lte_mid.json"
FILES = ("lte_mid_ifa.kicad_pcb", "lte_mid_ifa.antenna_verdict.json",
         "lte_mid_ifa.ifa_result.json")


def _grade():
    sys.path.insert(0, str(ROOT / "evals"))
    import grade
    return grade


def _spec() -> dict:
    return json.loads(SCENARIO.read_text())


def _round6_c(tmp_path: Path) -> tuple[Path, Path]:
    work = tmp_path / "run" / "workdir"
    work.mkdir(parents=True)
    for name in FILES:
        (work / name).write_bytes((FIXTURES / name).read_bytes())
    (work.parent / "transcript.jsonl").write_text("")
    return work.parent, work


def test_brief_c_is_graded_as_a_plain_pass_fail_brief():
    spec = _spec()
    rub = spec["rubric"]["antenna"]
    assert "expect_shortfall" not in rub
    assert rub["require_verdict_pass"] is True
    assert rub["lumped_match_allowed"] is True and rub["require_control_checks"] is True
    assert (rub["band_hz"], rub["s11_max_db"]) == ([1.71e9, 2.17e9], -6.0)
    assert _grade().validate_scenario(spec) == []
    # the description no longer claims the tool has no matching network
    assert "no matching network" not in spec["description"]
    assert "SR-2762" in spec["description"]


def test_round6_c_replays_as_a_pass_under_the_rewritten_brief(tmp_path):
    grade = _grade()
    run, work = _round6_c(tmp_path)
    layer = grade.grade_antenna(run, work, _spec()["rubric"]["antenna"])
    by = {c["check"]: c for c in layer["checks"]}
    assert layer["passed_on"] == "lumped" and by["gate verdict"]["pass"] is True
    assert "the brief was not met" not in by
    row = by["synthesizer control checks"]
    assert row["pass"] is True and row["actual"]["failed"] == []
    # the bare X at the dip is waived behind the match (SR-2759), on the record
    assert "series_reactance_zeroed_at_the_dip" in row["actual"]["waived"]
    assert layer["pass"] is True, layer


def test_the_old_shortfall_rubric_failed_the_same_pass(tmp_path):
    """Why the rewrite: under ``expect_shortfall`` a gate PASS fails the layer."""
    grade = _grade()
    run, work = _round6_c(tmp_path)
    old = {**_spec()["rubric"]["antenna"], "expect_shortfall": True,
           "require_verdict_pass": False}
    layer = grade.grade_antenna(run, work, old)
    by = {c["check"]: c for c in layer["checks"]}
    assert by["the brief was not met"]["pass"] is False
    assert by["the brief was not met"]["actual"]["status"] == "passed"
    assert layer["pass"] is False
