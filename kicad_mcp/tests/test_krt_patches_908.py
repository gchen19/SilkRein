"""SilkRein's KRT changes as patch files on the official KRT (#908)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from silkrein.route.autorouter import krt_patches as kp
from silkrein.route.autorouter import routability_krt_install as install


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def _body(first: str, last: str) -> str:
    """Long enough that a change to the last line is not in the first line's context."""
    return "\n".join([first, *(f"line {i}" for i in range(9)), last, ""])


@pytest.fixture
def krt(tmp_path) -> tuple[Path, Path]:
    """A tiny KRT repository at version 1.0 and a two-patch series for it. The second
    patch changes a file the first one changed, and adds one."""
    tree = tmp_path / "krt"
    tree.mkdir()
    _git(tree, "init", "-q", "-b", "main")
    (tree / "VERSION").write_text("1.0\n")
    (tree / "a.py").write_text(_body("one", "three"))
    _git(tree, "add", ".")
    _git(tree, "commit", "-qm", "base")
    _git(tree, "tag", "v1.0")
    work = tmp_path / "work"
    _git(tmp_path, "clone", "-q", str(tree), str(work))
    (work / "a.py").write_text(_body("ONE", "three"))
    _git(work, "commit", "-qam", "First change\n\nWhy it is there.\n\nSigned-off-by: x <x@y>")
    (work / "a.py").write_text(_body("ONE", "THREE"))
    (work / "new.py").write_text("new\n")
    _git(work, "add", ".")
    _git(work, "commit", "-qm", "Second change")
    root = tmp_path / "series"
    kp.export(work, "v1.0", root / "1.0")
    return tree, root


def test_export_writes_one_named_patch_per_commit_without_trailers(krt):
    _tree, root = krt
    names = [p.name for p in kp.series("1.0", root)]
    assert names == ["01-first-change.patch", "02-second-change.patch"]
    text = (root / "1.0" / names[0]).read_text()
    assert text.startswith("First change\n\nWhy it is there.\n\n---\n")
    assert "Signed-off-by" not in text


def test_apply_then_unapply_gives_the_original_tree_back(krt):
    tree, root = krt
    assert kp.status(tree, root)["state"] == kp.NOT_APPLIED
    kp.apply(tree, root)
    assert (tree / "a.py").read_text() == _body("ONE", "THREE")
    assert (tree / "new.py").exists()
    assert kp.status(tree, root)["state"] == kp.APPLIED
    assert "already" in kp.apply(tree, root)
    kp.unapply(tree)
    assert _git(tree, "status", "--porcelain") == ""


def test_a_patch_that_does_not_fit_changes_nothing(krt):
    tree, root = krt
    (tree / "a.py").write_text(_body("one", "something else"))   # only patch two fails
    _git(tree, "commit", "-qam", "upstream moved on")
    before = (tree / "a.py").read_text()
    with pytest.raises(kp.PatchError, match="02-second-change"):
        kp.apply(tree, root)
    assert (tree / "a.py").read_text() == before
    assert not (tree / kp.STAMP).exists()


def test_a_hand_edit_on_top_is_refused_both_ways(krt):
    tree, root = krt
    kp.apply(tree, root)
    (tree / "a.py").write_text(_body("ONE", "THREE") + "mine\n")
    assert kp.status(tree, root)["state"] == kp.EDITED
    for call in (lambda: kp.apply(tree, root), lambda: kp.unapply(tree)):
        with pytest.raises(kp.PatchError, match=r"a\.py"):
            call()
    assert (tree / "a.py").read_text() == _body("ONE", "THREE") + "mine\n"


def test_an_edit_the_patches_fit_over_is_refused_not_absorbed(krt):
    """Stamped with the patches it would pass for ours, and a clean-up could delete it."""
    tree, root = krt
    mine = _body("one", "three").replace("line 4", "my work")
    (tree / "a.py").write_text(mine)
    with pytest.raises(kp.EditedError, match=r"a\.py"):
        kp.apply(tree, root)
    assert (tree / "a.py").read_text() == mine
    assert not (tree / kp.STAMP).exists()


def test_commits_and_export_give_the_same_series_back(krt, tmp_path):
    tree, root = krt
    _git(tree, "config", "user.name", "t")
    _git(tree, "config", "user.email", "t@example.com")
    _git(tree, "config", "diff.noprefix", "true")
    kp.commit_each(tree, root)
    again = kp.export(tree, "v1.0", tmp_path / "again")
    assert [p.read_text() for p in again] == [p.read_text() for p in kp.series("1.0", root)]


def test_export_refuses_a_commit_that_holds_the_stamp(krt, tmp_path):
    tree, root = krt
    kp.apply(tree, root)
    _git(tree, "add", "-A")
    _git(tree, "commit", "-qm", "all at once")
    with pytest.raises(kp.PatchError, match="commit"):
        kp.export(tree, "v1.0", tmp_path / "out")


def _own_path() -> dict[str, str]:
    """For a fresh Python: a checkout's packages are not installed, ``kicad_mcp`` finds them."""
    return {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, sys.path))}


def test_the_module_runs_with_dash_m(krt):
    tree, _root = krt
    out = subprocess.run(
        [sys.executable, "-m", "silkrein.route.autorouter.krt_patches", "status", str(tree)],
        capture_output=True, text=True, check=False,
        env=_own_path())
    assert '"version": "1.0"' in out.stdout, out.stderr


def test_a_pin_without_a_series_is_not_ready(krt):
    tree, root = krt
    (tree / "VERSION").write_text("9.9\n")
    assert not kp.pin_is_ready(kp.status(tree, root), root)
    assert kp.pin_is_ready(kp.status(tree, root / "none"), root / "none")


