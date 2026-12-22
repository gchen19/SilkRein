"""Section 5's escape table: tracks between balls / between vias, and how a ball gets a via.

Uses the product's own fit checks (``bga_escape``). Run with ``kicad_mcp/.venv/bin/python``.
"""
from silkroute.layout.authoring.pcb import bga_escape as be

PITCH_LAND = [(1.27, 0.60), (1.0, 0.45), (0.8, 0.40), (0.65, 0.30), (0.5, 0.25), (0.4, 0.20)]
# track, clearance, via, drill, hole-to-hole
RULES = {
    "0.20/0.15, 0.60/0.30": (0.20, 0.15, 0.60, 0.30, 0.50),
    "0.127/0.127, 0.56/0.30": (0.127, 0.127, 0.56, 0.30, 0.50),
    "0.10/0.10, 0.45/0.20": (0.10, 0.10, 0.45, 0.20, 0.50),
    "0.09/0.09, 0.30/0.15": (0.09, 0.09, 0.30, 0.15, 0.25),
    "0.09/0.09, laser 0.20/0.10": (0.09, 0.09, 0.20, 0.10, 0.25),
}
HOLE_CLEARANCE = 0.20

for pitch, land in PITCH_LAND:
    cells = []
    for track, clr, via, drill, h2h in RULES.values():
        rs = {"track": track, "clearance": clr, "via": via, "drill": drill,
              "hole_clearance": HOLE_CLEARANCE, "hole_to_hole": h2h}
        dog, vip = be._fit("dogbone", pitch, land, rs), be._fit("via_in_pad", pitch, land, rs)
        how = "dogbone" if dog["fits"] else "via-in-pad only" if vip["fits"] else "none"
        between = be.tracks_between_vias(pitch, via=via, drill=drill, track=track,
                                         clearance=clr, hole_clearance=HOLE_CLEARANCE)
        cells.append(f"{be._tracks(pitch - land, track, clr)} / "
                     f"{between}, {how} "
                     f"({dog['margin_mm']:+.3f}, {vip['margin_mm']:+.3f})")
    print(pitch, land, " | ".join(cells))
