"""SR-1798 arm B — the MCP one-shot: build_project + autoroute(best), no iteration.

usage: oneshot.py <spec.json> <out_dir> <name>
"""
import json, os, subprocess, sys, time
from kicad_mcp.tools import authoring

# SR-2971: Freerouting's pass-cap memo is box-wide history keyed on the DSN — a board
# routed before runs capped and leaves its finish more time. Comparisons pin it off.
os.environ["SILKROUTE_FR_PASS_CAPS"] = "off"
spec_path, out, name = sys.argv[1], os.path.abspath(sys.argv[2]), sys.argv[3]
t = time.time()
r = authoring.build_project(json.load(open(spec_path)), out, project_name=name,
                            place_board=True, generate_pours=True)
r["_wall_s"] = round(time.time() - t, 1)
json.dump(r, open(f"{out}/build_result.json", "w"), indent=1, default=str)
print("build", r.get("ok"), r["_wall_s"], "s", r.get("warnings"))
