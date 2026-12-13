"""Deterministic, overlap-checked floorplans for the two asset-tag variants.

Every part is hard-locked, so the board is exactly what is written here and the
RF geometry is not at the mercy of a wirelength objective. ``check()`` asserts
courtyard separation per side and containment in the outline BEFORE emission, so
a bad layout fails here rather than 200 DRC violations later.
"""
from __future__ import annotations

# Courtyard boxes relative to the footprint origin: (x0, y0, x1, y1).
# Measured from the actual .kicad_mod files (F.CrtYd where present).
BOX = {
    "ANNA":     (-3.25, -3.25,  3.25,  3.25),
    "ANT_L":    (-12.30, -5.60,  3.20,  0.35),   # courtyard
    "ANT_CU":   (-11.85, -5.15,  2.55,  0.25),   # radiating F.Cu copper only
    "BUZZ":     (-5.25, -4.75,  5.25,  4.75),
    "BATT":     (-15.85, -9.80, 15.85, 11.10),
    "XTAL":     (-2.00, -1.15,  2.00,  1.15),
    "SW":       (-2.85, -1.85,  2.85,  1.85),
    "HDR5":     (-1.55, -1.14,  1.55,  6.22),
    "SOT23":    (-1.93, -1.70,  1.93,  1.70),
    "0402":     (-1.00, -0.55,  1.00,  0.55),
    "0603":     (-1.50, -0.70,  1.50,  0.70),
    "0805":     (-1.80, -0.90,  1.80,  0.90),
    "MH":       (-1.60, -1.60,  1.60,  1.60),
}

# ref -> box key, for the overlap check
KIND = {
    "U1": "ANNA", "E1": "ANT_L", "BZ1": "BUZZ", "BT1": "BATT",
    "SW1": "SW", "J1": "HDR5", "Q1": "SOT23", "MH1": "MH",
    "C1": "0402", "R1": "0402", "R3": "0402",
    "R4": "0402", "R5": "0402", "R6": "0402", "R7": "0402",
    "C10": "0402", "C11": "0402", "L1": "0402",
    "C2": "0805", "D1": "0603", "D2": "0603", "D3": "0603",
}

# ---------------------------------------------------------------------------
# Variant A: internal (in-SiP) antenna. Module hard into the top-left corner
# (UBX-18009821 sec 3.2.1). No RF parts on the carrier; the top-left corner
# region is kept clear of other parts for the u-blox ground pattern.
# ---------------------------------------------------------------------------
BOARD_INT = (40.0, 34.0)
PLACE_INT = {
    "U1":  (5.00,  5.00, 0.0, "F.Cu"),
    # sounder + its low-side FET, top-right
    "BZ1": (30.00,  7.00, 0.0, "F.Cu"),
    "Q1":  (14.00, 13.50, 0.0, "F.Cu"),
    "R3":  (19.00, 12.60, 0.0, "F.Cu"),
    "R4":  (19.00, 15.40, 0.0, "F.Cu"),
    # module supply decoupling, below the module
    "C1":  (4.50, 12.60, 0.0, "F.Cu"),
    "C2":  (9.00, 12.60, 0.0, "F.Cu"),
    "R1":  (24.00, 13.50, 0.0, "F.Cu"),
    # user IO along the bottom
    "SW1": (5.50, 20.50, 0.0, "F.Cu"),
    "J1":  (12.50, 19.00, 0.0, "F.Cu"),
    "D1":  (19.00, 20.50, 0.0, "F.Cu"),
    "R5":  (23.00, 20.50, 0.0, "F.Cu"),
    "D2":  (27.00, 20.50, 0.0, "F.Cu"),
    "R6":  (31.00, 20.50, 0.0, "F.Cu"),
    "D3":  (19.00, 24.50, 0.0, "F.Cu"),
    "R7":  (23.00, 24.50, 0.0, "F.Cu"),
    "MH1": (37.80,  3.00, 0.0, "F.Cu"),
    # coin cell on the BACK, clear of the antenna corner
    "BT1": (20.00, 22.00, 0.0, "B.Cu"),
}

