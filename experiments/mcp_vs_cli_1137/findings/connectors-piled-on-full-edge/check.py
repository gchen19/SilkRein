"""Three connectors where the left edge has room for two and the board's other edges are free."""
import re

TITLE = "placer: connectors with no edge given all go to the left edge, on top of each other when it is full"
HDR = "Connector_PinHeader_2.54mm:PinHeader_1x06_P2.54mm_Vertical"  # courtyard 16.3 mm long: three need 49 mm
REFS = ["J1", "J2", "J3"]
EDGE_MM = 2.0  # from the board's edge to the connector's courtyard

def sentences(x):
    """Every text anywhere in the answer, each on its own."""
    if isinstance(x, dict):
        x = list(x.values())
    return [s for y in x for s in sentences(y)] if isinstance(x, list) else [x] if isinstance(x, str) else []

def build(run, name, height, say):
    spec = {"board": {"layers": 2, "size_mm": [60, height]},
            "parts": [{"ref": r, "value": r, "footprint": HDR, **say} for r in REFS],
            "nets": [{"name": f"N{i}", "nodes": [[r, str(i)] for r in REFS]} for i in range(1, 7)]}
    r = run.tool("build_project", {"spec": spec, "out_dir": str(run.tmp / name), "project_name": "b", "place_board": True, "schematic": False})
    said, at = sentences(r), {}
    if list((run.tmp / name).glob("*.kicad_pcb")):  # any netlist will do: it only adds pin types, which are not read here
        at = {k: [v["side"], v["gap_mm"]] for k, v in run.measure(run.tmp / name, "b2_sensor")["geom"]["connectors"].items()}
    return {"legal": bool(r.get("ok")) and bool((r.get("placement") or {}).get("legal")), "stands_at": at,
            "names_the_full_edge": any(re.search(r"\bleft\b", s) and re.search(r"\bedge", s) and re.search(r"\bJ[123]\b", s)
                                       and re.search(r"\b(room|full|fits?|long|short|needs?)\b", s) for s in said),
            "advice": next((m.group(0) for s in said if (m := re.search(r"\(the parts do not fit[^)]*\)", s))), None)}

def judge(run, height):
    free = build(run, "free", height, {"role": "edge_connector"})  # says "an edge", not which one
    told = build(run, "told", height, {"edge": "left"})            # says "left", which cannot hold
    # a connector that is quietly put somewhere else is no repair: every one stands at an edge, and at the left one when told so
    on_edge = len(free["stands_at"]) == 3 and all(gap <= EDGE_MM for _, gap in free["stands_at"].values())
    on_left = len(told["stands_at"]) == 3 and all(e == "left" and gap <= EDGE_MM for e, gap in told["stands_at"].values())
    return {"fixed": free["legal"] and on_edge and (told["legal"] and on_left or told["names_the_full_edge"]),
            "measured": {"role_edge_connector_only": free, "all_told_left": told},
            "want": "edge not given: a legal board with each at an edge; all told left: a legal board with all at the left, or an answer that names the full edge and a connector"}

def check(run):
    return judge(run, 40)

def control(run):
    """The same parts on a board tall enough for all three on one edge."""
    return judge(run, 70)
