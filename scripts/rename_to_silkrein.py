#!/usr/bin/env python3
"""Rename SilkRoute to SilkRein across the tree. Safe to run more than once.

    python scripts/rename_to_silkrein.py            # apply to this checkout
    python scripts/rename_to_silkrein.py --check    # list what is left; exit 1 if any (CI)
    python <this file> --carry origin/main          # bring a branch from before the rename across

The rename is a script, not only a diff, because open branches keep adding the
old name. ``--carry`` brings such a branch over without rename conflicts: it
renames the branch and the last ``main`` before the rename, merges with the
renamed ``main`` as the base, so git sees only what the branch and the
hand-written part of the rename changed, and leaves one merge commit. A branch
from before the rename does not have this file; take it from ``main``::

    git show origin/main:scripts/rename_to_silkrein.py > /tmp/rename_to_silkrein.py

Three things keep the old name on purpose:

* **Records** (``RECORDS``): dated design notes, experiment results, eval runs
  and test datasets say what was run at the time.
* **Repositories that keep their name** (``KEEP``): the archived internal one,
  and the KRT fork with its branches. This one moved too (#635): ``REPO``.
* **State shared between checkouts** (``KEEP``): the claim refs, the machine
  locks and the caches. A checkout that used a new lock name would not see the
  holder of the old one, so two agents could hold one issue or run two solvers.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

SELF = "scripts/rename_to_silkrein.py"

RENAMES = (("SILKROUTE", "SILKREIN"), ("SilkRoute", "SilkRein"), ("silkroute", "silkrein"))

#: Trees that record what happened; only ``.py`` below ``CODE_IN_RECORDS`` changes,
#: because those scripts import the packages.
RECORDS = ("design/", "renders/", "experiments/", "pmars_corpus/", "logo/",
           "evals/examples/", "evals/fixtures/", "kicad_mcp/design/",
           "kicad_mcp/examples/phase_8/", "kicad_mcp/tests/datasets/",
           "kicad_mcp/tests/fixtures/")
CODE_IN_RECORDS = ("design/", "experiments/", "kicad_mcp/tests/datasets/",
                   "kicad_mcp/tests/fixtures/")
#: Whole files: this script and its test, the environment fallback, the submodule table.
SKIP_FILES = frozenset({
    SELF, "kicad_mcp/tests/test_silkrein_rename.py",
    "packages/silkrein-core/src/silkrein/core/legacy_env.py", ".gitmodules"})

#: This repository's address before it was renamed (#635). GitHub redirects the old
#: one, but ``github.repository`` in a workflow and the name on screen do not follow.
REPO = (re.compile(r"gchen19/silkroute-public", re.IGNORECASE), "gchen19/SilkRein")

KEEP = re.compile("|".join((
    # the archived repository, the KRT fork and its branches
    r"KiCadRoutingTools-silkroute",
    r"gchen19/(?:\" \+ \")?(?:SilkRoute|silkroute)",
    r"SilkRoute/issues",
    r"silkroute-0\.22[\w.-]*",
    r"(?:branch|KRT)\s+`?silkroute\b`?",
    # the claim protocol: refs, comment marker, breadcrumbs, identity variables
    r"silkroute-claims?\b",
    r"SILKROUTE_(?:AGENT|SESSION_ID|CLAIM_)\w*",
    # machine-wide locks, caches, data and runners
    r"silkroute-[\w-]+\.lock",
    r"silkroute mouser rate window",      # names the shared call-count file
    r"\.cache/silkroute",
    r"\"\.cache\" / \"silkroute\"",
    r"silkroute-(?:eval-data|local|ci|machine)\b",
    # a checkout's directory
    r"SilkRoute-worktrees",
    r"(?<=/)SilkRoute(?=[/\w\"'`\s-]|$)",
    r"-SilkRoute(?=/)",
    # schemas of recorded experiment data
    r"silkroute_stimulus",
    r"silkroute\.human_ballot",
)))
#: Lines that name both on purpose (a fallback to the old name) carry this word.
LEGACY_MARK = "legacy-name"


def tracked(root: Path) -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True,
                         check=True).stdout
    return [p for p in out.decode().split("\0") if p]


def in_scope(rel: str) -> bool:
    if rel in SKIP_FILES:
        return False
    if rel.startswith(RECORDS):
        return rel.endswith(".py") and rel.startswith(CODE_IN_RECORDS)
    return True


def _swap(text: str) -> str:
    for old, new in RENAMES:
        text = text.replace(old, new)
    return text


def rename_line(line: str) -> str:
    if LEGACY_MARK in line:
        return line
    line = REPO[0].sub(REPO[1], line)
    out, at = [], 0
    for m in KEEP.finditer(line):
        out += [_swap(line[at:m.start()]), m.group(0)]
        at = m.end()
    return "".join([*out, _swap(line[at:])])


def rename_text(text: str) -> str:
    return "".join(rename_line(ln) for ln in text.splitlines(keepends=True))


def rename_path(rel: str) -> str:
    return _swap(rel) if in_scope(rel) else rel


def move_all(root: Path, moves: list[tuple[str, str]]) -> None:
    """Move the files, tell git in one call, and drop directories left empty."""
    if clash := [new for _old, new in moves if (root / new).exists()]:
        raise SystemExit(f"rename_to_silkrein: both names exist, merge by hand: {clash}")
    for old, new in moves:
        (root / new).parent.mkdir(parents=True, exist_ok=True)
        (root / old).rename(root / new)
    names = "\0".join(p for pair in moves for p in pair)
    subprocess.run(["git", "update-index", "--add", "--remove", "-z", "--stdin"], cwd=root,
                   input=names.encode(), check=True)
    for parent in sorted({d for old, _ in moves for d in (root / old).parents
                          if root in d.parents}, key=lambda d: -len(d.parts)):
        if parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()


def git(root: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False)
    if check and done.returncode:
        raise SystemExit(f"rename_to_silkrein: git {' '.join(args)} failed:\n"
                         f"{done.stdout}{done.stderr}")
    return done.stdout.strip()


def pending(root: Path) -> tuple[list[tuple[Path, str]], list[tuple[str, str]]]:
    """``(edits, moves)`` the tree still needs: new texts by path, and path pairs."""
    edits, moves = [], []
    for rel in tracked(root):
        path = root / rel
        if path.is_symlink() or not path.is_file() or not in_scope(rel):
            continue
        if rename_path(rel) != rel:
            moves.append((rel, rename_path(rel)))
        raw = path.read_bytes()
        if b"\0" in raw or b"silkroute" not in raw.lower():
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if (new := rename_text(text)) != text:
            edits.append((path, new))
    return edits, moves


def apply(root: Path) -> tuple[int, int]:
    edits, moves = pending(root)
    for path, new in edits:
        path.write_bytes(new.encode("utf-8"))
    move_all(root, moves)
    return len(edits), len(moves)


def renamed_commit(root: Path, rev: str) -> str:
    """A commit, on no branch, holding the tree of ``rev`` with the rename applied."""
    with tempfile.TemporaryDirectory(prefix="silkrein-carry-") as tmp:
        tree = Path(tmp) / "tree"
        git(root, "worktree", "add", "--detach", str(tree), rev)
        try:
            apply(tree)
            git(tree, "add", "-u")
            return git(tree, "commit-tree", git(tree, "write-tree"), "-p", rev, "-m", "renamed")
        finally:
            git(root, "worktree", "remove", "--force", str(tree))


def carry(root: Path, target: str) -> int:
    """Merge the commit that landed the rename on ``target`` into the current branch."""
    if git(root, "status", "--porcelain", "--untracked-files=no"):
        raise SystemExit("rename_to_silkrein: commit or stash your changes first")
    landed = git(root, "log", "--first-parent", "-m", "--diff-filter=A", "--format=%H", "-1",
                 target, "--", SELF)
    if not landed:
        raise SystemExit(f"rename_to_silkrein: the rename is not on {target} yet")
    before = git(root, "rev-parse", f"{landed}^1")
    if git(root, "merge-base", "HEAD", landed) == landed:
        print("rename_to_silkrein: this branch already has the rename")
        return 0
    if git(root, "merge-base", "HEAD", before) != before:
        print(f"rename_to_silkrein: merging {before[:8]}, the last {target} before the rename")
        done = subprocess.run(["git", "merge", "--no-edit", before], cwd=root, check=False)
        if done.returncode:
            print("rename_to_silkrein: these conflicts are not from the rename. "
                  "Resolve and commit them, then run --carry again.")
            return 1
    base, ours = renamed_commit(root, before), renamed_commit(root, "HEAD")
    out = git(root, "merge-tree", "--write-tree", "--name-only", "--no-messages",
              f"--merge-base={base}", ours, landed, check=False).splitlines()
    if not out:
        raise SystemExit("rename_to_silkrein: git merge-tree failed; it needs git 2.40 or newer")
    tree, conflicts = out[0], out[1:]
    # Open a merge with the landed commit, then put the merged tree in place of its result.
    git(root, "merge", "--no-ff", "--no-commit", "-s", "ours", landed)
    git(root, "read-tree", "-u", "--reset", tree)
    if conflicts:
        print("rename_to_silkrein: resolve the conflict markers in these files, "
              "then `git add` them and `git commit`:")
        print("\n".join(f"  {p}" for p in conflicts))
        return 1
    git(root, "commit", "--no-verify", "-m",
        f"Merge the SilkRein rename ({landed[:8]}) with scripts/rename_to_silkrein.py --carry")
    left = pending(root)
    print(f"rename_to_silkrein: carried across; {len(left[0])} files and {len(left[1])} paths "
          f"left. Now merge {target}.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="report only; exit 1 if any is left")
    ap.add_argument("--carry", metavar="REF", help="merge the rename from REF (origin/main) "
                    "into the current branch without rename conflicts")
    args = ap.parse_args()
    root = Path(git(Path.cwd(), "rev-parse", "--show-toplevel"))
    if args.carry:
        return carry(root, args.carry)
    if args.check:
        edits, moves = pending(root)
        for path, _new in edits:
            print(f"content  {path.relative_to(root)}")
        for old, _new in moves:
            print(f"path     {old}")
        print(f"rename_to_silkrein: {len(edits)} files and {len(moves)} paths left")
        if edits or moves:
            print("The project is SilkRein now. Run `python scripts/rename_to_silkrein.py`; for a "
                  "branch from before the rename, see --carry in that file. A line that needs "
                  f"the old name on purpose carries the word {LEGACY_MARK}.")
        return 1 if edits or moves else 0
    edited, moved = apply(root)
    print(f"rename_to_silkrein: {edited} files edited, {moved} moved.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
