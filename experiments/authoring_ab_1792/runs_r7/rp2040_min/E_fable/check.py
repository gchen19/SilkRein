"""ERC + DRC(--schematic-parity --refill-zones) + renders for the current project; prints counts.
usage: check.py <tag> [pcb_path]   (pcb defaults to rp2040_min.kicad_pcb)"""
import json, subprocess, sys, collections
from pathlib import Path
from kicad_mcp.tools import authoring

tag = sys.argv[1]
pcb = sys.argv[2] if len(sys.argv) > 2 else "rp2040_min.kicad_pcb"
Path("renders").mkdir(exist_ok=True)
subprocess.run(["kicad-cli", "sch", "erc", "--format", "json", "--severity-all", "--exit-code-violations",
                "-o", "erc.json", "rp2040_min.kicad_sch"], capture_output=True, text=True)
subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all", "--schematic-parity",
                "--refill-zones", "--exit-code-violations", "-o", "drc.json", pcb], capture_output=True, text=True)
erc = json.load(open("erc.json")); drc = json.load(open("drc.json"))
ev = [v for s in erc.get("sheets", []) for v in s.get("violations", [])]
ec = collections.Counter((v["severity"], v["type"]) for v in ev)
print("ERC:", sum(1 for v in ev if v["severity"] == "error"), "errors,", sum(1 for v in ev if v["severity"] == "warning"), "warnings")
for k, n in sorted(ec.items()): print("   ", k, n)
dv = drc.get("violations", []); un = drc.get("unconnected_items", []); par = drc.get("schematic_parity", [])
dc = collections.Counter((v["severity"], v["type"]) for v in dv)
print("DRC:", sum(1 for v in dv if v["severity"] == "error"), "errors,", sum(1 for v in dv if v["severity"] == "warning"), "warnings;",
      "unconnected:", len(un), "parity:", len(par))
for k, n in sorted(dc.items()): print("   ", k, n)
for v in par[:8]: print("   parity:", v["type"], v["description"][:140])
r = authoring.render_schematic("rp2040_min.kicad_sch", f"renders/sch_{tag}.png", dpi=300, crop=True)
print("sch render", r["width_px"], r["height_px"])
r = authoring.render_pcb(pcb, f"renders/pcb_{tag}.png", dpi=400, crop=True, per_layer=True, pour_alpha=0.35)
print("pcb render", r.get("ok"), list((r.get("layers") or {}).keys()))
