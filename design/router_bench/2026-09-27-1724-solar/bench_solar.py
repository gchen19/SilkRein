import json, sys, time, hashlib
from pathlib import Path
sys.path.insert(0, "scripts")
import router_bench as RB
S = Path(sys.argv[1]); pre = S / "strip" / "solar_charger.kicad_pcb"; cli = RB.KiCadCli()
ctx = {"pre": pre, "circuit": None, "recipe": None, "bound": None, "route_nets": None, "stem": "solar_charger",
       "baseline": RB._drc_census(cli, pre, pre), "pre_sha": hashlib.sha256(pre.read_bytes()).hexdigest()[:16]}
print(json.dumps({"event": "baseline", **{k: ctx["baseline"][k] for k in ("unconnected", "drc_errors", "drc_kinds")}}), flush=True)
for eng, to in [(e.split(":")[0], float(e.split(":")[1])) for e in sys.argv[2:]]:
    class _A: engines, krt_dir, fr_jar = [eng], None, None
    _A.timeout = to
    routed = S / f"solar.{eng}.kicad_pcb"; t0 = time.time()
    row = {"engine": eng}
    try:
        row.update(RB.engine_table(_A())[eng](pre, routed, ctx))
        if row.get("ok") and routed.exists():
            row.update(RB.grade(routed, ctx, cli))
    except Exception as exc:
        row["error"] = f"{type(exc).__name__}: {exc}"[:300]
    row["wall_s"] = round(time.time() - t0, 1)
    print(json.dumps({k: row.get(k) for k in ("engine", "ok", "stage", "reason", "wall_s", "unconnected", "drc_errors",
                      "net_new_errors", "net_new_floor", "drc_kinds", "vias", "track_mm", "error")}, default=str), flush=True)