@pytest.mark.parametrize("after", [0, 1])
def test_a_killed_apply_is_finished_by_the_next(krt, after):
    """Without its clean-up, as a kill leaves it: the stamp and ``after`` files written."""
    tree, root = krt
    real = kp._restore

    def killed(where, files):
        real(where, dict(list(files.items())[:after]))
        os._exit(9)

    pid = os.fork()
    if pid == 0:
        kp._restore = killed
        kp.apply(tree, root)
    os.waitpid(pid, 0)
    assert kp.status(tree, root)["state"] == kp.STALE
    kp.apply(tree, root)
    assert kp.status(tree, root)["state"] == kp.APPLIED
    kp.unapply(tree)
    assert _git(tree, "status", "--porcelain") == ""


def test_two_applies_at_once_leave_the_patched_tree(krt):
    tree, root = krt
    code = (f"from silkrein.route.autorouter import krt_patches as kp; from pathlib import Path;"
            f"kp.apply(Path({str(tree)!r}), Path({str(root)!r}))")
    for _ in range(3):
        runs = [subprocess.Popen([sys.executable, "-c", code], env=_own_path())
                for _ in range(3)]
        assert [r.wait() for r in runs] == [0, 0, 0]
        assert kp.status(tree, root)["state"] == kp.APPLIED
        assert (tree / "a.py").read_text() == _body("ONE", "THREE")
        assert (tree / "new.py").exists()
        kp.unapply(tree)


def test_a_commit_that_took_our_patches_keeps_its_files(krt):
    """A KRT release with our changes in it, checked out over a patched tree."""
    tree, root = krt
    kp.apply(tree, root)
    (tree / "VERSION").write_text("2.0\n")
    _git(tree, "add", "VERSION", "a.py", "new.py")
    _git(tree, "commit", "-qm", "2.0")
    (tree / kp.STAMP).touch()
    kp.apply(tree, root)
    assert _git(tree, "status", "--porcelain") == ""
    assert (tree / "new.py").exists()
    assert not (tree / kp.STAMP).exists()


def test_patches_undone_by_git_can_be_applied_again(krt):
    """``git checkout .`` and ``git submodule update --force`` leave the stamp behind."""
    tree, root = krt
    kp.apply(tree, root)
    _git(tree, "checkout", "--", ".")
    assert kp.status(tree, root)["state"] == kp.STALE
    kp.apply(tree, root)
    assert kp.status(tree, root)["state"] == kp.APPLIED
    assert (tree / "a.py").read_text() == _body("ONE", "THREE")


def test_a_changed_series_replaces_the_old_one(krt):
    tree, root = krt
    kp.apply(tree, root)
    kp.series("1.0", root)[1].unlink()
    assert kp.status(tree, root)["state"] == kp.STALE
    kp.apply(tree, root)
    assert (tree / "a.py").read_text() == _body("ONE", "three")
    assert not (tree / "new.py").exists()


def test_a_tree_inside_another_repository_is_patched(krt, tmp_path):
    """Run below a repository's root, ``git apply`` skips the files and exits 0."""
    tree, root = krt
    outer = tmp_path / "outer"
    plain = outer / "krt"
    plain.mkdir(parents=True)
    _git(outer, "init", "-q")
    for name in ("VERSION", "a.py"):
        (plain / name).write_bytes((tree / name).read_bytes())
    kp.apply(plain, root)
    assert (plain / "a.py").read_text() == _body("ONE", "THREE")


def test_a_version_without_a_series_needs_none(krt):
    tree, root = krt
    (tree / "VERSION").write_text("9.9\n")
    assert kp.status(tree, root)["state"] == kp.NOT_NEEDED
    kp.apply(tree, root)
    assert (tree / "a.py").read_text() == _body("one", "three")


def test_an_unpatched_pin_is_not_called_the_pin(krt, monkeypatch):
    """``git submodule update`` alone gives the right commit and plain KRT."""
    tree, root = krt
    head = _git(tree, "rev-parse", "HEAD")
    monkeypatch.delenv("KICAD_ROUTING_TOOLS_DIR", raising=False)
    monkeypatch.setattr(install, "_inrepo_krt", lambda: tree)
    monkeypatch.setattr(install, "_krt_pin_shas", lambda _sub: (head, head))
    real = kp.status
    monkeypatch.setattr(install.krt_patches, "status", lambda t, _root=None: real(t, root))
    assert install.krt_pin_status(tree)["matches"] is False
    warning = install.krt_pin_warning(tree)
    assert "PATCHES MISSING" in warning
    assert "provision_krt.py" in warning
    kp.apply(tree, root)
    assert install.krt_pin_status(tree)["matches"] is True
    assert install.krt_pin_warning(tree) is None


def test_a_plain_install_without_the_patches_says_how_to_apply_them(krt, monkeypatch):
    tree, root = krt
    monkeypatch.setattr(install, "_inrepo_krt", lambda: None)
    real = kp.status
    monkeypatch.setattr(install.krt_patches, "status", lambda t, _root=None: real(t, root))
    assert f"krt_patches apply {tree}" in install.krt_pin_warning(tree)
    kp.apply(tree, root)
    assert install.krt_pin_warning(tree) is None


def test_the_shipped_series_fits_its_names():
    """Every shipped patch says why it exists, and carries no local path."""
    versions = [d for d in kp.HERE.iterdir() if d.is_dir() and d.name[0].isdigit()]
    assert versions
    for d in versions:
        patches = kp.series(d.name)
        assert [p.name[:2] for p in patches] == [f"{i:02d}" for i in range(1, len(patches) + 1)]
        for p in patches:
            head = p.read_text().split("\n---\n", 1)[0]
            assert len(head.splitlines()) >= 3, f"{p.name}: no reason given"
            assert "/home/" not in p.read_text()
            assert "/tmp/" not in p.read_text()
