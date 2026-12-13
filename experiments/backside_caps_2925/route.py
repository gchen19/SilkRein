"""SR-2925 route arm: autoroute (MCP tool) on a backside_decouplers board, graded by bench.py's
own refill + DRC in place, plus the per-cap census. One row per call, appended to rows.jsonl."""
import json
import os
import shutil
import sys
import time
from pathlib import Path

# SR-2971: Freerouting's pass-cap memo is box-wide history keyed on the DSN — a board
# routed before runs capped and leaves its finish more time. Comparisons pin it off.
os.environ["SILKROUTE_FR_PASS_CAPS"] = "off"

sys.path.insert(0, str(Path(__file__).parent))
from capcensus import census  # noqa: E402  (puts bga_baseline_2549 on sys.path for bench)
from bench import FIXTURES, _child_cpu, _copy_board, grade_and_census
from kicad_mcp.autorouter.freerouting import freerouting_busy
from kicad_mcp.tools import routing

PROF = {"bga100_stm32f103": "jlcpcb_4layer", "bga216_stm32f429_sdram": "jlcpcb_6layer",
        "ufbga81_stm32u073_hdi": "jlcpcb_hdi_6layer"}
work, fx, arm, timeout = Path(sys.argv[1]), sys.argv[2], sys.argv[3], float(sys.argv[4])
engine, _, fan = arm.partition("+")
pre = work / fx / "build" / f"{fx}.kicad_pcb"
adir = work / fx / arm
shutil.rmtree(adir, ignore_errors=True); adir.mkdir(parents=True)
src = adir / pre.name; _copy_board(pre, src, pre)
routed = adir / "routed.kicad_pcb"
if engine != "krt" and freerouting_busy():
    print("REFUSED: Freerouting busy", freerouting_busy()); sys.exit(3)
kw = {}
if fan:
    kw = {"fanout": "bga", "fanout_options": {"allow_via_in_pad": fan == "fan_vip",
                                              "fab_profile": PROF[fx],
                                              # SR-2949: the 180 s default times b out on a loaded box
                                              "timeout_s": float(os.environ.get("FAN_TIMEOUT", 180))}}
row = dict(fixture=fx, arm=arm, timeout_s=timeout, started=time.strftime("%Y-%m-%dT%H:%M:%S"),
           load1=os.getloadavg()[0], fr_jar=os.environ.get("FREEROUTING_JAR"),
           tree=__import__("kicad_mcp").__path__[0])  # SR-2949: which checkout routed it
t = time.time(); cpu0 = _child_cpu()
try:
    res = routing.autoroute(str(src), out_pcb=str(routed), timeout_s=timeout, engine=engine, **kw)
except Exception as exc:
    res = {"ok": False, "stage": "exception", "reason": f"{type(exc).__name__}: {exc}"}
row["wall_s"] = round(time.time() - t, 1); row["cpu_s"] = round(_child_cpu() - cpu0, 1)
(adir / "result.json").write_text(json.dumps(res, indent=1, default=str))
row["router"] = {k: res.get(k) for k in ("ok", "stage", "reason", "engine_chosen", "unconnected_after",
                 "drc_errors_by_type", "timed_out", "partial") if k in res}
if isinstance(res.get("engines"), (list, dict)):
    row["engines"] = json.dumps(res["engines"], default=str)[:2500]
fo = res.get("fanout") or {}
if fo.get("parts"):
    row["fanout"] = {"copper": fo.get("copper"), "copper_stamped": fo.get("copper_stamped"),
                     "copper_survived": fo.get("copper_survived"),
                     "drc_errors_added_by_type": fo.get("drc_errors_added_by_type"),
                     "caps": [{k: v for k, v in (p.get("backside_caps") or {}).items()
                               if k in ("pads", "connected", "by_how")} for p in fo["parts"]]}
out = Path(res.get("pcb_out") or routed)
if out.exists():
    g = grade_and_census(out, pre, adir, fx)
    row.update({k: g[k] for k in ("unconnected", "drc_errors", "drc_errors_by_type", "vias", "track_mm")})
    row["balls"] = {k: g["balls"].get(k) for k in ("outer_two_rings", "interior", "open_pads")}
    placed = json.loads((work / fx / "build_result.json").read_text())["placement"]["decouplers_under"]["placed_refs"]
    c = census(Path(g["graded"]), placed, FIXTURES[fx]["pitch"])
    (adir / "capcensus.json").write_text(json.dumps(c, indent=1))
    row["caps"] = {k: v for k, v in c.items() if k != "rows"}
    if not row["vias"] and not row["track_mm"]:
        row["no_board"] = True
else:
    row["no_board"] = True
with (work / "rows.jsonl").open("a") as fh:
    fh.write(json.dumps(row, default=str) + "\n")
print(json.dumps(row, indent=1, default=str))
