"""``scenario_panel.py --max-usd`` is a hard cap (SR-3265).

Both Opus panels overshot their cap ($50.95 on $45, $42.41 on $40) because the
cap was tested only before a run started, and the cheap scenarios were the ones
the cap cut. Offline: no key, no agent, no network — the runs are fakes and the
scenario files are written here.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
EVALS = REPO / "evals"
PAID = EVALS / "paid"


def _load(name: str, where: Path):
    spec = importlib.util.spec_from_file_location(f"b3265_{name}", where / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(where))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(where))
    return mod


sp = _load("scenario_panel", PAID)
rs = _load("run_scenario", EVALS)
grade = _load("grade", EVALS)

MODEL = "claude-opus-5-5"


@pytest.fixture
def evals_dir(tmp_path, monkeypatch):
    """A scenarios dir with three scenarios of known estimate."""
    d = tmp_path / "evals"
    (d / "scenarios").mkdir(parents=True)
    for sid, est in {"a": 1.0, "b": 5.0, "c": 3.0}.items():
        (d / "scenarios" / f"{sid}.json").write_text(
            json.dumps({"id": sid, "est_usd": {MODEL: est}}))
    monkeypatch.setattr(sp, "EVALS", d)
    return d


def _meta(runs_dir: Path, stamp: str, sid: str, cost, model=MODEL, budget=None):
    d = runs_dir / stamp / f"{sid}.t0" / sid / "20260101T000000Z"
    d.mkdir(parents=True)
    meta = {"model": model, "turn_totals": {"total_cost_usd": cost}}
    if budget is not None:
        meta["budget"] = budget
    (d / "meta.json").write_text(json.dumps(meta))
    return d


# --- estimates and order ------------------------------------------------------

def test_estimate_from_the_scenario_file(evals_dir, tmp_path):
    assert sp.estimate_usd("c", MODEL, tmp_path / "runs") == (3.0, "scenario file")


def test_estimate_takes_a_higher_last_run(evals_dir, tmp_path):
    runs = tmp_path / "runs"
    _meta(runs, "20260101T000000Z", "c", 9.0)   # older, ignored
    _meta(runs, "20260102T000000Z", "c", 4.5)   # last run
    _meta(runs, "20260103T000000Z", "c", 99.0, model="claude-sonnet-5-5")
    assert sp.estimate_usd("c", MODEL, runs) == (4.5, "last run")
    # a last run cheaper than the file does not lower the estimate
    _meta(runs, "20260104T000000Z", "c", 0.5)
    assert sp.estimate_usd("c", MODEL, runs) == (3.0, "scenario file")


def test_estimate_falls_back_to_the_model_default(evals_dir, tmp_path):
    (evals_dir / "scenarios" / "n.json").write_text(json.dumps({"id": "n", "est_usd": 2}))
    assert sp.estimate_usd("n", "claude-haiku-5-5", tmp_path) == (2.0, "scenario file")
    assert sp.estimate_usd("a", "claude-haiku-5-5", tmp_path) == (
        sp.EST_USD_PER_RUN["claude-haiku-5-5"], "model default")


def test_plan_runs_cheapest_first_every_trial():
    plan = sp.plan_runs(["b", "a", "c", "d"], 2, {"a": 1, "b": 5, "c": 3, "d": 3})
    assert plan == [(0, "a"), (0, "c"), (0, "d"), (0, "b"),
                    (1, "a"), (1, "c"), (1, "d"), (1, "b")]


# --- the cap in main() --------------------------------------------------------

def _run_panel(tmp_path, monkeypatch, argv, cost_of):
    calls = []

    def fake_run_one(scenario, model, run_root, max_budget_usd=None):
        calls.append((scenario, max_budget_usd))
        # The CLI's own --max-budget-usd: a run cannot bill more than it was given.
        cost = cost_of(scenario)
        if max_budget_usd is not None:
            cost = min(cost, max_budget_usd)
        return {"scenario": scenario, "verdict": "pass", "cost_usd": cost}

    monkeypatch.setattr(sp, "run_one", fake_run_one)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    out = tmp_path / "rep.json"
    assert sp.main(["--model", MODEL, "--scenarios", "a,b,c", "--out", str(out),
                    "--runs-dir", str(tmp_path / "runs"), *argv]) == 0
    return calls, json.loads(out.read_text())


def test_skips_what_would_cross_the_cap_and_keeps_going(evals_dir, tmp_path, monkeypatch):
    calls, rep = _run_panel(tmp_path, monkeypatch, ["--trials", "2", "--max-usd", "10"],
                            lambda s: {"a": 1.0, "b": 5.0, "c": 3.0}[s])
    # cheapest first; the remaining budget travels with each run
    assert calls == [("a", 10.0), ("c", 9.0), ("b", 6.0), ("a", 1.0)]
    assert [(k["scenario"], k["trial"]) for k in rep["skipped"]] == [("c", 1), ("b", 1)]
    assert rep["skipped"][0]["left_usd"] == pytest.approx(0.0)
    assert rep["billed_this_run_usd"] == pytest.approx(10.0)
    assert rep["partial"] is True and rep["max_usd"] == 10.0


def test_a_run_over_its_estimate_cannot_carry_the_panel_past_the_cap(
        evals_dir, tmp_path, monkeypatch):
    # The SR-3220 shape: estimates say everything fits, the last run costs triple.
    calls, rep = _run_panel(tmp_path, monkeypatch, ["--max-usd", "9.5"],
                            lambda s: {"a": 1.0, "c": 3.0, "b": 15.0}[s])
    assert calls == [("a", 9.5), ("c", 8.5), ("b", 5.5)]
    assert rep["billed_this_run_usd"] <= 9.5
    assert rep["skipped"] == [] and rep["partial"] is False


def test_an_estimate_bigger_than_whats_left_is_skipped_before_it_starts(
        evals_dir, tmp_path, monkeypatch):
    # The SR-3234 shape: the cheap scenarios must not be the ones cut.
    calls, rep = _run_panel(tmp_path, monkeypatch, ["--max-usd", "6"],
                            lambda s: {"a": 1.0, "b": 5.0, "c": 3.0}[s])
    assert [c[0] for c in calls] == ["a", "c"]
    assert [k["scenario"] for k in rep["skipped"]] == ["b"]
    assert rep["skipped"][0]["est_usd"] == 5.0


def test_no_cap_means_no_session_budget(evals_dir, tmp_path, monkeypatch):
    calls, rep = _run_panel(tmp_path, monkeypatch, [], lambda s: 1.0)
    assert calls == [("a", None), ("c", None), ("b", None)]
    assert rep["max_usd"] is None and rep["skipped"] == []


def test_dry_run_shows_order_and_what_the_cap_would_skip(evals_dir, tmp_path, capsys):
    assert sp.main(["--model", MODEL, "--scenarios", "a,b,c", "--dry-run",
                    "--max-usd", "6", "--runs-dir", str(tmp_path)]) == 0
    lines = [ln.strip() for ln in capsys.readouterr().out.splitlines()[1:]]
    assert [ln.split(":")[0] for ln in lines] == ["t0 a", "t0 c", "t0 b"]
    assert "skipped" in lines[2] and "skipped" not in lines[1]


def test_run_one_hands_the_budget_to_run_scenario(tmp_path, monkeypatch):
    seen = []

    class _P:
        returncode = 1

    monkeypatch.setattr(sp.subprocess, "run", lambda cmd, check: seen.append(cmd) or _P())
    sp.run_one("a", MODEL, tmp_path / "r", max_budget_usd=2.5)
    assert seen[0][-2:] == ["--max-budget-usd", "2.5000"]
    sp.run_one("a", MODEL, tmp_path / "r2")
    assert "--max-budget-usd" not in seen[1]


def test_a_run_the_budget_stopped_is_infra(tmp_path):
    d = _meta(tmp_path, "s", "a", 2.0, budget={"max_usd": 2.0, "hit": True})
    (d / "scorecard.json").write_text(json.dumps({"pass": False, "layers": {}}))
    row = sp.read_run(tmp_path / "s" / "a.t0")
    assert row["verdict"] == "infra" and row["budget_hit"] is True


# --- run_scenario: the budget inside the session -----------------------------

def test_usd_left_spans_turns():
    turns = [{"result": {"total_cost_usd": 1.25}}, {"result": {}},
             {"skipped": "x"}]
    assert rs._usd_left(None, turns) is None
    assert rs._usd_left(5.0, []) == 5.0
    assert rs._usd_left(5.0, turns) == pytest.approx(3.75)


def test_budget_args_round_down_to_the_cent():
    assert rs._budget_args(None) == []
    assert rs._budget_args(2.999) == ["--max-budget-usd", "2.99"]
    assert rs._budget_args(3.0) == ["--max-budget-usd", "3.00"]


def test_budget_hit_reads_the_cli_subtype():
    assert rs._budget_hit([{"result": {"subtype": "error_max_budget_usd"}}])
    assert not rs._budget_hit([{"result": {"subtype": "success"}}, {"skipped": "x"}])


def test_run_scenario_cli_passes_the_flag_to_run(monkeypatch):
    got = {}
    monkeypatch.setattr(rs, "run", lambda *a, **kw: got.update(kw) or 0)
    monkeypatch.setattr(sys, "argv", ["run_scenario.py", "x.json", "--model", "m",
                                      "--max-budget-usd", "4.2"])
    assert rs.main() == 0 and got["max_budget_usd"] == 4.2
    monkeypatch.setattr(sys, "argv", ["run_scenario.py", "x.json", "--model", "m"])
    rs.main()
    assert got["max_budget_usd"] is None


# --- the committed estimates --------------------------------------------------

def test_every_wide_panel_scenario_carries_an_opus_estimate(monkeypatch):
    # validate_scenario imports its sibling `deliverable` lazily; _load only
    # holds evals/ on sys.path while loading, so without this the test passed
    # only when an earlier test in the worker had left it there.
    monkeypatch.syspath_prepend(str(EVALS))
    for sid in sp.WIDE:
        scenario = json.loads((EVALS / "scenarios" / f"{sid}.json").read_text())
        assert grade.validate_scenario(scenario) == [], sid
        est, source = sp.estimate_usd(sid, MODEL, REPO / "no-such-runs-dir")
        assert source == "scenario file" and est > 0, sid
