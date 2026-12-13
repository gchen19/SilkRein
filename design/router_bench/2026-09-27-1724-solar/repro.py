import json, sys, time
from pathlib import Path
from kicad_mcp.autorouter import FreeroutingJarBackend, autoroute
S = Path(sys.argv[1]); PCB = Path("../solar_charger/solar_charger.kicad_pcb").resolve()
t0 = time.time()
res = autoroute(PCB, FreeroutingJarBackend(), options={"passes": 5}, out_pcb=S / "solar.routed.kicad_pcb",
                timeout_s=float(sys.argv[2]), verify=True)
br = res.get("backend_result") or {}
print(json.dumps({"ok": res.get("ok"), "stage": res.get("stage"), "secs": round(time.time()-t0,1),
                  "reason": res.get("reason") or br.get("reason"), "stats": br.get("stats"),
                  "keys": sorted(br.keys())}, default=str))
for k in ("log_tail", "stderr_tail", "stdout_tail", "log"):
    if br.get(k): print("----", k); print(str(br[k])[-4000:])
