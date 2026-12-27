#!/usr/bin/env python3
"""KRT pin guard (SR-1918): a PR may not move the KiCadRoutingTools pin without saying so.

``references/KiCadRoutingTools`` is a gitlink, and a gitlink is the one line in
a diff nobody reads. SR-1775 repinned it v0.22.0 -> v0.22.1 and SR-1609 ported three
tool surfaces to the v0.22.1 layout; two days later an unrelated evals squash
(PR SR-1916, ``da162d7c``) carried a stale pointer back to v0.22.0. Nothing went
red: ``provision_krt.py`` provisions whatever the pin says and
``assert_krt_version.py`` checks the provisioned tree against that same pin, so
a wrong pin verifies as cleanly as a right one.

Two rules, both about what the PR would land:

  * **Declared.** If the pin at HEAD differs from the pin at the merge base, the
    PR title must name it — ``KRT``, ``KiCadRoutingTools`` or ``repin``. The
    title is what a squash merge writes into ``main``'s history, so it is the
    place the move has to be visible.
  * **Not backwards.** If the new pin is an ANCESTOR of the old one, the title
    must also say so — ``revert``, ``downgrade`` or ``roll back``. "Repin"
    alone does not claim one.

The first rule is the one that would have stopped SR-1916. The second would not
have: until #908 the pin was a fork whose lines were an upstream tag plus fork
commits, so v0.22.1 -> v0.22.0 read as DIVERGED. Pinned to the official KRT, an
older tag is an ancestor and does read as backward.

Direction needs the submodule's history, which the lint lane does not check out
(it checks out no submodules). So it is asked of the local submodule when its objects
are present and of GitHub's compare API otherwise; when neither can answer the
guard says so and holds the PR to the first rule only.

Measured against the MERGE BASE, like the other ratchets: a branch that never
touched the pin has the base's pin whatever ``main`` has done since, so it is
never asked to explain a repin that is not its own.

Usage::

    python .github/krt_pin_guard.py                       # vs origin/main
    python .github/krt_pin_guard.py --vs-base origin/main --title "chore: repin KRT"

The title comes from ``--title``, else the live PR (``$PR_NUMBER`` +
``$GITHUB_REPOSITORY`` via ``gh`` — a re-run after a title edit must not read
the stale event payload), else ``$PR_TITLE``, else the subjects of the branch's
commits that touch the pin.

Exit codes: 0 = pin unchanged, or changed and declared; 1 = refused.
"""
from __future__ import annotations

import argparse
import configparser
import os
import re
import subprocess
import sys
from pathlib import Path

SUBMODULE_REL = "references/KiCadRoutingTools"

DECLARES = re.compile(r"\bKRT\b|KiCadRoutingTools|\bre-?pin", re.IGNORECASE)
DECLARES_BACKWARD = re.compile(r"\brevert|\bdowngrad|\broll(?:s|ed|ing)?[ -]?back", re.IGNORECASE)

FORWARD, BACKWARD, DIVERGED, UNKNOWN = "forward", "backward", "diverged", "unknown"


def _run(cmd: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError) as e:
        return subprocess.CompletedProcess(cmd, 127, "", f"{type(e).__name__}: {e}")


def gitlink(repo_root: Path, ref: str) -> str | None:
    """The commit ``ref`` pins the submodule to, or ``None`` if it pins nothing."""
    out = _run(["git", "ls-tree", ref, "--", SUBMODULE_REL], cwd=repo_root).stdout.split()
    return out[2] if len(out) >= 3 and out[1] == "commit" else None


def _direction_local(repo_root: Path, old: str, new: str) -> str:
    sub = repo_root / SUBMODULE_REL
    for sha in (old, new):
        if _run(["git", "-C", str(sub), "cat-file", "-e", f"{sha}^{{commit}}"]).returncode != 0:
            return UNKNOWN
    def is_ancestor(a: str, b: str) -> bool:
        return _run(["git", "-C", str(sub), "merge-base", "--is-ancestor", a, b]).returncode == 0
    if is_ancestor(new, old):
        return BACKWARD
    return FORWARD if is_ancestor(old, new) else DIVERGED


