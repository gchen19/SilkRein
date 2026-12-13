import json, sys, hashlib
from pathlib import Path
sys.path.insert(0, "scripts")
import router_bench as RB
W = Path(sys.argv[1]); pre = W / "pre.kicad_pcb"; routed = W / "base.kicad_pcb"; cli = RB.KiCadCli()
ctx = {"pre": pre, "circuit": None, "recipe": None, "bound": None, "route_nets": None, "baseline": RB._drc_census(cli, pre, pre)}
row = RB.grade(routed, ctx, cli)
print(json.dumps({k: row.get(k) for k in ("unconnected", "drc_errors", "net_new_errors", "net_new_floor", "drc_kinds", "vias", "track_mm")}))
