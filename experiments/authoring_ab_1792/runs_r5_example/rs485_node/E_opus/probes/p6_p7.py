"""P6 (SR-1966): the shipped spec with its 16 `place` entries listed in REVERSE order (followers before their
references) — is the emitted sheet byte-identical to the shipped one?
P7 (SR-1976): a `place` whose reference is posed by a RECOGNIZER, not by an entry: drop C7's own `place` (the decoupler
recognizer then poses C7 by U2) and place R10 `above` C7. Does R10 ship above C7, and does the record say so?"""
import json, os, re, filecmp, sys
from kicad_mcp.tools import authoring
KW = dict(preserve_edits=False, auto_split=False, sch_gd_levers={"label_outward_justify": True})
def pos_of(path):
    t = open(path).read()
    return {m.group(3): (float(m.group(1)), float(m.group(2))) for m in re.finditer(
        r'\(symbol\s*\(lib_id "[^"]+"\)\s*\(at ([-\d.]+) ([-\d.]+) \d+\).*?\(property "Reference" "([^"]+)"', t, re.S)}
which = sys.argv[1]
spec = json.load(open("rs485_node.spec.json"))
if which == "p6":
    places = [e for e in spec["draw"] if "place" in e][::-1]; chains = [e for e in spec["draw"] if "place" not in e]
    spec["draw"] = places + chains
    out = "probes/p6_reversed_places"; os.makedirs(out, exist_ok=True)
    r = authoring.build_project(spec, out, "rs485_node", **KW)
    print("P6 ok", r["ok"], r["draw"]["counts"], "| sheet byte-identical to shipped:",
          filecmp.cmp(f"{out}/rs485_node.kicad_sch", "rs485_node.kicad_sch", shallow=False))
    a, b = pos_of(f"{out}/rs485_node.kicad_sch"), pos_of("rs485_node.kicad_sch")
    print("   parts at a different position:", {k: (a[k], b[k]) for k in b if a.get(k) != b[k]})
else:
    spec["draw"] = [e for e in spec["draw"] if e.get("place") != "C7"]
    for e in spec["draw"]:
        if e.get("place") == "R10": e.update(relative_to="C7", side="above", gap_mm=7.62)
    out = "probes/p7_recognizer_leader"; os.makedirs(out, exist_ok=True); json.dump(spec, open(f"{out}/spec.json", "w"), indent=1)
    r = authoring.build_project(spec, out, "rs485_node", **KW)
    d = r["draw"]; print("P7 ok", r["ok"], d["counts"], "drift", d.get("drift"), "anomalies", d.get("anomalies"))
    for e in d["entries"]:
        if e["ref"] in ("R10",) or e["decision"] != "posed": print("  ", {k: e[k] for k in e if k not in ("placed", "adopted", "claimed")})
    print("   warnings:", [w[:300] for w in r["warnings"] if w.startswith("draw") or "follow" in w or "held" in w])
    p = pos_of(f"{out}/rs485_node.kicad_sch")
    print("   R10", p["R10"], "C7", p["C7"], "U2", p["U2"], "D6", p["D6"], "| R10-C7 delta", (round(p["R10"][0]-p["C7"][0], 2), round(p["R10"][1]-p["C7"][1], 2)))
    print("   netlist", {k: v for k, v in r["netlist_partition"].items() if k in ("ok", "merged", "split", "renamed")})
    authoring.render_schematic(f"{out}/rs485_node.kicad_sch", f"{out}/sch.png", dpi=110)
json.dump(r, open(f"{out}/result.json", "w"), indent=1, default=str)