def _submodule_slug(repo_root: Path) -> str | None:
    cp = configparser.ConfigParser()
    try:
        cp.read(repo_root / ".gitmodules")
        url = cp.get(f'submodule "{SUBMODULE_REL}"', "url")
    except (configparser.Error, OSError):
        return None
    m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?$", url.strip())
    return m.group(1) if m else None


def _direction_remote(repo_root: Path, old: str, new: str) -> str:
    slug = _submodule_slug(repo_root)
    if not slug:
        return UNKNOWN
    out = _run(["gh", "api", f"repos/{slug}/compare/{old}...{new}", "--jq", ".status"])
    status = out.stdout.strip() if out.returncode == 0 else ""
    return {"ahead": FORWARD, "behind": BACKWARD, "diverged": DIVERGED}.get(status, UNKNOWN)


def direction(repo_root: Path, old: str, new: str) -> str:
    """Which way ``old -> new`` moves in the submodule's own history."""
    local = _direction_local(repo_root, old, new)
    return local if local != UNKNOWN else _direction_remote(repo_root, old, new)


def verdict(old: str | None, new: str | None, title: str, moved: str) -> tuple[bool, str]:
    """The policy, with no I/O: ``(ok, message)``."""
    if old == new:
        return True, f"KRT pin unchanged ({(new or 'none')[:8]})."
    move = f"{(old or 'none')[:8]} -> {(new or 'none')[:8]} ({moved})"
    if not DECLARES.search(title):
        return False, (
            f"this PR moves the {SUBMODULE_REL} pin {move} and its title does not say so: "
            f"{title!r}. If the move is intended, name it in the title (KRT / "
            "KiCadRoutingTools / repin). If it is not — the usual cause is a branch cut "
            "before a repin — restore the base's pin: "
            f"`git checkout $(git merge-base origin/main HEAD) -- {SUBMODULE_REL}`.")
    if moved == BACKWARD and not DECLARES_BACKWARD.search(title):
        return False, (
            f"this PR moves the {SUBMODULE_REL} pin BACKWARDS {move}: the new pin is an "
            f"ancestor of the old one, and the title claims a repin, not a downgrade: "
            f"{title!r}. Say revert / downgrade / roll back in the title if that is the "
            "intent; otherwise restore the base's pin.")
    note = "" if moved != UNKNOWN else (
        " Direction could not be checked (no submodule objects here and the compare API "
        "did not answer) — only the title was held to account.")
    return True, f"KRT pin moves {move}, declared in the title.{note}"


def _title(repo_root: Path, base: str, explicit: str | None) -> str:
    if explicit is not None:
        return explicit
    number, repo = os.environ.get("PR_NUMBER"), os.environ.get("GITHUB_REPOSITORY")
    if number and repo:
        live = _run(["gh", "api", f"repos/{repo}/pulls/{number}", "--jq", ".title"])
        if live.returncode == 0 and live.stdout.strip():
            return live.stdout.strip()
    if os.environ.get("PR_TITLE"):
        return os.environ["PR_TITLE"]
    log = _run(["git", "log", "--format=%s", f"{base}..HEAD", "--", SUBMODULE_REL], cwd=repo_root)
    return " | ".join(log.stdout.splitlines())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--vs-base", default="origin/main", metavar="REF",
                    help="branch to take the merge base against (default: origin/main)")
    ap.add_argument("--title", default=None, help="PR title (default: live PR, $PR_TITLE, commits)")
    ap.add_argument("--repo-root", type=Path, default=None, metavar="DIR")
    args = ap.parse_args(argv)
    repo_root = (args.repo_root or Path(__file__).resolve().parents[1]).resolve()

    mb = _run(["git", "merge-base", args.vs_base, "HEAD"], cwd=repo_root)
    if mb.returncode != 0:
        print(f"::error::krt_pin_guard: no merge base with {args.vs_base}: {mb.stderr.strip()}")
        return 1
    base = mb.stdout.strip()
    old, new = gitlink(repo_root, base), gitlink(repo_root, "HEAD")
    moved = direction(repo_root, old, new) if old and new and old != new else UNKNOWN
    ok, msg = verdict(old, new, _title(repo_root, base, args.title), moved)
    print(msg if ok else f"::error::{msg}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
