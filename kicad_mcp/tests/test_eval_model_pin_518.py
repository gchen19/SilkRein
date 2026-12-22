"""#518: an eval run names its model, and records the one the CLI really ran.

The CLI's default model changed between two antenna rounds; the driver followed
it silently and wrote ``default``. The claude CLI is stubbed throughout.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

EVALS = Path(__file__).resolve().parents[2] / "evals"
sys.path.insert(0, str(EVALS))

import agent_session  # noqa: E402
import run_scenario as rs  # noqa: E402

sys.path.insert(0, str(EVALS / "paid"))
import scenario_panel as sp  # noqa: E402


def _init(model):
    return {"type": "system", "subtype": "init", "session_id": "s1",
            "tools": ["Read"], "model": model}


def _said(model):
    return {"type": "assistant", "session_id": "s1",
            "message": {"id": "m", "model": model, "content": []}}


def _done(*billed):
    return {"type": "result", "subtype": "success", "session_id": "s1",
            "num_turns": 1, "total_cost_usd": 0.01,
            "modelUsage": {m: {"costUSD": 0.01} for m in billed}}


@pytest.fixture
def drive(tmp_path, monkeypatch):
    """``drive(model, *turns)`` runs the real driver; each turn is an event list."""
    import grade

    monkeypatch.setenv(rs.EVALS_CACHE_ENV, str(tmp_path / "cache"))
    monkeypatch.setattr(rs, "venv_preflight", lambda *a, **k: None)
    monkeypatch.setattr(rs, "_freerouting_busy", lambda: None)
    monkeypatch.setattr(rs, "_resolved_server_path", lambda p: "x")
    monkeypatch.setattr(grade, "grade_run", lambda *a: {
        "pass": True, "harness": {"pass": True}})
    runs, cmds = tmp_path / "runs", []

    def go(model, *turns):
        feed = iter(turns)

        def fake(cmd, *, stdout, **_kw):
            cmds.append(cmd)
            stdout.write("".join(json.dumps(e) + "\n" for e in next(feed)))
            stdout.flush()
            return 0, {"terminated": [], "killed": []}

        monkeypatch.setattr(rs, "run_agent", fake)
        spath = tmp_path / "s.json"
        spath.write_text(json.dumps(
            {"id": "t", "allowed_tools": ["Read"],
             "turns": [{"prompt": "go"} for _ in turns] or [{"prompt": "go"}]}))
        rc = rs.run(spath, model, runs, None, None)
        metas = sorted(runs.rglob("meta.json"))
        return rc, metas[-1] if metas else None, cmds
    return go


@pytest.mark.parametrize("model", [None, "", "  ", "default", "Default"])
def test_a_run_without_a_pinned_model_is_refused_before_anything_starts(
        drive, tmp_path, capsys, model):
    rc, meta, cmds = drive(model)
    assert rc == 2 and meta is None and cmds == []
    assert not (tmp_path / "runs").exists()
    assert "--model" in capsys.readouterr().err


def test_the_command_line_requires_the_model(monkeypatch, capsys):
    monkeypatch.setattr(rs, "run", lambda *a, **k: pytest.fail("started a run"))
    monkeypatch.setattr(sys, "argv", ["run_scenario.py", "s.json"])
    with pytest.raises(SystemExit) as exc:
        rs.main()
    assert exc.value.code == 2 and "--model" in capsys.readouterr().err


def test_the_name_asked_for_and_the_model_that_ran_are_both_recorded(drive):
    rc, meta_path, cmds = drive(
        "opus", [_init("claude-opus-5-5"), _said("claude-opus-5-5"),
                 _done("claude-opus-5-5", "claude-haiku-5")])
    assert rc == 0
    assert cmds[0][cmds[0].index("--model") + 1] == "opus"
    assert "_opus_" in meta_path.parent.name
    meta = json.loads(meta_path.read_text())
    assert meta["model"] == "opus"
    assert meta["model_reported"] == {
        "session": ["claude-opus-5-5"], "answered": ["claude-opus-5-5"],
        "billed": ["claude-opus-5-5", "claude-haiku-5"]}
    # ...and the panel carries the resolved name into its own rows.
    row = sp.read_run(meta_path.parents[2])
    assert row["model_reported"] == ["claude-opus-5-5"]


def test_a_later_turn_on_another_model_shows(drive):
    _rc, meta_path, _cmds = drive(
        "opus", [_init("claude-opus-5-5"), _done()], [_init("claude-opus-6"), _done()])
    meta = json.loads(meta_path.read_text())
    assert meta["model_reported"]["session"] == ["claude-opus-5-5", "claude-opus-6"]


def test_a_silent_cli_reports_nothing_rather_than_the_requested_name():
    events = [{"type": "system", "subtype": "init"}, _said("<synthetic>"),
              {"type": "result"}]
    assert agent_session.reported_models(events) == {
        "session": [], "answered": [], "billed": []}


@pytest.mark.parametrize(("name", "leaf"), [
    ("claude-opus-5-5", "claude-opus-5-5"),
    ("claude-opus-5-5[1m]", "claude-opus-5-5-1m"),
    ("us.vendor/claude-x:0", "us.vendor-claude-x-0"),
    ("../..", "model")])
def test_the_model_is_one_safe_path_component(name, leaf):
    assert rs._dir_safe(name) == leaf
