#!/usr/bin/env python3
"""Test files the per-push smoke tier must not inherit TRANSITIVELY (SR-1357).

``ci_affected.py`` maps a changed module onto every test file that imports it,
with **no notion of runtime**. That is correct as a dependency answer and wrong
as a scheduling one: a low-risk change to a widely-imported module selects the
whole slow tier along with everything else. Measured instances --

* PR SR-1354 (a ``board_placer`` + ``silk_labels`` change): its ``smoke`` job ran
  **60m30s** before being cancelled, holding the single-slot self-hosted runner
  ahead of two other PRs -- one of them the fix for an undeclared ``main`` red
  that every PR inherited.
* PR SR-1378 (a ``port_label`` change, i.e. exactly the "LOW-RISK" shape
  CLAUDE.md says this tier is for): ``Affected targets: 119 test files``,
  including essentially the entire slow tier.

⚠ **The metric here is a SINGLE FILE's cost, not the selection's total.** The
tier runs ``-n 8 --dist=loadfile``, so a file is the scheduling atom and cannot
be split across workers: one file's own cost is a hard LOWER BOUND on the job's
wall clock however many workers there are. That is the same arithmetic as SR-1393,
where the nightly ``remainder`` shard's critical path turned out to be ONE
144-minute file. Deferring the ten most expensive *files* therefore buys far
more wall clock than deferring a hundred merely-slow tests would.

## What deferral does and does not mean

A file listed here is dropped from the smoke selection **only when nothing in
the diff points at it directly**. It still runs when:

* the diff EDITS it (you always run the test you changed); or
* it is the ``test_<stem>.py`` of a module the diff changed (a module's own
  test file is its owner, not a transitive dependant); or
* the change is BROAD and ``ci_affected`` returns ``FULL`` -- this ledger never
  narrows the full-suite fallback.

Otherwise it runs in ``nightly.yml``'s unscoped regression (the whole default
marker set, 98.5-101.2 min across four consecutive jobs) and, for sch_gd work,
in ``scripts/sch_gd_gate_train.sh``. So the coverage is DELAYED, not dropped --
the same bargain ``ci_deselect.py`` makes, and this file deliberately mirrors
its shape, including ``--verify``.

⚠ ``--verify`` is not decoration. An entry naming a file that no longer exists
is a silent no-op: the file quietly rejoins the smoke tier and the ledger keeps
reading as live debt. ci.yml runs it as an always-run step for the same reason
it runs ``ci_deselect.py --verify`` (SR-1116).
"""
from __future__ import annotations

import sys
from pathlib import Path

# Paths in EXPENSIVE are relative to the project dir (``kicad_mcp/``), which
# is where the smoke tier runs pytest from — the same convention
# ci_affected.py emits and ci_deselect.py consumes.
PROJECT_DIR = Path(__file__).resolve().parent.parent / "kicad_mcp"

# A single file's own worker-seconds is what matters (see the module docstring),
# so this floor is a per-FILE cost, not a share of the selection's total.
#
# Sized from the measurement below, not from taste: it is the knee of the
# distribution -- the point above which a file's own cost alone exceeds what
# CLAUDE.md calls a fast signal, and below which files are indistinguishable
# from ordinary suite noise.
DEFER_FLOOR_S = 900.0

# MEASURED 2026-09-05 on linux-box, the same invocation the smoke tier uses
# (`-n 8 --dist=loadfile` under the DEFAULT marker set, ci_deselect applied):
#
#   pytest -n 8 --dist=loadfile -q --durations=0 --durations-min=0.5   ->   10773 passed, 0 failed, 2:06:21
#
# ⚠ The box was CONTENDED during the run (load average 14-23 on 24 cores; five
# other agent sessions were working). So these are an upper bound and a
# RANKING, not clean absolute times -- which is the safe direction for a floor:
# a contended measurement over-states cost, so it can only make this ledger
# more conservative about what it calls expensive, never less.
#
# ⚠ Re-measure rather than trusting a number here as gospel; the point of the
# comment is the ORDER, which is stable, and the arithmetic that follows from
# it.
EXPENSIVE: dict[str, float] = {
    "tests/test_gate_escape.py": 5283,   # 88.1 min
    "tests/test_output_cap_anchor.py": 2881,   # 48.0 min
    "tests/test_side_hint_reliability_gate.py": 2822,   # 47.0 min
    "tests/test_input_cap_cluster.py": 2744,   # 45.7 min
    "tests/test_config_pullups.py": 2718,   # 45.3 min
    "tests/test_cross_consumer_lethal.py": 2595,   # 43.2 min
    "tests/test_switcher_keepout.py": 2571,   # 42.9 min
    "tests/test_sch_gd_scaffold.py": 1723,   # 28.7 min
    "tests/test_connection_aware_orient.py": 1392,   # 23.2 min
    "tests/test_sch_gd_power_symbol_overlap_floor.py": 1185,   # 19.7 min
    "tests/test_golden_harness.py": 1104,   # 18.4 min
    "tests/test_corpus_erc.py": 983,   # 16.4 min
    "tests/test_sch_gd_corpus_lethal_floor.py": 972,   # 16.2 min
}


def expensive_files() -> dict[str, float]:
    """The ledger, as {repo-relative-from-kicad_mcp test path: worker-seconds}."""
    return dict(EXPENSIVE)


def verify() -> list[str]:
    """Entries naming a file that no longer exists.

    A stale entry is a SILENT no-op: the file quietly rejoins the smoke tier and
    the ledger keeps reading as live debt. Same failure shape, and same remedy,
    as ``ci_deselect.py --verify`` (SR-1116).
    """
    return [p for p in sorted(EXPENSIVE) if not (PROJECT_DIR / p).exists()]


def main(argv: list[str] | None = None) -> int:
    argv = list(argv or ())
    if argv and argv != ["--verify"]:
        sys.stderr.write(f"usage: {Path(__file__).name} [--verify]\n")
        return 2
    if argv == ["--verify"]:
        stale = verify()
        if stale:
            print("STALE (the file is gone — delete the entry):")
            for p in stale:
                print(f"  {p}")
            return 1
        total = sum(EXPENSIVE.values()) / 60
        print(f"all {len(EXPENSIVE)} ledger entries still exist "
              f"({total:.0f} worker-min deferred from the smoke tier)")
        return 0
    for p, s in sorted(EXPENSIVE.items(), key=lambda kv: -kv[1]):
        print(f"{s / 60:7.1f} min  {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
