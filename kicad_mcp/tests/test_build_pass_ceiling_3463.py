"""SR-3576 / SR-3463 — a ceiling on sch_gd pipeline passes for two paid-panel builds.

SR-3463 traced a 2.1x rise in ``build_project``'s pipeline passes since SR-3260 to
SR-3384's open-lanes search. On 2026-12-11 that cost was ACCEPTED as the intended
behaviour of SR-3384: the A/B in draft PR SR-3567 found no cut that keeps every sheet.
What was missing is a guard, so that the next rise is caught instead of found by
accident. This is that guard.

It replays eval-panel chains from ``experiments/build_latency_3260/cases`` (the
SR-3260 corpus: the builds an agent actually sent, with its options) in ONE fresh
interpreter and ONE fresh directory per chain, in order, as the MCP server saw
them, and counts the calls to ``glue._run_once`` (the full sch_gd pipeline pass
that ``experiments/build_latency_3260/replay.py`` reports as ``run_once_calls``
and SR-3463 measured as "passes"). The count is work, not time: it does not move
with the load on the box, so a ceiling ~10 % above today's count catches a new
search or a second sweep without flaking.

The builds cost tens of CPU minutes each, so the rows are ``slow`` AND in the
``sch_gd_heavy`` ledger (``tests/_sch_gd_heavy.py``): they run in the WEEKLY lane
(``.github/workflows/weekly-heavy.yml``), never per PR, never in the gate train.

**A deliberate rise** (a new search that buys a better sheet) must re-record the
number here, with the measured count and the reason, in the same PR. Do not raise
a ceiling to make the weekly lane green without saying what bought the passes.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_TREE = Path(__file__).resolve().parents[1]
_CASES = _TREE.parent / "experiments" / "build_latency_3260" / "cases"

#: case -> {build index in the chain: ceiling on ``glue._run_once`` calls}.
#: The chain is replayed from build 0 up to the highest index named, because a
#: later build reads what the earlier one left (``preserve_edits``, the memos).
#: Ceiling = measured + ~10 %. Measured by SR-3576 on main 731621343, twice each,
#: identical counts and identical sheet hashes both times (2026-12-11, load 9-60):
#:   respin_change_request #0    62 passes  -> 68   (rides along: built anyway for #1)
#:   respin_change_request #1   370 passes  -> 407  (SR-3384's open-lanes search, cost
#:                                                    accepted on SR-3463; 56 at SR-3260)
#:   buck_5v_2a #0              103 passes  -> 113
#: The SR-3463 numbers from main 32b8f2e20 (377 / 195) differ; why is in PR for SR-3576.
#: connector_constrained #1 (710 passes at 32b8f2e20, 1-2 CPU hours) is left out: it
#: would dominate the weekly lane and runs the same open-lanes search as respin #1.
#: A deliberate rise re-records the measured count here with its reason (SR-3463).
#:
#: Re-recorded (#205, 2026-12-16): respin_change_request #0  126 passes -> 139.
#: Bisected to SR-3535 (private d01e5ad1c), which turned
#: ``same_ink.COUNT_ON_DRAWN_LINE`` ON (SR-3165) to buy tps61088's sheet. With
#: crossings counted on the drawn line, usb_uart's pick now trips the ship guard
#: (``guarded_fallback`` probes its closures' rescue ladders, ~30 builds), the
#: open-lanes lane-shift search runs (~26) and the family-rescue guard is armed
#: (35 of the 64 on its own). No build is repeated: it is search work, not a
#: cache miss. The sheet does not move (sha256 18d7242fce14e334 at 62 and at
#: 126); the flag set OFF reads 62 again. 126 on every commit measured from
#: d01e5ad1c to main a8fb575.
_CEILINGS: dict[str, dict[int, int]] = {
    "respin_change_request": {0: 139, 1: 407},
    "buck_5v_2a": {0: 113},
}

_CHILD = r"""
import hashlib, importlib, json, os, pkgutil, sys
import kicad_mcp  # puts this checkout's packages/*/src on sys.path (SR-3087)
from kicad_mcp.tools import authoring
_SCH_GD = "silkrein.schematic.authoring.sch_gd"
pkg = importlib.import_module(_SCH_GD)
for info in pkgutil.walk_packages(pkg.__path__, _SCH_GD + "."):
    if ".verification" in info.name or ".tests" in info.name:
        continue
    try:
        importlib.import_module(info.name)
    except Exception:
        pass
