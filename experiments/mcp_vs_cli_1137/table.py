"""One row per project from measure.json / row.json. usage: table.py RUNS REPLAY OUT.json"""
import json
import sys
from pathlib import Path

RUNS, REP, OUT = map(Path, sys.argv[1:4])
B = ["b1_buck", "b2_sensor", "b3_photodiode", "b4_lipo", "b5_can", "b6_motor", "b7_esp32", "b8_relay"]
def load(*ps):
    for p in ps:
        if p.exists(): return json.loads(p.read_text())
rows = []
for b in B:
    for arm, ps in {"cli": [RUNS/b/"cli/m/measure.json"], "mcp": [RUNS/b/"mcp/m/measure.json"], "cascade": [REP/"cascade"/b/"m/measure.json", REP/"cascade"/b/"row.json"],
                    "floorplan": [REP/"floorplan"/b/"m/measure.json", REP/"floorplan"/b/"row.json"], "sch_default": [REP/"sch"/b/"m/measure.json", REP/"sch"/b/"row.json"]}.items():
        m = load(*ps)
        if m is None: print("MISSING", b, arm); continue
        rows.append({"brief": b, "arm": arm, **m})
OUT.write_text(json.dumps(rows, indent=1, default=str))
print(json.dumps(rows[0], default=str)[:2500])
