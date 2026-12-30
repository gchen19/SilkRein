"""The placement verdict of a build must agree with check_placement (KiCad's DRC) for a part with a round courtyard.

Where the numbers come from: F.CrtYd of CP_Radial_D8.0mm_P3.50mm in KiCad 10 is a circle of radius 4.25 mm round x = 1.75, so it
ends at x = 6; a 0603 capacitor turned by 90 degrees is 0.73 mm half as wide and 1.48 mm half as high.
In the corner case its nearest corner is 0.1 mm outside the circle on the diagonal, 1.2 mm inside the box round the circle: a
repair that compares boxes does not pass. The control is a 2220 capacitor, a rectangle of half 3.7 x 2.95 mm."""
TITLE = "build: a legal board is reported as not legal when a fixed part with a round courtyard has a close neighbour"
ROUND = ("Capacitor_THT:CP_Radial_D8.0mm_P3.50mm", 6.0, (5.556, 4.556))
RECTANGLE = ("Capacitor_SMD:C_2220_5750Metric", 3.7, (4.53, 4.53))

def judge(run, footprint, reach, corner):
    rows = {}
    for name, (dx, dy) in {"0.1 mm apart": (reach + 0.83, 0), "0.1 mm off the corner": corner, "0.5 mm overlap": (reach + 0.23, 0)}.items():
        parts = [{"ref": "C1", "value": "100uF", "footprint": footprint, "symbol": "Device:C", "pcb_at_mm": [15, 15], "pcb_rotation_deg": 0},
                 {"ref": "C2", "value": "100nF", "footprint": "Capacitor_SMD:C_0603_1608Metric", "symbol": "Device:C",
                  "pcb_at_mm": [round(15 + dx, 3), round(15 + dy, 3)], "pcb_rotation_deg": 90}]
        nets = [{"name": "VIN", "nodes": [["C1", "1"], ["C2", "1"]]}, {"name": "GND", "nodes": [["C1", "2"], ["C2", "2"]]}]
        pcb = run.tmp / f"b{len(rows)}.kicad_pcb"
        r = run.tool("build_pcb", {"spec": {"parts": parts, "nets": nets, "board": {"size_mm": [40, 30]}},
                                   "out_pcb": str(pcb), "place_board": True})
        if not pcb.exists():
            raise RuntimeError(f"no board: {str(r)[:500]}")
        c = run.tool("check_placement", {"pcb_path": str(pcb)})
        rows[name] = {"build_says_legal": r["placement"]["legal"], "check_placement_says_legal": c["legal"],
                      "warned": [w[:60] for w in r["warnings"] if "LEGAL" in w]}
    *apart, overlap = rows.values()
    if not all(a["check_placement_says_legal"] for a in apart) or overlap["check_placement_says_legal"]:
        raise RuntimeError(f"the boards of this check are not what they should be: {rows}")
    return {"fixed": all(a["build_says_legal"] and not a["warned"] for a in apart) and not overlap["build_says_legal"], "measured": rows,
            "want": "0.1 mm apart, also in the corner: legal in both, no warning; 0.5 mm overlap: legal in neither"}

def check(run):
    return judge(run, *ROUND)

def control(run):
    return judge(run, *RECTANGLE)
