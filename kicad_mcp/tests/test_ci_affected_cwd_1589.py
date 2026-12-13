"""SR-1589 — the selector's answer must not depend on where it was launched.

``.github/ci_affected.py`` had two cwd dependences, both only correct when the
script runs from ``kicad_mcp/`` (which is what CI does):

* ``changed_files`` ran ``git diff`` with ``cwd=".."`` — the parent of the
  launch directory, not the repo root;
* the test scan used ``Path("tests")`` and the final filter ``Path(p).exists()``.

Launched from the repo root — the natural place for
``python .github/ci_affected.py <base> <head>`` — ``..`` is the repo's PARENT,
``git diff`` failed against a non-repo, and the failure was swallowed
(``capture_output=True``, return code unchecked). The script printed **nothing**,
and per its own contract empty output means *"no test-relevant change; run only
the collection-sanity gate"*. A selector that could not diff at all reported a
clean bill of health.

Measured on ``d473a65d`` (the SR-1560 squash), same interpreter, same arguments:

    launched from repo root   ->  0 files (empty stdout, rc 0)
    launched from kicad_mcp/  ->  53 files

Two agents hit it on 2026-09-12. The local gate-train smoke mode
(``head == "WORKTREE"``) had the same dependence.

These run the REAL script as a subprocess from several directories, because the
defect is precisely a property of the process's cwd — a test that imports the
module and calls ``main()`` in-process cannot see it.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

_PROJECT_DIR = Path(__file__).resolve().parent.parent          # …/kicad_mcp
_ROOT = _PROJECT_DIR.parent                                    # the repo root
_SELECTOR = _ROOT / ".github" / "ci_affected.py"

pytestmark = pytest.mark.skipif(not _SELECTOR.exists(),
                                reason="selector not present")


def _run(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(_SELECTOR), *args],
                          capture_output=True, text=True, cwd=str(cwd),
                          check=False)


def _base_head() -> tuple[str, str]:
    """A real two-commit range in this repo: ``HEAD~1..HEAD``."""
    head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                          text=True, cwd=str(_ROOT), check=False)
    parent = subprocess.run(["git", "rev-parse", "HEAD~1"], capture_output=True,
                            text=True, cwd=str(_ROOT), check=False)
    if head.returncode or parent.returncode:
        pytest.skip("not a git checkout with at least two commits")
    return parent.stdout.strip(), head.stdout.strip()


@pytest.fixture(scope="module")
def rng():
    return _base_head()


def test_the_selection_is_the_same_from_the_root_and_the_project_dir(rng, tmp_path):
    """The bug itself. Three launch directories — the repo root, the project
    dir CI uses, and an unrelated one — must give byte-identical stdout."""
    base, head = rng
    outs = {}
    for label, cwd in (("root", _ROOT), ("project", _PROJECT_DIR),
                       ("elsewhere", tmp_path)):
        p = _run(cwd, base, head)
        assert p.returncode == 0, f"{label}: rc={p.returncode} {p.stderr[:400]}"
        outs[label] = p.stdout.split()
    assert outs["root"] == outs["project"] == outs["elsewhere"], outs


def test_a_real_diff_never_selects_nothing_from_the_root(rng):
    """The consequence, asserted on its own: an EMPTY selection is the script's
    way of saying "no test-relevant change", so it must never be what a broken
    launch directory produces. ``HEAD~1..HEAD`` on this repo is a real commit;
    if it genuinely touches no test-relevant file the assertion is vacuous, so
    require the project-dir arm to be non-empty before trusting the root arm."""
    base, head = rng
    proj = _run(_PROJECT_DIR, base, head)
    if not proj.stdout.split():
        pytest.skip("HEAD~1..HEAD touches no test-relevant file — vacuous here")
    root = _run(_ROOT, base, head)
    assert root.stdout.split(), \
        "selector run from the repo root reported NO affected tests (SR-1589)"


def test_worktree_mode_also_works_from_the_root(rng):
    """``head == "WORKTREE"`` is the local gate-train smoke path and carried the
    same dependence."""
    base, _ = rng
    root = _run(_ROOT, base, "WORKTREE")
    proj = _run(_PROJECT_DIR, base, "WORKTREE")
    assert root.returncode == 0 and proj.returncode == 0, root.stderr[:400]
    assert root.stdout.split() == proj.stdout.split()


def test_a_git_diff_that_fails_refuses_instead_of_selecting_nothing():
    """The guard, not just the path fix. An unresolvable base used to come back
    as an empty file list — rc 0, empty stdout — which the caller reads as "no
    test-relevant change". This is the SR-876/SR-1168 blind-spot class, procedural
    rather than a mapping gap: the only honest answer is to refuse loudly."""
    p = _run(_ROOT, "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef", "HEAD")
    assert p.returncode != 0, \
        f"a selector that cannot diff exited 0 with stdout={p.stdout!r}"
    assert not p.stdout.strip(), "a failed diff must not emit a selection"
    assert "ci_affected" in p.stderr and "failed" in p.stderr, p.stderr[:400]


def test_the_module_anchors_are_the_repo_and_project_roots():
    """Cheap structural twin: the anchors exist and point where they claim, so a
    refactor that reintroduces a cwd-relative path is visible here too."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("_ci_affected_1589", _SELECTOR)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.ROOT == _ROOT
    assert mod.PROJ == _PROJECT_DIR
    assert mod.TESTS_DIR == _PROJECT_DIR / "tests"
    assert mod.TESTS_DIR.is_dir()
