#!/usr/bin/env python3
"""Hand placement + hand routing of afe4ch (arm A). All coordinates board-local mm."""
import json, os, sys
from pcblib import Board

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC = "/home/user/SilkRoute/experiments/authoring_ab_1792/specs/afe4ch.spec.json"
spec = json.load(open(SPEC))
B = Board(spec, os.path.join(HERE, "afe4ch.kicad_sch"))

W, H = 76.0, 35.0
UX, UY = 30.0, 17.5          # U1 centre


def q(ref, dx, dy, r, rt=None):
    B.place(ref, UX + dx, UY + dy, r, reftext=rt)


# ---------------------------------------------------------------- placement
B.place("U1", UX, UY, 0)
# channel 1 (upper-left)
q("R2", -3.3, -6.3, 180); q("R3", -6.4, -6.3, 180); q("D2", -8.0, -2.3, 90)
q("C1", -10.6, -4.065, 90); q("R1", -13.6, -3.24, 0); q("R4", -2.475, -9.3, 90); q("C2", -4.6, -9.3, 270)
# channel 4 (upper-right)
q("R14", 3.3, -6.3, 0); q("R15", 6.4, -6.3, 0); q("D5", 8.0, -2.3, 90)
q("C7", 10.6, -4.065, 90); q("R13", 13.6, -3.24, 180); q("R16", 2.475, -9.3, 90); q("C8", 4.6, -9.3, 270)
# channel 2 (lower-left)
q("R6", -3.3, 6.3, 180); q("R7", -6.4, 6.3, 180); q("D3", -8.0, 2.3, 270)
q("C3", -10.6, 4.065, 270); q("R5", -13.6, 3.24, 0); q("R8", -2.475, 9.3, 270); q("C4", -4.6, 9.3, 90)
# channel 3 (lower-right)
q("R10", 3.3, 6.3, 0); q("R11", 6.4, 6.3, 0); q("D4", 8.0, 2.3, 270)
q("C5", 10.6, 4.065, 270); q("R9", 13.6, 3.24, 180); q("R12", 2.475, 9.3, 270); q("C6", 4.6, 9.3, 90)
# op-amp decoupling, right of U1 between pins 11 and the band
q("C9", 5.3, 0.0, 90)

# connectors
B.place("J1", 3.0, UY - 3.81, 0)                 # pins 1..5 downwards
U2X, U2Y = 52.5, UY
B.place("U2", U2X, U2Y, 270)                     # analog pins on the left end
B.place("J2", 73.5, UY + 3.81, 180)              # pin5 (ALERT) on top
# power / digital region
B.place("U3", 61.5, UY - 1.0, 0)
B.place("C10", 55.9, 20.2, 270)
B.place("C11", 59.6, 21.8, 0)
B.place("C12", 68.0, 16.5, 0)
B.place("R17", 64.6, 11.5, 0)
B.place("D1", 67.6, 11.5, 180)
B.place("R20", 62.0, 10.5, 90)
B.place("R19", 64.0, 22.4, 270)
B.place("R18", 66.0, 23.0, 270)

ov = B.courtyard_overlaps()
for a, b in ov:
    print("COURTYARD OVERLAP", a, b)


# ---------------------------------------------------------------- routing
T = B.track
V = B.via
SIG, NARROW, PWR, GNDW = 0.25, 0.2, 0.4, 0.3


def gv(pad, at, w=GNDW):
    """GND pad -> short stub -> via to the planes."""
    T("GND", [pad, at], w)
    V("GND", at)


