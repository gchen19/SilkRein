"""Five parts at given positions, all legal, with free board all round. The library puts each reference 1.43 mm above
an 0603, which here is on the pads of the next resistor. Is any reference printed on a pad, on an outline or on another
reference? Judged by KiCad's DRC with its silkscreen checks on (a build switches one of them off)."""
import json
import shutil

import measure as M

TITLE = "Board references stay where the library drew them: on the neighbour's pads and outlines, although there is room"
R, C, U = "Resistor_SMD:R_0603_1608Metric", "Capacitor_SMD:C_0603_1608Metric", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"
SPEC = {"parts": [
    {"ref": "U1", "value": "LM358", "footprint": U, "symbol": "Amplifier_Operational:LM358", "pcb_at_mm": [10, 10]},
    {"ref": "R1", "value": "10k", "footprint": R, "symbol": "Device:R", "pcb_at_mm": [16, 8.2]},
    {"ref": "R2", "value": "10k", "footprint": R, "symbol": "Device:R", "pcb_at_mm": [16, 10]},
    {"ref": "R3", "value": "10k", "footprint": R, "symbol": "Device:R", "pcb_at_mm": [16, 11.8]},
    {"ref": "C1", "value": "100nF", "footprint": C, "symbol": "Device:C", "pcb_at_mm": [10, 14]}],
    "nets": [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"], ["U1", "3"]]},
             {"name": "B", "nodes": [["R2", "2"], ["R3", "1"], ["U1", "2"]]},
             {"name": "VCC", "nodes": [["U1", "8"], ["C1", "1"], ["R1", "2"]]},
             {"name": "GND", "nodes": [["U1", "4"], ["C1", "2"], ["R3", "2"]]}],
    "board": {"size_mm": [24, 20]}}
READ = """import json,sys,pcbnew
b=pcbnew.LoadBoard(sys.argv[1]); e=b.GetBoardEdgesBoundingBox(); o={}
for f in b.GetFootprints():
    t=f.Reference(); p=t.GetBoundingBox().GetCenter()
    o[f.GetReference()]={"at":[p.x/1e6,p.y/1e6],"on_board":e.Contains(t.GetBoundingBox()),"height":t.GetTextHeight()/1e6,"shown":t.IsVisible() and b.GetLayerName(t.GetLayer()).startswith(("F.Silk","B.Silk")),
                         "pads":[[q.GetPosition().x/1e6,q.GetPosition().y/1e6] for q in f.Pads()]}
print("@@"+json.dumps(o))"""
MOVE = """import json,sys,pcbnew
b=pcbnew.LoadBoard(sys.argv[1])
for f in b.GetFootprints():
    x,y=json.loads(sys.argv[3])[f.GetReference()]; f.Reference().SetTextPos(pcbnew.VECTOR2I(int(x*1e6),int(y*1e6)))
b.Save(sys.argv[2])"""

def build(run, name, **extra):
    r = run.tool("build_project", {"spec": SPEC, "out_dir": str(run.tmp / name), "project_name": "x", "schematic": False, **extra})
    return None if "_error" in r else run.tmp / name / "x.kicad_pcb"

def judge(run, pcb):
    d = run.tmp / f"judge_{pcb.parent.name}"; d.mkdir(exist_ok=True); b = d / "x.kicad_pcb"; shutil.copy(pcb, b)
    p = json.loads(pcb.with_suffix(".kicad_pro").read_text())
    p.setdefault("board", {}).setdefault("design_settings", {}).setdefault("rule_severities", {}).update(silk_over_copper="warning", silk_overlap="warning", silk_edge_clearance="warning")
    b.with_suffix(".kicad_pro").write_text(json.dumps(p))
    run.kicad("pcb", "drc", "--format", "json", "--severity-all", "-o", d / "drc.json", b)
    rows = [v for v in json.loads((d / "drc.json").read_text())["violations"]
            if v["type"].startswith("silk") and any(i["description"].startswith("Reference field") for i in v["items"])]
    parts = json.loads(M.run([M.kpy(), "-c", READ, b])[1].split("@@")[1])
    def near(ref):  # the part whose pad is nearest to the text
        x, y = parts[ref]["at"]
        return min((min((x - a) ** 2 + (y - c) ** 2 for a, c in q["pads"]), k) for k, q in parts.items())[1]
    return {"on_a_pad": sum(v["type"] == "silk_over_copper" for v in rows), "on_other_silk_or_edge": sum(v["type"] != "silk_over_copper" for v in rows),
            "not_printed": sorted(k for k, q in parts.items() if not q["shown"]), "beside_another_part": sorted(k for k, q in parts.items() if q["shown"] and near(k) != k),
            # KiCad has no row for a text wholly outside the outline; 0.8 mm is its smallest silkscreen text by default
            "off_board_or_tiny": sorted(k for k, q in parts.items() if q["shown"] and not (q["on_board"] and q["height"] >= 0.79))}

def result(measured):
    return {"fixed": all(not any(m.values()) for m in measured.values()), "measured": measured,
            "want": "every reference printed at 0.8 mm or more, on the board, beside its own part, clear of pads, outlines and other references. "
                    "2026-12-29: 4 rows on pads and 3 on outlines, with the placer off and on"}

def check(run):
    out = {}
    for name, extra in {"positions_given": {}, "placer_on": {"place_board": True}}.items():
        m = judge(run, build(run, name, **extra))
        if any(m.values()):  # the library's silk pass, should it become an option of the tool
            pcb = build(run, name + "_ladder", silk_ladder=True, **extra)
            m = min(m, judge(run, pcb), key=lambda q: sum(bool(v) for v in q.values())) if pcb else m
        out[name] = m
    return result(out)

def control(run):
    """The same board with the references placed by hand."""
    pcb = build(run, "hand"); moved = run.tmp / "moved.kicad_pcb"
    M.run([M.kpy(), "-c", MOVE, pcb, moved, json.dumps({"U1": [10, 6.4], "R1": [18.8, 8.2], "R2": [18.8, 10], "R3": [18.8, 11.8], "C1": [10, 15.6]})])
    shutil.copy(moved, pcb)
    return result({"by_hand": judge(run, pcb)})
