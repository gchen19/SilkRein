"""Arm E — the agent's BOARD layout: every footprint pinned (x_mm, y_mm = footprint origin, KiCad y-down).
Board 70 x 46 mm, origin (0,0). MCU (TQFP-32, rot 0) centre-right of middle; terminal block J1 on the left edge
with the RS-485 protection/bias column and U2 (rot 180: A/B face J1, logic faces U1) beside it; power strip along
the top (J1.1 -> D1 -> C8 -> U3 -> C9 -> C10 -> U4 -> C11 -> power LED); sensor header J3 top-right with its
pull-ups; analog header J4 right edge with its RC filters; crystal bottom-left of U1 by pins 7/8; ISP header
bottom; reset switch above U1.
Self-check: prints rotated courtyard pairs closer than 0.5 mm and anything off the board (pad positions use
KiCad's footprint rotation: x' = fx + x cos r + y sin r ; y' = fy - x sin r + y cos r)."""
import json, math, re, sys
from pathlib import Path
FP = Path("/home/user/.local/opt/AppDir/share/kicad/footprints")
W, H = 70.0, 46.0
spec = json.load(open(Path(__file__).with_name("rs485_node.spec.pristine.json")))
fp_of = {p["ref"]: p["footprint"] for p in spec["parts"]}
F = []


def fix(ref, x, y, rot, why=""):
    F.append({"ref": ref, "x_mm": round(x, 3), "y_mm": round(y, 3), "rotation_deg": float(rot), "lock": True, "reason": why})


# --- left edge: terminal + RS-485 line network -------------------------------------------------
fix("J1", 4.2, 10.0, 270, "terminal block on the left edge, pin 1 (+12V) at top")
fix("D2", 12.0, 15.08, 0, "TVS on the A row of J1")
fix("D3", 12.0, 17.62, 0, "TVS on the B row of J1")
fix("R6", 15.4, 12.8, 270, "A bias to +5V, A pad down toward R5")
fix("R5", 15.4, 16.35, 270, "120R termination across A/B")
fix("R7", 15.4, 20.2, 270, "B bias to GND, B pad up toward R5")
fix("U2", 21.0, 20.0, 180, "transceiver: A/B face J1, RO/DE/DI face the MCU")
fix("C7", 21.0, 24.5, 0, "U2 decap by VCC (pin 8)")
fix("R11", 27.0, 19.365, 0, "DE pull-down on the DE row")
fix("R14", 27.0, 22.2, 180, "RO pull-up, RXD pad toward U2.1")
fix("R10", 27.0, 16.5, 0, "TX LED resistor off DI")
fix("D6", 30.9, 16.5, 0, "TX LED")
# --- power strip along the top -----------------------------------------------------------------
fix("D1", 13.6, 6.3, 180, "reverse-protection Schottky, anode toward J1.1")
fix("C8", 20.5, 6.8, 90, "VIN bulk cap, VIN pad on the D1 -> U3.VI line")
fix("U3", 28.5, 6.0, 0, "5 V LDO, tab (+5V) to the right")
fix("C9", 35.5, 5.0, 90, "+5V output cap at the tab")
fix("C10", 38.5, 6.0, 90, "3V3 LDO input cap")
fix("U4", 42.0, 6.0, 180, "3V3 LDO, VI faces left")
fix("C11", 46.4, 5.05, 0, "+3V3 output cap at VO")
fix("R8", 50.4, 5.05, 0, "power LED resistor")
fix("D4", 54.3, 5.05, 180, "power LED, anode toward R8")
# --- MCU + its close passives ------------------------------------------------------------------
fix("U1", 38.0, 27.0, 0, "MCU, pin 1 top-left")
fix("C3", 31.5, 26.0, 90, "VCC decap on pins 3/4 (GND up, VCC down)")
fix("C4", 29.1, 27.8, 90, "VCC decap on pins 5/6")
fix("Y1", 28.0, 32.2, 0, "crystal by pins 7/8")
fix("C1", 25.2, 35.6, 180, "XTAL1 load cap")
fix("C2", 30.8, 35.6, 0, "XTAL2 load cap")
fix("C6", 44.6, 26.9, 90, "AREF cap on pins 20/21")
fix("C5", 44.6, 30.8, 270, "AVCC decap, AVCC pad up at pin 18")
fix("L1", 47.2, 30.3, 90, "AVCC bead, AVCC pad up")
fix("R9", 37.5, 35.0, 270, "status LED resistor under PB1")
fix("D5", 37.5, 38.6, 90, "status LED, anode up")
fix("SW1", 38.0, 15.0, 180, "reset switch above the MCU, RESET pads toward U1")
fix("R1", 36.0, 20.2, 0, "reset pull-up")
fix("C12", 39.8, 20.2, 0, "reset cap")
fix("J2", 44.0, 38.2, 0, "ISP header below the MCU (MOSI/MISO/SCK side)")
# --- right edge: sensor + analog headers -------------------------------------------------------
fix("J3", 67.3, 4.5, 0, "sensor header, pin 1 (+3V3) at top")
fix("R2", 62.3, 7.04, 0, "SDA pull-up on its J3 row")
fix("R3", 62.3, 9.58, 0, "SCL pull-up")
fix("R4", 62.3, 12.12, 0, "INT pull-up")
fix("J4", 67.3, 24.0, 0, "analog header, pin 1 (+5V) at top")
fix("R12", 62.3, 26.54, 180, "AIN0 series R on its J4 row")
fix("R13", 62.3, 29.08, 180, "AIN1 series R")
fix("C13", 59.3, 25.6, 90, "AIN0 filter cap")
fix("C14", 59.3, 29.9, 270, "AIN1 filter cap")