# ---- channel 1 (upper-left)
T("AMP1", ["U1.1", "R2.1", "R4.1"])
T("FB1", ["U1.2", (25.875, 14.96), "R2.2", "R3.1"])
T("AIN1_F", ["U1.3", (26.1, 16.23), (24.13, 14.26), (22.0, 14.26), "C1.1", "R1.2"])
T("ADC1", ["C2.1", (25.4, 7.375), "R4.2"])
T("ADC1", ["R4.2", (27.525, 4.0), (52.0, 4.0), "U2.4"], NARROW)
gv("R3.2", (21.4, 11.2)); gv("C1.2", (19.4, 11.35)); gv("C2.2", (25.4, 10.1)); gv("D2.1", (19.75, 16.14))
T("AIN1_RAW", ["J1.1", (14.9, 13.69), (15.47, 14.26), "R1.1"])
# ---- channel 2 (lower-left)
T("AMP2", ["U1.7", "R6.1", "R8.1"])
T("FB2", ["U1.6", (25.875, 20.04), "R6.2", "R7.1"])
T("AIN2_F", ["U1.5", (26.1, 18.77), (24.13, 20.74), (22.0, 20.74), "C3.1", "R5.2"])
T("ADC2", ["C4.1", (25.4, 27.625), "R8.2"])
T("ADC2", ["R8.2", (27.525, 31.0), (47.5, 31.0)], NARROW)
V("ADC2", (47.5, 31.0))                       # hop under the ADC3 lane
T("ADC2", [(47.5, 31.0), (47.5, 28.6)], NARROW, "B.Cu")
V("ADC2", (47.5, 28.6))
T("ADC2", [(47.5, 28.6), (47.5, 19.3)], NARROW)
V("ADC2", (47.5, 19.3))                       # hop under the +3V3 band
T("ADC2", [(47.5, 19.3), (47.5, 15.9)], NARROW, "B.Cu")
V("ADC2", (47.5, 15.9))
T("ADC2", [(47.5, 15.9), (48.2, 15.9), (51.0, 15.9), "U2.5"], NARROW)
gv("R7.2", (21.4, 23.8)); gv("C3.2", (19.4, 23.65)); gv("C4.2", (25.4, 24.9)); gv("D3.1", (23.9, 19.9))
T("AIN2_RAW", ["J1.2", (10.0, 16.23), (14.51, 20.74), "R5.1"])
# ---- channel 3 (lower-right)
T("AMP3", ["U1.8", "R10.1", "R12.1"])
T("FB3", ["U1.9", (34.125, 20.04), "R10.2", "R11.1"])
T("AIN3_F", ["U1.10", (33.9, 18.77), (35.87, 20.74), (38.0, 20.74), "C5.1", "R9.2"])
T("ADC3", ["C6.1", (34.6, 27.625), "R12.2"])
T("ADC3", ["R12.2", (32.475, 30.0), (51.5, 30.0), "U2.6"], NARROW)
gv("R11.2", (38.6, 23.8)); gv("C5.2", (40.6, 23.65)); gv("C6.2", (34.6, 24.9)); gv("D4.1", (40.3, 18.86))
T("AIN3_RAW", ["J1.3", (7.2, 18.77), (7.2, 25.3), (8.7, 26.8), (45.8, 26.8), (45.8, 20.74), "R9.1"], NARROW)
# ---- channel 4 (upper-right)
T("AMP4", ["U1.14", "R14.1", "R16.1"])
T("FB4", ["U1.13", (34.125, 14.96), "R14.2", "R15.1"])
T("AIN4_F", ["U1.12", (33.9, 16.23), (35.87, 14.26), (38.0, 14.26), "C7.1", "R13.2"])
T("ADC4", ["C8.1", (34.6, 7.375), "R16.2"])
T("ADC4", ["R16.2", (32.475, 5.0), (49.5, 5.0), (49.5, 14.4)], NARROW)
V("ADC4", (49.5, 14.4))                       # hop under ADC2, the band and ADC3
T("ADC4", [(49.5, 14.4), (49.5, 21.2), (50.5, 22.2), (52.2, 22.2)], NARROW, "B.Cu")
V("ADC4", (52.2, 22.2))
T("ADC4", [(52.2, 22.2), (52.0, 21.6), "U2.7"], NARROW)
gv("R15.2", (38.6, 11.2)); gv("C7.2", (40.6, 11.35)); gv("C8.2", (34.6, 10.1)); gv("D5.1", (36.1, 15.1))
T("AIN4_RAW", ["J1.4", (5.0, 21.31), (6.0, 20.31), (6.0, 8.2)], NARROW, "B.Cu")
V("AIN4_RAW", (6.0, 8.2))
T("AIN4_RAW", [(6.0, 8.2), (45.8, 8.2), (45.8, 14.26), "R13.1"], NARROW)
# ---- op-amp supply: left band, under-body tunnel, C9, right band
T("+3V3", ["U1.4", (22.95, 17.5), (21.05, 17.5), "D3.2"], PWR)
T("+3V3", [(22.95, 17.5), "D2.2"], PWR)
T("+3V3", ["U1.4", (28.8, 17.5), (29.43, 18.135), (34.6, 18.135), "C9.1"], SIG)
T("+3V3", ["C9.1", (35.95, 17.5), (37.05, 17.5), (38.95, 17.5), (50.0, 17.5), (56.8, 17.5), (57.8, 16.5), "U3.2"], PWR)
T("+3V3", [(37.05, 17.5), "D4.2"], PWR)
T("+3V3", [(38.95, 17.5), "D5.2"], PWR)
T("GND", ["U1.11", (33.9, 17.5), (34.9, 16.725), "C9.2"], GNDW)
T("GND", ["U1.11", (30.9, 16.95)], GNDW); V("GND", (30.9, 16.95))
# ---- ADC U2
T("+3V3", [(52.5, 17.5), "U2.8"], 0.3)
T("+3V3", [(55.9, 17.5), "C10.1"], PWR)
gv("C10.2", (55.9, 22.1))
T("GND", ["U2.3", (52.5, 16.45), (53.5, 16.45), "U2.1"], NARROW)
gv("U2.1", (53.9, 13.3), NARROW)
T("ALERT", ["U2.2", (53.0, 9.0), (71.0, 9.0), (71.0, 10.5), (71.65, 11.15), "J2.5"], NARROW)
T("ALERT", ["R20.2", (62.0, 9.0)], NARROW)
T("SCL", ["U2.10", (53.5, 23.0), (71.0, 23.0), (71.0, 14.35), (71.65, 13.69), "J2.4"], NARROW)
T("SDA", ["U2.9", (53.0, 24.0), (71.8, 24.0), (71.8, 16.87), (72.44, 16.23), "J2.3"], NARROW)
T("SCL", ["R19.2", (64.0, 23.0)], NARROW)
T("SDA", ["R18.2", (66.0, 24.0)], NARROW)
# ---- power
gv("U3.1", (58.35, 12.3), 0.5)
T("+3V3", [(64.65, 15.0), (64.65, 13.0), (62.0, 13.0), "R20.1"], PWR)
T("+3V3", [(64.65, 13.0), (63.775, 12.3), "R17.1"], PWR)
T("+3V3", [(64.65, 18.0), (64.65, 20.6), (64.0, 21.25), "R19.1"], PWR)
T("+3V3", [(64.65, 20.6), (65.35, 21.3), (66.0, 21.3), "R18.1"], PWR)
T("+3V3", [(64.65, 16.5), "C12.1"], 0.6)
gv("C12.2", (68.95, 14.8), 0.5)
T("LED_PWR", ["R17.2", "D1.2"], SIG)
gv("D1.1", (68.4, 12.9))
T("+5V", ["U3.3", (58.65, 19.6), "C11.1"], 0.6)
T("+5V", ["C11.1", (57.4, 21.8)], 0.5)
V("+5V", (57.4, 21.8), 0.8, 0.4)
T("+5V", ["J2.1", (72.3, 22.5), (58.2, 22.5), (57.4, 21.8)], 0.5, "B.Cu")
gv("C11.2", (61.8, 21.0), 0.5)
T("+3V3", ["U3.2", (64.65, 16.5)], 0.8)          # pin 2 <-> tab under the body

