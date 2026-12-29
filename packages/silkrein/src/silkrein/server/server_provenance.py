"""Where the running MCP server's code came from, and whether it is stale (SR-1795).

The ``silkrein`` server every session on a box talks to is an EDITABLE install:
it imports whatever the checkout it was installed from has checked out. On
2026-09-28 that checkout sat on a fix branch 165 commits behind ``origin/main``,
so ``autoroute`` had no ``engine`` parameter and ``build_project`` scored a
LETHAL that ``main`` did not — and nothing told the agent. Any session that
``git switch``es that checkout also changes, on the next server restart, what
every other session's tools do.

This module answers two questions, cheaply:

* :func:`provenance` — the server's package directory, git SHA, branch, dirty
  flag and commits behind / ahead of ``origin/main`` (against the LAST fetch; no
  network), captured once at import, i.e. for the code actually loaded;
* :func:`staleness_warning` — a one-line warning when that code is more than
  ``KICAD_MCP_STALE_COMMITS`` (default 20) commits behind ``origin/main``, or
  when the checkout's HEAD has moved since the server started (the loaded code
  no longer matches the tree; restart to pick it up). ``None`` otherwise.

Being on a non-``main`` branch is NOT by itself a warning: development worktrees
and CI legitimately run on feature branches that contain ``main``. Behind-count
is the signal that matters. ``KICAD_MCP_STALENESS=0`` turns the per-call stamp
off; :func:`provenance` still reports.

A copy installed from a wheel has no checkout. ``git`` run in its folder would answer
for whatever repository the venv happens to sit in, usually the user's own project, so
nothing is asked there and every git field is ``None`` (#892).
"""
from __future__ import annotations

import os
import subprocess
import threading
import time
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
#: where this package sits in a SilkRein checkout, relative to the repo root
_CHECKOUT_LAYOUT = ("packages", "silkrein", "src", "silkrein", "server")
_DEFAULT_STALE_COMMITS = 20
_HEAD_TTL_S = 30.0


def _git(*args: str, timeout: float = 5.0) -> str | None:
    """``git -C <package dir> args`` → stripped stdout, or ``None`` on any failure
    (no git, not a SilkRein checkout, a missing ref). Never raises."""
    if PACKAGE_DIR.parts[-len(_CHECKOUT_LAYOUT):] != _CHECKOUT_LAYOUT:
        return None
    try:
        out = subprocess.run(["git", "-C", str(PACKAGE_DIR), *args],
                             stdin=subprocess.DEVNULL,
                             capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def _count(rev_range: str) -> int | None:
    s = _git("rev-list", "--count", rev_range)
    try:
        return int(s) if s is not None else None
    except ValueError:
        return None


def _capture() -> dict:
    sha = _git("rev-parse", "HEAD")
    branch = _git("symbolic-ref", "--quiet", "--short", "HEAD")   # None ⇒ detached
    porcelain = _git("status", "--porcelain", "--untracked-files=no")
    has_main = _git("rev-parse", "--verify", "--quiet", "origin/main") is not None
    return {
        "package_dir": str(PACKAGE_DIR),
        "git_sha": sha,
        "branch": branch,
        "detached": sha is not None and branch is None,
        "dirty": bool(porcelain) if porcelain is not None else None,
        "behind_main": _count("HEAD..origin/main") if has_main and sha else None,
        "ahead_main": _count("origin/main..HEAD") if has_main and sha else None,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }


_LOADED = _capture()
_lock = threading.Lock()
_head_cache: dict = {"t": 0.0, "sha": _LOADED["git_sha"]}   # re-read at most every TTL


def provenance() -> dict:
    """The loaded code's provenance (captured at import) plus the checkout's
    CURRENT HEAD and whether it still matches. A copy — callers may mutate it."""
    out = dict(_LOADED)
    cur = _current_head()
    out["current_sha"] = cur
    out["head_moved"] = bool(cur and _LOADED["git_sha"] and cur != _LOADED["git_sha"])
    out["stale_commits_threshold"] = _threshold()
    return out


def _current_head() -> str | None:
    """HEAD of the checkout now, re-read at most every ``_HEAD_TTL_S`` seconds."""
    with _lock:
        if time.monotonic() - _head_cache["t"] < _HEAD_TTL_S:
            return _head_cache["sha"]
    sha = _git("rev-parse", "HEAD")
    with _lock:
        _head_cache.update(t=time.monotonic(), sha=sha)
    return sha


def _threshold() -> int:
    raw = os.getenv("KICAD_MCP_STALE_COMMITS", "").strip()
    try:
        return max(0, int(raw)) if raw else _DEFAULT_STALE_COMMITS
    except ValueError:
        return _DEFAULT_STALE_COMMITS


def _enabled() -> bool:
    return os.getenv("KICAD_MCP_STALENESS", "1").strip().lower() not in (
        "0", "false", "no", "off")


def staleness_warning() -> str | None:
    """One line naming why this server's tools may not be ``main``'s, or ``None``."""
    if not _enabled():
        return None
    p = provenance()
    where = p["branch"] or (f"detached {p['git_sha'][:8]}" if p["git_sha"] else "?")
    if p["head_moved"]:
        return (f"silkrein server is running code from {p['git_sha'][:8]} but its "
                f"checkout ({p['package_dir']}) is now at {p['current_sha'][:8]} — "
                f"restart the MCP server to load it")
    behind = p["behind_main"]
    if behind is not None and behind > p["stale_commits_threshold"]:
        return (f"silkrein server code is {behind} commits behind origin/main "
                f"({where} @ {p['git_sha'][:8]} in {p['package_dir']}); tool behaviour "
                f"and docs may not match main — run the server from a checkout that "
                f"tracks main (docs/mcp_deployment.md)")
    return None


def stamp(result):
    """Attach :func:`staleness_warning` to a tool result when there is one: a
    ``server_staleness`` key on a dict (and prepended to its ``warnings`` list if
    it has one), a first line on a str. Anything else, or no warning, passes
    through unchanged."""
    msg = staleness_warning()
    if msg is None:
        return result
    if isinstance(result, dict):
        out = {**result, "server_staleness": msg}
        if isinstance(result.get("warnings"), list):
            out["warnings"] = [f"server_staleness: {msg}", *result["warnings"]]
        return out
    if isinstance(result, str):
        return f"[server_staleness] {msg}\n{result}"
    return result
