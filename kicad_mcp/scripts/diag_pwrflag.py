#!/usr/bin/env python3
"""Diagnose the 3 PWR_FLAG de-stack regressions: dump the new lethal/HARD
violations + ERC errors with full detail."""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from kicad_mcp.authoring.sch_gd.glue import run_on_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file  # noqa: E402
from kicad_mcp.authoring.sch.boundary_score import score_pool  # noqa: E402
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch  # noqa: E402
from kicad_mcp.authoring.sch_gd.ir import PowerSym  # noqa: E402
from kicad_mcp.cli import KiCadCli  # noqa: E402
from kicad_mcp.scratch_dir import scratch_dir  # noqa: E402

FX = REPO / "tests" / "datasets" / "hand_authored_references"
cli = KiCadCli()

for name in ("crystal_rotated", "four_sided_chip", "mcu_quad_decoupling"):
    spec = json.loads((FX / name / "spec.json").read_text())
    res = run_on_spec(spec)
    print("=" * 90)
    print(f"FIXTURE {name}   (flag glyph + stub for each flagged net)")
    flagged = set(res.driven_power_nets)
    for ps in res.geometry.power_symbols:
        if ps.net not in flagged:
            flagged.add(ps.net)
            sym = ps.sym_at if ps.sym_at is not None else ps.at
            print(f"  net={ps.net:<8} sym_at={tuple(round(x,1) for x in sym)} "
                  f"outward={ps.outward}")
    td = scratch_dir(prefix="diag_pwrflag_")
    out = td / f"{name}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    pool = build_pool_from_sch(out)
    score = score_pool(pool, detect_net_merge=True)
    print("  -- LETHAL/HARD violations --")
    for v in score.all():
        if v.tier.name in ("LETHAL", "HARD"):
            print(f"    [{v.tier.name}] {v.kind.value}: {v.description} @"
                  f"{[round(x,1) for x in v.location]}")
    d = cli.erc(out).to_dict()
    errs = [v for sh in d.get("report", {}).get("sheets", [])
            for v in sh.get("violations", []) if v.get("severity") == "error"]
    print(f"  -- ERC errors ({len(errs)}) --")
    for v in errs:
        items = v.get("items", [])
        pos = items[0].get("pos") if items else None
        print(f"    {v.get('type')}: {v.get('description','')[:70]} @{pos}")