# ---- silkscreen reference positions (board-local, horizontal, 0.6 mm)
REFPOS = {
    "R2": (26.7, 10.25), "R3": (23.6, 10.25), "C2": (24.1, 8.2), "R4": (28.8, 8.2), "D2": (24.2, 14.6),
    "C1": (18.0, 12.4), "R1": (16.4, 13.2),
    "R6": (26.7, 24.75), "R7": (23.6, 24.75), "C4": (24.1, 26.8), "R8": (28.8, 26.8), "D3": (24.2, 20.4),
    "C3": (18.0, 22.6), "R5": (16.4, 21.8),
    "R14": (33.3, 10.25), "R15": (36.4, 10.25), "C8": (35.9, 8.2), "R16": (31.2, 8.2), "D5": (35.8, 14.6),
    "C7": (42.0, 12.4), "R13": (43.6, 13.2),
    "R10": (33.3, 24.75), "R11": (36.4, 24.75), "C6": (35.9, 26.8), "R12": (31.2, 26.8), "D4": (35.8, 20.4),
    "C5": (42.0, 22.6), "R9": (43.6, 21.8),
    "C9": (36.4, 17.5), "U1": (30.0, 17.5), "J1": (3.0, 11.8), "J2": (73.5, 9.3), "U2": (52.5, 17.5),
    "U3": (61.5, 16.5), "C10": (57.1, 20.2), "C11": (59.6, 23.2), "C12": (68.0, 15.2), "R17": (64.6, 9.9),
    "D1": (67.6, 9.9), "R20": (60.8, 10.5), "R19": (62.9, 22.4), "R18": (67.2, 23.0),
}
TS = 0.8