def geom(fpname):
    lib, n = fpname.split(":")
    t = (FP / f"{lib}.pretty" / f"{n}.kicad_mod").read_text()
    xs, ys = [], []
    for c in re.findall(r'\(fp_(?:rect|line|poly)(?:(?!\(fp_).)*?\(layer "F.CrtYd"\)', t, re.S):
        for a, b in re.findall(r'\((?:start|end|xy) ([-\d.]+) ([-\d.]+)\)', c):
            xs.append(float(a)); ys.append(float(b))
    pads = [(p, float(x), float(y)) for p, x, y in
            re.findall(r'\(pad "([^"]*)" \w+ \w+\s*\(at ([-\d.]+) ([-\d.]+)', t)]
    return (min(xs), min(ys), max(xs), max(ys)), pads


def xf(f, x, y):
    r = math.radians(f["rotation_deg"]); c, s = math.cos(r), math.sin(r)
    return f["x_mm"] + x * c + y * s, f["y_mm"] - x * s + y * c


boxes, padpos = {}, {}
for f in F:
    (x0, y0, x1, y1), pads = geom(fp_of[f["ref"]])
    pts = [xf(f, x, y) for x, y in ((x0, y0), (x1, y0), (x0, y1), (x1, y1))]
    boxes[f["ref"]] = (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))
    for p, x, y in pads:
        padpos[(f["ref"], p)] = tuple(round(v, 2) for v in xf(f, x, y))
missing = sorted(set(fp_of) - set(boxes)); assert not missing and len(F) == len(fp_of), (missing, len(F))
bad = 0
refs = sorted(boxes)
for i, a in enumerate(refs):
    A = boxes[a]
    if A[0] < 0.3 or A[1] < 0.3 or A[2] > W - 0.3 or A[3] > H - 0.3:
        print("OFF/EDGE", a, [round(v, 2) for v in A]); bad += 1
    for b in refs[i + 1:]:
        B = boxes[b]
        dx = max(A[0] - B[2], B[0] - A[2]); dy = max(A[1] - B[3], B[1] - A[3])
        if max(dx, dy) < 0.75:
            print("CLOSE", a, b, round(max(dx, dy), 2)); bad += 1
if "--nets" in sys.argv:
    for n in spec["nets"]:
        if n["name"] not in ("GND", "+5V"):
            print(n["name"], [(r, p, padpos.get((r, p))) for r, p in n["nodes"]])
out = Path(__file__).with_name("rs485_node.constraints.json")
json.dump({"version": 1, "fixed": F}, open(out, "w"), indent=1)
print(len(F), "fixed refs ->", out.name, "| problems:", bad)
