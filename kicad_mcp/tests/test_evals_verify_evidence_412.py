"""#412: the bring-up checks ``verify`` reports count as consulting them."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
EVALS = REPO_ROOT / "evals"
sys.path.insert(0, str(EVALS))

import grade  # noqa: E402 — evals/ is not a package
import transcript_layers  # noqa: E402

SOC = json.loads((EVALS / "scenarios" / "soc_bringup_straps.json").read_text())
ALL = ["strap_conflicts", "boot_sequence", "power_cycles"]


def _verified(assessed: list[str], **block) -> dict:
    return {"erc": {}, "bring_up": {"status": "no_findings", "assessed": assessed, **block}}


def _transcript(tmp_path: Path, *steps) -> Path:
    """Each step is a tool name, or ``(tool name, result, is_error)``."""
    lines = ["not json"]
    for i, step in enumerate(steps):
        name, result, err = step if isinstance(step, tuple) else (step, {"ok": True}, False)
        text = result if isinstance(result, str) else json.dumps(result)
        lines += [
            json.dumps({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": f"t{i}", "name": f"mcp__kicad__{name}"}]}}),
            json.dumps({"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": f"t{i}", "is_error": err,
                 "content": [{"type": "text", "text": text}]}]}})]
    path = tmp_path / "transcript.jsonl"
    path.write_text("\n".join(lines))
    return path


def _grade(tmp_path: Path, *steps) -> dict:
    path = _transcript(tmp_path, *steps)
    return grade.grade_process(grade.tool_calls(path), SOC["rubric"]["process"],
                               transcript_layers.process_evidence(path))


def test_an_assessed_verify_after_the_last_build_is_the_evidence(tmp_path):
    got = _grade(tmp_path, "build_project", "render_schematic", "build_project",
                 ("verify", _verified(ALL), False))
    assert got["pass"], got
    assert got["tool_calls"] == 4, "evidence entries are not tool calls"


def test_an_assessed_verify_on_a_draft_is_not(tmp_path):
    got = _grade(tmp_path, "build_project", ("verify", _verified(ALL), False),
                 "render_schematic", "build_project")
    assert got["missing_must_call"] == [] and not got["after_last"][0]["pass"]
    assert not got["pass"]


@pytest.mark.parametrize(("result", "err"), [
    (_verified(["power_cycles"], not_assessed=["strap_conflicts", "boot_sequence"]), False),
    (_verified(["power_cycles"], failed=["strap_conflicts", "boot_sequence"]), False),
    ({"erc": {}, "drc": {}}, False),
    ({"bring_up": {"status": "not_assessed", "reason": "no schematic found"}}, False),
    ("Output too large, saved to a file", False),
    ([1, 2], False),
    (_verified(ALL), True),
], ids=["not assessed", "failed", "no block", "block not assessed", "unreadable",
        "not an object", "refused call"])
def test_what_verify_did_not_assess_is_no_evidence(tmp_path, result, err):
    got = _grade(tmp_path, "build_project", "render_schematic", ("verify", result, err))
    assert not got["pass"] and not got["after_last"][0]["pass"]


def test_another_tool_cannot_claim_the_evidence(tmp_path):
    got = _grade(tmp_path, "build_project", "render_schematic",
                 ("describe_schematic", _verified(ALL), False))
    assert not got["pass"]


def test_the_standalone_tools_still_count(tmp_path):
    assert _grade(tmp_path, "build_project", "render_schematic", "check_power_cycles_tool",
                  "check_strap_conflicts_tool")["pass"]


def test_every_check_the_rubric_names_is_one_verify_runs():
    summary = pytest.importorskip("silkroute.server.verify_summary")
    process = SOC["rubric"]["process"]
    named = [t.partition(":")[2] for t in
             [*process["must_call"][2], *process["after_last"][0]["call"]] if ":" in t]
    assert sorted(named) == sorted(ALL) and set(named) <= set(summary.CHECKS)