def text_box(ref, x, y, size=TS):
    w = len(ref) * 0.72 * size + 0.15
    h = size + 0.15
    return (x - w / 2, y - h / 2, x + w / 2, y + h / 2)


def obstacles():
    obs = []   # rects
    segs = []
    for f in B.fps.values():
        for plist in f["pads"].values():
            for p in plist:
                w, h = (p["w"], p["h"]) if f["r"] in (0, 180) else (p["h"], p["w"])
                obs.append((p["x"] - w / 2 - 0.15, p["y"] - h / 2 - 0.15, p["x"] + w / 2 + 0.15, p["y"] + h / 2 + 0.15))
        for kind, pts in f["silk"]:
            if kind == "box":
                (a, b), (c, d) = pts
                obs.append((a - 0.15, b - 0.15, c + 0.15, d + 0.15))
            else:
                segs += list(zip(pts, pts[1:]))
    return obs, segs


def hits(box, obs, segs, placed):
    x1, y1, x2, y2 = box
    if x1 < 0.5 or y1 < 0.5 or x2 > W - 0.5 or y2 > H - 0.5:
        return True
    for o in obs + placed:
        if x1 < o[2] and o[0] < x2 and y1 < o[3] and o[1] < y2:
            return True
    for (a, b) in segs:
        n = max(2, int(((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5 / 0.05))
        for i in range(n + 1):
            px = a[0] + (b[0] - a[0]) * i / n; py = a[1] + (b[1] - a[1]) * i / n
            if x1 - 0.15 < px < x2 + 0.15 and y1 - 0.15 < py < y2 + 0.15:
                return True
    return False


OBS, SEGS = obstacles()
PLACED = []
for ref in sorted(B.fps, key=lambda r: (r[0] not in "UJ", r)):
    f = B.fps[ref]
    cx1, cy1, cx2, cy2 = f["crt"]
    mx, my = (cx1 + cx2) / 2, (cy1 + cy2) / 2
    cands = []
    if ref in REFPOS:
        cands.append(REFPOS[ref])
    for d in (0.0, 0.3, 0.6, 1.0, 1.5):
        cands += [(mx, cy1 - 0.5 - d), (mx, cy2 + 0.5 + d), (cx1 - 1.3 - d, my), (cx2 + 1.3 + d, my),
                  (mx, cy1 + 0.3 - d), (mx, cy2 - 0.3 + d), (cx1 - 0.6 - d, my), (cx2 + 0.6 + d, my)]
    for dx in (-1.0, 1.0, -2.0, 2.0):
        for dy in (-1.2, 1.2, -2.0, 2.0):
            cands.append((mx + dx, my + dy))
    chosen = None
    for (x, y) in cands:
        bx = text_box(ref, x, y)
        if not hits(bx, OBS, SEGS, PLACED):
            chosen = (x, y); break
    if chosen is None:
        print("REF TEXT: no free spot for", ref); chosen = cands[0]
    PLACED.append(text_box(ref, *chosen))
    f["reftext"] = (chosen[0] - f["x"], chosen[1] - f["y"], TS)

# ---- silk: connector pin names, title
for i, nm in enumerate(["AIN1", "AIN2", "AIN3", "AIN4", "GND"]):
    B.texts.append((nm, 4.7, 13.69 + 2.54 * i, 0.8, "F.SilkS", "left"))
for nm, y in (("ALRT", 11.15), ("SCL", 13.69), ("SDA", 16.23), ("GND", 18.77), ("+5V", 21.31)):
    B.texts.append((nm, 72.0, y, 0.8, "F.SilkS", "right"))
B.texts.append(("afe4ch  4-CH ANALOG FRONT END  rev A", 8.0, 33.4, 1.0, "F.SilkS", "left"))
B.texts.append(("PWR", 67.6, 13.9, 0.8, "F.SilkS", None))


# ---- GND stitching: grid + targeted, keep only vias with generous clearance
def seg_dist(px, py, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    L = dx * dx + dy * dy
    t = 0 if L == 0 else max(0, min(1, ((px - x1) * dx + (py - y1) * dy) / L))
    return ((px - x1 - t * dx) ** 2 + (py - y1 - t * dy) ** 2) ** 0.5


def via_ok(x, y, m=0.35):
    if x < 1.5 or y < 1.5 or x > W - 1.5 or y > H - 1.5:
        return False
    for (x1, y1, x2, y2, w, layer, net) in B.tracks:
        if seg_dist(x, y, x1, y1, x2, y2) < 0.3 + w / 2 + m:
            return False
    for (vx, vy, sz, d, net) in B.vias:
        if ((vx - x) ** 2 + (vy - y) ** 2) ** 0.5 < 1.6:
            return False
    for f in B.fps.values():
        cx1, cy1, cx2, cy2 = f["crt"]
        if cx1 - 0.2 < x < cx2 + 0.2 and cy1 - 0.2 < y < cy2 + 0.2:
            return False
    if 7.0 < x < 35.0 and y > 31.8:
        return False                       # keep the title text clear
    return True


cands = [(30.0, 6.5), (30.0, 10.0), (30.0, 24.8), (30.0, 28.5), (47.0, 10.0), (47.0, 24.0), (51.0, 8.5),
         (51.0, 26.0), (44.0, 17.5), (12.0, 17.5), (9.5, 20.0)]
xs = [2.0 + 4.0 * i for i in range(19)]
ys = [2.0, 6.5, 11.0, 15.5, 20.0, 24.5, 29.0, 33.0]
cands += [(x, y) for y in ys for x in xs]
n0 = len(B.vias)
for (x, y) in cands:
    if via_ok(x, y):
        B.via("GND", (x, y))
print("stitching vias:", len(B.vias) - n0)

# ---- ground pours, both layers, whole board (inset 0.3 from edge)
POLY = [(0.3, 0.3), (W - 0.3, 0.3), (W - 0.3, H - 0.3), (0.3, H - 0.3)]
B.zone("GND", "F.Cu", POLY, clearance=0.25, min_th=0.2)
B.zone("GND", "B.Cu", POLY, clearance=0.25, min_th=0.2)


if __name__ == "__main__":
    B.emit(os.path.join(HERE, "afe4ch_placed.kicad_pcb"), W, H, routed=False)
    B.emit(os.path.join(HERE, "afe4ch.kicad_pcb"), W, H, routed=True)
    print("placed", len(B.fps), "footprints;", len(B.tracks), "segments,", len(B.vias), "vias")
