#!/usr/bin/env python3
"""Docstring ratchet (SR-2196): a tool description the client will truncate may
not grow, and nothing new may join it.

Claude Code's MCP client cuts every tool description at 2048 characters and
logs ``Tool "openems_synthesize_ifa" description truncated from 3863 to 2048``
on its own side only. The repo's contract is that the docstring IS the
agent-facing spec, so for 41 of 190 tools (census 2026-10-26) the
agent read a fraction of it — ``build_project`` shipped 28 538 characters of
which 7 % arrived — and a ⚠ warning past the fold is a warning nobody sees.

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
``silkrein.server.tool_descriptions.as_sent(docstring)`` on every Python, and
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
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BUDGET = 2000          # characters the client reliably delivers (its cut is 2048)
WARNING = "⚠"

# A tool here may not grow past its number; raise a number only on purpose, with the
# reason in the PR. #874 rewrote the 36 that were here on 2026-12-29 and left three,
# which need more than BUDGET to say what each argument does.
OVER_BUDGET: dict[str, int] = {
    "build_project": 11595,
    "autoroute": 4728,
    "openems_synthesize_ifa": 3434,
}

# Tools whose docstring still carries a ⚠ past the fold, with the offset of the first
# one. Empty since #874; an entry added here is a warning that a client may never show.
LATE_WARNING_DEBT: dict[str, int] = {}

OPENING = 120          # characters of a description's first sentence
#: What a description may open with. A new verb is welcome: add it here.
VERBS = frozenset("""
    Add Analyze Append Ask Attach Audit Build Calculate Check Choose Commit Compare Connect
    Count Create Decide Delete Derive Describe Design Detect Diagnose Download Draw Drop Emit
    Escape Estimate Explain Export Extract Fetch Filter Find Finish Fit Flag Generate Get Give
    Grade Import Inspect Install Lint List Look Measure Mirror Move Open Place Plan Price
    Propose Put Rank Rasterize Re-check Read Record Refine Register Remove Rename Render Repair
    Report Resolve Return Review Rewire Rewrite Rotate Route Run Save Score Search Set Simulate
    Size Solve Stamp Start Steer Stop Suggest Summarize Sync Synthesize Triage Turn Update
    Validate Verify Write
""".split())
_LABEL = re.compile(r"\bSR-\d+|(?<![\w&])#\d+\b|\bPhase \d+\w?|\b[Ii]ssue #?\d+")
_SENTENCE_END = re.compile(r"(?<!e\.g)(?<!i\.e)(?<!etc)[.?!:](?=\s|$)")


def tool_descriptions() -> dict[str, str]:
    """``{tool name: description}`` from the registered server, as it is sent."""
    sys.path.insert(0, str(REPO_ROOT / "kicad_mcp"))
    from kicad_mcp import server  # after the path insert

    tools = asyncio.run(server.mcp.list_tools())
    return {t.name: t.description or "" for t in tools}


def as_sent(desc: str) -> str:
    """The server's own measure (``silkrein.server.tool_descriptions``)."""
    if str(REPO_ROOT / "kicad_mcp") not in sys.path:
        sys.path.insert(0, str(REPO_ROOT / "kicad_mcp"))
    from silkrein.server.tool_descriptions import as_sent as _as_sent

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


def first_sentence(desc: str) -> str:
    """The first sentence, on one line: to the first ``.``, ``?``, ``!`` or ``:`` before
    a space, or the whole first paragraph."""
    head = " ".join(desc.split("\n\n", 1)[0].split())
    end = _SENTENCE_END.search(head)
    return head[:end.end()] if end else head


def check_openings(descs: dict[str, str]) -> list[str]:
    """Every description that opens badly or carries a label, as one line each (#874)."""
    problems: list[str] = []
    for name, desc in descs.items():
        first = first_sentence(desc)
        verb = first.split(" ", 1)[0].rstrip(",.:")
        if len(first) > OPENING:
            problems.append(f"{name}: its first sentence is {len(first)} characters, over "
                            f"{OPENING} — say what the tool does, then the rest")
        if verb not in VERBS:
            problems.append(f"{name}: opens with {verb!r}, not a verb — say what the tool "
                            f"does (or add the verb to VERBS)")
        label = _LABEL.search(desc)
        if label:
            problems.append(f"{name}: carries the label {label.group()!r}, which an agent "
                            f"cannot look up — move it to a comment above the function")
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
    problems = check(descs) + check_openings(descs)
    for p in problems:
        print("  " + p)
    if problems:
        print(f"FAIL: {len(problems)} docstring-ratchet violation(s) (SR-2196, #874).")
        return 1
    print(f"OK: {len(over)} ledgered tools over {BUDGET} chars, none grew; "
          f"{len(descs) - len(over)} tools within budget.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