# ---------------------------------------------------------------------------
# Variant B: carrier PCB antenna. Straight right-to-left RF chain along the top
# edge: U1.ANT -> C10 (shunt) -> L1 (series) -> C11 (shunt) -> E1 feed.
# U1's ANT pad is at local (-2.84, +0.70), i.e. it exits LEFT toward E1.
# Spacing accounts for the antenna copper reaching +2.55 mm past its feed pad.
# ---------------------------------------------------------------------------
BOARD_PCB = (60.0, 34.0)
PLACE_PCB = {
    # RF chain, monotonic right-to-left along y = 8.90:
    #   U1.6 (32.66) -> C10.1 (29.50) -> L1.1 (26.53) | L1.2 (25.47) -> C11.1 (22.50) -> E1.1 (17.00)
    #
    # Orientation is load-bearing, not cosmetic:
    #  * the SHUNT caps are rotated 270 deg so only their RF pad sits on the line
    #    and the GND pad points off it (down, toward the pour). Left flat at 0 deg
    #    they were INLINE, putting each cap's GND pad between U1 and its own RF
    #    pad — a straight feed would have run over a grounded pad. 270 and not 90:
    #    at 90 the rotation maps pad 2 onto the line, i.e. GND on the RF path,
    #    which is the same defect mirrored.
    #  * L1 is rotated 180 deg so pad 1 (RF_FEED) faces U1. At 0 deg the series
    #    inductor was reversed end-for-end, so RF_FEED had to run past L1's own
    #    RF_ANT pad to reach it.
    #  * y is offset by half a 0402 pad pitch (8.90 + 0.53) so each rotated
    #    shunt's pad 1 lands exactly on the y = 8.90 feed line.
    "E1":  (17.00,  8.20, 0.0, "F.Cu"),   # copper x[5.15,19.55] y[3.05,8.45]
    "C11": (22.50,  9.43, 270.0, "F.Cu"), # p1 RF_ANT on the line, p2 GND below
    "L1":  (26.00,  8.90, 180.0, "F.Cu"),  # p1 RF_FEED faces U1
    "C10": (29.50,  9.43, 270.0, "F.Cu"), # p1 RF_FEED on the line, p2 GND below
    "U1":  (35.50,  8.20, 0.0, "F.Cu"),   # ANT pad at (32.66, 8.90) -> C10
    # supply decoupling
    "C1":  (35.00, 13.00, 0.0, "F.Cu"),
    "C2":  (39.50, 13.00, 0.0, "F.Cu"),
    "R1":  (44.00, 13.00, 0.0, "F.Cu"),
    # sounder + FET, right side
    "BZ1": (52.00, 12.00, 0.0, "F.Cu"),
    "Q1":  (48.00, 20.00, 0.0, "F.Cu"),
    "R3":  (53.00, 19.00, 0.0, "F.Cu"),
    "R4":  (53.00, 21.50, 0.0, "F.Cu"),
    # user IO along the bottom, all right of the antenna keepout
    "SW1": (25.00, 20.50, 0.0, "F.Cu"),
    "J1":  (32.00, 19.00, 0.0, "F.Cu"),
    "D1":  (25.00, 28.50, 0.0, "F.Cu"),
    "R5":  (29.00, 28.50, 0.0, "F.Cu"),
    "D2":  (33.00, 28.50, 0.0, "F.Cu"),
    "R6":  (37.00, 28.50, 0.0, "F.Cu"),
    "D3":  (41.00, 28.50, 0.0, "F.Cu"),
    "R7":  (45.00, 28.50, 0.0, "F.Cu"),
    "MH1": (56.50,  3.00, 0.0, "F.Cu"),
    # Coin cell on the BACK, pushed right so NO battery metal sits behind the
    # antenna -- a ground/metal object behind a PCB antenna detunes and blinds it.
    "BT1": (40.00, 22.00, 0.0, "B.Cu"),
}

