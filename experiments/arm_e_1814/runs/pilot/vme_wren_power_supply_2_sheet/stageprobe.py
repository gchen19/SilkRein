import json, sys, os
import kicad_mcp.authoring.sch_gd.glue as g
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
WATCH = sys.argv[2].split(",")
state = {"parts": None, "last": {}}
def snap(parts):
    out = {}
    for r, p in parts.items():
        if r in WATCH: out[r] = (tuple(round(v, 2) for v in p.at_mm), p.rotation_deg)
    return out
for name in dir(g):
    if name.startswith("_stage_"):
        f = getattr(g, name)
        def wrap(*a, _f=f, _n=name, **k):
            r = _f(*a, **k)
            if os.environ.get("DBG"): print("CALL", _n, type(k.get("parts")), flush=True)
            parts = k.get("parts") or state["parts"]
            if parts is not None:
                state["parts"] = parts
                s = snap(parts)
                if s != state["last"]:
                    ch = {r_: v for r_, v in s.items() if state["last"].get(r_) != v}
                    print(_n, ch); state["last"] = s
            return r
        setattr(g, name, wrap)
spec = json.load(open(sys.argv[1]))
run = g._run_once(spec, diag=Diagnostics(), **json.loads(os.environ.get("LEV", "{}")))
print("final", {r: run.positions[r] for r in WATCH})
