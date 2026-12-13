"""Arm E board floorplan — every footprint's (x, y, rot) decided by the agent.

Writes daq_node.constraints.json (one locked `fixed` entry per ref) and
checks the plan for courtyard overlaps / off-board parts before any build.
Board: 76 x 52 mm, origin (0,0) top-left, y down (KiCad PCB frame).
Rotation convention (KiCad, CCW positive, y-down screen):
  world = (x*cos + y*sin, -x*sin + y*cos)  for local (x, y).
"""
import json, math, sys

BOARD_W, BOARD_H = 76.0, 52.0

# Courtyard half-extents at rotation 0: (x0, y0, x1, y1) local, from the KiCad
# library .kicad_mod files (read earlier) or pad extents + 0.25 mm.
CY = {
    "QFN56":   (-4.47, -4.13, 4.13, 4.13),
    "SOIC8":   (-4.65, -2.97, 4.65, 2.90),
    "SOT223":  (-4.40, -3.64, 4.40, 3.60),
    "SOT23-6": (-2.05, -1.84, 2.05, 1.70),
    "SOT23":   (-1.93, -1.70, 1.93, 1.70),
    "XTAL":    (-2.10, -1.75, 2.10, 1.75),
    "USBC":    (-5.32, -4.76, 5.32, 4.18),
    "TL3342":  (-4.25, -3.00, 4.25, 3.00),
    "0603":    (-1.50, -0.75, 1.50, 0.75),
    "0805":    (-1.70, -0.95, 1.70, 0.95),
    "1206":    (-2.45, -1.25, 2.45, 1.25),
    "SMA":     (-3.51, -1.75, 3.50, 1.75),
    "SRN6045": (-3.50, -3.25, 3.50, 3.25),
    "HSOP8":   (-3.75, -2.81, 3.75, 2.75),
    "SOIC14":  (-3.70, -4.70, 3.70, 4.58),
    "TSSOP10": (-3.13, -1.75, 3.13, 1.75),
}
def hdr(n):  # 1xN 2.54 mm header, pin 1 at origin, pads along +y (KiCad courtyard is +-1.8)
    return (-1.80, -1.80, 1.80, 2.54 * n - 2.54 + 1.80)

FP = {  # ref -> courtyard key
    "U1": "QFN56", "U2": "SOIC8", "U3": "SOT223", "U4": "SOT23-6", "Y1": "XTAL",
    "J1": "USBC", "J2": hdr(3), "J3": hdr(20), "J4": hdr(18), "J5": hdr(2), "J6": hdr(5),
    "SW1": "TL3342", "SW2": "TL3342", "D1": "0603", "D2": "0603",
    "U5": "HSOP8", "D3": "SMA", "L1": "SRN6045", "U6": "SOIC14", "U7": "TSSOP10",
    "C3": "0805", "C4": "0805", "C20": "1206", "C24": "1206", "C25": "1206",
    "D4": "SOT23", "D5": "SOT23", "D6": "SOT23", "D7": "SOT23",
}

# ---- the layout -----------------------------------------------------------
P = {}
def at(ref, x, y, rot=0.0, layer="F.Cu"): P[ref] = (x, y, rot, layer)

# edges / connectors
at("J4", 62.0, 2.54, 270)      # GPIO_B along the top edge, pin 1 at the right
at("J3", 12.0, 49.46, 90)      # GPIO_A along the bottom edge, pin 1 at the left
at("J1", 4.6, 16.0, 270)       # USB-C on the left edge, mating face out
at("J5", 3.7, 6.5, 90)         # VIN_12V top-left corner
at("J2", 42.0, 17.0, 0)        # SWD interior, near U1's SWD side
at("J6", 73.0, 33.0, 0)        # ANALOG_IN on the right edge

# buck (top-left band under J4's power end)
at("C21", 10.5, 5.0);  at("C22", 16.0, 5.4)
at("U5", 16.0, 9.0);   at("C20", 10.7, 8.6, 90);  at("L1", 24.0, 8.5)
at("C23", 21.5, 12.5); at("R21", 18.0, 13.5); at("R20", 24.5, 13.5); at("R22", 14.5, 13.5)
at("C24", 30.5, 8.5, 90); at("C25", 33.5, 8.5, 90)

# USB front end
at("U4", 13.5, 16.5); at("R2", 11.0, 12.8); at("R3", 11.5, 23.5)
at("D3", 14.0, 20.5, 180)      # anode (pad 2) toward the USB-C, cathode -> +5V
at("R5", 19.5, 22.0); at("R4", 19.5, 23.6)

# MCU + decoupling + flash + crystal.  Iteration 5: the it3/it4 ring of 13
# 0603s at 3.2 mm pitch walled the 0.4 mm-pitch QFN in on all four sides (40 of
# 235 connections unroutable, nearly all U1 escapes).  Now 8 decaps sit on the
# BACK under U1 and the 5 front ones leave a >=2.4 mm fan-out channel per side.
at("U1", 28.0, 24.0, 90)
at("C14", 22.0, 20.5, 90); at("C5", 24.5, 17.0); at("C7", 32.0, 17.0)
at("C8", 26.0, 31.0); at("C9", 32.0, 31.0)
for ref, x, y in (("C6", 26.0, 21.3), ("C12", 26.0, 23.1), ("C13", 26.0, 24.9), ("C16", 26.0, 26.7),
                  ("C10", 30.0, 21.3), ("C11", 30.0, 23.1), ("C15", 30.0, 24.9), ("C17", 30.0, 26.7)):
    at(ref, x, y, 0, "B.Cu")
