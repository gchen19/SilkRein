"""``.github/ci_docs_only.py``: which diffs may skip ci.yml's pytest shards (#306)."""
from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / ".github" / "ci_docs_only.py"


@pytest.fixture
def mod():
    spec = importlib.util.spec_from_file_location("ci_docs_only", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture
def repo(mod, tmp_path, monkeypatch):
    """A throwaway repo whose one test reads ``docs/pinned.md``."""
    def git(*args):
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
            cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()

    def commit(**files):
        for name, text in files.items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        git("add", "-A")
        git("commit", "-qm", "c")
        return git("rev-parse", "HEAD")

    git("init", "-q")
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    base = commit(**{"docs/free.md": "a\n", "docs/pinned.md": "a\n", "pkg/code.py": "x = 1\n",
                     "tests/test_doc.py": "DOC = 'docs/pinned.md'\n"})
    return git, commit, base


@pytest.mark.parametrize(("files", "expected"), [
    ({"docs/free.md": "b\n"}, True),
    ({"NOTES.md": "b\n", "design/plan.md": "b\n"}, True),
    ({"docs/pinned.md": "b\n"}, False),                          # a test reads it
    ({"docs/free.md": "b\n", "pkg/code.py": "x = 2\n"}, False),  # mixed
    ({"experiments/table.md": "b\n"}, False),                    # not a docs directory
    ({"docs/data.json": "{}\n"}, False),                         # not markdown
])
def test_docs_only(mod, repo, files, expected):
    _, commit, base = repo
    assert mod.docs_only(mod.changed_files(base, commit(**files))) is expected


def test_code_renamed_into_docs_is_not_docs_only(mod, repo):
    git, commit, base = repo
    git("mv", "pkg/code.py", "docs/code.md")
    assert not mod.docs_only(mod.changed_files(base, commit()))


def test_empty_diff_runs_the_suite(mod, repo):
    _, _, base = repo
    assert not mod.docs_only(mod.changed_files(base, base))


def test_an_unreadable_diff_fails(mod, repo):
    with pytest.raises(SystemExit, match="git diff failed"):
        mod.changed_files("0" * 40, "HEAD")