# Region that must stay free of copper pour on BOTH layers for variant B.
#
# Antenna copper is x[5.15, 19.55], y[3.05, 8.45]. The right edge is NOT free
# choice: E1 pad 2 (the antenna's ground pad, at x = 19.1) is its counterpoise
# and MUST be tied to the ground plane. An earlier keepout of x < 21.5 swallowed
# that pad, so the pour could not reach it and DRC reported
#   Zone [GND] on F.Cu  <->  PTH pad 2 [GND] of E1
# as an unroutable missing connection — i.e. an antenna with no ground reference.
# So the pour boundary is placed just LEFT of the ground pad: the plane stops
# under the radiating meander but still lands on pad 2.
ANT_KEEPOUT_PCB = (0.0, 0.0, 18.6, 13.0)


def boxes(place: dict, clearance: float = 0.0):
    out = []
    for ref, (x, y, rot, layer) in place.items():
        k = KIND.get(ref)
        if k is None:
            continue
        x0, y0, x1, y1 = BOX[k]
        if rot in (90.0, 270.0):
            x0, y0, x1, y1 = y0, x0, y1, x1
        out.append((ref, layer,
                    x + x0 - clearance, y + y0 - clearance,
                    x + x1 + clearance, y + y1 + clearance))
    return out


def check(place: dict, board: tuple[float, float], *, clearance: float = 0.20,
          edge_margin: float = 0.30, ant_keepout=None) -> list[str]:
    """Return a list of problems; empty means the floorplan is geometrically sound."""
    problems = []
    W, H = board
    bs = boxes(place, clearance=0.0)
    # containment
    for ref, layer, x0, y0, x1, y1 in bs:
        if x0 < edge_margin or y0 < edge_margin or x1 > W - edge_margin or y1 > H - edge_margin:
            problems.append(f"{ref} outside board+margin: "
                            f"[{x0:.2f},{y0:.2f},{x1:.2f},{y1:.2f}] vs {W}x{H}")
    # pairwise overlap, per side
    for i in range(len(bs)):
        for j in range(i + 1, len(bs)):
            ra, la, ax0, ay0, ax1, ay1 = bs[i]
            rb, lb, bx0, by0, bx1, by1 = bs[j]
            if la != lb:
                continue
            if (ax0 - clearance < bx1 and bx0 - clearance < ax1
                    and ay0 - clearance < by1 and by0 - clearance < ay1):
                problems.append(f"{ra} overlaps {rb} on {la}")
    # antenna copper must not be covered by any part on either side
    if ant_keepout and "E1" in place:
        ex, ey, _, _ = place["E1"]
        cx0, cy0, cx1, cy1 = BOX["ANT_CU"]
        ax0, ay0, ax1, ay1 = ex + cx0, ey + cy0, ex + cx1, ey + cy1
        for ref, layer, x0, y0, x1, y1 in bs:
            if ref == "E1":
                continue
            if x0 < ax1 and ax0 < x1 and y0 < ay1 and ay0 < y1:
                problems.append(f"{ref} ({layer}) sits over the antenna copper "
                                f"[{ax0:.2f},{ay0:.2f},{ax1:.2f},{ay1:.2f}]")
    return problems


if __name__ == "__main__":
    for name, place, board, ko in (("int", PLACE_INT, BOARD_INT, None),
                                   ("pcb", PLACE_PCB, BOARD_PCB, ANT_KEEPOUT_PCB)):
        probs = check(place, board, ant_keepout=ko)
        print(f"== {name}  board={board[0]}x{board[1]} parts={len(place)} "
              f"-> {'CLEAN' if not probs else str(len(probs)) + ' PROBLEM(S)'}")
        for p in probs:
            print("   ", p)