at("Y1", 38.0, 25.0); at("R1", 38.0, 21.5); at("C1", 36.5, 29.0); at("C2", 40.0, 29.0)
at("U2", 19.0, 34.5)

# LDO + bulk caps + BOOTSEL (bottom-left)
at("U3", 9.5, 30.0); at("C3", 10.0, 36.5); at("C4", 17.0, 39.0)
at("SW1", 8.0, 42.5); at("R6", 15.0, 42.0); at("R7", 19.0, 42.0)

# LEDs, RUN button, SWD pull-up (top-right of MCU)
at("R9", 37.0, 6.5); at("D1", 41.0, 6.5); at("R10", 37.0, 9.0); at("D2", 41.0, 9.0)
at("R8", 44.0, 13.5); at("SW2", 48.0, 8.5)

# analog front end
at("U6", 56.0, 30.0); at("U7", 56.0, 40.5); at("C40", 56.0, 36.5); at("C41", 61.5, 41.5, 90)
# ch1 (U6 pins 1-3, left upper)
at("R31", 49.5, 25.5); at("R32", 46.0, 25.5); at("R33", 49.5, 23.5); at("C31", 46.0, 23.5)
at("R30", 49.5, 27.5); at("C30", 46.0, 27.5); at("D4", 46.0, 30.5)
# ch2 (U6 pins 5-7, left lower)
at("R34", 49.5, 31.5); at("C32", 49.5, 33.5); at("D5", 46.0, 34.5)
at("R35", 49.5, 35.5); at("R36", 49.5, 37.5); at("R37", 46.0, 38.5); at("C33", 49.5, 39.5)
# ch4 (U6 pins 12-14, right upper)
at("R45", 62.5, 21.5); at("C37", 62.5, 23.5); at("D7", 66.0, 24.0); at("C36", 66.0, 27.5)
at("R42", 69.5, 27.5); at("R43", 69.5, 25.5); at("R44", 69.5, 23.5)
# ch3 (U6 pins 8-10, right lower)
at("R38", 69.5, 31.5); at("C34", 66.0, 31.5); at("D6", 66.0, 35.0)
at("R39", 69.5, 33.5); at("R40", 69.5, 35.5); at("R41", 62.5, 36.5); at("C35", 62.5, 38.5)
# I2C / ALERT pull-ups
at("R50", 65.0, 41.0); at("R51", 65.0, 43.0); at("R52", 68.5, 42.0)

# ---- checks ---------------------------------------------------------------
def rect(ref):
    x, y, rot, _layer = P[ref]
    cy = FP.get(ref, "0603")
    x0, y0, x1, y1 = CY[cy] if isinstance(cy, str) else cy
    r = math.radians(rot); c, s = math.cos(r), math.sin(r)
    pts = [(px * c + py * s + x, -px * s + py * c + y)
           for px, py in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))

def main(spec_path, out_path):
    spec = json.load(open(spec_path))
    refs = [p["ref"] for p in spec["parts"]]
    missing = [r for r in refs if r not in P]
    extra = [r for r in P if r not in refs]
    assert not missing, f"unplaced refs: {missing}"
    assert not extra, f"unknown refs: {extra}"
    rects = {r: rect(r) for r in refs}
    bad = 0
    for r, (x0, y0, x1, y1) in rects.items():
        if x0 < 0.3 or y0 < 0.3 or x1 > BOARD_W - 0.3 or y1 > BOARD_H - 0.3:
            print(f"OFF-BOARD {r}: {x0:.2f},{y0:.2f}..{x1:.2f},{y1:.2f}"); bad += 1
    rl = list(rects.items())
    for i in range(len(rl)):
        for j in range(i + 1, len(rl)):
            if P[rl[i][0]][3] != P[rl[j][0]][3]:
                continue
            a, b = rl[i][1], rl[j][1]
            ox = min(a[2], b[2]) - max(a[0], b[0]); oy = min(a[3], b[3]) - max(a[1], b[1])
            if ox > 0.0 and oy > 0.0:
                print(f"OVERLAP {rl[i][0]} x {rl[j][0]}: {ox:.2f} x {oy:.2f} mm"); bad += 1
    print(f"{len(refs)} refs placed, {bad} problems")
    fixed = [{"ref": r, "x_mm": P[r][0], "y_mm": P[r][1], "rotation_deg": float(P[r][2]),
              "layer": P[r][3], "lock": True, "reason": "arm E agent floorplan"} for r in refs]
    back = sorted(r for r in refs if P[r][3] == "B.Cu")
    print("B.Cu parts:", back)
    json.dump({"version": 1, "fixed": fixed}, open(out_path, "w"), indent=1)
    print("wrote", out_path)
    return bad

if __name__ == "__main__":
    sys.exit(1 if main(sys.argv[1], sys.argv[2]) else 0)
