"""Probe P1 (SR-1858 / SR-1976 / SR-1965): `place` entries whose leader is posed by a CHAIN, and a chain anchored on such a
follower. Variant of the shipped spec: J2 below C12 (C12 is posed by the SW1.1 chain) and R10 below D3 (posed by the
J1.4 chain); the R10.2 chain (series D6) then hangs off a part that followed. Schematic only."""
import json, sys, os, re
from kicad_mcp.tools import authoring
spec = json.load(open("rs485_node.spec.json"))
for e in spec["draw"]:
    if e.get("place") == "J2": e.update(relative_to="C12", side="below", gap_mm=7.62)
    if e.get("place") == "R10": e.update(relative_to="D3", side="below", gap_mm=7.62)
out = "probes/p1"; os.makedirs(out, exist_ok=True)
json.dump(spec, open(f"{out}/spec.json", "w"), indent=1)
r = authoring.build_project(spec, out, "rs485_node", preserve_edits=False, auto_split=False,
                            sch_gd_levers={"label_outward_justify": True})
json.dump(r, open(f"{out}/result.json", "w"), indent=1, default=str)
d = r["draw"]; print("ok", r["ok"], d["counts"], "drift", d.get("drift"), "anomalies", d.get("anomalies"))
for e in d["entries"]:
    if e["ref"] in ("J2", "R10", "SW1", "J1") or "follow" in str(e["rationale"]) or e["decision"] != "posed":
        print(" ", {k: e[k] for k in e if k not in ("placed", "adopted", "claimed")})
print([w for w in r["warnings"] if "draw" in w or "follow" in w])
print("netlist_partition", {k: v for k, v in r["netlist_partition"].items() if k != "items"})
t = open(f"{out}/rs485_node.kicad_sch").read()
pos = {m.group(3): (float(m.group(1)), float(m.group(2))) for m in re.finditer(
    r'\(symbol\s*\(lib_id "[^"]+"\)\s*\(at ([-\d.]+) ([-\d.]+) \d+\).*?\(property "Reference" "([^"]+)"', t, re.S)}
for a, b in (("J2", "C12"), ("R10", "D3"), ("D6", "R10")):
    print(a, pos[a], b, pos[b], "delta", (round(pos[a][0] - pos[b][0], 2), round(pos[a][1] - pos[b][1], 2)))
print(authoring.render_schematic(f"{out}/rs485_node.kicad_sch", f"{out}/sch.png", dpi=110)["pages"])
