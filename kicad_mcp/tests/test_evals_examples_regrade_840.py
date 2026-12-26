"""#840: the promoted eval runs, regraded with today's graders and KiCad.

All 11 had gone red and nothing said so. ``evals/examples/RECORDED.json`` now
states what each run was graded with and which layers are red today, with a
reason each. Here every run is graded again on a copy (kicad-cli only: no model,
no router, no solver) and the red layers must be exactly the listed ones, so
both a recorded pass that stops passing and a reason that no longer holds fail.
"""
from __future__ import annotations

import functools
import json
import shutil
from pathlib import Path

import pytest

EVALS = Path(__file__).resolve().parents[2] / "evals"
EXAMPLES = EVALS / "examples"
RUNS = json.loads((EXAMPLES / "RECORDED.json").read_text())["runs"]


@pytest.fixture
def evals_path(monkeypatch):
    monkeypatch.syspath_prepend(str(EVALS))


@functools.cache
def _kicad() -> tuple[int, ...] | None:
    if shutil.which("kicad-cli") is None:
        return None
    from kicad_mcp.cli import KiCadCli
    return tuple(int(n) for n in KiCadCli().version().split("~")[0].split("-")[0].split("."))


def test_every_promoted_run_has_an_entry():
    on_disk = {f"{p.parent.parent.name}/{p.parent.name}"
               for p in EXAMPLES.glob("*/*/scorecard.json")}
    assert on_disk == set(RUNS)


@pytest.mark.parametrize("run", sorted(RUNS))
def test_the_entry_states_what_the_run_was_graded_with(run, evals_path):
    from run_scenario import graded_with
    card = json.loads((EXAMPLES / run / "scorecard.json").read_text())
    entry = RUNS[run]
    assert entry["graded_with"] == graded_with(EXAMPLES / run, card)
    assert entry["graded_with"]["kicad"], "no KiCad version recorded"
    assert entry["recorded_pass"] is card["pass"]
    assert all(reason.strip() for reason in entry["red_now"].values())


@pytest.mark.parametrize("run", sorted(RUNS))
def test_a_recorded_pass_that_is_red_now_is_marked_historical(run):
    entry = RUNS[run]
    if entry["recorded_pass"] and not entry["historical"]:
        assert not entry["red_now"], "it no longer passes: mark it historical"


@pytest.mark.parametrize("run", sorted(RUNS))
def test_the_run_grades_as_the_entry_says(run, evals_path, tmp_path):
    version = _kicad()
    if version is None:
        pytest.skip("kicad-cli not installed")
    if version < (10, 0, 4):
        pytest.skip("this kicad-cli does not check keep-out zones; the entries "
                    "were measured with one that does")
    import grade
    copy = tmp_path / "run"
    shutil.copytree(EXAMPLES / run, copy)
    scenario = json.loads(
        (EVALS / "scenarios" / f"{run.split('/')[0]}.json").read_text())
    card = grade.grade_run(copy, scenario)
    red = {k: v for k, v in card["layers"].items() if not v.get("pass")}
    listed = set(RUNS[run]["red_now"])
    assert set(red) == listed, (
        f"newly red: {sorted(set(red) - listed)}; listed but not red: "
        f"{sorted(listed - set(red))}. Find the cause before editing "
        f"RECORDED.json.\n{json.dumps(red, indent=1, default=str)[:4000]}")
    assert card["pass"] is (not listed)