glue = importlib.import_module(_SCH_GD + ".glue")
orig = glue._run_once
calls = [0]
def counted(*a, **k):
    calls[0] += 1
    return orig(*a, **k)
# A `from glue import _run_once` copies the binding: rebind every module-level
# name that points at the original, not only glue's own.
rebound = 0
for mod in list(sys.modules.values()):
    name = getattr(mod, "__name__", "") or ""
    if name.startswith(("kicad_mcp", "silkrein")):
        for attr, val in list(vars(mod).items()):
            if val is orig:
                setattr(mod, attr, counted)
                rebound += 1
case = json.load(open(sys.argv[1]))
last = int(sys.argv[3])
out = sys.argv[2]
for b in case["builds"][: last + 1]:
    calls[0] = 0
    # #877: the ceilings count sch_gd passes, so the sheet goes to the search engine; a
    # small sheet now goes to the rule layout by default (#771) and counts none.
    res = authoring.build_project(b["spec"], out, **{"sheet_layout": "search", **b["kwargs"]})
    sch = sorted(p for p in os.listdir(out) if p.endswith(".kicad_sch"))
    print("RESULT " + json.dumps({
        "n": b["n"], "ok": res.get("ok"), "passes": calls[0], "rebound": rebound,
        "sch_sha": {p: hashlib.sha256(open(os.path.join(out, p), "rb").read()).hexdigest()[:16]
                    for p in sch}}), flush=True)
"""


def replay_passes(case: str, last: int, out: Path) -> list[dict]:
    """Replay ``case``'s builds 0..``last`` in one fresh interpreter; one row per build."""
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(_TREE), *filter(None, [env.get("PYTHONPATH")])])
    env["PYTHONHASHSEED"] = "0"
    proc = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", _CHILD, str(_CASES / f"{case}.json"),
         str(out), str(last)],
        capture_output=True, text=True, env=env, cwd=str(_TREE), check=False)
    rows = [json.loads(ln[len("RESULT "):]) for ln in proc.stdout.splitlines()
            if ln.startswith("RESULT ")]
    assert len(rows) == last + 1, (
        f"{case}: {len(rows)} of {last + 1} builds reported (rc {proc.returncode})\n"
        f"{proc.stderr[-3000:]}")
    return rows


def over_ceiling(case: str, rows: list[dict], ceilings: dict[int, int]) -> list[str]:
    """One message per build whose pass count is above its ceiling."""
    return [f"{case} #{r['n']}: {r['passes']} sch_gd pipeline passes, ceiling "
            f"{ceilings[r['n']]} (SR-3463: a deliberate rise re-records the number "
            f"with its reason)"
            for r in rows if r["n"] in ceilings and r["passes"] > ceilings[r["n"]]]


@pytest.mark.slow
@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli")
@pytest.mark.parametrize("case", sorted(_CEILINGS))
def test_panel_build_pipeline_passes_stay_under_ceiling(case, tmp_path):
    ceilings = _CEILINGS[case]
    rows = replay_passes(case, max(ceilings), tmp_path / "out")
    print(f"\nSR-3463 passes {case}: " + json.dumps(rows))
    assert all(r["rebound"] >= 1 for r in rows), rows      # the counter is wired
    assert all(r["passes"] > 0 for r in rows), rows        # and it counted
    assert all(r["ok"] is True for r in rows), rows
    bad = over_ceiling(case, rows, ceilings)
    assert not bad, "\n".join(bad)


def test_every_ceiling_case_is_on_disk():
    for case, ceilings in _CEILINGS.items():
        builds = json.loads((_CASES / f"{case}.json").read_text())["builds"]
        assert [b["n"] for b in builds][: max(ceilings) + 1] == list(
            range(max(ceilings) + 1)), case


def test_the_ceiling_check_flags_a_count_above_and_not_at_the_ceiling():
    rows = [{"n": 0, "passes": 100}, {"n": 1, "passes": 101}]
    want = ("x #1: 101 sch_gd pipeline passes, ceiling 100 (SR-3463: a deliberate rise "
            "re-records the number with its reason)")
    assert over_ceiling("x", rows, {0: 100, 1: 100}) == [want]
