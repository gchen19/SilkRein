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
# ---------------- buck converter U12 ----------------
# VIN input bus: 100n nearest the pin, then the four 22u bulk caps, VCC label at the far end
draw.append(C("U12.1", [{"gap_mm": 25.4}, {"shunt_down": "C48"},
                        {"gap_mm": 15.24}, {"shunt_down": "C42"},
                        {"gap_mm": 15.24}, {"shunt_down": "C45"},
                        {"gap_mm": 15.24}, {"shunt_down": "C267"},
                        {"gap_mm": 15.24}, {"shunt_down": "C271"},
                        {"gap_mm": 5.08}, {"label": True}]))
# MODE1 divider: R37 to GND, R36 up to VDD (labelled)
draw.append(C("U12.21", [{"gap_mm": 38.1}, {"shunt_down": "R37"},
                         {"series": "R36", "gap_mm": 5.08}, {"label": True}]))
# MODE2 strap to GND
draw.append(C("U12.20", [{"gap_mm": 25.4}, {"shunt_down": "R42"}]))
# VDD decoupling + label (R36 lands on it by name)
draw.append(C("U12.15", [{"gap_mm": 12.7}, {"shunt_down": "C52"}, {"gap_mm": 2.54}, {"label": True}]))
# VDRV decoupling
draw.append(C("U12.12", [{"gap_mm": 5.08}, {"shunt_down": "C55"}]))
# bootstrap cap BOOT->PHASE
draw.append(C("U12.23", [{"gap_mm": 5.08}, {"series": "C59"}, {"label": True}]))
# feedback divider: R53 to GND, R52 up to 5V_OUT (by name)
draw.append(C("U12.17", [{"gap_mm": 7.62}, {"shunt_down": "R53"},
                         {"series": "R52", "gap_mm": 5.08}, {"label": True}]))
# power stage: SW -> L1 -> output caps -> 5V_OUT
draw.append(C("U12.5", [{"gap_mm": 45.72}, {"series": "L1"},
                        {"gap_mm": 7.62}, {"shunt_down": "C63"},
                        {"gap_mm": 12.7}, {"shunt_down": "C66"},
                        {"gap_mm": 12.7}, {"shunt_down": "C69"},
                        {"gap_mm": 12.7}, {"shunt_down": "C72"},
                        {"gap_mm": 7.62}, {"label": True}]))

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
    draw.append(P(rsh, cf, "above", gap=12.7, rot=0))
    # IN+ : filter cap left pin -> straight down into IN+, sense R out to the source net
    draw.append(C(f"{cf}.2", [{"gap_mm": 5.08}, {"branch": [
        [{"series": rp}, {"label": True}],
        [{"to": f"{u}.1"}]]}]))
    # IN- : from the pin, up into the filter cap's right pin, sense R out to the rail
    draw.append(C(f"{u}.2", [{"gap_mm": 2.54}, {"branch": [
        [{"series": rn}, {"label": True}],
        [{"to": f"{cf}.1"}]]}]))
    # VS decoupling
    draw.append(C(f"{u}.4", [{"gap_mm": 7.62}, {"shunt_down": cd}]))
    # shunt path: source label -> Rsh -> rail (TVS down) -> label
    draw.append(C(f"{rsh}.1", [{"gap_mm": 5.08}, {"label": True}]))
    draw.append(C(f"{rsh}.2", [{"gap_mm": 12.7}, {"shunt_down": d}, {"gap_mm": 5.08}, {"label": True}]))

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
