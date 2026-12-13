import json
import time
from pathlib import Path

from silkroute.route.autorouter import engines

import kicad_mcp

print(kicad_mcp.__path__, engines.__file__, flush=True)
from kicad_mcp.autorouter import FreeroutingJarBackend, autoroute

pre = Path.home() / "tmp/rb3389/bestcheck/pre.kicad_pcb"
fr = FreeroutingJarBackend()
def _fr(p, o, t):
    return autoroute(p, fr, options={"threads": 1, "passes": 25}, timeout_s=t, out_pcb=o)
t0 = time.time()
res = engines.route_with_engine(pre, "best", out_pcb=pre.with_name("best.kicad_pcb"), fr_route=_fr,
                                timeout_s=900, fr_version=fr.version,
                                best_arms=("trouting", "trouting_then_krt"))
print(json.dumps({"wall": round(time.time()-t0,1), "chosen": res.get("engine_chosen"),
                  "budget": res.get("budget"), "census": {k: {kk: v.get(kk) for kk in ("unconnected","drc_errors","vias","track_mm","plane_veto","wall_s")} for k, v in res["engines"].items()}}, indent=1, default=str))
