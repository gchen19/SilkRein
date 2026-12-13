"""Generate the draw list for the spec copy (arm E layout)."""
import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parents[1]
SPEC = HERE / "jetson_agx_thor_baseboard_dcdc_blk0.spec.json"
BASE = HERE / "base" / "spec0.json"
s = json.loads(BASE.read_text())

def P(ref, rel, side, gap=12.7, rot=0, **kw):
    d = {"place": ref, "relative_to": rel, "side": side, "gap_mm": gap, "rotation": rot}
    d.update(kw); return d
def C(anchor, chain, **kw):
    d = {"anchor": anchor, "override": True, "chain": chain}; d.update(kw); return d

draw = []
def T(anchor, targets, gap=None, **kw):
    ch = [] if gap is None else [{"gap_mm": gap}]
    if len(targets) == 1:
        st = {"to": targets[0]}; st.update(kw); ch.append(st)
    else:
        ch.append({"branch": [[{"to": t}] for t in targets]})
    return C(anchor, ch)

# ---------------- buck converter U12 (root, not placed) ----------------
# VIN bulk/HF caps: a row left of U12, VCC up / GND down; 100n nearest the pin
draw.append(P("C48", "U12", "left", gap=25.4, rot=270, align="pin:U12.1=C48.2"))
draw.append(P("C42", "C48", "left", gap=15.24, rot=90))
draw.append(P("C45", "C42", "left", gap=15.24, rot=90))
draw.append(P("C267", "C45", "left", gap=15.24, rot=90))
draw.append(P("C271", "C267", "left", gap=15.24, rot=90))
# config straps, nested L's: lower pin rows land in nearer columns
draw.append(P("C55", "U12", "left", gap=12.7, rot=90, align="pin:U12.12=C55.2"))
draw.append(T("U12.12", ["C55.2"]))
draw.append(P("C52", "U12", "left", gap=27.94, rot=90, align="pin:U12.15=C52.2"))
draw.append(P("R42", "U12", "left", gap=43.18, rot=90, align="pin:U12.20=R42.2"))
draw.append(T("U12.20", ["R42.2"]))
draw.append(P("R37", "U12", "left", gap=58.42, rot=90, align="pin:U12.21=R37.2"))
draw.append(P("R36", "R37", "left", gap=5.08, rot=180, align="pin:R37.2=R36.1"))
draw.append(T("U12.21", ["R37.2", "R36.1"], gap=None))
# bootstrap cap stood between BOOT and PHASE
draw.append(P("C59", "U12", "right", gap=7.62, rot=90, align="pin:U12.24=C59.1"))
draw.append(T("U12.24", ["C59.1"]))
draw.append(T("C59.2", [], gap=None) if False else None)
# feedback divider
draw.append(P("R53", "U12", "right", gap=7.62, rot=90, align="pin:U12.17=R53.2"))
draw.append(P("R52", "R53", "right", gap=5.08, rot=0, align="pin:R53.2=R52.1"))
draw.append(T("U12.17", ["R53.2", "R52.1"]))
# power stage: L1 on the SW row, output caps hanging off its far end
draw.append(P("L1", "U12", "right", gap=40.64, rot=270, align="pin:U12.5=L1.1"))
draw.append(P("C63", "L1", "right", gap=15.24, rot=90, align="pin:L1.2=C63.2"))
draw.append(P("C66", "C63", "right", gap=15.24, rot=90))
draw.append(P("C69", "C66", "right", gap=15.24, rot=90))
draw.append(P("C72", "C69", "right", gap=15.24, rot=90))

# ---------------- three INA219 monitor blocks ----------------
blocks = [  # (INA, filter cap, shunt, IN+ sense R, IN- sense R, TVS, VS decap)
    ("U50", "C383", "R77", "R315", "R368", "D8", "C197"),
    ("U76", "C382", "R366", "R314", "R367", "D62", "C387"),
    ("U60", "C384", "R258", "R316", "R369", "D9", "C217"),
]
prev = None
for (u, cf, rsh, rp, rn, d, cd) in blocks:
    if prev is None:
        draw.append(P(u, "U12", "below", gap=40.64))
    else:
        draw.append(P(u, prev, "right", gap=63.5))
    prev = u
    draw.append(P(cf, u, "above", gap=5.08, rot=180))
    draw.append(P(rp, cf, "left", gap=7.62, rot=180, align=f"pin:{cf}.2={rp}.1"))
    draw.append(T(f"{rp}.1", [f"{cf}.2", f"{u}.1"], gap=2.54))
    draw.append(C(f"{u}.2", [{"gap_mm": 2.54}, {"branch": [
        [{"series": rn}, {"label": True}],
        [{"to": f"{cf}.1"}]]}]))
    draw.append(P(cd, u, "right", gap=7.62, rot=90, align=f"pin:{u}.4={cd}.2"))
    draw.append(P(rsh, cf, "above", gap=12.7, rot=(270 if u == "U50" else 0)))
    draw.append(P(d, rsh, "right", gap=15.24, rot=270))
draw = [e for e in draw if e is not None]
s["draw"] = draw
for p in s["parts"]:
    if p["ref"].startswith("C"):
        p["role"] = "filter"
SPEC.write_text(json.dumps(s, indent=1))
refs = set()
for e in draw:
    if "place" in e: refs.add(e["place"])
    def walk(ch):
        for st in ch:
            for k in ("series", "shunt_down", "shunt_up"):
                if k in st: refs.add(st[k])
            if "branch" in st:
                for b in st["branch"]: walk(b)
    if "chain" in e: walk(e["chain"])
allrefs = {p["ref"] for p in s["parts"]}
print("unposed:", sorted(allrefs - refs), "entries", len(draw))
