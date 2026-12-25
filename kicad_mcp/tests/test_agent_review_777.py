"""The agent review (#777): what the workflow gives the agent, whose PRs it runs on,
and that ``.github/agent_review/post.py`` never goes green without a verdict."""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

_ROOT = Path(__file__).resolve().parents[2]
_DIR = _ROOT / ".github" / "agent_review"
_TEXT = (_ROOT / ".github" / "workflows" / "agent-review.yml").read_text(encoding="utf-8")
_WORKFLOW = yaml.safe_load(_TEXT)
_JOB = _WORKFLOW["jobs"]["review"]
_STEPS = {s.get("name", s.get("uses", "")): s for s in _JOB["steps"]}

_spec = importlib.util.spec_from_file_location("_agent_review_post", _DIR / "post.py")
assert _spec
assert _spec.loader
post = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(post)


def _finding(severity="suggestion", **kw):
    return {"severity": severity, "file": "a/b.py", "line": 3, "title": "T", "detail": "D"} | kw


def _result(verdict="pass", findings=(), **kw):
    review = {"verdict": verdict, "summary": "S", "findings": list(findings)}
    return json.dumps({"subtype": "success", "is_error": False, "structured_output": review} | kw)


def _run(tmp_path, raw, *args):
    path = tmp_path / "review.json"
    path.write_text(raw, encoding="utf-8")
    return post.main([*args, str(path)])


# --- the verdict -----------------------------------------------------------

@pytest.mark.parametrize(("raw", "why"), [
    ("", "no result"),
    ("not json", "no result"),
    ("[]", "no result"),
    (_result(is_error=True, result="Invalid API key"), "Invalid API key"),
    (_result(structured_output=None, subtype="error_max_budget_usd"), "error_max_budget_usd"),
    (_result("approve"), "schema.json"),
    (_result(structured_output={"verdict": "pass", "summary": "S"}), "schema.json"),
])
def test_no_verdict_fails_and_says_why(tmp_path, capsys, monkeypatch, raw, why):
    monkeypatch.setattr(post, "gh", lambda *a, **k: pytest.fail("posted without a verdict"))
    assert _run(tmp_path, raw) == 1
    out = capsys.readouterr().out
    assert out.startswith("::error::")
    assert why in out


def test_exit_code_follows_the_verdict(tmp_path):
    assert _run(tmp_path, _result(findings=[_finding()]), "--dry-run") == 0
    assert _run(tmp_path, _result("block", [_finding("blocking")]), "--dry-run") == 1


def test_a_blocking_finding_under_pass_blocks(tmp_path, capsys):
    assert _run(tmp_path, _result("pass", [_finding("blocking")]), "--dry-run") == 1
    assert "blocking issues" in capsys.readouterr().out


def test_an_error_cannot_start_a_second_workflow_command(tmp_path, capsys):
    _run(tmp_path, _result(is_error=True, result="x\n::add-mask::y\r::z"))
    assert len(capsys.readouterr().out.splitlines()) == 1


# --- the comment -----------------------------------------------------------

def test_agent_text_mentions_nobody_and_leaks_no_key():
    key = "sk-ant-" + "oat01-abc_DEF"
    review = json.loads(_result(findings=[_finding(detail=f"ask @someone, {key}")]))
    body = post.render(review["structured_output"], "0123456789")
    assert "@someone" not in body
    assert "abc_DEF" not in body
    assert body.startswith(post.MARKER)
    assert "`0123456`" in body
    assert "`a/b.py:3`" in body


def test_a_long_review_still_fits_in_a_comment():
    review = {"verdict": "pass", "summary": "x" * 200_000, "findings": []}
    body = post.render(review, "0" * 40)
    assert len(body) < 65_536
    assert body.endswith(post.FOOTER)


@pytest.mark.parametrize(("comments", "method", "path"), [
    ([], "POST", "repos/o/r/issues/5/comments"),
    # Somebody quoting the marker is not the bot, and the bot has other comments.
    ([("someone", "MARK"), (post.BOT, "other")], "POST", "repos/o/r/issues/5/comments"),
    ([(post.BOT, "MARK old"), ("someone", "hi")], "PATCH", "repos/o/r/issues/comments/1"),
])
def test_one_comment_edited_in_place(monkeypatch, comments, method, path):
    calls = []
    page = [{"id": i, "user": {"login": who}, "body": body.replace("MARK", post.MARKER)}
            for i, (who, body) in enumerate(comments, 1)]

    def gh(*args, payload=None):
        calls.append((args, payload))
        return json.dumps([page])

    monkeypatch.setattr(post, "gh", gh)
    post.post("o/r", "5", "new")
    assert len(calls) == 2
    args, payload = calls[1]
    assert args[:3] == ("-X", method, path)
    assert json.loads(payload) == {"body": "new"}


