"""Offline legibility check for my board layout: courtyard / silk-ref / fab-value box overlaps.
Geometry model verified against the emitted PCB (pads.py): world = at + Rccw(rot) * local, text stays horizontal."""
import json, math, sys
SPEC = json.load(open("afe4ch.spec.json"))
FP = {}
for p in SPEC["parts"]: FP[p["ref"]] = (p["footprint"].split(":")[1], p["value"])
# courtyard (x0,x1,y0,y1), ref offset y, value offset (x,y)
G = {"R_0603_1608Metric": ((-1.48, 1.48, -0.73, 0.73), -1.43, (0, 1.43)),
     "C_0603_1608Metric": ((-1.48, 1.48, -0.73, 0.73), -1.43, (0, 1.43)),
     "LED_0603_1608Metric": ((-1.48, 1.48, -0.73, 0.73), -1.43, (0, 1.43)),
     "C_0805_2012Metric": ((-1.7, 1.7, -0.98, 0.98), -1.68, (0, 1.68)),
     "SOT-23": ((-1.93, 1.93, -1.7, 1.7), -2.4, (0, 2.4)),
     "SOIC-14_3.9x8.7mm_P1.27mm": ((-3.7, 3.7, -4.58, 4.58), -5.28, (0, 5.28)),
     "TSSOP-10_3x3mm_P0.5mm": ((-3.13, 3.13, -1.75, 1.75), -2.45, (0, 2.45)),
     "SOT-223-3_TabPin2": ((-4.4, 4.4, -3.6, 3.6), -4.5, (0, 4.5)),
     "PinHeader_1x05_P2.54mm_Vertical": ((-1.77, 1.77, -1.77, 11.93), -2.38, (0, 12.54))}
def rot(x, y, r):
    t = math.radians(r); return (x*math.cos(t) + y*math.sin(t), -x*math.sin(t) + y*math.cos(t))
def boxes(P):
    out = []
    for ref, (x, y, r) in P.items():
        fp, val = FP[ref]; cy, ry, (vx, vy) = G[fp]
        pts = [rot(a, b, r) for a in cy[:2] for b in cy[2:]]
        out.append((ref, "body", x+min(p[0] for p in pts), x+max(p[0] for p in pts), y+min(p[1] for p in pts), y+max(p[1] for p in pts)))
        for kind, txt, (ox, oy) in (("ref", ref, (0, ry)), ("val", val, (vx, vy))):
            cx, cyy = rot(ox, oy, r); hw = 0.43*len(txt) + 0.05
            out.append((ref, kind, x+cx-hw, x+cx+hw, y+cyy-0.5, y+cyy+0.5))
    return out
def check(P, W, H, verbose=True):
    B = boxes(P); res = {"silk": [], "fab": [], "court": [], "edge": []}
    for i, a in enumerate(B):
        if a[1] != "val" and (a[2] < 0.3 or a[3] > W-0.3 or a[4] < 0.3 or a[5] > H-0.3): res["edge"].append((a[0], a[1]))
        for b in B[i+1:]:
            if a[0] == b[0] and "body" in (a[1], b[1]) and (a[1], b[1]) != ("body", "body"):
                own = True
            else: own = False
            ov = min(a[3], b[3]) - max(a[2], b[2]); ovy = min(a[5], b[5]) - max(a[4], b[4])
            if ov <= 0.1 or ovy <= 0.1: continue
            kinds = {a[1], b[1]}
            if kinds == {"body"}: res["court"].append((a[0], b[0]))
            elif "val" in kinds: res["fab"].append((a[0]+"."+a[1], b[0]+"."+b[1], own))
            else: res["silk"].append((a[0]+"."+a[1], b[0]+"."+b[1], own))
    if verbose:
        print("courtyard overlaps:", res["court"]); print("off-board:", res["edge"])
        print("silk (ref) overlaps  other:", [x[:2] for x in res["silk"] if not x[2]], " own:", len([x for x in res["silk"] if x[2]]))
        print("fab (value) overlaps other:", len([x for x in res["fab"] if not x[2]]), [x[:2] for x in res["fab"] if not x[2]][:40], " own:", len([x for x in res["fab"] if x[2]]))
    return res
if __name__ == "__main__":
    ns = {}; sys.argv, a1 = sys.argv[:1], sys.argv[1]; exec(open(a1).read().split("OX, OY")[0], ns)
    P = {r: (x, y + ns["DY"], rr) for r, (x, y, rr) in ns["P"].items()}
    W, H = ns.get("BOARD", (59.0, 28.0)); check(P, W, H)
