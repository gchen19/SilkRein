#!/usr/bin/env python3
"""Gate for issue SR-67 — the post-route silk ladder, across hash seeds.

Builds each gate board the way the placer validation does (corpus spec +
library recipe, ``place_board=True``; bq25622 through the genuine WQFN-HR-18
harness), runs :func:`kicad_mcp.authoring.silk_ladder.resolve_silk_overlaps`,
and reports the kicad-cli ``silk_overlap`` count before/after plus every
omission. tps59124's DRC counts are PYTHONHASHSEED-nondeterministic, so the
sweep re-execs itself per seed — a 1-seed pass is not a pass.

Also runs two seed-independent cases once:

* the archived POST-ROUTE bq25622 (``renders/router_comparison-2026-06-20/
  k1_boards/bq25622.fanout_FR.kicad_pcb`` — Freerouting output, 1 known
  ``silk_overlap``), copied to a tempdir first; and
* byte-identity on the clean golds (ams1117 / lmr33630): a board whose DRC is
  already silk-clean must come out byte-identical.

Acceptance: after == 0 on every board/seed (omissions allowed but reported),
and byte_identical == True wherever before == 0.

Usage:
    .venv/bin/python3 scripts/validate_silk_ladder.py [--seeds 0,1,2]
    .venv/bin/python3 scripts/validate_silk_ladder.py --one tps65263   # child
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # kicad_mcp/
REPO = ROOT.parent                                      # repo root
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from kicad_mcp.scratch_dir import scratch_dir  # noqa: E402

CORPUS = ROOT / "tests/datasets/hand_authored_references"
LIB = ROOT / "../packages/silkrein-layout/src/silkrein/layout/authoring/recipes/library"
ROUTED_BQ = (REPO / "renders/router_comparison-2026-06-20/k1_boards/"
                    "bq25622.fanout_FR.kicad_pcb")

# Seed-swept recipe builds. tps65263 / tps59124 / bq25622 are the acceptance
# boards; adp5052 carries the other known place-time residual (informational);
# ams1117 / lmr33630 are the clean golds (byte-identity evidence).
BOARDS = ["tps65263", "tps59124", "bq25622", "adp5052", "ams1117", "lmr33630"]


def _library_places(spec: dict) -> dict:
    """``spec`` with the references left where the footprints have them: a build arranges them by
    itself (#1153), and then the ladder has nothing to resolve."""
    return {**spec, "board": {**(spec.get("board") or {}), "silk_references": "library"}}


def _build(name: str) -> tuple[Path, "str | None"]:
    warnings.filterwarnings("ignore")
    from kicad_mcp.authoring import build_project
    # Built board: the ladder report (printed as RESULT json) is the artifact (SR-885).
    td = scratch_dir(prefix=f"silkgate_{name}_")
    if name == "bq25622":
        import test_bq25622_genuine as bq
        spec_of = bq._spec
        bq._spec = lambda: _library_places(spec_of())
        return bq._build(td), "jlcpcb_4layer"
    spec = _library_places(json.loads((CORPUS / name / "spec.json").read_text()))
    rec = json.loads((LIB / f"{name}.json").read_text())
    res = build_project(spec, td / "p", project_name=name,
                        place_board=True, layout_recipes=[rec])
    return Path(res["files"]["pcb"]), spec["board"].get("fab_profile")


def _ladder(pcb: Path, profile: "str | None") -> dict:
    from kicad_mcp.authoring.silk_ladder import resolve_silk_overlaps
    pre = pcb.read_bytes()
    rep = resolve_silk_overlaps(pcb, fab_profile=profile).to_dict()
    rep["byte_identical"] = (pcb.read_bytes() == pre) \
        if rep["before_overlaps"] == 0 else None
    rep["action_summary"] = {a["ref"]: a["action"] for a in rep.pop("actions")}
    return rep


def run_one(name: str) -> None:
    if name == "routed_bq25622":
        td = scratch_dir(prefix="silkgate_routedbq_")
        pcb = td / ROUTED_BQ.name
        shutil.copy(ROUTED_BQ, pcb)
        rep = _ladder(pcb, "jlcpcb_4layer")
    else:
        pcb, profile = _build(name)
        rep = _ladder(pcb, profile)
    rep["board"] = name
    rep["seed"] = os.environ.get("PYTHONHASHSEED", "unset")
    print("RESULT " + json.dumps(rep), flush=True)


def sweep(seeds: list[str]) -> int:
    rows: list[dict] = []

    def _child(board: str, seed: "str | None") -> None:
        env = dict(os.environ)
        if seed is not None:
            env["PYTHONHASHSEED"] = seed
        out = subprocess.run(
            [sys.executable, __file__, "--one", board],
            capture_output=True, text=True, env=env)
        for line in out.stdout.splitlines():
            if line.startswith("RESULT "):
                rows.append(json.loads(line[len("RESULT "):]))
                return
        print(f"child FAILED: {board} seed={seed}\n{out.stdout[-2000:]}"
              f"\n{out.stderr[-2000:]}", file=sys.stderr)
        rows.append({"board": board, "seed": seed, "error": "child failed"})

    for seed in seeds:
        for board in BOARDS:
            _child(board, seed)
    _child("routed_bq25622", None)      # post-route case: once, seed-free

    print(f"\n{'board':<16}{'seed':<7}{'before':<8}{'after':<7}"
          f"{'omitted':<9}{'byte-id':<9}actions")
    ok = True
    for r in rows:
        if "error" in r:
            ok = False
            print(f"{r['board']:<16}{str(r['seed']):<7}ERROR: {r['error']}")
            continue
        acts = ", ".join(f"{k}:{v}" for k, v in
                         sorted(r["action_summary"].items())) or "-"
        bi = {True: "yes", False: "NO!", None: "n/a"}[r["byte_identical"]]
        print(f"{r['board']:<16}{str(r['seed']):<7}{r['before_overlaps']:<8}"
              f"{r['after_overlaps']:<7}{r['omitted_count']:<9}{bi:<9}{acts}")
        if r["after_overlaps"] != 0 or r["byte_identical"] is False:
            ok = False
    print(f"\ngate: {'PASS' if ok else 'FAIL'} "
          f"(after == 0 everywhere, clean boards byte-identical)")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--one", help="build+ladder one board (child mode)")
    ap.add_argument("--seeds", default="0,1,2",
                    help="comma-separated PYTHONHASHSEED values")
    args = ap.parse_args()
    if args.one:
        run_one(args.one)
        return 0
    return sweep([s.strip() for s in args.seeds.split(",") if s.strip()])


if __name__ == "__main__":
    sys.exit(main())
