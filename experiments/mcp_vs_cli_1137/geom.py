"""Geometry of an unrouted board, read with KiCad's own pcbnew. Imports nothing from SilkRein.
usage: <KiCad python> geom.py BOARD.kicad_pcb NETLIST.xml   -> one JSON object on stdout"""
import json
import math
import re
import sys
import xml.etree.ElementTree as ET

import pcbnew

b = pcbnew.LoadBoard(sys.argv[1])
MM = 1e6
ptype, func = {}, {}
for n in ET.parse(sys.argv[2]).getroot().iter("net"):
    for x in n.iter("node"):
        ptype[x.get("ref"), x.get("pin")] = x.get("pintype", "")
        func[x.get("ref"), x.get("pin")] = x.get("pinfunction", "")
bb = b.GetBoardEdgesBoundingBox()
edge = [bb.GetLeft() / MM, bb.GetTop() / MM, bb.GetRight() / MM, bb.GetBottom() / MM]
parts, nets = {}, {}
for f in b.GetFootprints():
    ref = f.GetReference()
    pads = [(p.GetNumber(), p.GetNetname(), p.GetPosition().x / MM, p.GetPosition().y / MM) for p in f.Pads()]
    c = f.GetCourtyard(f.GetLayer()).BBox()
    box = [c.GetLeft() / MM, c.GetTop() / MM, c.GetRight() / MM, c.GetBottom() / MM]
    if box[2] - box[0] <= 0:
        g = f.GetBoundingBox(False)
        box = [g.GetLeft() / MM, g.GetTop() / MM, g.GetRight() / MM, g.GetBottom() / MM]
    parts[ref] = {"at": [f.GetPosition().x / MM, f.GetPosition().y / MM], "rot": f.GetOrientationDegrees() % 360,
                      "box": box, "pads": pads, "fp": str(f.GetFPIDAsString()), "back": f.IsFlipped(), "value": f.GetValue()}
    for num, net, x, y in pads:
        if net:
            nets.setdefault(net, []).append((ref, num, x, y))
GND = re.compile(r"(^|/)(A|D|P)?GND|(^|/)VSS", re.IGNORECASE)
dist = lambda p, q: math.hypot(p[-2] - q[-2], p[-1] - q[-1])
is_cap = lambda r: re.match(r"C\d", r)
hpwl = {n: max(p[2] for p in v) - min(p[2] for p in v) + max(p[3] for p in v) - min(p[3] for p in v)
        for n, v in nets.items() if len({p[0] for p in v}) > 1 and not GND.search(n)}
caps = {r for r, p in parts.items() if is_cap(r) and any(GND.search(x[1]) for x in p["pads"])}
decap = []
for r, p in parts.items():
    if not re.match(r"(U|IC)\d", r):
        continue
    for num, net, x, y in p["pads"]:
        if net and ptype.get((r, num), "").startswith("power_in") and not GND.search(net):
            c = [(dist((x, y), q), q[0]) for q in nets[net] if q[0] in caps]
            decap.append({"pin": f"{r}.{num}", "func": func.get((r, num)), "net": net, "cap": min(c)[1] if c else None,
                              "mm": round(min(c)[0], 2) if c else None})
def side(box):
    g = {"left": box[0] - edge[0], "top": box[1] - edge[1], "right": edge[2] - box[2], "bottom": edge[3] - box[3]}
    s = min(g, key=g.get)
    return s, round(g[s], 2)
conn = {r: dict(zip(("side", "gap_mm"), side(p["box"])), fp=p["fp"].split(":")[-1], rot=p["rot"]) for r, p in parts.items() if re.match(r"(J|P|CN|TB|X)\d", r)}
xtal = []
for r, p in parts.items():
    if re.match(r"(Y|X)\d", r) and "rystal" in p["fp"]:
        for num, net, x, y in p["pads"]:
            t = [dist((x, y), q) for q in nets.get(net, []) if re.match(r"U\d", q[0])]
            if net and not GND.search(net) and t:
                xtal.append({"pad": f"{r}.{num}", "mm": round(min(t), 2)})
RAIL = {n for n, v in nets.items() if GND.search(n) or len({p[0] for p in v}) >= 6 or re.search(r"(^|/)(\+?\d+V\d*|VBUS|VCC|VDD|VIN|VBAT|VM)$", n, re.IGNORECASE)}
sat = []
for r, p in parts.items():
    if len({x[0] for x in p["pads"]}) != 2 or r[0] not in "RCLD":
        continue
    d = [(min(dist((x, y), q) for q in nets[net] if q[0] != r), net) for num, net, x, y in p["pads"]
         if net and net not in RAIL and any(q[0] != r for q in nets[net])]
    if d:
        sat.append({"ref": r, "mm": round(max(d)[0], 2), "net": max(d)[1]})
out = [r for r, p in parts.items() if any(not (edge[0] <= x <= edge[2] and edge[1] <= y <= edge[3]) for _, _, x, y in p["pads"])]
area = sum((p["box"][2] - p["box"][0]) * (p["box"][3] - p["box"][1]) for p in parts.values())
rats = []
for n, v in nets.items():  # minimum spanning tree over the pads of every net but ground
    if GND.search(n):
        continue
    done, todo = v[:1], v[1:]
    while todo:
        d, a, c = min(((dist(p, q), p, q) for p in done for q in todo), key=lambda z: z[0])
        rats.append([a[2], a[3], c[2], c[3], n in RAIL]); done.append(c); todo.remove(c)
med = lambda v: round(sorted(v)[len(v) // 2], 2) if v else None
print(json.dumps({
    "board_mm": [round(edge[2] - edge[0], 2), round(edge[3] - edge[1], 2)], "parts": len(parts),
    "hpwl_mm": round(sum(hpwl.values()), 1), "hpwl_worst": sorted(((round(v, 1), k) for k, v in hpwl.items()), reverse=True)[:6],
    "decap_median_mm": med([d["mm"] for d in decap if d["mm"] is not None]),
    "decap_max_mm": max([d["mm"] for d in decap if d["mm"] is not None], default=None),
    "decap_over_3mm": [d for d in decap if d["mm"] is None or d["mm"] > 3], "decap": decap, "crystal": xtal, "connectors": conn,
    "satellite_median_mm": med([s["mm"] for s in sat]), "satellite_over_10mm": [s for s in sat if s["mm"] > 10],
    "pads_off_board": out, "odd_rotation": [r for r, p in parts.items() if p["rot"] % 90], "courtyard_fill": round(area / ((edge[2] - edge[0]) * (edge[3] - edge[1])), 2),
    "edge_abs": edge, "rats": rats, "tracks": len(b.GetTracks()), "zones": len(list(b.Zones())), "poses": {r: [round(p["at"][0] - edge[0], 2), round(p["at"][1] - edge[1], 2), p["rot"], p["back"]] for r, p in parts.items()}}))
