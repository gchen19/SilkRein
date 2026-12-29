#!/usr/bin/env python3
"""An outside pull request may not quietly change a file a maintainer's machine obeys (#958).

Most of a pull request is inert until someone runs it. Some files are not: a workflow, a CI
script, a git hook, ``CLAUDE.md`` or a skill (which agents here follow as orders), a
dependency list, a submodule pointer or the patches on it, a symlink. ``ci.yml`` runs this
in the required ``leak gate`` job. When a pull request comes from a fork whose author is not
a maintainer and touches one of those, it fails until a maintainer **approves the exact
commit** in a review; then re-run the job. A push after the approval needs a new one, which
is why this is a review and not a label. The tests need this job, so they start only after
that approval: it says "I have read these files", and the merge still waits for tests.

    python3 -I .github/outside_pr_gate.py HEAD^1      # in CI, on the PR's merge commit

It reads the event from ``$GITHUB_EVENT_PATH`` and the reviews from the API with
``$GITHUB_TOKEN``. Exit status: 0 clean, 1 needs a maintainer, 2 could not tell.

WHAT IT CANNOT DO. A fork's run uses the fork's copy of the workflow and of this file, so
a pull request can switch the gate off. It guards against a change nobody noticed; the
person who approves the run and merges still reads the list of files. Nor does it guard
every document an agent may read, only those that ``CLAUDE.md`` sends it to for commands.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

TRUSTED = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})

# Compared in lower case: on a case-insensitive disk ``claude.md`` is ``CLAUDE.md``.
KRT_PATCHES = "packages/silkrein-route/src/silkrein/route/autorouter/krt_patches/"
# The patches are to KiCadRoutingTools what its submodule pointer is: setup applies and runs them.
DIRS = (".github/", ".githooks/", ".claude/", KRT_PATCHES)
NAMES = frozenset({
    "claude.md", "claude.local.md", "agents.md", ".mcp.json",       # orders and tools for agents
    ".gitmodules", ".gitattributes",
    "pyproject.toml", "uv.lock", "setup.py", "setup.cfg",            # what an install fetches or runs
    "license", "security.md",
})
# Documents CLAUDE.md sends an agent to for the commands it then runs.
FOLLOWED = frozenset({
    "contributing.md", "docs/agent_claims.md", "kicad_mcp/docs/antenna_workflow.md",
    "packages/versioning.md", "design/krt_submodule_codev_2026-06-13.md",
    KRT_PATCHES + "readme.md",
})
# CONTRIBUTING.md asks for this one to be regenerated with a tool change.
OPEN = frozenset({".github/tool_surface.json"})
MODES = {"120000": "symlink", "160000": "submodule"}


def is_outside(event: dict, repo: str) -> bool:
    pr = event["pull_request"]
    head = (pr["head"].get("repo") or {}).get("full_name")       # None: the fork is deleted
    return head != repo and pr.get("author_association") not in TRUSTED


def why_guarded(path: str, mode: str) -> str | None:
    """Why this changed file needs a maintainer, or None."""
    if mode in MODES:
        return MODES[mode]
    low = path.lower()
    if path in OPEN:
        return None
    if (low.startswith(DIRS) or "/.claude/" in low or low in FOLLOWED
            or low.rsplit("/", 1)[-1] in NAMES):
        return "guarded file"
    return None


def changed(base: str, head: str = "HEAD") -> list[tuple[str, str]]:
    """(path, mode) of each changed file. The mode is the old one where that is a symlink
    or a submodule (replacing one is as much a change to it as adding one) or the file is gone."""
    # --no-renames: a file moved away must show its old path too.
    raw = subprocess.run(["git", "diff", "--raw", "--no-renames", "-z", base, head],
                         capture_output=True, text=True, check=True).stdout.split("\0")
    out = []
    for meta, path in zip(raw[::2], raw[1::2], strict=False):
        old, new = meta.lstrip(":").split()[:2]
        out.append((path, old if new == "000000" or old in MODES else new))
    return out


def approved(reviews: list[dict], sha: str) -> bool:
    """Whether a maintainer's latest verdict is an approval of exactly this commit."""
    latest: dict[str, dict] = {}
    for r in reviews:                                             # oldest first
        if r.get("author_association") in TRUSTED and r["state"] != "COMMENTED":
            latest[(r.get("user") or {}).get("login", "")] = r
    verdicts = list(latest.values())
    return (any(r["state"] == "APPROVED" and r["commit_id"] == sha for r in verdicts)
            and not any(r["state"] == "CHANGES_REQUESTED" for r in verdicts))


def fetch_reviews(repo: str, number: int) -> list[dict]:
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    out: list[dict] = []
    for page in range(1, 100):
        req = urllib.request.Request(
            f"{api}/repos/{repo}/pulls/{number}/reviews?per_page=100&page={page}",
            headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
                     "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            batch = json.load(resp)
        out += batch
        if len(batch) < 100:
            break
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
        repo = os.environ["GITHUB_REPOSITORY"]
        if not is_outside(event, repo):
            print("outside PR gate: a maintainer's or this repository's own branch; nothing to check")
            return 0
        hits = [(p, why) for p, mode in changed(argv[0]) if (why := why_guarded(p, mode))]
        if not hits:
            print("outside PR gate: no guarded file is changed")
            return 0
        pr = event["pull_request"]
        sha = pr["head"]["sha"]
        ok = approved(fetch_reviews(repo, pr["number"]), sha)
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"::error::outside PR gate could not tell: {type(exc).__name__}: {exc}")
        return 2
    for path, why in hits:
        print(f"  {path!r}  ({why})")
    if ok:
        print(f"outside PR gate: a maintainer approved {sha[:8]} with the files above")
        return 0
    print(f"::error::{len(hits)} changed file(s) need a maintainer's approving review of "
          f"commit {sha[:8]}; then re-run this job. See CONTRIBUTING.md, "
          "'Pull requests from outside the project'.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
