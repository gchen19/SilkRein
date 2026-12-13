import json, sys
OX, OY = 100.0, 50.0
W, H = 90.0, 70.0
P = {}
def put(ref, x, y, rot=0): P[ref] = (x, y, rot)
# connectors on edges
put("J3", 3.0, 9.0, 0)          # GPIO_A, left edge
put("J4", 14.0, 67.6, 90)       # GPIO_B, bottom edge
put("J1", 32.0, 4.6, 180)       # USB-C, top edge, mouth up
put("J5", 52.0, 3.0, 90)        # VIN 12V, top edge
put("J6", 87.0, 40.0, 0)        # analog in, right edge
put("J2", 63.0, 67.6, 90)       # SWD, bottom edge
# MCU core
put("U1", 26.0, 36.0, 0)
put("U2", 15.0, 25.0, 0)
put("C15", 15.0, 20.5, 0); put("R7", 10.0, 20.5, 0); put("R6", 19.5, 20.5, 0)
put("SW1", 13.0, 13.0, 0)
put("C6", 22.4, 29.5, 0); put("C7", 26.0, 29.5, 0); put("C11", 29.6, 29.5, 0)
put("C13", 32.5, 32.9, 90); put("C8", 32.5, 36.5, 90); put("C12", 32.5, 40.1, 90)
put("C16", 35.0, 32.9, 90); put("C17", 35.0, 36.6, 90)
put("C9", 29.3, 42.6, 0); put("C10", 33.0, 43.4, 0)
put("C5", 20.0, 34.4, 90); put("C14", 20.0, 38.1, 90)
put("Y1", 21.0, 45.0, 0); put("C1", 17.0, 45.0, 90); put("C2", 21.0, 49.0, 0); put("R1", 25.5, 44.5, 90)
put("SW2", 12.0, 52.0, 0); put("R8", 19.0, 53.0, 90)
put("R9", 38.5, 38.0, 0); put("D1", 38.5, 40.5, 0); put("D2", 38.5, 43.5, 0); put("R10", 38.5, 46.0, 0)
# USB
put("U4", 32.0, 14.0, 0); put("R2", 26.5, 13.2, 90); put("R3", 37.5, 13.2, 90)
put("R4", 30.0, 19.5, 90); put("R5", 33.0, 19.5, 90)
put("D3", 43.0, 8.0, 0)
# power
put("U5", 62.0, 12.0, 0); put("C20", 55.0, 9.0, 90); put("C21", 56.6, 14.5, 90)
put("C22", 67.5, 9.5, 90); put("L1", 73.0, 12.0, 0)
put("C24", 80.5, 10.0, 90); put("C25", 84.0, 10.0, 90)
put("C23", 62.0, 17.5, 0); put("R20", 67.0, 17.5, 90); put("R21", 69.5, 17.5, 90); put("R22", 57.0, 18.5, 90)
put("U3", 48.0, 18.0, 0); put("C3", 42.0, 19.0, 90); put("C4", 48.0, 24.0, 0)
# AFE: channel rows, Rin near J6 (right) ... Co near U7 (left)
rows = {1: 35.0, 2: 30.5, 3: 49.0, 4: 53.5}
CH = {1: ("R30","C30","D4","R31","R32","R33","C31"), 2: ("R34","C32","D5","R35","R36","R37","C33"),
      3: ("R38","C34","D6","R39","R40","R41","C35"), 4: ("R42","C36","D7","R43","R44","R45","C37")}
for k, (Ri, Ci, Dk, Rf, Rg, Ro, Co) in CH.items():
    y = rows[k]
    put(Ri, 81.0, y, 90); put(Ci, 78.5, y, 90); put(Dk, 75.0, y, 0)
    put(Rf, 71.0, y, 90); put(Rg, 68.5, y, 90); put(Ro, 66.0, y, 90); put(Co, 63.5, y, 90)
put("U6", 72.0, 42.0, 270); put("C40", 80.0, 42.0, 90)
put("U7", 55.0, 50.0, 0); put("C41", 55.0, 54.5, 0)
put("R50", 50.0, 44.5, 90); put("R51", 52.5, 44.5, 90); put("R52", 55.0, 44.5, 90)
spec = json.load(open('daq_node.spec.json'))
refs = sorted({p['ref'] for p in spec['parts']})
missing = [r for r in refs if r not in P]; extra = [r for r in P if r not in refs]
assert not missing and not extra, (missing, extra)
cons = {"version": 1, "fixed": [{"ref": r, "x_mm": OX + x, "y_mm": OY + y, "rotation_deg": float(rot), "lock": True} for r, (x, y, rot) in sorted(P.items())]}
out = sys.argv[1]
json.dump(cons, open(out, 'w'), indent=1)
# overlap self-check
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from kicad_mcp.authoring.pcb import footprint_geom as fg
c = parse_spec(json.load(open('daq_node.spec.orig.json')))
parts = {p.ref: p for p in c.parts}
R = {}
for r, (x, y, rot) in P.items():
    x0, y0, x1, y1 = fg.courtyard_offset_rect(parts[r], rot_deg=rot, clearance_mm=0.0)
    R[r] = (x + x0, y + y0, x + x1, y + y1)
    if R[r][0] < 0 or R[r][1] < 0 or R[r][2] > W or R[r][3] > H: print("OFFBOARD", r, [round(v, 2) for v in R[r]])
ks = sorted(R)
for i, a in enumerate(ks):
    for b in ks[i+1:]:
        A, B = R[a], R[b]
        ox = min(A[2], B[2]) - max(A[0], B[0]); oy = min(A[3], B[3]) - max(A[1], B[1])
        if ox > -0.25 and oy > -0.25: print("CLOSE", a, b, round(ox, 2), round(oy, 2))
