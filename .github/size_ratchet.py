#!/usr/bin/env python3
"""Size ratchet (SR-1665): an oversized module or function may not grow.

The decomposition epics (SR-604, SR-1663) keep losing to arithmetic. While SR-604 sat
open, ``board_placer.py`` went 4,711 -> 5,627 lines before its split and
``sch_gd/glue.py`` 4,659 -> 5,937 — ``_run_once`` alone is 4,222 lines, growing
by roughly 400 a month, a dozen lines at a time. ``lint_ratchet.py`` already
ratchets ``PLR0915``, but that counts OFFENDING FUNCTIONS: a 4,000-line function
that grows to 4,200 is still "1".

Same philosophy as the lint ratchet (SR-601): no big-bang gate. A PR may leave the
debt alone, but it may not add to it.

  * A product **function** of >= 400 lines may not grow at all. Put new logic in
    a new function and call it; to pay for the call line, extract something.
    A function is measured WITHOUT its leading docstring (SR-1871): the ratchet is
    about code mass, and an MCP tool's docstring is the contract the server
    publishes to agents — ``tools/authoring.py::build_project`` was 541 lines of
    which 387 were docstring, and counting them punished documenting a knob.
  * A product **module** of >= 1,500 lines may grow by at most 20 lines per PR —
    room for a bug fix, not for a feature. Features go in a sibling module.
  * Nothing may grow ACROSS a threshold (390 -> 410 is growth, not a new entry).
  * A NEW over-threshold entry (new file, or code that moved) passes only if the
    total over-threshold lines of that kind did not rise. That is what lets a
    split through — ``glue.py`` 5,937 -> a 300-line façade plus a 4,300-line
    ``glue_run.py`` is progress — while a brand-new 2,000-line module is not.

Measured against the MERGE BASE with ``--vs-base`` (default ``origin/main``),
for the reason spelled out in ``lint_ratchet.baseline_from_ref``: a committed
baseline goes stale within hours on this repo and then fails PRs for growth
that is not theirs. The merge base asks the question we mean — "did THIS branch
grow it" — and cannot go stale. Only files the branch touched are parsed: an
untouched file cannot have changed size.

The head side is the WORKING TREE (committed + uncommitted + untracked), so the
script answers the same locally before a commit as it does in CI after one.

    python .github/size_ratchet.py                      # what CI runs
    python .github/size_ratchet.py --vs-base <ref>
    python .github/size_ratchet.py --report             # every offender today
    python .github/size_ratchet.py --repo-root <tree>   # another worktree (default: this script's)

``--report`` is the epic's scoreboard: SR-1663 is done when it prints nothing
outside ``EXEMPT``. Exit status is 1 on a regression so CI can gate on it.
"""
from __future__ import annotations

import argparse
import ast
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import product_tree  # noqa: E402  (sibling script: where product code lives)

REPO_ROOT = Path(__file__).resolve().parents[1]
# Product code is the legacy package and every packages/*/src/silkroute/* root
# (SR-3087): a file that moves into a package stays measured, and its move is the
# "code that moved" case below.
PATHSPECS = product_tree.PATHSPECS

MODULE_MIN_LINES = 1500
FUNCTION_MIN_LINES = 400
MODULE_TOLERANCE = 20                        # lines an oversized module may gain per PR
FUNCTION_TOLERANCE = 0                       # an oversized function may not grow

# Keys (as printed by --report) this ratchet must ignore, each WITH ITS REASON.
# For data tables and generated code, where line count is not complexity. Adding
# an entry is the one deliberate override, and it is visible in the PR diff —
# which is the point. Empty today.
EXEMPT: dict[str, str] = {}

Sizes = dict[str, int]


def _is_product(path: str) -> bool:
    return product_tree.is_product_path(path)


def _docstring_lines(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    """Lines spanned by ``fn``'s leading docstring (0 when it has none)."""
    first = fn.body[0] if fn.body else None
    if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)):
        return first.end_lineno - first.lineno + 1
    return 0


def measure_source(path: str, source: str) -> tuple[Sizes, Sizes]:
    """``({path: lines}, {path::qualname: lines})`` for one file's text.

    A function's size is ``end_lineno - lineno + 1`` of the ``def`` itself —
    decorators above it are not the function getting longer — minus the lines of
    its leading docstring, if it has one (SR-1871: documentation is not code mass;
    an MCP tool's docstring is its published schema text). Nested functions
    and methods are measured too, under their dotted qualname, because the
    closures inside ``_run_once`` are part of what has to come out.
    """
    modules = {path: source.count("\n") + (0 if source.endswith("\n") or not source else 1)}
    functions: Sizes = {}
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return modules, functions            # unparseable is ruff's problem, not ours

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = f"{prefix}{child.name}"
                functions[f"{path}::{name}"] = (child.end_lineno - child.lineno + 1
                                                - _docstring_lines(child))
                walk(child, name + ".")
            elif isinstance(child, ast.ClassDef):
                walk(child, f"{prefix}{child.name}.")
            else:
                walk(child, prefix)

    walk(tree, "")
    return modules, functions


def _git(*args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True)
    if proc.returncode != 0:
        # Same rule as ci_affected (SR-1589): a gate that cannot measure must not
        # report a clean bill of health.
        raise SystemExit(f"size_ratchet: `git {' '.join(args)}` failed: "
                         f"{proc.stderr.strip()[:400]}")
    return proc.stdout


def changed_product_files(base: str) -> list[str]:
    """Product files that differ between ``base`` and the working tree, either side."""
    names = set(_git("diff", "--name-only", "--no-renames", base).splitlines())
    names |= set(_git("ls-files", "--others", "--exclude-standard", "--",
                       *PATHSPECS).splitlines())
    return sorted(n for n in names if _is_product(n))


