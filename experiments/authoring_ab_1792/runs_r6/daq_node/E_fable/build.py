"""Arm E — one build iteration: build_project (sch + board, locked floorplan,
pours) -> result json -> ERC -> DRC -> renders. Routing is a separate step."""
import json, os, subprocess, sys, time
from kicad_mcp.tools import authoring

HERE = os.path.dirname(os.path.abspath(__file__))
TAG = sys.argv[1] if len(sys.argv) > 1 else "iter"
spec = json.load(open(os.path.join(HERE, "daq_node.spec.json")))

t0 = time.time()
r = authoring.build_project(
    spec, HERE, "daq_node",
    preserve_edits=False,
    auto_split=False,
    place_board=True,
    generate_pours=True,
    pour_thermal=False,          # 0603 GND lands cannot take thermal spokes
    pour_power_planes=True,
    strict_wire_on_pin=False,    # report, don't refuse: I want the sheet to read
)
r["_build_wall_s"] = round(time.time() - t0, 1)
json.dump(r, open(os.path.join(HERE, f"build_result_{TAG}.json"), "w"), indent=1, default=str)

print("ok", r.get("ok"), "reason", r.get("reason"), "wall", r["_build_wall_s"], "s",
      "pipeline_runs", r.get("pipeline_runs"))
for w in r.get("warnings", []):
    print("W:", w[:300])
d = r.get("draw") or {}
ents = d.get("entries") or []
dec = [e for e in ents if e.get("decision") != "posed"]
print(f"draw entries: {len(ents)}, declined/other: {len(dec)}, drift: {d.get('drift')}")
for e in dec:
    print("  DECL", e.get("index"), e.get("decision"), (e.get("rationale") or "")[:400])
for e in ents:
    if e.get("undrawn") or e.get("partial") or e.get("labelled"):
        print("  NOTE", e.get("index"), "undrawn", e.get("undrawn"), "partial", e.get("partial"),
              "labelled", e.get("labelled"))
print("lethal_wire_on_pin", len(r.get("lethal_wire_on_pin") or []),
      "visual_short", (r.get("lethal_visual_short") or {}).get("total"),
      "wire_on_body", (r.get("lethal_wire_on_body") or {}).get("total"))
print("placement.legal", (r.get("placement") or {}).get("legal"),
      "outline_ok", r.get("outline_ok"), "movable_overlaps", (r.get("placement") or {}).get("movable_overlaps"))
print("netlist_partition", {k: v for k, v in (r.get("netlist_partition") or {}).items() if k in ("checked", "ok", "merged", "split", "renamed")})

# ERC / DRC
sch = os.path.join(HERE, "daq_node.kicad_sch"); pcb = os.path.join(HERE, "daq_node.kicad_pcb")
subprocess.run(["kicad-cli", "sch", "erc", "--format", "json", "--severity-all", "--exit-code-violations",
                "-o", os.path.join(HERE, "erc.json"), sch], capture_output=True)
erc = json.load(open(os.path.join(HERE, "erc.json")))
viol = [v for s in erc.get("sheets", []) for v in s.get("violations", [])]
from collections import Counter
print("ERC:", Counter((v["severity"], v["type"]) for v in viol))
subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all", "--schematic-parity",
                "--refill-zones", "--exit-code-violations", "-o", os.path.join(HERE, "drc.json"), pcb],
               capture_output=True)
drc = json.load(open(os.path.join(HERE, "drc.json")))
print("DRC:", Counter((v["severity"], v["type"]) for v in drc.get("violations", [])),
      "unconnected", len(drc.get("unconnected_items", [])), "parity", len(drc.get("schematic_parity", [])))

# renders
rs = authoring.render_schematic(sch, os.path.join(HERE, f"sch_{TAG}.png"), dpi=110, crop=True)
print("sch render", rs.get("ok"), rs.get("pages"), rs.get("width_px"), rs.get("height_px"))
rp = authoring.render_pcb(pcb, os.path.join(HERE, f"pcb_{TAG}.png"), dpi=200, crop=True, pour_alpha=0.3)
print("pcb render", rp.get("ok"), rp.get("png_path"))
