"""SR-1795 — the MCP server says which code it is running, and every tool result
warns when that code is far behind ``origin/main`` or its checkout moved.

The live server is an editable install: it ran a fix branch 165 commits behind
main for days (no ``autoroute(engine=...)``, a LETHAL main did not have) and no
tool result said so.
"""
from __future__ import annotations

import asyncio
import subprocess

import pytest

from kicad_mcp import server
from kicad_mcp import server_provenance as sp


@pytest.fixture
def staleness_on(monkeypatch):
    monkeypatch.setenv("KICAD_MCP_STALENESS", "1")
    monkeypatch.delenv("KICAD_MCP_STALE_COMMITS", raising=False)


def _fake(monkeypatch, **over):
    base = {"package_dir": "/srv/kicad_mcp", "git_sha": "4d5807a1" + "0" * 32,
            "branch": "fix/1440-x", "detached": False, "dirty": False,
            "behind_main": 0, "ahead_main": 1, "started_at": "t",
            "current_sha": "4d5807a1" + "0" * 32, "head_moved": False,
            "stale_commits_threshold": 20}
    base.update(over)
    monkeypatch.setattr(sp, "provenance", lambda: dict(base))


def test_far_behind_main_warns(staleness_on, monkeypatch):
    _fake(monkeypatch, behind_main=165)
    w = sp.staleness_warning()
    assert w and "165 commits behind origin/main" in w and "fix/1440-x" in w


def test_a_feature_branch_near_main_is_quiet(staleness_on, monkeypatch):
    _fake(monkeypatch, behind_main=3)
    assert sp.staleness_warning() is None


def test_a_moved_checkout_says_restart(staleness_on, monkeypatch):
    _fake(monkeypatch, head_moved=True, current_sha="e548242b" + "0" * 32)
    w = sp.staleness_warning()
    assert w and "restart" in w and "e548242b" in w


def test_threshold_and_kill_switch(staleness_on, monkeypatch):
    _fake(monkeypatch, behind_main=30)
    monkeypatch.setenv("KICAD_MCP_STALE_COMMITS", "50")
    assert sp._threshold() == 50
    monkeypatch.setenv("KICAD_MCP_STALENESS", "0")
    assert sp.staleness_warning() is None


def test_stamp_shapes(staleness_on, monkeypatch):
    _fake(monkeypatch, behind_main=165)
    d = sp.stamp({"ok": True, "warnings": ["w1"]})
    assert d["server_staleness"].startswith("silkrein server code is 165")
    assert d["warnings"][0].startswith("server_staleness: ") and d["warnings"][1] == "w1"
    assert sp.stamp("10.0.1").splitlines()[1] == "10.0.1"
    assert sp.stamp(7) == 7
    _fake(monkeypatch, behind_main=0)
    assert sp.stamp({"ok": True}) == {"ok": True}


def test_behind_count_is_read_from_git(tmp_path, monkeypatch):
    """A real checkout: HEAD 3 commits behind origin/main, on a branch."""
    def g(*a):
        subprocess.run(["git", "-C", str(tmp_path), *a], check=True, capture_output=True)
    g("init", "-q", "-b", "main")
    g("config", "user.email", "t@t")
    g("config", "user.name", "t")
    for i in range(4):
        g("commit", "-q", "--allow-empty", "-m", f"c{i}")
    g("update-ref", "refs/remotes/origin/main", "HEAD")
    g("checkout", "-q", "-b", "old", "HEAD~3")
    package = tmp_path / "packages/silkrein/src/silkrein/server"
    package.mkdir(parents=True)
    monkeypatch.setattr(sp, "PACKAGE_DIR", package)
    p = sp._capture()
    assert (p["branch"], p["behind_main"], p["ahead_main"], p["detached"]) == ("old", 3, 0, False)
    # A wheel in that repository's venv: the commits are the user's, not ours (#892).
    installed = tmp_path / ".venv/lib/python3.12/site-packages/silkrein/server"
    installed.mkdir(parents=True)
    monkeypatch.setattr(sp, "PACKAGE_DIR", installed)
    p = sp._capture()
    assert (p["git_sha"], p["branch"], p["dirty"], p["behind_main"]) == (None,) * 4


def test_the_mcp_boundary_stamps_results(staleness_on, monkeypatch):
    """Through the real wrapper installer — what an agent receives."""
    class FakeMCP:
        def __init__(self):
            self.registered = {}

        def tool(self, *_a, **_k):
            def register(fn):
                self.registered[fn.__name__] = fn
                return fn
            return register

    fake = FakeMCP()
    server._install_structured_errors(fake)

    @fake.tool()
    def probe() -> dict:
        return {"ok": True}

    _fake(monkeypatch, behind_main=165)
    out = fake.registered["probe"]()
    if asyncio.iscoroutine(out):
        out = asyncio.run(out)
    assert out["ok"] is True and "165 commits behind" in out["server_staleness"]
    assert probe() == {"ok": True}          # direct Python callers are untouched
