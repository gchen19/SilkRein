import json, sys, glob, os
sys.path.insert(0, "~/SilkRoute/kicad_mcp"); sys.path.insert(0, "~/SilkRoute/kicad_mcp/scripts")
from pathlib import Path
from kicad_mcp.authoring.pcb.toys import _count_copper
def census(rep):
    unc = rep.get("unconnected_items", []) or []
    errs = [v for v in rep.get("violations", []) if v.get("severity") == "error"]
    kinds = {}
    for v in errs: kinds[v["type"]] = kinds.get(v["type"], 0) + 1
    return len(unc), len(errs), kinds
C = Path.home()/".runner-cache/router_bench"
out = []
for b in "ams1117 lm2662 lmr33630 max38641 tps25810 tps61235 bq25622 adp5052 tps65263 tps546c23 solar_charger".split():
    d = sorted(C.glob(f"{b}-*/{b}"), key=lambda p: p.stat().st_mtime)[-1]
    pu, pe, pk = census(json.load(open(d/"pre.drc.json")))
    for eng in ("fr", "krt_pin"):
        f = d/f"{eng}.rep0.drc.json"
        if not f.exists(): out.append({"board": b, "engine": "nightly_"+eng, "missing": True}); continue
        u, e, k = census(json.load(open(f)))
        cc = _count_copper(d/f"{eng}.rep0.kicad_pcb")
        out.append({"board": b, "engine": "nightly_"+eng, "unconnected": u, "net_new_errors": e-pe,
                    "kinds": {t: n-pk.get(t,0) for t,n in k.items() if n-pk.get(t,0)>0}, **cc, "drc_mtime": os.path.getmtime(f)})
for r in out: print(json.dumps(r))
