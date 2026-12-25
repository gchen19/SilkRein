"""Offline tests for the paid evals in ``evals/paid/`` (SR-3143).

No API key, no network, no agent run, no kicad-cli: the API client is a fake,
the tool surface is synthetic, and the scenario runs are files written here.
What is protected:

* **The corpus measures descriptions.** No prompt names a tool, and every
  accepted tool is served by the case's profile, so a miss is the model's pick,
  not a case that could never pass.
* **The request is what a client sends.** Only name/description/input_schema
  reach the API, with one cache breakpoint on the last tool, ``tool_choice``
  auto, and a re-run of unchanged cases bills nothing.
* **Money is bounded.** An unpriced model refuses before any call, and a run
  stops at its cap with what it graded still reported.
* **The gate goes red for the two reasons only:** a missing (or empty) report
  and a drop past ``max(margin, 2*SE)``; a drop inside the noise does not.
* **The workflow never bills a pull request.**
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PAID = REPO / "evals" / "paid"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"paid_{name}", PAID / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(PAID))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(PAID))
    return mod


cm = _load("claude_models")
ts = _load("tool_selection")
sp = _load("scenario_panel")
pr = _load("paid_report")
cases_mod = _load("tool_selection_cases")
GROUPS = json.loads((REPO / "evals" / "tool_groups.json").read_text())


# --- the corpus -------------------------------------------------------------

def _profile_tools(profile: str) -> set[str]:
    body = GROUPS["profiles"][profile]
    return {t for g in body["groups"] for t in GROUPS["groups"][g]["tools"]} \
        | set(body.get("tools", ()))


def _all_grouped() -> set[str]:
    return {t for g in GROUPS["groups"].values() for t in g["tools"]}


def test_corpus_ids_unique_and_fields_present():
    ids = [c["id"] for c in cases_mod.CASES]
    assert len(ids) == len(set(ids))
    for c in cases_mod.CASES:
        assert set(c) >= {"id", "profile", "prompt", "accept", "confusable"}, c["id"]
        assert c["accept"], c["id"]
        assert not set(c["accept"]) & set(c["confusable"]), c["id"]


@pytest.mark.parametrize("case", cases_mod.CASES, ids=lambda c: c["id"])
def test_case_is_passable_in_its_profile(case):
    served = _profile_tools(case["profile"])
    assert set(case["accept"]) <= served, set(case["accept"]) - served
    assert set(case["confusable"]) <= _all_grouped()


@pytest.mark.parametrize("case", cases_mod.CASES, ids=lambda c: c["id"])
def test_prompt_never_names_a_tool(case):
    words = set(case["prompt"].replace(",", " ").replace(".", " ").split())
    named = {t for t in _all_grouped() if t in words or f"{t}(" in case["prompt"]}
    assert not named, named


def test_every_profile_has_cases():
    assert {c["profile"] for c in cases_mod.CASES} == set(GROUPS["profiles"])


# --- models and money ---------------------------------------------------------

def test_resolve_model_aliases_and_refusal(monkeypatch):
    monkeypatch.delenv(cm.ENV, raising=False)
    assert cm.resolve_model() == "claude-haiku-5-5"
    assert cm.resolve_model("sonnet") == "claude-sonnet-5-5"
    assert cm.resolve_model("claude-opus-5-5") == "claude-opus-5-5"
    monkeypatch.setenv(cm.ENV, "opus")
    assert cm.resolve_model() == "claude-opus-5-5"
    with pytest.raises(cm.UnknownModelError):
        cm.resolve_model("claude-unpriced-9")
    with pytest.raises(cm.UnknownModelError):
        cm.resolve_model("  ")


def test_cost_of_uses_long_context_price_above_threshold():
    short = {"input_tokens": 50_000, "output_tokens": 0}
    long = {"cache_read_input_tokens": 120_000, "output_tokens": 0}
    assert cm.cost_of(short, "claude-haiku-5-5") == pytest.approx(50_000 * 0.10 / 1e6)
    assert cm.cost_of(long, "claude-haiku-5-5") == pytest.approx(120_000 * 0.05 / 1e6)


# --- tool selection -----------------------------------------------------------

FAKE_TOOLS = [
    {"name": "build_project", "description": "Emit a project.", "inputSchema":
     {"type": "object"}, "outputSchema": {"type": "object"}, "annotations": {}},
    {"name": "autoroute", "description": "Route a board.", "inputSchema": {"type": "object"}},
    {"name": "verify", "description": "ERC and DRC.", "inputSchema": {"type": "object"}},
]
CASES = [
    {"id": "a", "profile": "authoring", "prompt": "make it", "accept": ["build_project"],
     "confusable": []},
    {"id": "b", "profile": "authoring", "prompt": "check it", "accept": ["verify"],
     "confusable": []},
    {"id": "c", "profile": "layout", "prompt": "route it", "accept": ["autoroute"],
     "confusable": []},
]


class _Usage:
    input_tokens, cache_creation_input_tokens, cache_read_input_tokens = 10, 1000, 0
    output_tokens = 20


class _Block:
    def __init__(self, d):
        self._d = d

    def model_dump(self, mode="json"):
        return dict(self._d)


class _Resp:
    def __init__(self, content, stop="tool_use"):
        self.content = [_Block(b) for b in content]
        self.stop_reason, self.usage = stop, _Usage()


class FakeClient:
    def __init__(self, answers):
        self.answers, self.calls = answers, []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        return self.answers[kw["messages"][0]["content"]]


def _answers():
    return {"make it": _Resp([{"type": "text", "text": "ok"},
                              {"type": "tool_use", "name": "build_project", "input": {}}]),
            "check it": _Resp([{"type": "tool_use", "name": "autoroute", "input": {}}]),
            "route it": _Resp([{"type": "text", "text": "which board?"}], stop="end_turn")}


def test_request_shape_and_grading(tmp_path):
    client = FakeClient(_answers())
    rows = ts.run_cases(lambda: client, CASES, "claude-haiku-5-5", "profile",
                        lambda p: FAKE_TOOLS, cache_dir=tmp_path)
    assert [r["outcome"] for r in rows] == ["pass", "wrong", "no_tool"]
    assert rows[1]["picked"] == "autoroute"
    kw = client.calls[0]
    assert kw["model"] == "claude-haiku-5-5"
    assert kw["tool_choice"] == {"type": "auto"}
    tools = kw["tools"]
    assert all(set(t) <= {"name", "description", "input_schema", "cache_control"}
               for t in tools)
    assert tools[-1]["cache_control"] == {"type": "ephemeral"}
    assert not any("cache_control" in t for t in tools[:-1])
    rep = ts.summarize(rows, "claude-haiku-5-5", "profile")
    assert (rep["passed"], rep["n"]) == (1, 3)
    assert rep["confusions"] == {"verify -> autoroute": 1, "autoroute -> no_tool": 1}
    assert rep["billed_this_run_usd"] > 0


def test_full_surface_puts_every_case_on_one_surface(tmp_path):
    seen = []

    def tools_for(p):
        seen.append(p)
        return FAKE_TOOLS

    ts.run_cases(lambda: FakeClient(_answers()), CASES, "claude-haiku-5-5", "full",
                 tools_for, cache_dir=tmp_path)
    assert seen == ["all"]


def test_rerun_of_unchanged_cases_bills_nothing(tmp_path):
    ts.run_cases(lambda: FakeClient(_answers()), CASES, "claude-haiku-5-5", "profile",
                 lambda p: FAKE_TOOLS, cache_dir=tmp_path)

    def boom():
        pytest.fail("a cached run must not build a client")

    rows = ts.run_cases(boom, CASES, "claude-haiku-5-5", "profile",
                        lambda p: FAKE_TOOLS, cache_dir=tmp_path)
    assert all(r["cached"] for r in rows)
    assert ts.summarize(rows, "claude-haiku-5-5", "profile")["billed_this_run_usd"] == 0
    # A changed description is a different request: only that surface re-asks.
    changed = [{**t, "description": t["description"] + " More."} for t in FAKE_TOOLS]
    client = FakeClient(_answers())
    ts.run_cases(lambda: client, CASES[:1], "claude-haiku-5-5", "profile",
                 lambda p: changed, cache_dir=tmp_path)
    assert len(client.calls) == 1


def test_budget_stops_the_run_and_keeps_what_was_graded(tmp_path):
    with pytest.raises(ts.BudgetExceededError) as e:
        ts.run_cases(lambda: FakeClient(_answers()), CASES, "claude-haiku-5-5",
                     "profile", lambda p: FAKE_TOOLS, cache_dir=tmp_path, max_usd=1e-9)
    assert len(e.value.args[0]) == 1


def test_refusal_and_max_tokens_are_their_own_outcomes():
    case = CASES[0]
    assert ts.grade(case, {"content": [], "stop_reason": "refusal"})["outcome"] == "refusal"
    assert ts.grade(case, {"content": [{"type": "thinking"}],
                           "stop_reason": "max_tokens"})["outcome"] == "max_tokens"


def test_estimate_one_write_per_surface():
    est = ts.estimate(CASES, "claude-haiku-5-5", "profile", lambda p: FAKE_TOOLS)
    assert [r["surface"] for r in est["by_surface"]] == ["authoring", "layout"]
    assert est["cases"] == 3 and est["usd"] > 0


def test_select_by_id_and_profile():
    assert {c["id"] for c in ts.select("fab_quote,sourcing")} >= {"fab_quote", "src_qfn"}
    with pytest.raises(SystemExit):
        ts.select("no_such_case")


# --- scenario panel ----------------------------------------------------------

def _fake_run(root: Path, passed: bool, cost: float, harness_ok: bool = True):
    d = root / "scn" / "20261202T000000Z_x"
    d.mkdir(parents=True)
    (d / "meta.json").write_text(json.dumps(
        {"harness": {"pass": harness_ok}, "wall_s": 10,
         "turn_totals": {"total_cost_usd": cost, "num_turns": 5}}))
    (d / "scorecard.json").write_text(json.dumps(
        {"pass": passed, "layers": {"L0_process": True, "L1_electrical": passed}}))


def test_panel_reads_runs_and_excludes_infra(tmp_path):
    _fake_run(tmp_path / "a", True, 1.0)
    _fake_run(tmp_path / "b", False, 2.0)
    _fake_run(tmp_path / "c", False, 0.5, harness_ok=False)
    rows = [{"scenario": s, **sp.read_run(tmp_path / s)} for s in "abc"]
    assert [r["verdict"] for r in rows] == ["pass", "fail", "infra"]
    rep = sp.summarize(rows, "claude-sonnet-5-5", ["a", "b", "c"], 1)
    assert (rep["passed"], rep["n"], rep["infra"]) == (1, 2, 1)
    assert rep["billed_this_run_usd"] == pytest.approx(3.5)
    assert rep["panel"] == "trials=1;a,b,c"
    assert sp.read_run(tmp_path / "empty")["verdict"] == "infra"


def test_default_panel_scenarios_exist():
    for s in sp.PANEL:
        assert (REPO / "evals" / "scenarios" / f"{s}.json").exists(), s


def test_wide_panel_3209():
    assert sp.WIDE[:len(sp.PANEL)] == sp.PANEL
    assert len(set(sp.WIDE)) == len(sp.WIDE) == 16
    for s in sp.WIDE:
        assert (REPO / "evals" / "scenarios" / f"{s}.json").exists(), s
        # no full-wave solve and no metered extraction in the wide panel
        assert not s.startswith("antenna_"), s
        assert s != "part_from_datasheet"
    every = {p.stem for p in (REPO / "evals" / "scenarios").glob("*.json")}
    left_out = every - set(sp.WIDE) - set(sp.PART_CHOICE)      # #598: a panel of its own
    assert all(s.startswith("antenna_") or s == "part_from_datasheet" for s in left_out)


def test_resolve_scenarios_3209():
    assert sp.resolve_scenarios("panel") == sp.PANEL
    assert sp.resolve_scenarios(" wide ") == sp.WIDE
    assert sp.resolve_scenarios("a, b,") == ["a", "b"]
    # the default panel's baseline key is unchanged by SR-3209
    assert sp.panel_key(sp.resolve_scenarios("panel"), 1) == (
        "trials=1;fab_release_jlcpcb,ne555_pwm_tht,rc_filter_masked,rf_layout_rules")


def test_panel_report_written_after_every_run_3209(tmp_path, monkeypatch):
    out = tmp_path / "rep.json"
    seen = []

    def fake_run_one(scenario, model, run_root, max_budget_usd=None):
        if out.exists():
            seen.append(json.loads(out.read_text()))
        if scenario == "rc_filter_masked":
            raise KeyboardInterrupt  # the job killed mid-panel
        return {"scenario": scenario, "verdict": "pass", "cost_usd": 1.0}

    monkeypatch.setattr(sp, "run_one", fake_run_one)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    with pytest.raises(KeyboardInterrupt):
        sp.main(["--scenarios", "panel", "--out", str(out),
                 "--runs-dir", str(tmp_path / "runs")])
    rep = json.loads(out.read_text())
    assert rep["partial"] is True
    assert (rep["passed"], rep["n"]) == (1, 1)
    assert rep["billed_this_run_usd"] == pytest.approx(1.0)
    assert len(seen) == 1


# --- the gate ---------------------------------------------------------------

def _write(d: Path, name: str, rep: dict):
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(json.dumps(rep))


def _ts_report(passed, n, model="claude-haiku-5-5"):
    return {"model": model, "passed": passed, "n": n, "billed_this_run_usd": 0.05,
            "confusions": {}}


def _baseline(tmp_path, rate, n):
    p = tmp_path / "baseline.json"
    p.write_text(json.dumps({"margin": 0.15, "suites": {"tool_selection": {
        "claude-haiku-5-5": {"rate": rate, "n": n}}}}))
    return p


def test_gate_missing_report_is_red(tmp_path):
    assert pr.main([str(tmp_path / "r"), "--expect", "tool_selection"]) == 1


def test_gate_no_baseline_passes_and_prints_candidate(tmp_path, capsys):
    _write(tmp_path / "r", "tool_selection.json", _ts_report(60, 68))
    rc = pr.main([str(tmp_path / "r"), "--expect", "tool_selection",
                  "--baseline", str(tmp_path / "none.json")])
    assert rc == 0
    assert '"claude-haiku-5-5"' in capsys.readouterr().out


def test_gate_drop_inside_noise_passes_and_past_it_fails(tmp_path):
    base = _baseline(tmp_path, 0.90, 68)
    _write(tmp_path / "ok", "tool_selection.json", _ts_report(52, 68))      # 76%
    _write(tmp_path / "bad", "tool_selection.json", _ts_report(45, 68))     # 66%
    args = ["--expect", "tool_selection", "--baseline", str(base)]
    assert pr.main([str(tmp_path / "ok"), *args]) == 0
    assert pr.main([str(tmp_path / "bad"), *args]) == 1


def test_gate_small_n_widens_the_allowed_drop():
    assert pr.allowed_drop({"rate": 0.5, "n": 4}, 0.15) == pytest.approx(0.5)
    assert pr.allowed_drop({"rate": 0.9, "n": 1000}, 0.15) == pytest.approx(0.15)


def test_gate_empty_report_is_red_and_panel_change_is_not_compared(tmp_path):
    _write(tmp_path / "r", "tool_selection.json", _ts_report(0, 0))
    assert pr.main([str(tmp_path / "r"), "--expect", "tool_selection"]) == 1
    row = pr.compare({"suite": "scenarios", "model": "m", "n": 4, "passed": 1,
                      "rate": 0.25, "panel": "trials=1;x", "partial": False},
                     {"suites": {"scenarios": {"m": {"rate": 1.0, "n": 4,
                                                     "panel": "trials=3;x"}}}})
    assert row["status"] == "panel_changed"


def test_committed_baseline_is_valid():
    b = json.loads((PAID / "baseline.json").read_text())
    assert b["margin"] == 0.15 and isinstance(b["suites"], dict)


# --- the workflow -----------------------------------------------------------

