"""Control: the SHIPPED E spec with only `draw` removed (subsystem tags, board size, constraints kept) and the SAME
build kwargs as E (label_outward_justify pinned in both arms). Tries the default strict gates first; if the build is
refused, records that and rebuilds with strict_wire_on_pin=False so a sheet exists to score."""
import json, os, shutil, time, traceback
from kicad_mcp.tools import authoring
here = os.path.dirname(os.path.abspath(__file__)); os.chdir(here); N = "rs485_node"
spec = json.load(open("../E_opus/rs485_node.spec.json")); spec.pop("draw")
json.dump(spec, open(f"{N}.spec.json", "w"), indent=1)
shutil.copy(f"../E_opus/{N}.constraints.json", f"{N}.constraints.json")
kw = dict(preserve_edits=False, auto_split=False, sch_gd_levers={"label_outward_justify": True},
          place_board=True, generate_pours=True, pour_thermal=False)
log = {}
for strict in (None, False):
    t = time.time()
    try:
        r = authoring.build_project(spec, ".", N, strict_wire_on_pin=strict, **kw)
        r["_wall_s"] = round(time.time() - t, 1); r["_strict_wire_on_pin_arg"] = strict
        json.dump(r, open("result.json", "w"), indent=1, default=str)
        log[str(strict)] = {"ok": r["ok"], "wall_s": r["_wall_s"]}
        break
    except Exception as e:
        log[str(strict)] = {"raised": type(e).__name__, "msg": str(e)[:500], "wall_s": round(time.time() - t, 1)}
json.dump(log, open("build_log.json", "w"), indent=1); print(json.dumps(log, indent=1))