def measure_worktree(paths: list[str]) -> tuple[Sizes, Sizes]:
    modules: Sizes = {}
    functions: Sizes = {}
    for p in paths:
        f = REPO_ROOT / p
        if not f.is_file():
            continue                         # deleted on this branch
        m, fn = measure_source(p, f.read_text(encoding="utf-8", errors="ignore"))
        modules.update(m)
        functions.update(fn)
    return modules, functions


def measure_ref(ref: str, paths: list[str]) -> tuple[Sizes, Sizes]:
    modules: Sizes = {}
    functions: Sizes = {}
    present = set(_git("ls-tree", "-r", "--name-only", ref, "--", *PATHSPECS).splitlines())
    for p in paths:
        if p not in present:
            continue                         # new on this branch
        m, fn = measure_source(p, _git("show", f"{ref}:{p}"))
        modules.update(m)
        functions.update(fn)
    return modules, functions


def compare(base: Sizes, head: Sizes, *, threshold: int, tolerance: int,
            kind: str) -> tuple[list[str], list[str]]:
    """``(failures, notes)`` for one kind of entry. Pure — the unit under test."""
    failures: list[str] = []
    notes: list[str] = []
    new_offenders: list[str] = []
    for key in sorted(head):
        size = head[key]
        if size < threshold or key in EXEMPT:
            continue
        was = base.get(key)
        if was is None:
            new_offenders.append(key)
        elif was < threshold:
            failures.append(f"{kind} crossed the {threshold}-line threshold: "
                            f"{key}  {was} -> {size}  (+{size - was})")
        elif size > was + tolerance:
            allowed = f"at most +{tolerance}" if tolerance else "no growth"
            failures.append(f"oversized {kind} grew: {key}  {was} -> {size}  "
                            f"(+{size - was}; {allowed} allowed)")
        elif size < was:
            notes.append(f"{kind} shrank: {key}  {was} -> {size}  ({size - was})")
    for key in sorted(base):
        if base[key] >= threshold and head.get(key, 0) < threshold and key not in EXEMPT:
            now = head.get(key)
            notes.append(f"{kind} no longer oversized: {key}  {base[key]} -> "
                         f"{'gone' if now is None else now}")
    if new_offenders:
        def total(sizes: Sizes) -> int:
            return sum(v for k, v in sizes.items() if v >= threshold and k not in EXEMPT)
        before, after = total(base), total(head)
        listing = ", ".join(f"{k} ({head[k]})" for k in new_offenders)
        if after > before:
            failures.append(
                f"new oversized {kind}(s): {listing}. Over-threshold {kind} lines in the "
                f"files this branch touches went {before} -> {after} (+{after - before}). "
                f"A split may create one only while that total does not rise.")
        else:
            notes.append(f"new oversized {kind}(s) accepted — moved code, total over-threshold "
                         f"lines {before} -> {after}: {listing}")
    return failures, notes


def report() -> int:
    paths = sorted(p for p in _git("ls-files", "--", *PATHSPECS).splitlines() if _is_product(p))
    modules, functions = measure_worktree(paths)
    rows = [(v, "module", k) for k, v in modules.items() if v >= MODULE_MIN_LINES]
    rows += [(v, "function", k) for k, v in functions.items() if v >= FUNCTION_MIN_LINES]
    for size, kind, key in sorted(rows, reverse=True):
        flag = f"   EXEMPT: {EXEMPT[key]}" if key in EXEMPT else ""
        print(f"{size:6d}  {kind:8s}  {key}{flag}")
    n_mod = sum(1 for _, k, _ in rows if k == "module")
    print(f"\n{n_mod} module(s) >= {MODULE_MIN_LINES} lines, {len(rows) - n_mod} function(s) "
          f">= {FUNCTION_MIN_LINES} lines, across {len(paths)} product files (SR-1663).")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--vs-base", default="origin/main", metavar="REF",
                    help="measure growth since the merge base with REF (default origin/main)")
    ap.add_argument("--report", action="store_true", help="list every oversized entry and exit")
    ap.add_argument("--repo-root", type=Path, default=None, metavar="DIR",
                    help="measure this checkout instead of the one the script lives in")
    args = ap.parse_args(argv)
    if args.repo_root is not None:
        # The trap lint_ratchet has: a script run by path from ANOTHER worktree
        # silently measures its own checkout, and reports that one's clean bill
        # of health for a tree it never looked at.
        global REPO_ROOT
        REPO_ROOT = args.repo_root.resolve()
    if args.report:
        return report()

    sha = _git("merge-base", "HEAD", args.vs_base).strip()
    paths = changed_product_files(sha)
    base_m, base_f = measure_ref(sha, paths)
    head_m, head_f = measure_worktree(paths)
    fail_m, note_m = compare(base_m, head_m, threshold=MODULE_MIN_LINES,
                             tolerance=MODULE_TOLERANCE, kind="module")
    fail_f, note_f = compare(base_f, head_f, threshold=FUNCTION_MIN_LINES,
                             tolerance=FUNCTION_TOLERANCE, kind="function")
    print(f"baseline: merge-base {sha[:12]} with {args.vs_base}; "
          f"{len(paths)} changed product file(s)")
    for line in note_m + note_f:
        print(f"  {line}")
    failures = fail_m + fail_f
    if failures:
        for line in failures:
            print(f"  REGRESSED {line}")
        print(f"\nFAIL: {len(failures)} size regression(s). Oversized code may not grow "
              f"(SR-1663): move the new logic into its own function or sibling module. "
              f"`python .github/size_ratchet.py --report` lists every entry; a genuine "
              f"exception (a data table) goes in EXEMPT with its reason.")
        return 1
    print("\nOK: no oversized module or function grew.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
