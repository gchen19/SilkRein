"""A connector whose footprint draws a "PCB Edge" line, asked to sit on an edge, must have that line on the board's edge.

Where the numbers come from: the line on Dwgs.User beside the text "PCB Edge" in KiCad 10's stock footprints:
USB4105 y = 3.675, HDMI Amphenol 10029449 y = 3.5, USB-A plug Molex 48037 x = -5.625."""
import math
import re

TITLE = "placement: an edge connector is held behind the PCB-edge line its own footprint draws"
USB_C = "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal"
# footprint: (a point of its line, the edge asked for)
PARTS = {"J1": (USB_C, (0, 3.675), "left"),
         "J2": ("Connector_USB:USB_A_Molex_48037-2200_Horizontal", (-5.625, 0), "right"),
         "J3": ("Connector_Video:HDMI_A_Amphenol_10029449-x01xLF_Horizontal", (0, 3.5), "top")}
W, H = 90, 60
NEAR_MM = 0.3  # today 1.3 to 16.3 mm; the line itself is 0

def poses(pcb):
    out = {}
    for block in pcb.read_text().split("\n\t(footprint ")[1:]:
        ref = re.search(r'"Reference" "([^"]+)"', block).group(1)
        out[ref] = [float(v) for v in re.search(r"\(at ([^)]*)\)", block).group(1).split()] + [0.0]
    return out

def behind(pose, line, edge):
    """How far inside the board the footprint's line is, in mm; negative: past the edge."""
    t = math.radians(pose[2])
    x = pose[0] + line[0] * math.cos(t) + line[1] * math.sin(t)
    y = pose[1] - line[0] * math.sin(t) + line[1] * math.cos(t)
    return round({"left": x, "right": W - x, "top": y, "bottom": H - y}[edge], 2)

def judge(run, placers):
    got, legal = {}, {}
    for placer in placers:
        parts = [{"ref": r, "value": "x", "footprint": fp, "symbol": "Connector:Conn_01x02"} for r, (fp, _, _) in PARTS.items()]
        # power and ground of each part, by its own pad names
        pads = {"J1": ("A4", "A1"), "J2": ("1", "4"), "J3": ("18", "17")}
        nets = [{"name": n, "nodes": [[r, p[i]] for r, p in pads.items()]} for i, n in enumerate(("+5V", "GND"))]
        spec = {"parts": parts, "nets": nets, "board": {"size_mm": [W, H]}}
        if placer == "placement block":
            spec["placement"] = {"edges": {r: e for r, (_, _, e) in PARTS.items()}}
        elif placer == "default placer":
            for p in parts:
                p["edge"] = PARTS[p["ref"]][2]
        else:  # posed by hand, the line on the edge
            spec["placement"] = {"fixed": {"J1": {"at_mm": [3.675, 30], "rotation_deg": 270},
                                           "J2": {"at_mm": [W + 5.625, 30], "rotation_deg": 0},
                                           "J3": {"at_mm": [45, 3.5], "rotation_deg": 180}}}
        pcb = run.tmp / f"{placer.split()[0]}.kicad_pcb"
        r = run.tool("build_pcb", {"spec": spec, "out_pcb": str(pcb), "place_board": True})
        if not pcb.exists():
            raise RuntimeError(f"no board: {str(r)[:500]}")
        at, legal[placer] = poses(pcb), r["placement"]["legal"]
        got[placer] = {fp.split(":")[1][:24]: behind(at[ref], line, edge) for ref, (fp, line, edge) in PARTS.items()}
    return {"fixed": all(abs(v) <= NEAR_MM for row in got.values() for v in row.values()) and all(legal.values()),
            "measured": {"line_inside_board_mm": got, "legal": legal},
            "want": f"the drawn PCB-edge line within {NEAR_MM} mm of the board edge, and the build calls the placement legal"}

def check(run):
    return judge(run, ("placement block", "default placer"))

def control(run):
    return judge(run, ("by hand",))
