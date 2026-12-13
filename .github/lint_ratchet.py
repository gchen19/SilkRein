#!/usr/bin/env python3
"""Lint/type ratchet (SR-601): the counts we are NOT yet at zero on may only fall.

Two tiers live in this repo:

  * **hard gate** — `ruff check` under the `[tool.ruff.lint]` select set in
    `kicad_mcp/pyproject.toml`. Zero today, must stay zero. Run it directly;
    this script does not duplicate it.
  * **ratchet** (here) — everything ruff and mypy *could* say beyond that set.
    ~4.9k ruff findings and ~1069 mypy errors on `main`. Enabling them as a
    gate would mean a big-bang reformat of the emitter (2424 of the ruff
    findings are `Optional[X]` -> `X | None` alone); instead we record a
    per-rule baseline and fail only when a rule's count GROWS.

So a PR may leave the debt alone, but it may not add to it — and every
reduction is picked up automatically the next time the baseline is updated.

Only the RUFF half gates; mypy is advisory. See the comment in ``main`` — its
counts move with the runner (platform, installed extras), and a gate that moves
on its own just trains people to re-baseline on red.

Usage (from the repo root or from `kicad_mcp/`):

    python .github/lint_ratchet.py --vs-base origin/main   # what CI runs
    python .github/lint_ratchet.py            # check against the committed baseline
    python .github/lint_ratchet.py --update   # re-record (after improving)
    python .github/lint_ratchet.py --skip-mypy

Exit status is 1 when any rule regressed, so CI can gate on it.

On a regression the script also says WHERE (SR-2725): for each regressed rule it
compares per-file counts in the files changed since the merge base (committed,
uncommitted and untracked), and prints every finding of that rule in each file
whose count grew, as `path:line:col  RULE  message`. A bare "TRY003 714 -> 715"
used to leave the author re-running ruff by hand to find the one line.

Run it before you push — a plain `ruff check` is clean on code this fails,
because the ratchet's rule set (RUFF_SELECT below) is far broader than the
hard gate's.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import shutil
import tempfile
from pathlib import Path

# The ASPIRATIONAL ruff set: everything we would like to be clean on one day.
# Deliberately broader than the hard gate in pyproject.toml — but it must still
# be DEBT, not noise, or the ratchet stops meaning anything.
RUFF_SELECT = ("E,F,W,B,I,UP,C4,SIM,PIE,RUF,PERF,FURB,TRY,DTZ,ISC,LOG,G,"
               "PLE,PLW,PLR0911,PLR0915,PLR1730,PLR5501")

# Rules excluded from the ratchet because they flag a DELIBERATE convention
# here, so counting them would only ever measure how much code exists.
RUFF_IGNORE = ",".join([
    "S101",      # 13825 — `assert` in tests. Asserts ARE the test suite.
    "PLC0415",   # 2889  — import not at top of file. Function-local imports are
                 #         how this tree breaks its circular-import graph
                 #         (sch_writer <-> pcb_writer <-> board_placer).
    "PLR2004",   # 2546  — "magic value". Geometry code is full of real
                 #         millimetre constants; naming each would obscure it.
    "PLR0913",   # 522   — too many arguments. build_project/build_pcb are wide
                 #         keyword surfaces by design; SR-604 is the real fix.
    "RUF002", "RUF003",  # 1501 — ambiguous unicode (en-dashes, arrows) in
                 #         docstrings and comments, used deliberately.
])

REPO_ROOT = Path(__file__).resolve().parents[1]
PKG_DIR = REPO_ROOT / "kicad_mcp"
BASELINE = Path(__file__).resolve().parent / "lint_baseline.json"

# Relative to PKG_DIR. ``../packages`` is where code moves to in SR-3084
# (``product_tree.py``); without it a moved file would leave the count, and its
# findings with it, and the ratchet would read the move as a clean-up (SR-3087).
# ``--config`` keeps kicad_mcp's ruff settings for it: packages/ has none of its
# own, and ruff would otherwise lint it under its defaults.
TARGETS = ["kicad_mcp", "tests", "../packages"]
RUFF_CONFIG = ["--config", "pyproject.toml"]


def _run(cmd: list[str]) -> str:
    proc = subprocess.run(cmd, cwd=PKG_DIR, capture_output=True, text=True)
    return proc.stdout + proc.stderr


def ruff_counts() -> dict[str, int]:
    """Per-rule violation counts from `ruff check --statistics`."""
    out = _run([sys.executable, "-m", "ruff", "check", "--no-cache",
                *RUFF_CONFIG, "--select", RUFF_SELECT, "--ignore", RUFF_IGNORE,
                "--statistics", *TARGETS])
    counts: dict[str, int] = {}
    for line in out.splitlines():
        # e.g. "2424\tUP045  \t[*] non-pep604-annotation-optional"
        m = re.match(r"\s*(\d+)\s+([A-Z]+\d+)\s", line)
        if m:
            counts[m.group(2)] = int(m.group(1))
    if not counts and "error" in out.lower():
        print("ruff invocation failed:\n" + out[:2000], file=sys.stderr)
        sys.exit(2)
    return counts


def mypy_counts() -> dict[str, int]:
    """Per-error-code counts from a plain mypy run."""
    out = _run([sys.executable, "-m", "mypy", "--no-error-summary", "kicad_mcp"])
    counts: dict[str, int] = {}
    for line in out.splitlines():
        m = re.search(r"\[([a-z][a-z-]+)\]\s*$", line)
        if m:
            counts["mypy:" + m.group(1)] = counts.get("mypy:" + m.group(1), 0) + 1
    return counts


def changed_py_files(sha: str) -> list[str]:
    """Python files under ``kicad_mcp/`` that differ from ``sha``, relative to
    PKG_DIR. Diffs the WORKING TREE (not HEAD) and adds untracked files, so a
    local pre-push run sees the same files the full-tree count does."""
    def git(*args: str) -> list[str]:
        proc = subprocess.run(["git", *args], cwd=REPO_ROOT,
                              capture_output=True, text=True)
        return proc.stdout.splitlines() if proc.returncode == 0 else []

    paths = set(git("diff", "--name-only", "--diff-filter=d", sha))
    paths |= set(git("ls-files", "--others", "--exclude-standard"))
    prefix = "kicad_mcp/"
    out = []
    for p in paths:
        if not p.endswith(".py"):
            continue
        if p.startswith(prefix) and p[len(prefix):].split("/", 1)[0] in TARGETS:
            out.append(p[len(prefix):])
        elif p.startswith("packages/"):
            out.append("../" + p)              # TARGETS' ``../packages``
    return sorted(out)


def ruff_findings(pkg_dir: Path, files: list[str], select: str) -> list[dict]:
    """Individual ruff findings (``filename`` relative to ``pkg_dir``) for the
    given files. ``--force-exclude`` keeps pyproject's extend-exclude in force
    for explicitly named paths, as it is for the directory walk in ruff_counts."""
    files = [f for f in files if (pkg_dir / f).is_file()]
    if not files:
        return []
    proc = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "--no-cache", "--exit-zero",
         "--force-exclude", "--output-format", "json", *RUFF_CONFIG,
         "--select", select, "--ignore", RUFF_IGNORE, *files],
        cwd=pkg_dir, capture_output=True, text=True)
    try:
        raw = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError:
        print("ruff (locate) produced no JSON:\n" + (proc.stdout + proc.stderr)[:2000],
              file=sys.stderr)
        return []
    out = []
    for f in raw:
        # relpath, not relative_to: a ``../packages`` file is outside pkg_dir
        rel = os.path.relpath(Path(f["filename"]).resolve(), pkg_dir.resolve())
        out.append({"file": rel, "code": f.get("code") or "?",
                    "row": f["location"]["row"], "col": f["location"]["column"],
                    "message": f.get("message", "")})
    return out


def changed_lines(sha: str, file: str) -> set[int] | None:
    """Line numbers of ``file`` (relative to PKG_DIR) added or modified since
    ``sha``, from the ``-U0`` hunk headers. None means the whole file is new
    (untracked, or absent at ``sha``)."""
    path = os.path.normpath(f"kicad_mcp/{file}")    # ../packages/… -> packages/…
    known = subprocess.run(["git", "cat-file", "-e", f"{sha}:{path}"],
                           cwd=REPO_ROOT, capture_output=True)
    if known.returncode != 0:
        return None
    diff = subprocess.run(["git", "diff", "-U0", sha, "--", path],
                          cwd=REPO_ROOT, capture_output=True, text=True).stdout
    lines: set[int] = set()
    for m in re.finditer(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", diff, re.M):
        start, n = int(m.group(1)), int(m.group(2) or 1)
        lines.update(range(start, start + n))
    return lines


def _per_file(findings: list[dict]) -> dict[tuple[str, str], int]:
    counts: dict[tuple[str, str], int] = {}
    for f in findings:
        key = (f["file"], f["code"])
        counts[key] = counts.get(key, 0) + 1
    return counts


def locate(rules: list[str], sha: str, base_findings: list[dict] | None) -> None:
    """Print where the regressed ``rules`` grew, per changed file.

    ``base_findings`` are the merge base's findings in the same files (None in
    baseline-file mode, where there is no base tree to count — then every
    finding of the rule in a changed file is listed)."""
    files = changed_py_files(sha)
    head = [f for f in ruff_findings(PKG_DIR, files, ",".join(rules))
            if f["code"] in rules]
    head_n = _per_file(head)
    base_n = _per_file(base_findings or [])
    grown = {k for k, n in head_n.items()
             if base_findings is None or n > base_n.get(k, 0)}

    print(f"\nWhere ({len(files)} .py file(s) changed since {sha[:12]}; "
          f"'+' = on a line this branch added or changed):")
    for rule in rules:
        keys = sorted(k for k in grown if k[1] == rule)
        if not keys:
            print(f"  {rule}: no changed file grew — the count moved elsewhere. "
                  f"From kicad_mcp/: python -m ruff check --select {rule} "
                  f"--ignore {RUFF_IGNORE} --config pyproject.toml "
                  f"kicad_mcp tests ../packages")
            continue
        for file, _ in keys:
            now = head_n[(file, rule)]
            was = None if base_findings is None else base_n.get((file, rule), 0)
            shown = os.path.normpath(f"kicad_mcp/{file}")
            print(f"  {rule}  {shown}  "
                  f"{'?' if was is None else was} -> {now}")
            hits = sorted((f for f in head if f["file"] == file
                           and f["code"] == rule), key=lambda f: f["row"])
            touched = changed_lines(sha, file)
            on_diff = [f for f in hits if touched is None or f["row"] in touched]
            # Show only the findings on lines this branch wrote when they
            # account for the growth; otherwise (a finding that moved onto an
            # untouched line, or no base count) show them all, marked.
            if was is not None and len(on_diff) >= now - was:
                hits = on_diff
            for f in hits:
                mark = "+" if f in on_diff else " "
                print(f"   {mark}{shown}:{f['row']}:{f['col']}  {rule}  "
                      f"{f['message']}")


def collect(skip_mypy: bool) -> dict[str, int]:
    counts = ruff_counts()
    if not skip_mypy:
        counts.update(mypy_counts())
    return dict(sorted(counts.items()))


def baseline_from_ref(ref: str) -> tuple[dict[str, int], str, list[dict]]:
    """Ruff counts at the MERGE BASE of HEAD and ``ref``, plus that sha and the
    base's individual findings in the files this branch changed (for locate).

    A committed baseline file goes stale on a repo landing ~900 commits a
    month: every PR that merges new code raises the counts, so the NEXT PR
    trips the ratchet for changes that are not its own. (Observed: the first
    real CI run reported 18 'regressions' totalling +72, every one of them
    already on ``main``.)

    Measuring against the merge base asks the question we actually mean — "did
    THIS branch add findings" — and can never go stale. Costs one extra ruff
    run in a throwaway worktree.
    """
    base = subprocess.run(["git", "merge-base", "HEAD", ref], cwd=REPO_ROOT,
                          capture_output=True, text=True)
    if base.returncode != 0:
        raise SystemExit(f"cannot resolve merge-base with {ref}: {base.stderr}")
    sha = base.stdout.strip()
    changed = changed_py_files(sha)

    global PKG_DIR
    with tempfile.TemporaryDirectory() as tmp:
        wt = Path(tmp) / "base"
        add = subprocess.run(["git", "worktree", "add", "--detach", str(wt), sha],
                             cwd=REPO_ROOT, capture_output=True, text=True)
        if add.returncode != 0:
            raise SystemExit(f"worktree add failed: {add.stderr}")
        try:
            saved, PKG_DIR = PKG_DIR, wt / "kicad_mcp"
            # Run the base with THIS branch's ruff config. `--select`/`--ignore`
            # are passed on the CLI, but ruff still reads pyproject.toml for
            # line-length, target-version, extend-exclude and per-file-ignores —
            # and at an older merge base that `[tool.ruff]` section may differ or
            # not exist at all. Leaving it would measure the CONFIG delta as
            # source drift (first run: RUF100 +46, purely from per-file-ignores
            # being absent at the base). Only the source may differ.
            shutil.copyfile(saved / "pyproject.toml", PKG_DIR / "pyproject.toml")
            print(f"baseline: ruff at merge-base {sha[:12]} (HEAD's ruff config)")
            return (ruff_counts(), sha,
                    ruff_findings(PKG_DIR, changed, RUFF_SELECT))
        finally:
            PKG_DIR = saved
            subprocess.run(["git", "worktree", "remove", "--force", str(wt)],
                           cwd=REPO_ROOT, capture_output=True, text=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--update", action="store_true",
                    help="re-record the baseline from the current tree")
    ap.add_argument("--skip-mypy", action="store_true",
                    help="ruff only (mypy is the slow half)")
    ap.add_argument("--vs-base", metavar="REF",
                    help="compare against ruff counts at the MERGE BASE with "
                         "REF (e.g. origin/main) instead of the committed "
                         "baseline file. This is what CI uses — see "
                         "baseline_from_ref for why.")
    args = ap.parse_args()

    current = collect(args.skip_mypy)

    if args.vs_base and not args.update:
        base, sha, base_findings = baseline_from_ref(args.vs_base)
        current = {k: v for k, v in current.items() if not k.startswith("mypy:")}
        return report(current, base, label=f"merge-base with {args.vs_base}",
                      where=lambda rules: locate(rules, sha, base_findings))

    if args.update:
        prior = json.loads(BASELINE.read_text())["counts"] if BASELINE.exists() else {}
        merged = dict(prior)
        merged.update(current)          # keep mypy entries when --skip-mypy
        BASELINE.write_text(json.dumps(
            {"_comment": "Per-rule lint/type debt. Written by lint_ratchet.py "
                         "--update. Counts may only FALL; see SR-601.",
             "ruff_select": RUFF_SELECT, "ruff_ignore": RUFF_IGNORE,
             "counts": dict(sorted(merged.items()))}, indent=2) + "\n")
        print(f"baseline updated: {len(merged)} rules, "
              f"{sum(merged.values())} total findings -> {BASELINE}")
        return 0

    if not BASELINE.exists():
        print(f"no baseline at {BASELINE}; run with --update", file=sys.stderr)
        return 2

    return report(current, json.loads(BASELINE.read_text())["counts"],
                  label=str(BASELINE.name), where=_locate_vs_origin_main)


def _locate_vs_origin_main(rules: list[str]) -> None:
    """Baseline-file mode has no base tree; list the rules' findings in the
    files changed since the merge base with origin/main, if there is one."""
    base = subprocess.run(["git", "merge-base", "HEAD", "origin/main"],
                          cwd=REPO_ROOT, capture_output=True, text=True)
    if base.returncode == 0:
        locate(rules, base.stdout.strip(), None)


def report(current: dict[str, int], base: dict[str, int], *, label: str,
           where=None) -> int:
    regressed, improved, new = [], [], []
    for rule, n in current.items():
        b = base.get(rule)
        if b is None:
            new.append((rule, n))
        elif n > b:
            regressed.append((rule, b, n))
        elif n < b:
            improved.append((rule, b, n))

    for rule, b, n in improved:
        print(f"  improved  {rule:24s} {b} -> {n}")
    for rule, n in new:
        print(f"  NEW RULE  {rule:24s} {n}  (not in baseline)")
    for rule, b, n in regressed:
        print(f"  REGRESSED {rule:24s} {b} -> {n}  (+{n - b})")

    # Only the RUFF half gates. Ruff is version-pinned in pyproject
    # (>=0.16,<0.17) and reads nothing but the source tree, so its per-rule
    # counts are identical on every runner. mypy's are NOT: its output depends
    # on which optional extras happen to be installed, on the platform (the
    # pool spans Linux and macOS since SR-569), and on stubs availability — the
    # first CI run of this script failed on the Mac with a `mypy:syntax` entry
    # that does not reproduce on Linux at all. Gating on a number that moves
    # with the runner would just teach everyone to re-baseline on red, so mypy
    # is reported and not enforced. Tighten it by making mypy deterministic
    # first (pin the extras into the lint env), not by flipping this flag.
    def gating(rule: str) -> bool:
        return not rule.startswith("mypy:")

    hard_regressed = [r for r in regressed if gating(r[0])]
    hard_new = [r for r in new if gating(r[0])]
    soft = (len(regressed) - len(hard_regressed)) + (len(new) - len(hard_new))
    if soft:
        print(f"\n  ({soft} mypy delta(s) above — advisory, not gating)")

    if hard_regressed or hard_new:
        added = sum(n - b for _, b, n in hard_regressed) + sum(n for _, n in hard_new)
        print(f"\nFAIL vs {label}: {len(hard_regressed)} rule(s) regressed, "
              f"{len(hard_new)} new — {added} finding(s) added by this branch. "
              f"Fix them, or (baseline-file mode only) re-record with `--update` "
              f"if the growth is deliberate and explained in the PR.")
        if where is not None:
            where([r[0] for r in hard_regressed] + [r[0] for r in hard_new])
        return 1

    ruff_now = {k: v for k, v in current.items() if gating(k)}
    ruff_base = {k: v for k, v in base.items() if gating(k)}
    total = sum(ruff_now.values())
    cleared = sum(ruff_base.values()) - total
    print(f"\nOK vs {label}: {len(ruff_now)} ruff rules at or below baseline "
          f"({total} findings"
          + (f", {cleared} cleared" if cleared > 0 else "") + ").")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
