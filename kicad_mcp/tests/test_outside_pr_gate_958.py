"""``.github/outside_pr_gate.py``: which outside pull requests need a maintainer (#958)."""
from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_SCRIPT = _REPO / ".github" / "outside_pr_gate.py"
REPO, FORK, SHA = "octo/repo", "stranger/repo", "a" * 40


@pytest.fixture
def gate():
    spec = importlib.util.spec_from_file_location("_outside_pr_gate", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _event(head: str | None = FORK, association: str = "NONE") -> dict:
    return {"pull_request": {"number": 7, "author_association": association,
                             "head": {"sha": SHA, "repo": head and {"full_name": head}}}}


def _review(state="APPROVED", association="OWNER", sha=SHA, login="boss") -> dict:
    return {"state": state, "author_association": association, "commit_id": sha,
            "user": {"login": login}}


@pytest.fixture
def pr(gate, tmp_path, monkeypatch):
    """Run the gate on a real two-commit repo; returns its exit status."""
    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                       cwd=tmp_path, check=True, capture_output=True)

    def run(edit, *, event=None, reviews=()) -> int:
        git("init", "-q", "-b", "main")
        (tmp_path / ".github").mkdir()
        (tmp_path / ".github" / "ci.py").write_text("old\n")
        (tmp_path / "code.py").write_text("old\n")
        (tmp_path / "link").symlink_to("code.py")
        git("add", "-A")
        git("commit", "-qm", "base")
        edit(tmp_path)
        git("add", "-A")
        git("commit", "-qm", "change")
        path = tmp_path / "event.json"
        path.write_text(json.dumps(event or _event()))
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("GITHUB_EVENT_PATH", str(path))
        monkeypatch.setenv("GITHUB_REPOSITORY", REPO)

        def fetch(*_):
            if isinstance(reviews, Exception):
                raise reviews
            return list(reviews)
        monkeypatch.setattr(gate, "fetch_reviews", fetch)
        return gate.main(["HEAD^1"])
    return run


def _ci(root: Path) -> None:
    (root / ".github" / "ci.py").write_text("new\n")


def _code(root: Path) -> None:
    (root / "code.py").write_text("new\n")


def test_ordinary_code_passes(pr):
    assert pr(_code) == 0


def test_a_ci_script_needs_a_maintainer(pr, capsys):
    assert pr(_ci) == 1
    assert ".github/ci.py" in capsys.readouterr().out


def test_moving_a_guarded_file_away_is_seen(pr):
    assert pr(lambda r: (r / ".github" / "ci.py").rename(r / "ci.py")) == 1


def test_a_symlink_is_guarded_wherever_it_is(pr):
    assert pr(lambda r: (r / "notes.txt").symlink_to("/etc/hosts")) == 1


def _replace_link(root: Path) -> None:
    (root / "link").unlink()
    (root / "link").write_text("a regular file now\n")


@pytest.mark.parametrize("edit", [_replace_link, lambda r: (r / "link").unlink()])
def test_a_symlink_replaced_or_removed_is_guarded(pr, capsys, edit):
    assert pr(edit) == 1
    assert "'link'  (symlink)" in capsys.readouterr().out


def test_a_submodule_replaced_by_files_is_guarded(gate, tmp_path, monkeypatch):
    def git(*args: str) -> str:
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                              cwd=tmp_path, check=True, capture_output=True, text=True).stdout
    git("init", "-q", "-b", "main")
    git("commit", "-q", "--allow-empty", "-m", "seed")
    git("update-index", "--add", "--cacheinfo", f"160000,{git('rev-parse', 'HEAD').strip()},dep")
    git("commit", "-qm", "base")
    git("rm", "-q", "--cached", "dep")
    (tmp_path / "dep").write_text("a regular file now\n")
    git("add", "dep")
    git("commit", "-qm", "change")
    monkeypatch.chdir(tmp_path)
    assert gate.changed("HEAD^1") == [("dep", "160000")]


def test_an_approval_of_this_commit_opens_it(pr):
    assert pr(_ci, reviews=[_review()]) == 0


@pytest.mark.parametrize("event", [
    _event(head=REPO),                       # a branch here: somebody with write access
    _event(association="COLLABORATOR"),
])
def test_the_projects_own_pull_requests_are_not_checked(pr, event):
    assert pr(_ci, event=event) == 0


def test_a_deleted_fork_is_still_outside(pr):
    assert pr(_ci, event=_event(head=None)) == 1


def test_no_answer_from_the_api_is_not_a_pass(pr):
    assert pr(_ci, reviews=OSError("down")) == 2


@pytest.mark.parametrize("reviews", [
    [],
    [_review(association="NONE")],                              # a stranger approves
    [_review(sha="b" * 40)],                                     # approved, then pushed again
    [_review(), _review(state="CHANGES_REQUESTED")],             # changed their mind
    [_review(), _review(state="DISMISSED")],
    [_review(), _review(state="CHANGES_REQUESTED", login="other")],
])
def test_what_is_not_an_approval(gate, reviews):
    assert not gate.approved(reviews, SHA)


def test_a_later_comment_does_not_undo_an_approval(gate):
    assert gate.approved([_review(), _review(state="COMMENTED")], SHA)


@pytest.mark.parametrize("path", [
    ".github/workflows/ci.yml", ".githooks/pre-push", "CLAUDE.md", "claude.md",
    "kicad_mcp/CLAUDE.md", ".Claude/skills/x/SKILL.md", "sub/.claude/settings.json",
    "uv.lock", "packages/silkrein-core/pyproject.toml", ".mcp.json", ".gitmodules",
    "CONTRIBUTING.md", "docs/agent_claims.md", "kicad_mcp/docs/antenna_workflow.md",
    "packages/VERSIONING.md", "design/krt_submodule_codev_2026-06-13.md",
    "packages/silkrein-route/src/silkrein/route/autorouter/krt_patches/README.md",
    "packages/silkrein-route/src/silkrein/route/autorouter/krt_patches/0.25.0/01-a.patch",
])
def test_guarded_paths(gate, path):
    assert gate.why_guarded(path, "100644")


@pytest.mark.parametrize("path", [
    ".github/tool_surface.json", "docs/fab_profiles.md", "kicad_mcp/tests/test_x.py",
    "packages/silkrein-core/src/silkrein/core/queries.py",
])
def test_open_paths(gate, path):
    assert gate.why_guarded(path, "100644") is None


def test_the_followed_documents_exist_and_claude_md_names_them(gate):
    # A renamed document would otherwise drop out of the guard without a word.
    orders = (_REPO / "CLAUDE.md").read_text(encoding="utf-8").lower()
    tracked = subprocess.run(["git", "ls-files"], cwd=_REPO, check=True,
                             capture_output=True, text=True).stdout.lower().split("\n")
    for path in gate.FOLLOWED:
        assert path in tracked
        assert path in orders


def test_a_submodule_pointer_is_guarded(gate):
    assert gate.why_guarded("references/KiCadRoutingTools", "160000") == "submodule"


def test_ci_runs_it_in_the_required_job():
    ci = (_REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    job = ci.split("\n  leak-gate:\n", 1)[1].split("\n  lint:\n", 1)[0]
    assert "outside_pr_gate.py HEAD^1" in job
