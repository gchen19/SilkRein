"""SR-1443 — a worktree's `.venv` SYMLINK must be ignored, not just a `.venv` dir.

Worktrees here get their venv by `ln -sfn <main>/kicad_mcp/.venv <wt>/kicad_mcp/.venv`
rather than a second `pip install`. `.gitignore`'s pattern was `.venv/`, which is
**directory-only**, so git did not ignore the symlink and every worktree carried
one permanent untracked entry.

That is not cosmetic: a symlinked venv shows up in `git status --porcelain`,
so every worktree looks like it holds uncommitted work, and any tool that
treats a dirty worktree as work at risk refuses to touch it.

The fix is one character (drop the trailing slash), so the test has to be about
the SEMANTICS rather than the text — a pattern assertion would pass for
`.venv/` too if someone wrote it carelessly.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]


def _check_ignore(path: str) -> int:
    """`git check-ignore` rc: 0 = ignored, 1 = not. Takes a PATH STRING, so it
    answers for a path that need not exist — which is exactly the distinction
    that bit here: git treats a non-existent path as a file, and a
    directory-only pattern therefore does not match it."""
    return subprocess.run(
        ["git", "check-ignore", "-q", path],
        cwd=str(_REPO), capture_output=True, check=False).returncode


@pytest.mark.parametrize("path", [
    "kicad_mcp/.venv",              # where a worktree's symlink actually lands
    "does/not/exist/.venv",         # a non-dir path: the discriminating case
    ".venv",
])
def test_a_venv_path_is_ignored_even_when_it_is_not_a_directory(path):
    """Fails against `.venv/`: on the two non-directory paths git reports
    not-ignored, which is the state that made every worktree look dirty."""
    assert _check_ignore(path) == 0, (
        f"{path!r} is not ignored — a worktree venv wired as a SYMLINK will "
        f"show up in `git status --porcelain` as uncommitted work (SR-1443).")


def test_the_repo_has_no_tracked_path_called_venv():
    """The one-character widening can only ever ignore MORE, so the thing to
    check is that nothing legitimate falls into it."""
    out = subprocess.run(["git", "ls-files"], cwd=str(_REPO),
                         capture_output=True, text=True, check=True).stdout
    tracked = [ln for ln in out.splitlines()
               if ln == ".venv" or ln.endswith("/.venv")
               or "/.venv/" in ln or ln.startswith(".venv/")]
    assert tracked == [], f"widening .venv/ -> .venv would shadow: {tracked}"
