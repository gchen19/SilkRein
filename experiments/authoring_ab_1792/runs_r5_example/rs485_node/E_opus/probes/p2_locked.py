"""Probe P2 (SR-1968 / SR-1994 / SR-1995) + P3 (SR-1969). Board-only builds (schematic=False).
 a) the shipped constraints: is the board-only .kicad_pcb byte-identical to the full build's unrouted board?
 b) C7 moved onto U2 (true locked collision) and J3 moved to x=69.6 (pads over the 70 mm edge): what do `legal`,
    locked_overlaps / locked_collisions / locked_off_board and the warnings say?"""
import json, os, shutil, filecmp
from kicad_mcp.tools import authoring
spec = json.load(open("rs485_node.spec.json"))
def build(out, mutate=None):
    os.makedirs(out, exist_ok=True)
    c = json.load(open("rs485_node.constraints.json"))
    if mutate: mutate({f["ref"]: f for f in c["fixed"]})
    json.dump(c, open(f"{out}/rs485_node.constraints.json", "w"), indent=1)
    r = authoring.build_project(spec, out, "rs485_node", preserve_edits=False, auto_split=False, schematic=False,
                                place_board=True, generate_pours=True, pour_thermal=False)
    json.dump(r, open(f"{out}/result.json", "w"), indent=1, default=str)
    return r
r = build("probes/p3_board_only")
print("P3 board-only ok", r["ok"], "schematic_sync", r.get("schematic_sync"),
      "| byte-identical to full build's unrouted pcb:", filecmp.cmp("probes/p3_board_only/rs485_node.kicad_pcb", "rs485_node_unrouted.kicad_pcb", shallow=False))
print("   warnings:", [w[:160] for w in r["warnings"]])
def bad(f):
    f["C7"].update(x_mm=21.0, y_mm=20.0); f["J3"].update(x_mm=69.6)
r = build("probes/p2_collide", bad); p = r["placement"]
print("P2 ok", r["ok"], "legal", p["legal"], "lex", p["board_score"]["lex_tuple"])
for k in ("locked_overlaps", "locked_collisions", "locked_off_board", "locked_off_board_parts", "movable_overlaps"):
    print("  ", k, json.dumps(p.get(k), default=str)[:400])
print("   outline_fit", {k: r["outline_fit"][k] for k in ("ok", "severity", "pads_off_board", "pads_over_edge", "refs_pads_over_edge", "refs_courtyard_over_edge")}, "outline_ok", r["outline_ok"])
for v in p["board_score"]["violations"]["constraint_violations"] + p["board_score"]["violations"]["off_board_parts"]:
    print("   ", v.get("kind"), v.get("refs"), v.get("detail"), v.get("kicad"))
print("   warnings:", [w[:300] for w in r["warnings"] if "lock" in w.lower() or "edge" in w.lower() or "overlap" in w.lower() or "legal" in w.lower()])
