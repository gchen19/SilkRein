"""#941 — a build under a clock is served no answer of an earlier build.

The selector's combo, the legibility rescue's and the lane search's are memoised per spec
for the life of the process. A budgeted build that read them shipped the full search's
pick, named it the best found before the deadline, and so differed from the same call in a
fresh process (and a test of the spent budget passed or failed by what ran before it).

What these hold:

* two builds in one process give what two fresh processes give: the budgeted build's
  sheets and report do not depend on an unbudgeted build before it, nor the reverse;
* under a clock a memo answers only with what this very build kept there; without one, and
  with only a stop request open, it answers as before;
* what a deadline cut inside the ship guard is not kept as the complete answer.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from silkrein.schematic.authoring.sch_gd import (
    build_deadline,
    registry_rescue,
    registry_select,
    ship_guard,
    work_bound,
)

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(__file__).parent / "datasets"


@pytest.fixture
def clock(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(build_deadline, "_clock", lambda: now[0])
    return now


# -- the memos --------------------------------------------------------------------

def test_a_clocked_build_is_served_only_what_it_kept():
    memo: dict = {}
    build_deadline.keep(memo, "k", {"full": True})
    assert build_deadline.recall(memo, "k") == {"full": True}
    with build_deadline.deadline(100):
        assert build_deadline.recall(memo, "k") is None
        build_deadline.keep(memo, "k", {})              # an empty combo is an answer
        assert build_deadline.recall(memo, "k") == {}
    assert build_deadline.recall(memo, "k") == {}       # complete: any later build's too
    with build_deadline.deadline(100):
        assert build_deadline.recall(memo, "k") is None


def test_an_earlier_answer_put_back_is_still_an_earlier_one():
    """The ship guard pops the rescue's entry, walks the ladder and puts it back."""
    memo = {"k": {"earlier": True}}
    with build_deadline.deadline(100):
        held = memo.pop("k")
        build_deadline.keep(memo, "k", {"earlier": True})
        memo["k"] = held
        assert build_deadline.recall(memo, "k") is None


def test_a_stop_request_without_a_clock_leaves_the_memos_alone():
    memo = {"k": {"full": True}}
    with build_deadline.deadline(None, lambda: False):
        assert build_deadline.recall(memo, "k") == {"full": True}


def test_the_spend_reported_is_the_clocked_searchs_own(monkeypatch, clock):
    monkeypatch.setattr(registry_select, "_SWEEP_REPORTS", {})
    monkeypatch.setattr(registry_select, "_TIMED_SWEEP_REPORTS", {})
    spec = {"parts": []}
    slot = (registry_select._spec_key(spec), None)
    full, none, some = work_bound.Sweep(), work_bound.Sweep(), work_bound.Sweep()
    full.candidates, some.candidates = 36, 2
    registry_select._file_sweep(slot, full)
    with build_deadline.deadline(1):
        clock[0] = 2.0
        assert build_deadline.stop("lever_candidates")
        registry_select._file_sweep(slot, none)         # cut before its first build
        assert registry_select.sweep_report(spec) is none
        registry_select._file_sweep(slot, some)
        assert registry_select.sweep_report(spec) is some
    assert registry_select.sweep_report(spec) is full


# -- what the guard keeps ----------------------------------------------------------

@pytest.mark.parametrize("cut", [True, False])
def test_a_ladder_cut_inside_the_guard_is_not_kept_as_complete(monkeypatch, clock, cut):
    spec = {"parts": [], "name": "guard"}
    lexes, handed = {}, {}
    monkeypatch.setattr(ship_guard, "SHIPPED_LEX_CACHE", lexes)
    monkeypatch.setattr(registry_rescue, "_RESCUE_COMBO_CACHE", handed)

    def ladder(_spec, combo, **_kw):
        if cut:
            clock[0] = 20.0
            assert build_deadline.stop("legibility_rescue")
        return dict(combo), None, []

    monkeypatch.setattr(ship_guard, "_post_rescue", ladder)
    monkeypatch.setattr(ship_guard, "shipped_diag_lex", lambda *_a: (0, 0, 0, 0))
    with build_deadline.deadline(10):
        assert ship_guard.rescued_base_lex(spec) == (0, 0, 0, 0)
        assert ship_guard.guard_fires(spec, {"port_labels": True}) is False
    assert bool(lexes) is not cut and bool(handed) is not cut


# -- the build ---------------------------------------------------------------------

_CHILD = r"""
import hashlib, json, sys
from pathlib import Path
import kicad_mcp
from silkrein.authoring.authoring.project_builder import build_project
raw = json.load(open(sys.argv[1]))
spec = raw.get("spec", raw)
TIMES = ("elapsed_seconds", "lookahead_seconds", "seconds", "deadline")
for i, budget in enumerate(json.loads(sys.argv[3])):
    out = Path(sys.argv[2]) / str(i)
    res = build_project(json.loads(json.dumps(spec)), str(out), project_name="p",
                        sheet_layout="search", build_budget_seconds=budget)
    rows = {}
    for s in res.get("sub_sheets") or [res]:
        sel = s.get("lever_selection") or {}
        rows[s.get("name", "root")] = {
            "selection": {k: v for k, v in sel.items() if k not in TIMES},
            "work": s.get("work_bound"), "promotion": s.get("one_global_label")}
    print("RESULT " + json.dumps({
        "stopped": (res.get("build_budget") or {}).get("stopped"), "sheets": rows,
        "files": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in sorted(out.glob("*.kicad_*")) if p.suffix != ".json"}}))
"""


def _process(spec: Path, out: Path, budgets: list) -> subprocess.Popen:
    env = {**os.environ, "PYTHONHASHSEED": "0"}
    return subprocess.Popen(
        [sys.executable, "-c", _CHILD, str(spec), str(out), json.dumps(budgets)],
        cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True)


def _builds(proc: subprocess.Popen) -> list[dict]:
    out, err = proc.communicate(timeout=600)
    assert proc.returncode == 0, err[-3000:]
    return [json.loads(line[7:]) for line in out.splitlines() if line.startswith("RESULT ")]


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli")
def test_two_builds_in_one_process_give_what_two_processes_give(tmp_path):
    """The budget is spent before the first candidate, so what it reaches is the same on
    any box. The sheet must leave ``trunk_destrike`` work to cut: a wire drawn through
    other nets' labels (#914 cleared the one on ``mixed_local_and_global``)."""
    spec = DATA / "label_placement" / "dangling_label_in_body.spec.json"
    spent = 1e-6
    full_first = _process(spec, tmp_path / "a", [None, spent])
    budget_first = _process(spec, tmp_path / "b", [spent, None])
    full, budgeted_after = _builds(full_first)
    budgeted, full_after = _builds(budget_first)
    assert budgeted != full and "trunk_destrike" in budgeted["stopped"]
    assert budgeted_after == budgeted
    assert full_after == full
