#!/usr/bin/env python3
"""SR-116 root-cause-#2 diagnostic — FANOUT=0 route adp5052, apply the post-route
local power pours, then dissect the disjoint F.Cu islands (PVIN2/PVIN4/SW1).

Run ONLY on a quiet box (no CI Runner.Worker, no other FR — the unrouted count is
contention-sensitive and there's a no-concurrent-FR rule). Mirrors
``fr_residual_count.py``'s FANOUT=0 flow but KEEPS the routed+poured board and
reports, per net, how many F.Cu filled islands exist and whether a via/pad of the
net sits inside each — the thing that decides which stitcher fix SR-116 needs.

    cd kicad_mcp
    FREEROUTING_JAVA=/home/user/.local/opt/jdk25/bin/java \
        .venv/bin/python scripts/diag_adp5052_islands.py [board=adp5052]

Writes the routed+poured board to scratchpad/<board>_diag_routed.kicad_pcb.
"""
from __future__ import annotations

import os
import sys
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
for p in (str(PKG), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

from render_nogold_wiring import (_best_seed, _route_best,             # noqa: E402
                                  _apply_local_power_pours, _count_unrouted)
from kicad_mcp.autorouter import FreeroutingJarBackend                # noqa: E402
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend  # noqa: E402
from kicad_mcp.authoring import build_project                         # noqa: E402
from kicad_mcp.cli import KiCadCli                                    # noqa: E402
from silkrein.core.run_report import require_report  # noqa: E402
from kicad_mcp import sexpr                                           # noqa: E402
from kicad_mcp.analysis.pdn import _parse_pads                        # noqa: E402

OUT = Path("/tmp/claude-1000/-home-user-SilkRoute/"
           "88421b44-f5d5-412a-a2e1-4cb827e4eae7/scratchpad")
NETS_OF_INTEREST = ("PVIN2", "PVIN4", "SW1")


def _pip(pt, poly) -> bool:
    """Even-odd point-in-polygon."""
    x, y = pt
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _filled_islands(board, net, layer="F.Cu"):
    """Every filled_polygon island (list of pts) for ``net`` on ``layer``."""
    islands = []
    for zone in sexpr.find_all(board, "zone"):
        nn = sexpr.value_of(zone, "net_name")
        if nn is None:
            nn = sexpr.value_of(zone, "net")
        if str(nn) != net:
            continue
        for fp in zone:
            if sexpr.tag_of(fp) != "filled_polygon":
                continue
            fl = sexpr.value_of(fp, "layer")
            if str(fl) != layer:
                continue
            pts = sexpr.first(fp, "pts")
            if pts is None:
                continue
            poly = [(float(xy[1]), float(xy[2])) for xy in pts[1:]
                    if sexpr.tag_of(xy) == "xy" and len(xy) >= 3]
            if poly:
                islands.append(poly)
    return islands


def _net_vias(board, net):
    out = []
    for via in sexpr.find_all(board, "via"):
        nn = sexpr.value_of(via, "net")
        # via net is an index; also try net_name form
        at = sexpr.first(via, "at")
        if at is None:
            continue
        out.append((float(at[1]), float(at[2]), nn))
    return out


def main(name: str) -> int:
    backend = FreeroutingJarBackend()
    ok, why = backend.available()
    if not ok:
        print(f"FR unavailable: {why}", file=sys.stderr)
        return 3
    krt = KiCadRoutingToolsBackend()
    if not krt.available()[0]:
        krt = None
    cli = KiCadCli()
    spec, rec, lib, seed, qual, build_kw, strip = _best_seed(name, name, None)
    work = OUT / f"{name}_diag_work"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    res = build_project(spec, work / name, project_name=name, place_board=True,
                        layout_recipes=[rec], extra_lib_symbols=lib,
                        refine_seed=seed, signal_taxonomy=True, **build_kw)
    placed = Path(res["files"]["pcb"])
    routed, before, after, variant = _route_best(
        placed, spec, name, backend, work, name, try_fanout=False, krt_backend=krt)
    print(f"ROUTE: before={before} after(baseline)={after} variant={variant}")
    lpp = _apply_local_power_pours(routed, spec, name, cli)
    after2 = _count_unrouted(routed, cli)
    print(f"after local_power_pours {lpp}: unconnected={after2}")

    keep = OUT / f"{name}_diag_routed.kicad_pcb"
    shutil.copy(routed, keep)
    print(f"routed+poured board -> {keep}")

    # DRC unconnected zone<->zone pairs
    rep = require_report(cli.drc(routed, schematic_parity=False, rules_from=routed))
    print("\n=== DRC unconnected_items (zone/net pairs) ===")
    for v in rep.get("violations", []):
        if v.get("type") in ("unconnected_items", "copper_zone_net_mismatch"):
            items = v.get("items", [])
            descs = " | ".join(it.get("description", "") for it in items)
            print(f"  [{v['type']}] {descs}")

    # island topology per net of interest
    board = sexpr.load(keep)
    print("\n=== F.Cu filled-island topology ===")
    all_vias = _net_vias(board, None)
    for net in NETS_OF_INTEREST:
        islands = _filled_islands(board, net, "F.Cu")
        print(f"\n  {net}: {len(islands)} F.Cu island(s)")
        for k, poly in enumerate(islands):
            xs = [p[0] for p in poly]; ys = [p[1] for p in poly]
            bbox = (round(min(xs), 2), round(min(ys), 2), round(max(xs), 2), round(max(ys), 2))
            nvia = sum(1 for (vx, vy, _n) in all_vias if _pip((vx, vy), poly))
            print(f"    island {k}: bbox={bbox} vias_inside(any-net)={nvia} pts={len(poly)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "adp5052"))
