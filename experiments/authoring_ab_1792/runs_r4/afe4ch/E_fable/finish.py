"""Post-route: DRC (parity + refill), renders, numbers into notes.md + run_meta.json."""
import json, subprocess, collections, os, time
from kicad_mcp.tools import authoring

here = os.path.dirname(os.path.abspath(__file__)); os.chdir(here)
route = json.load(open("afe4ch.kicad_pcb.route.json")) if os.path.exists("afe4ch.kicad_pcb.route.json") else {}
subprocess.run(["kicad-cli", "pcb", "drc", "--schematic-parity", "--refill-zones", "--severity-all",
                "--format", "json", "-o", "drc.json", "afe4ch.kicad_pcb"], check=False,
               capture_output=True, text=True)
d = json.load(open("drc.json"))
viol = d.get("violations", [])
cnt = collections.Counter((v["type"], v["severity"]) for v in viol)
errors = [v for v in viol if v["severity"] == "error"]
e = json.load(open("erc.json"))
eitems = [v for s in e.get("sheets", []) for v in s.get("violations", [])]
ecnt = collections.Counter((v["type"], v["severity"]) for v in eitems)
r = authoring.render_pcb("afe4ch.kicad_pcb", "pcb.png", dpi=300, crop=True, per_layer=True)
res = json.load(open("result.json"))
lines = []
lines.append(f"- ERC (`kicad-cli sch erc --severity-all`): **{len(eitems)} violations** "
             f"({dict(ecnt) or 'none'}).")
lines.append(f"- DRC (`kicad-cli pcb drc --schematic-parity --refill-zones --severity-all`): "
             f"**{len(errors)} errors**, {len(viol) - len(errors)} warnings — by type: "
             f"{ {f'{t}/{s}': n for (t, s), n in cnt.items()} }.")
lines.append(f"- Unconnected items: **{len(d.get('unconnected_items', []))}**; "
             f"schematic parity items: **{len(d.get('schematic_parity', []))}**.")
lines.append(f"- Autoroute (`route_serial.py … best`): ok={route.get('ok')} engine={route.get('engine_chosen')} "
             f"drc_clean={route.get('drc_clean')} unconnected_after={route.get('unconnected_after')} "
             f"wall={route.get('_wall_s')} s (waited for the FR lock/queue: {route.get('_waited_for_foreign_fr_s')} s).")
lines.append(f"- Schematic lethal report from `build_project`: wire_on_pin {len(res['lethal_wire_on_pin'])}, "
             f"visual_short {res['lethal_visual_short']['total']}, wire_on_body {res['lethal_wire_on_body']['total']}; "
             f"netlist_partition ok={res['netlist_partition']['ok']} (merged {res['netlist_partition']['merged']}, "
             f"split {res['netlist_partition']['split']}).")
dr = res.get("draw", {}); c = dr.get("counts", {})
lines.append(f"- `draw`: {c.get('entries')} entries, {c.get('posed')} posed, {c.get('declined')} declined, "
             f"{c.get('drifted')} drifted, {c.get('anomalies')} anomalies; board placer: "
             f"{len(res['placement'].get('locked_anchors') or [])}/42 locked anchors, score "
             f"{res['placement']['board_score']['lex_tuple']} (constraint/courtyard/off-board/keepout), "
             f"HPWL {res['placement']['board_score']['summary']['hpwl']} mm.")
lines.append(f"- Renders: `sch.png`, `sch_hi.png`, `pcb.png` + {sorted(os.path.basename(p) for p in (r.get('layers') or {}).values())}.")
txt = "\n".join(lines)
s = open("notes.md").read().replace("RESULTS_PLACEHOLDER", txt)
open("notes.md", "w").write(s)
print(txt)
m = json.load(open("run_meta.json")); m["end_time"] = subprocess.run(["date", "-Iseconds"], capture_output=True, text=True).stdout.strip()
json.dump(m, open("run_meta.json", "w"), indent=1)
