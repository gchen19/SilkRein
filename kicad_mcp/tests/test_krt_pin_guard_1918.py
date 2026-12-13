"""``.github/krt_pin_guard.py`` (SR-1918) — a PR may not move the KRT pin silently.

PR SR-1916 (an evals squash) carried a stale gitlink and took ``main`` from KRT
v0.22.1 back to v0.22.0; nothing failed, because every existing check compares
the provisioned tree against the pin and a wrong pin verifies like a right one.
These cases pin the policy (``verdict``) and the whole thing end to end in a
throwaway superproject + submodule pair.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / ".github" / "krt_pin_guard.py"

OLD, NEW = "a" * 40, "b" * 40


@pytest.fixture()
def guard():
    if not _SCRIPT.exists():
        pytest.skip(f"{_SCRIPT} not present")
    spec = importlib.util.spec_from_file_location("_krt_pin_guard_under_test", _SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


# --- policy -------------------------------------------------------------------------

def test_an_unchanged_pin_passes_whatever_the_title(guard):
    ok, _ = guard.verdict(OLD, OLD, "evals: round 3", guard.UNKNOWN)
    assert ok


def test_the_1916_shape_is_refused(guard):
    """A move under a title that never mentions the router. Across fork lines it reads
    as DIVERGED, not backward — the declaration rule is the one that catches it."""
    ok, msg = guard.verdict(
        NEW, OLD, "evals: SR-1915 — placement comparison round 3 on main", guard.DIVERGED)
    assert not ok
    assert "title does not say so" in msg and guard.SUBMODULE_REL in msg


@pytest.mark.parametrize("title", [
    "chore(routing): SR-1775 — repin KiCadRoutingTools v0.22.0 -> v0.22.1",
    "chore(krt): bump KRT to 83f1f0b",
    "fix(routing): SR-1918 — re-pin the router",
])
def test_a_declared_forward_move_passes(guard, title):
    ok, msg = guard.verdict(OLD, NEW, title, guard.FORWARD)
    assert ok, msg


def test_a_backward_move_needs_more_than_repin(guard):
    ok, msg = guard.verdict(NEW, OLD, "chore: repin KRT", guard.BACKWARD)
    assert not ok and "BACKWARDS" in msg
    ok, msg = guard.verdict(NEW, OLD, "chore: revert the KRT repin (SR-1775)", guard.BACKWARD)
    assert ok, msg


def test_an_uncheckable_direction_still_demands_the_declaration(guard):
    ok, _ = guard.verdict(OLD, NEW, "evals: round 3", guard.UNKNOWN)
    assert not ok
    ok, msg = guard.verdict(OLD, NEW, "chore: repin KRT", guard.UNKNOWN)
    assert ok and "could not be checked" in msg


def test_a_word_that_merely_contains_krt_does_not_declare(guard):
    ok, _ = guard.verdict(OLD, NEW, "docs: fix the pinout table", guard.FORWARD)
    assert not ok


# --- end to end ---------------------------------------------------------------------

def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "protocol.file.allow=always",
         *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture()
def repos(tmp_path, monkeypatch):
    """A superproject on ``main`` pinning a two-commit submodule at its SECOND commit."""
    for var in ("PR_NUMBER", "PR_TITLE", "GITHUB_REPOSITORY"):
        monkeypatch.delenv(var, raising=False)
    krt = tmp_path / "krt"
    krt.mkdir()
    _git(krt, "init", "-q", "-b", "main")
    shas = []
    for n in (1, 2):
        (krt / "v").write_text(f"{n}\n")
        _git(krt, "add", "v")
        _git(krt, "commit", "-q", "-m", f"v{n}")
        shas.append(_git(krt, "rev-parse", "HEAD"))
    sup = tmp_path / "sup"
    sup.mkdir()
    _git(sup, "init", "-q", "-b", "main")
    _git(sup, "submodule", "add", "-q", str(krt), "references/KiCadRoutingTools")
    _git(sup, "commit", "-q", "-m", "pin v2")
    return sup, shas


def _repin(sup: Path, sha: str, subject: str) -> None:
    _git(sup, "update-index", "--cacheinfo", f"160000,{sha},references/KiCadRoutingTools")
    _git(sup, "commit", "-q", "-m", subject)


def test_e2e_a_stale_pointer_in_an_unrelated_branch_is_refused(guard, repos, capsys):
    sup, (v1, _v2) = repos
    _git(sup, "switch", "-q", "-c", "evals/round-3")
    _repin(sup, v1, "evals: round 3")
    rc = guard.main(["--repo-root", str(sup), "--vs-base", "main", "--title", "evals: round 3"])
    assert rc == 1
    assert "(backward)" in capsys.readouterr().out


def test_e2e_the_title_falls_back_to_the_commits_that_touch_the_pin(guard, repos):
    sup, (v1, _v2) = repos
    _git(sup, "switch", "-q", "-c", "chore/downgrade")
    _repin(sup, v1, "chore: revert the KRT pin to v1")
    assert guard.main(["--repo-root", str(sup), "--vs-base", "main"]) == 0


def test_e2e_a_branch_behind_a_repin_is_not_asked_to_explain_it(guard, repos):
    """``main`` repins AFTER the branch was cut; the branch never touched the pin."""
    sup, (v1, _v2) = repos
    _git(sup, "switch", "-q", "-c", "docs/unrelated")
    (sup / "README").write_text("x\n")
    _git(sup, "add", "README")
    _git(sup, "commit", "-q", "-m", "docs: unrelated")
    _git(sup, "switch", "-q", "main")
    _repin(sup, v1, "chore: revert the KRT pin")
    _git(sup, "switch", "-q", "docs/unrelated")
    assert guard.main(["--repo-root", str(sup), "--vs-base", "main", "--title", "docs: x"]) == 0


