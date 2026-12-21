#!/usr/bin/env python3
"""Docstring ratchet (SR-2196): a tool description the client will truncate may
not grow, and nothing new may join it.

Claude Code's MCP client cuts every tool description at 2048 characters and
logs ``Tool "openems_synthesize_ifa" description truncated from 3863 to 2048``
on its own side only. The repo's contract is that the docstring IS the
agent-facing spec, so for 41 of 190 tools (census 2026-10-26, below) the
agent reads a fraction of it — ``build_project`` ships 28 538 characters of
which 7 % arrive — and a ⚠ warning past the fold is a warning nobody sees.

Decision on SR-2196 (option A): a ledger, not a big-bang rewrite. Same
philosophy as ``lint_ratchet.py`` and ``size_ratchet.py`` — a PR may leave
the debt alone, but it may not add to it:

  * A tool NOT in ``OVER_BUDGET`` may not exceed ``BUDGET`` characters.
  * A tool in ``OVER_BUDGET`` may not exceed its frozen length. Shrinking is
    free; growing is a deliberate edit to the frozen number, visible in the
    PR diff, with the reason beside it.
  * A ledger tool that drops to ``BUDGET`` or under must be REMOVED from the
    ledger (the ``ci_deselect`` rule: the list only shrinks).
  * No tool may carry a ``⚠`` after character ``BUDGET`` unless it is in
    ``LATE_WARNING_DEBT``; a debt entry whose late warnings are gone must be
    removed. Lanes clear their entries by moving the warning paragraphs above
    the fold and the measured essays below it (or into ``docs/``).

The ledger is measured from the registered server (``mcp.list_tools()``,
the SR-719 canary's method), so it sees what the client sees: the server sends
``silkroute.server.tool_descriptions.as_sent(docstring)`` on every Python, and
that text is measured as it is, relative indentation included. A registered
description that is not already ``as_sent`` is itself a violation — it would
go out longer on Python 3.12 than on 3.13 (#500). Run from the
repo root with the venv python; the script puts its own ``kicad_mcp`` on the
path, so a worktree measures itself::

    python .github/docstring_ratchet.py            # what CI runs (exit 1 on a violation)
    python .github/docstring_ratchet.py --report   # every tool over budget today
    python .github/docstring_ratchet.py --update   # print a fresh OVER_BUDGET block
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BUDGET = 2000          # characters the client reliably delivers (its cut is 2048)
WARNING = "⚠"

# Frozen on 2026-10-26 from main 091b7cc8; re-measured on 2026-12-21 (#500) in
# the as-sent measure (as_sent: relative indentation counts, the old
# measure stripped it), every number reset to the tool's length then. A tool
# here may not grow past its number; raise a number only on purpose, with the
# reason in the PR.
OVER_BUDGET: dict[str, int] = {
    "build_project": 27686,   # #132: +108 = its 54 refs rewritten #N -> SR-N (2 chars each) by the public export; #370: +74, placement_plan; #404: +76, sch_at_mm; #405: +52, they are pins
    "autoroute": 15744,   # #370: +165, placement_preflight; #380: +92, its "auto" mode; #446: +160, derived_rules
    "openems_synthesize_ifa": 6619,   # SR-2626: +1 line, antenna_depth_max_mm; #82: +217, parts_model
    "place_board": 5606,
    "openems_simulate": 4822,
    "build_pcb": 5001,   # #370: +52, placement_plan; #404: +79, sch_at_mm; #405: +52, they are pins
    "diagnose_routability": 4859,
    "route_feedback": 4740,
    "generate_part": 4811,
    "openems_antenna_gate": 3726,   # #82: +120, parts_model
    "check_rf_structure_layout_tool": 3548,
    "report_placement_channels": 3350,
    "route_diff_pairs": 3251,
    "spice_simulate": 3269,
    "cooperative_route": 3213,
    "find_parts_all": 3251,
    "grade_layout_considerations": 3047,
    "synthesize_design": 3027,
    "place_by_rules": 2919,
    "describe_placement_context": 2814,
    "move_symbol": 2594,
    "openems_chip_antenna_check": 2619,
    "grade_layout_recipe": 2577,
    "rotate_symbol": 2242,
    "openems_simulate_microstrip": 2497,
    "openems_rf_net_sparams": 2487,
    "openems_simulate_net": 2496,
    "mirror_symbol": 2144,
    "check_placement": 2470,
    "route_length_matched": 2445,
    "analyze_pdn_tool": 2391,
    "generate_antenna_keepout": 2309,
    "openems_fit_crosstalk_model": 2257,
    "find_antennas": 2287,
    "score_schematic": 2173,
    "check_mount_agreement": 2171,
    "find_parts_mouser": 2159,
    "check_derating_tool": 2051,
    "openems_plan_region_mesh": 2009,
}

# Tools whose docstring still carries a ⚠ past the fold, with the offset of
# the first one on 2026-10-26. Remove an entry when its lane moves the
# warnings up (SR-2192 cleared the two openems entries on 2026-10-26).
LATE_WARNING_DEBT: dict[str, int] = {
    "build_project": 8937,
    "autoroute": 11013,
    "diagnose_routability": 4452,
    "route_feedback": 2369,
}


def tool_descriptions() -> dict[str, str]:
    """``{tool name: description}`` from the registered server, as it is sent."""
    sys.path.insert(0, str(REPO_ROOT / "kicad_mcp"))
    from kicad_mcp import server  # after the path insert

    tools = asyncio.run(server.mcp.list_tools())
    return {t.name: t.description or "" for t in tools}


def as_sent(desc: str) -> str:
    """The server's own measure (``silkroute.server.tool_descriptions``)."""
    if str(REPO_ROOT / "kicad_mcp") not in sys.path:
        sys.path.insert(0, str(REPO_ROOT / "kicad_mcp"))
    from silkroute.server.tool_descriptions import as_sent as _as_sent

    return _as_sent(desc)


