#!/usr/bin/env python3
"""Rename SilkRoute to SilkRein across the tree. Safe to run more than once.

    python scripts/rename_to_silkrein.py            # apply to this checkout
    python scripts/rename_to_silkrein.py --check    # list what is left; exit 1 if any

The rename is a script, not only a diff, because open branches keep adding the
old name: after merging ``main`` (or on a branch being brought forward) run it
again, then ``uv lock``.

Three things keep the old name on purpose:

* **Records** (``RECORDS``): dated design notes, experiment results, eval runs
  and test datasets say what was run at the time.
* **Names somebody else owns** (``KEEP``): the GitHub repositories, and the KRT
  fork with its branches. Change these when the repositories are renamed.
* **State shared between checkouts** (``KEEP``): the claim refs, the machine
  locks and the caches. A checkout that used a new lock name would not see the
  holder of the old one, so two agents could hold one issue or run two solvers.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

RENAMES = (("SILKROUTE", "SILKREIN"), ("SilkRoute", "SilkRein"), ("silkroute", "silkrein"))

#: Trees that record what happened; only ``.py`` below ``CODE_IN_RECORDS`` changes,
#: because those scripts import the packages.
RECORDS = ("design/", "renders/", "experiments/", "pmars_corpus/", "logo/",
           "evals/examples/", "evals/fixtures/", "kicad_mcp/design/",
           "kicad_mcp/examples/phase_8/", "kicad_mcp/tests/datasets/",
           "kicad_mcp/tests/fixtures/")
CODE_IN_RECORDS = ("design/", "experiments/", "kicad_mcp/tests/datasets/",
                   "kicad_mcp/tests/fixtures/")
#: Whole files: this script and its test, the environment fallback, the submodule table, and the lock (``uv lock`` writes it).
SKIP_FILES = frozenset({
    "scripts/rename_to_silkrein.py", "kicad_mcp/tests/test_silkrein_rename.py",
    "packages/silkrein-core/src/silkrein/core/legacy_env.py", ".gitmodules", "uv.lock"})

KEEP = re.compile("|".join((
    # GitHub repositories, the KRT fork and its branches
    r"KiCadRoutingTools-silkroute",
    r"gchen19/(?:\" \+ \")?SilkRoute(?:-public)?",
    r"SilkRoute/issues",
    r"silkroute-0\.22[\w.-]*",
    r"(?:branch|KRT)\s+`?silkroute\b`?",
    # the claim protocol: refs, comment marker, breadcrumbs, identity variables
    r"silkroute-claims?\b",
    r"SILKROUTE_(?:AGENT|SESSION_ID|CLAIM_)\w*",
    # machine-wide locks, caches, data and runners
    r"silkroute-[\w-]+\.lock\b",
    r"silkroute mouser rate window",      # names the shared call-count file
    r"\.cache/silkroute",
    r"\"\.cache\" / \"silkroute\"",
    r"silkroute-(?:eval-data|local|ci|machine)\b",
    # a checkout's directory
    r"SilkRoute-worktrees",
    r"(?<=/)SilkRoute(?=[/\w\"'`\s-]|$)",
    r"-SilkRoute(?=/)",
    r"(?<=\.git )SilkRoute",
    r"(?<=cd )SilkRoute",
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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="report only; exit 1 if any is left")
    args = ap.parse_args()
    edits, moves = [], []
    for rel in tracked(REPO_ROOT):
        path = REPO_ROOT / rel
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
    if args.check:
        for path, _new in edits:
            print(f"content  {path.relative_to(REPO_ROOT)}")
        for old, _new in moves:
            print(f"path     {old}")
        print(f"rename_to_silkrein: {len(edits)} files and {len(moves)} paths left")
        return 1 if edits or moves else 0
    for path, new in edits:
        path.write_bytes(new.encode("utf-8"))
    move_all(REPO_ROOT, moves)
    print(f"rename_to_silkrein: {len(edits)} files edited, {len(moves)} moved. Now run `uv lock`.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
