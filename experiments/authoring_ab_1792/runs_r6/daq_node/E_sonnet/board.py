"""Board placement authored by the agent: every footprint locked at an explicit pose.
Board 100 x 80 mm, origin top-left. USB-C and the J5 power input on the bottom edge / bottom-left,
GPIO headers on the left (J3) and right (J4) edges, analog front end on the right, buck bottom-left."""
import json, os
D = os.path.dirname(os.path.abspath(__file__))
B = {}
def at(ref, x, y, rot=0): B[ref] = (x, y, rot)
# --- MCU core
at("U1", 50, 33)
at("U2", 44, 19.5)
at("C9", 51.5, 16.8); at("C10", 36.5, 14.5)
at("C5", 44.3, 26.8); at("C6", 41.3, 26.8); at("C7", 56.0, 26.8); at("C8", 59.0, 26.8)
at("C14", 44.3, 39.2); at("C15", 41.3, 39.2); at("C16", 56.0, 39.2); at("C17", 59.0, 39.2)
at("C11", 51.8, 26.6); at("C12", 52.5, 39.4); at("C13", 48.5, 39.4)
at("Y1", 50, 45.5); at("C1", 45.5, 46.8); at("C2", 54.5, 46.8); at("R1", 50, 49.6, 90)
at("SW1", 22, 12); at("R6", 30, 14, 90); at("R7", 33.5, 18.5, 90)
at("SW2", 43, 55); at("R8", 50, 55, 90)
at("J2", 36, 45)
at("R9", 22, 55); at("D1", 22, 59, 90); at("R10", 28, 55); at("D2", 28, 59, 90)
# --- headers on the edges
at("J3", 5, 6); at("J4", 105, 8)
# --- USB front end
at("J1", 62, 77); at("U4", 62, 65.5); at("R4", 56, 57.5, 90); at("R5", 59, 57.5, 90)
at("R2", 69, 66, 90); at("R3", 72, 66, 90)
# --- buck + LDO, bottom-left
at("J5", 6.5, 64)
at("C20", 12.5, 66.5, 90); at("C21", 12.5, 71, 90); at("U5", 21, 69); at("C23", 15.5, 75.5)
at("C22", 28.5, 66); at("L1", 31.5, 70.5); at("C24", 38, 66.5, 90); at("C25", 38, 71.5, 90)
at("R20", 22, 63.5, 90); at("R21", 25, 63.5, 90); at("R22", 18, 63.5, 90)
at("D3", 42, 76); at("U3", 46.5, 68.5); at("C3", 45, 62.5); at("C4", 52, 68.5, 90)
# --- analog front end: U6 centred, channels 1/2 left of it, 3/4 right; U7 + I2C pull-ups above
at("U7", 92, 16); at("C40", 92, 11.5); at("C41", 86, 16)
at("R52", 97.5, 21, 90); at("R51", 100.5, 21, 90); at("R50", 97.5, 12.5, 90)
at("U6", 88, 40); at("J6", 80, 63, 90)
def cell(left, yc, names):
    rin, cin, dc, rfb, rg, rout, cout = names
    ya, yb, yc2 = yc - 4, yc, yc + 4
    if left:
        c = [82, 78, 74, 70, 66]
        at(rfb, c[0], ya); at(rg, c[0], yc2)
        at(rout, c[1], ya); at(cout, c[2], ya)
        at(cin, c[1], yb, 90); at(rin, c[3], yb); at(dc, c[2], yc2)
    else:
        c = [94.5, 98, 101.5]
        at(rfb, c[0], ya); at(rg, c[0], yc2)
        at(rout, c[1], ya); at(cout, c[2], ya)
        at(cin, c[1], yb, 90); at(rin, c[2], yb); at(dc, c[1], yc2)
cell(True, 33, ("R30","C30","D4","R31","R32","R33","C31"))
cell(True, 47, ("R34","C32","D5","R35","R36","R37","C33"))
cell(False, 33, ("R42","C36","D7","R43","R44","R45","C37"))
cell(False, 47, ("R38","C34","D6","R39","R40","R41","C35"))
def write():
    fixed = [{"ref": r, "x_mm": x, "y_mm": y, "rotation_deg": rot, "lock": True} for r, (x, y, rot) in B.items()]
    json.dump({"version": 1, "fixed": fixed}, open(os.path.join(D, "daq_node.constraints.json"), "w"), indent=1)
    return fixed
if __name__ == "__main__":
    import sys
    spec = json.load(open(os.path.join(D, "daq_node.spec.json")))
    refs = {p["ref"] for p in spec["parts"]}
    print("missing", sorted(refs - set(B)), "extra", sorted(set(B) - refs))
    write(); print(len(B))