def late_warning_at(desc: str) -> int | None:
    """Offset of the first ⚠ past the fold, or ``None``."""
    pos = desc.find(WARNING, BUDGET)
    return None if pos < 0 else pos


def check(descs: dict[str, str]) -> list[str]:
    """Every violation as one line; empty means the ratchet holds."""
    problems: list[str] = []
    for name, desc in descs.items():
        if desc != as_sent(desc):
            problems.append(f"{name}: registered description is not as_sent ("
                            f"{len(desc)} chars, {len(as_sent(desc))} dedented) — the "
                            f"server must dedent it, or Python 3.12 sends the indentation")
    for name, frozen in OVER_BUDGET.items():
        if name not in descs:
            problems.append(f"{name}: in OVER_BUDGET but not registered — remove it")
        elif len(descs[name]) <= BUDGET:
            problems.append(f"{name}: now {len(descs[name])} chars (<= {BUDGET}) — "
                            f"remove it from OVER_BUDGET, the ledger only shrinks")
        elif len(descs[name]) > frozen:
            problems.append(f"{name}: grew {frozen} -> {len(descs[name])} chars; a "
                            f"truncated docstring may not grow — trim it, or raise the "
                            f"frozen number in OVER_BUDGET with the reason in the PR")
    for name, desc in descs.items():
        if name not in OVER_BUDGET and len(desc) > BUDGET:
            problems.append(f"{name}: {len(desc)} chars exceeds the {BUDGET}-char budget "
                            f"and is not in the ledger — the client will truncate it")
        late = late_warning_at(desc)
        if late is not None and name not in LATE_WARNING_DEBT:
            problems.append(f"{name}: a {WARNING} warning at char {late} is past the "
                            f"{BUDGET}-char fold — move it into the first {BUDGET}")
        if late is None and name in LATE_WARNING_DEBT:
            problems.append(f"{name}: no late {WARNING} any more — remove it from "
                            f"LATE_WARNING_DEBT")
    for name in LATE_WARNING_DEBT:
        if name not in descs:
            problems.append(f"{name}: in LATE_WARNING_DEBT but not registered — remove it")
    return sorted(problems)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--report", action="store_true", help="list every tool over budget")
    ap.add_argument("--update", action="store_true", help="print a fresh OVER_BUDGET block")
    args = ap.parse_args(argv)
    descs = tool_descriptions()
    over = sorted(((len(d), n) for n, d in descs.items() if len(d) > BUDGET), reverse=True)
    if args.report:
        for length, name in over:
            late = late_warning_at(descs[name])
            print(f"{length:6d}  {name}" + (f"   late {WARNING} at {late}" if late else ""))
        print(f"{len(over)} of {len(descs)} tools over {BUDGET}")
        return 0
    if args.update:
        print("OVER_BUDGET: dict[str, int] = {")
        for length, name in over:
            print(f'    "{name}": {length},')
        print("}")
        return 0
    problems = check(descs)
    for p in problems:
        print("  " + p)
    if problems:
        print(f"FAIL: {len(problems)} docstring-ratchet violation(s) (SR-2196).")
        return 1
    print(f"OK: {len(over)} ledgered tools over {BUDGET} chars, none grew; "
          f"{len(descs) - len(over)} tools within budget.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
