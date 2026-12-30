"""A screw terminal asked to sit on a board edge must have its wire openings facing off the board.

Where the numbers come from: in KiCad 10's 3D models of these families the wire openings are on the footprint's
+y side (seen with `kicad-cli pcb render --side front` on a row of them at rotation 0; the other side is a blank wall).
So +y must point off the board: 270 on the left edge, 90 right, 180 top, 0 bottom.
A vertical pin header has no opening and lies along its edge, today and after a repair: a rule "+y out for every
connector" would stand it on end."""
import math
import re

TITLE = "placement: a screw terminal on the left or top edge is turned with its wire openings into the board"
OUT = {"left": (-1, 0), "right": (1, 0), "top": (0, -1), "bottom": (0, 1)}
PHOENIX = "TerminalBlock_Phoenix:TerminalBlock_Phoenix_"
TERMINALS = {"MKDS-1,5": PHOENIX + "MKDS-1,5-3-5.08_1x03_P5.08mm_Horizontal",
             "MKDS-3 two-way": PHOENIX + "MKDS-3-2-5.08_1x02_P5.08mm_Horizontal",
             "PT-1,5": PHOENIX + "PT-1,5-3-5.0-H_1x03_P5.00mm_Horizontal"}
# opening on +y too, and far enough from the pins that today's rule sees it
SIDE_ENTRY = {"JST PH": "Connector_JST:JST_PH_S2B-PH-K_1x02_P2.00mm_Horizontal",
              "HB9500": "TerminalBlock_Ningbo-Kagnex:TerminalBlock_Ningbo-Kagnex_HB9500_1x03_P9.5mm"}
HEADER = ("pin header", "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical")  # its row runs along y

def poses(pcb):
    out = {}
    for block in pcb.read_text().split("\n\t(footprint ")[1:]:
        ref = re.search(r'"Reference" "([^"]+)"', block).group(1)
        out[ref] = [float(v) for v in re.search(r"\(at ([^)]*)\)", block).group(1).split()] + [0.0]
    return out

def judge(run, footprints):
    wanted, parts = {}, []
    for name, fp in [*footprints.items(), HEADER]:
        for edge in OUT:
            ref = f"J{len(parts) + 1}"
            wanted[ref] = (name, edge)
            parts.append({"ref": ref, "value": name, "footprint": fp, "symbol": "Connector:Screw_Terminal_01x02"})
    nets = [{"name": n, "nodes": [[p["ref"], pin] for p in parts]} for n, pin in (("A", "1"), ("B", "2"))]
    wrong, seen = [], 0
    for placer in ("placement block", "default placer"):
        spec = {"parts": [dict(p) for p in parts], "nets": nets, "board": {"size_mm": [160, 160]}}
        if placer == "placement block":
            spec["placement"] = {"edges": {r: e for r, (_, e) in wanted.items()}}
        else:
            for p in spec["parts"]:
                p["edge"] = wanted[p["ref"]][1]
        pcb = run.tmp / f"{placer.split()[0]}.kicad_pcb"
        r = run.tool("build_pcb", {"spec": spec, "out_pcb": str(pcb), "place_board": True})
        if not pcb.exists():
            raise RuntimeError(f"no board: {str(r)[:500]}")
        at = poses(pcb)
        for ref, (name, edge) in wanted.items():
            turn = math.radians(at[ref][2])
            mouth = (math.sin(turn), math.cos(turn))  # where the footprint's +y points on the board
            seen += 1
            outward = mouth[0] * OUT[edge][0] + mouth[1] * OUT[edge][1]
            if abs(outward) > 0.01 if name == HEADER[0] else outward < 0.99:
                wrong.append(f"{placer}: {name} {edge} at {at[ref][2]:g}")
    return {"fixed": not wrong, "measured": {"wrong": len(wrong), "of": seen, "which": wrong},
            "want": "every opening points off its edge: rotation 270 left, 90 right, 180 top, 0 bottom; a pin header lies along its edge"}

def check(run):
    return judge(run, TERMINALS)

def control(run):
    return judge(run, SIDE_ENTRY)
