"""A radio module asked to sit on a board edge must have the antenna end of its body at that edge, or past it.

Where the numbers come from: the body on F.Fab of KiCad 10's footprints ends at y = -13.1 (ESP32-C3-WROOM-02) and
-12.75 (ESP32-S3-WROOM-1); the text "Antenna" is drawn at that end. ESP-12E ends at y = -12 and draws no room beyond it.
1 mm is the limit because a part whose courtyard hugs its body is placed 0.7 mm from the edge.
The antenna may hang over the edge (Espressif's hardware design guidelines ask for that first), the pads may not: the build
must still call the placement legal, and the first pads begin 6.6 mm or more behind the antenna end, so 6 mm out is the most."""
import math
import re

TITLE = "placement: a radio module 'on the edge' has its antenna 6 to 16 mm inside the board, reported as met"
W, H = 80, 60
NEAR_MM, PAST_MM = 1.0, 6.0
WITH_ROOM = {"ESP32-C3-WROOM-02": (-13.1, "1", "9"), "ESP32-S3-WROOM-1": (-12.75, "2", "1")}
TIGHT = {"ESP-12E": (-12.0, "8", "15")}

def pose(pcb, ref):
    for block in pcb.read_text().split("\n\t(footprint ")[1:]:
        if re.search(r'"Reference" "([^"]+)"', block).group(1) == ref:
            return [float(v) for v in re.search(r"\(at ([^)]*)\)", block).group(1).split()] + [0.0]
    raise RuntimeError(f"{ref} is not on the board")

def judge(run, modules):
    inside, said, legal = {}, {}, {}
    for module, (end, vcc, gnd) in modules.items():
        for placer, edge in (("placement block", "right"), ("default placer", "top")):
            parts = [{"ref": "U1", "value": module, "footprint": f"RF_Module:{module}", "symbol": f"RF_Module:{module}"},
                     {"ref": "R1", "value": "10k", "footprint": "Resistor_SMD:R_0603_1608Metric", "symbol": "Device:R"}]
            nets = [{"name": "+3V3", "nodes": [["U1", vcc], ["R1", "1"]]}, {"name": "GND", "nodes": [["U1", gnd], ["R1", "2"]]}]
            spec = {"parts": parts, "nets": nets, "board": {"size_mm": [W, H], "fab_profile": "jlcpcb_2layer"}}
            if placer == "placement block":
                spec["placement"] = {"edges": {"U1": edge}}
            else:
                parts[0]["edge"] = edge
            pcb = run.tmp / f"{module}_{edge}.kicad_pcb"
            r = run.tool("build_pcb", {"spec": spec, "out_pcb": str(pcb), "place_board": True})
            if not pcb.exists():
                raise RuntimeError(f"no board: {str(r)[:500]}")
            x, y, rot = pose(pcb, "U1")[:3]
            t = math.radians(rot)
            at = {"right": W - (x + end * math.sin(t)), "top": y + end * math.cos(t)}[edge]
            inside[f"{module}, {placer}"], legal[f"{module}, {placer}"] = round(at, 2), r["placement"]["legal"]
            for row in r["placement"].get("constraints") or []:
                said[f"{module}, {row['constraint']}"] = row["met"]
    return {"fixed": all(-PAST_MM <= v <= NEAR_MM for v in inside.values()) and all(legal.values()),
            "measured": {"antenna_end_inside_board_mm": inside, "met": said, "legal": legal},
            "want": f"the antenna end of the body at most {NEAR_MM:g} mm inside the edge and {PAST_MM:g} mm past it, placement legal"}

def check(run):
    return judge(run, WITH_ROOM)

def control(run):
    return judge(run, TIGHT)
