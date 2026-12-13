"""detour_stats.py <out.json> <sch>... — per-run (ratio, excess, leaves) for calibration."""
import json
import sys
from pathlib import Path

from kicad_mcp.authoring.sch import wire_detour as WD
from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch

rows = []
paths = []
for a in sys.argv[2:]:
    a = Path(a)
    if a.is_dir():
        paths += sorted(a.glob("*/good_placement.kicad_sch")) or sorted(a.glob("*/*.kicad_sch"))
    else:
        paths.append(a)
for s in paths:
    pool = build_pool_from_sch(s, drop_hidden_pin_names=True)
    regions = [r.bbox for r in pool.iter_kind(Kind.SUBSYSTEM_REGION)]
    maze = WD._Maze(pool)
    for run in WD.wire_runs(pool):
        t = run["terminals"]
        ref = WD.shortest_route_mm(t)
        fl = WD._frame_leave(run, regions) if t else None
        leaves = None if fl is None else (len(fl[0]), fl[2])
        rows.append({"sheet": str(s), "nterm": len(t), "len": round(run["length"], 2),
                     "ref": round(ref, 2), "ratio": round(run["length"] / ref, 3) if ref else None,
                     "excess": round(run["length"] - ref, 2), "n_regions": len(regions),
                     "leaves": leaves,
                     "maze": (maze.route_mm(*t) if len(t) == 2 else None)})
Path(sys.argv[1]).write_text(json.dumps(rows))
print(len(rows), "runs")
