"""SR-1753: route stripped solar with the pinned KRT exactly as router_bench's krt_pin does,
teeing KRT's full stdout/stderr and the command line."""
import json, subprocess, sys, time
from pathlib import Path
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend
W = Path(sys.argv[1]); tag = sys.argv[2]; extra = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
real = subprocess.run
CALLS = [0]
def tee(cmd, **kw):
    i = CALLS[0]; CALLS[0] += 1
    (W / f"{tag}.{i}.cmd.txt").write_text(" ".join(map(str, cmd)))
    r = real(cmd, **kw)
    (W / f"{tag}.{i}.stdout.txt").write_text(r.stdout or ""); (W / f"{tag}.{i}.stderr.txt").write_text(r.stderr or "")
    return r
subprocess.run = tee
krt = KiCadRoutingToolsBackend()
t0 = time.time()
res = krt.route_pcb(W / "pre.kicad_pcb", W / f"{tag}.kicad_pcb", nets=None,
                    options={"grid_step": 0.05, "max_ripup": 8, "hole_clearance_guard": False, **extra}, timeout_s=3600)
st = res.stats or {}
print(json.dumps({"ok": res.ok, "secs": round(time.time()-t0,1), "reason": res.reason,
                  "failed": len(st.get("failed_single") or []), "keys": sorted(st),
                  "sub_rule_rescued": st.get("sub_rule_rescued"), "min_clearance_used": st.get("min_clearance_used")}, default=str))