# --- what the agent is given -----------------------------------------------

def test_the_agent_can_only_read():
    script = (_DIR / "run.sh").read_text(encoding="utf-8")
    assert re.findall(r'--tools "([^"]*)"', script) == ["Read,Grep,Glob"]
    for flag in ("--restricted", "--strict-mcp-config", "--permission-mode dontAsk"):
        assert flag in script
    assert "allowedTools" not in script


def test_no_step_holds_both_the_claude_and_the_github_credential():
    assert "GH_TOKEN" not in _JOB["env"]
    held = {name: str(step.get("env", {})) for name, step in _STEPS.items()}
    assert "secrets.CLAUDE_CODE_OAUTH_TOKEN" in held["Review"]
    for name, env in held.items():
        assert not ("secrets." in env and "github.token" in env), name


def test_the_pr_is_never_checked_out_or_given_secrets_as_a_fork():
    # PyYAML reads the key `on` as True.
    assert set(_WORKFLOW[True]) == {"pull_request"}
    checkouts = [s for s in _JOB["steps"] if s.get("uses", "").startswith("actions/checkout@")]
    assert [c["with"]["ref"] for c in checkouts] == ["${{ github.event.pull_request.base.sha }}"]
    assert checkouts[0]["with"]["persist-credentials"] is False


def test_no_event_text_is_pasted_into_a_script():
    for name, step in _STEPS.items():
        assert "${{" not in step.get("run", ""), name


def test_every_step_after_the_gate_waits_for_it():
    after = _JOB["steps"][1:]
    assert after
    for step in after:
        assert step["if"] == "steps.gate.outputs.run == 'true'"


# --- the shell gates, run for real -----------------------------------------

def _shell(tmp_path, step, **env):
    bash = shutil.which("bash")
    if os.name == "nt" or not bash:
        pytest.skip("the workflow's scripts run on Linux")
    out = tmp_path / "out"
    out.touch()
    env |= {"PATH": os.environ["PATH"], "GITHUB_OUTPUT": str(out)}
    proc = subprocess.run([bash, "-c", _STEPS[step]["run"]], capture_output=True, text=True,
                          check=False, env=env)
    return proc, out.read_text(encoding="utf-8").strip()


_OWN = {"REPO": "o/r", "HEAD_REPO": "o/r", "AUTHOR": "me", "ASSOC": "OWNER", "DRAFT": "false"}


@pytest.mark.parametrize(("change", "run"), [
    ({}, "true"),
    ({"ASSOC": "COLLABORATOR"}, "true"),
    ({"DRAFT": "true"}, "false"),
    ({"HEAD_REPO": "fork/r"}, "false"),
    ({"HEAD_REPO": ""}, "false"),           # the fork was deleted
    ({"ASSOC": "CONTRIBUTOR"}, "false"),
    ({"AUTHOR": "dependabot[bot]"}, "false"),
])
def test_whose_pr_is_reviewed(tmp_path, change, run):
    proc, out = _shell(tmp_path, "Whose PR is it?", **(_OWN | change))
    assert proc.returncode == 0, proc.stderr
    assert out == f"run={run}"
    assert ("::notice::" in proc.stdout) == (run == "false")


_OAT, _API = "sk-ant-" + "oat01-x", "sk-ant-" + "api03-x"


@pytest.mark.parametrize(("oauth", "key", "says"), [
    (_OAT, "", None),
    ("", _API, None),
    (_OAT, _API, None),
    ("", "", "Set the repository secret"),
    (_OAT + "\n", "", "whitespace"),
    (_API, "", "not a claude setup-token"),
    ("", _OAT, "Store it as CLAUDE_CODE_OAUTH_TOKEN"),
])
def test_an_unusable_credential_is_named_and_not_printed(tmp_path, oauth, key, says):
    proc, _ = _shell(tmp_path, "Is there a usable credential?", OAUTH=oauth, KEY=key)
    assert (proc.returncode == 0) == (says is None), proc.stdout + proc.stderr
    if says:
        assert says in proc.stdout
    assert "01-x" not in proc.stdout + proc.stderr
    assert "03-x" not in proc.stdout + proc.stderr
