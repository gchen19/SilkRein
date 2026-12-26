"""``.github/claim.py`` and a KRT submodule that carries SilkRein's patches (#908).

``.gitmodules`` says ``ignore = dirty`` for KRT, so plain ``git status`` is silent about
everything inside it. The claim protocol must still see work somebody left there before it
frees a branch, and must not call our own patches work. Real git repositories throughout.
"""
from __future__ import annotations

import contextlib
import importlib.util
import subprocess
from pathlib import Path

import pytest
from silkrein.route.autorouter import krt_patches as kp

_REPO = Path(__file__).resolve().parents[2]
SUB = "references/KiCadRoutingTools"
BRANCH = "feat/908-x"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
         "-c", "protocol.file.allow=always", *args],
        cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"_{name}_908", _REPO / ".github" / f"{name}.py")
    assert spec
    assert spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def claim():
    return _load("claim")


@pytest.fixture
def tree(tmp_path) -> Path:
    """A worktree on a claimed branch whose KRT submodule is at the pin, not provisioned."""
    krt = tmp_path / "krt"
    (krt / "tests").mkdir(parents=True)
    _git(krt, "init", "-q", "-b", "main")
    (krt / "VERSION").write_text("1.0\n")
    (krt / "a.py").write_text("one\n" + "x\n" * 9 + "end\n")
    (krt / "plain.py").write_text("plain\n")
    (krt / "tests" / "t.py").write_text("t\n")
    _git(krt, "add", ".")
    _git(krt, "commit", "-qm", "base")
    pin = _git(krt, "rev-parse", "HEAD")
    (krt / "a.py").write_text("ONE\n" + "x\n" * 9 + "end\n")
    (krt / "tests" / "new.py").write_text("new\n")
    _git(krt, "add", ".")
    _git(krt, "commit", "-qm", "A change\n\nWhy.")
    kp.export(krt, pin, tmp_path / "series" / "1.0")
    _git(krt, "reset", "-q", "--hard", pin)

    sup = tmp_path / "super"
    sup.mkdir()
    _git(sup, "init", "-q", "-b", "main")
    _git(sup, "submodule", "--quiet", "add", str(krt), SUB)
    _git(sup, "config", "--file", ".gitmodules", f"submodule.{SUB}.ignore", "dirty")
    _git(sup, "add", ".")
    _git(sup, "commit", "-qm", "base")
    wt = tmp_path / "wt"
    _git(sup, "worktree", "add", "-q", "-b", BRANCH, str(wt))
    _git(wt, "submodule", "--quiet", "update", "--init")
    return wt


def _provision(tree: Path) -> Path:
    """What ``provision_krt.py`` leaves behind, short of the exclude file: patches and stamp,
    the venv link, the rust core."""
    sub = tree / SUB
    kp.apply(sub, tree.parent / "series")
    (sub / ".venv").symlink_to(tree.parent)
    (sub / "rust_router").mkdir()
    (sub / "rust_router" / "grid_router.so").write_bytes(b"so")
    return sub


def _held(claim, tree, monkeypatch) -> tuple[list[str], bool]:
    """(paths that count as work, does the reaper see a holder with work?)"""
    monkeypatch.setattr(claim, "_repo_root", lambda: str(tree))
    head = _git(tree, "rev-parse", "HEAD")
    holders = claim._holders_with_work(claim._local_holders(BRANCH, head))
    return claim._uncommitted_paths(str(tree)), bool(holders)


def test_plain_git_status_is_blind_here(tree):
    """The reason ``_porcelain_v2`` overrides the setting."""
    (tree / SUB / "plain.py").write_text("work\n")
    assert _git(tree, "status", "--porcelain") == ""


def test_provisioning_alone_is_no_work(claim, tree, monkeypatch):
    _load("provision_krt").exclude_artifacts(_provision(tree))
    assert _held(claim, tree, monkeypatch) == ([], False)


def _edit_patched(sub):
    (sub / "a.py").write_text((sub / "a.py").read_text() + "mine\n")


def _edit_added(sub):
    (sub / "tests" / "new.py").write_text("mine\n")


def _edit_plain(sub):
    (sub / "plain.py").write_text("mine\n")


def _new_file(sub):
    (sub / "mine.py").write_text("mine\n")


def _new_file_in_new_dir(sub):
    (sub / "mine").mkdir()
    (sub / "mine" / "m.py").write_text("mine\n")


def _delete_plain(sub):
    (sub / "plain.py").unlink()


def _delete_patched(sub):
    (sub / "a.py").unlink()


def _stage_plain(sub):
    _edit_plain(sub)
    _git(sub, "add", "plain.py")


def _stage_then_revert(sub):
    """The work is only in the submodule's index."""
    _stage_plain(sub)
    (sub / "plain.py").write_text("plain\n")


def _stage_patched_then_back(sub):
    """The hand edit is only in the index; the file itself is as the patch left it."""
    before = (sub / "a.py").read_text()
    _edit_patched(sub)
    _git(sub, "add", "a.py")
    (sub / "a.py").write_text(before)


def _stage_new(sub):
    _new_file(sub)
    _git(sub, "add", "mine.py")


def _commit(sub):
    _edit_plain(sub)
    _git(sub, "commit", "-qam", "mine")


def _commit_and_edit(sub):
    _commit(sub)
    _edit_patched(sub)


def _rename(sub):
    _git(sub, "mv", "plain.py", "other.py")


@pytest.mark.parametrize("work", [
    _edit_patched, _edit_added, _edit_plain, _new_file, _new_file_in_new_dir, _delete_plain,
    _delete_patched, _stage_plain, _stage_then_revert, _stage_patched_then_back, _stage_new,
    _commit, _commit_and_edit, _rename], ids=lambda f: f.__name__.strip("_"))
def test_work_on_top_of_a_provisioned_tree_is_seen(claim, tree, monkeypatch, work):
    sub = _provision(tree)
    _load("provision_krt").exclude_artifacts(sub)
    work(sub)
    paths, held = _held(claim, tree, monkeypatch)
    assert paths
    assert held


def test_a_moved_submodule_staged_in_the_superproject_is_seen(claim, tree, monkeypatch):
    sub = _provision(tree)
    _commit(sub)
    _git(tree, "add", SUB)
    paths, held = _held(claim, tree, monkeypatch)
    assert paths == [SUB]
    assert held


def test_an_edit_made_before_provisioning_is_seen(claim, tree, monkeypatch):
    """A hand edit in a file the patches also change, far enough from them to fit: ``apply``
    must not put it under the stamp, where it reads as provisioning."""
    sub = tree / SUB
    (sub / "a.py").write_text((sub / "a.py").read_text() + "mine\n")
    assert _held(claim, tree, monkeypatch) == ([f"{SUB}/a.py"], True)
    with contextlib.suppress(kp.PatchError):
        _provision(tree)
    assert "mine" in (sub / "a.py").read_text()
    paths, held = _held(claim, tree, monkeypatch)
    assert f"{SUB}/a.py" in paths
    assert held


def test_a_broken_stamp_hides_nothing(claim, tree, monkeypatch):
    sub = _provision(tree)
    (sub / kp.STAMP).write_text("{")
    paths, held = _held(claim, tree, monkeypatch)
    assert f"{SUB}/a.py" in paths
    assert held


def test_the_two_lists_of_provisioned_files_agree(claim):
    pk = _load("provision_krt")
    assert {p.lstrip("/") for p in pk.PROVISIONED_ARTIFACTS} == set(
        claim.SUBMODULE_PROVISIONING_ARTIFACTS)
