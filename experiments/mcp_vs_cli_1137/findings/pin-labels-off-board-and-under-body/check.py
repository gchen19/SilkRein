"""Pin labels (silk_label_pins / label_pins) on three common parts with free board beside each: a pin header 2.5 mm from
the right edge, a screw terminal, and a push button with two pads per contact. Is each label on the board, clear of
the part's outline, readable once the part is fitted, and beside the pin it names? The button's two pads per contact may
carry one label or two: both are accepted, and only counted."""
import json
import shutil

import measure as M

TITLE = "Pin labels run off the board, and lie on the part's own outline or under its body, although there is room beside it"
SPEC = {"parts": [
    {"ref": "J1", "value": "CONN", "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical", "symbol": "Connector_Generic:Conn_01x04", "pcb_at_mm": [27.5, 6]},
    {"ref": "J2", "value": "PWR", "footprint": "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-2-5.08_1x02_P5.08mm_Horizontal", "symbol": "Connector:Screw_Terminal_01x02", "pcb_at_mm": [8, 20]},
    {"ref": "SW1", "value": "RST", "footprint": "Button_Switch_SMD:SW_SPST_PTS810", "symbol": "Switch:SW_Push", "pcb_at_mm": [9, 7], "label_pins": True}],
    "nets": [{"name": "VBAT", "nodes": [["J1", "1"], ["J2", "1"]]}, {"name": "SDA", "nodes": [["J1", "2"]]},
             {"name": "RESET", "nodes": [["J1", "3"], ["SW1", "1"]]}, {"name": "GND", "nodes": [["J1", "4"], ["J2", "2"], ["SW1", "2"]]}],
    "board": {"size_mm": [30, 30]}}
WANT = {("J1", "VBAT"), ("J1", "SDA"), ("J1", "RESET"), ("J1", "GND"), ("J2", "VBAT"), ("J2", "GND"), ("SW1", "RESET"), ("SW1", "GND")}
# every label with its height, the part and net of the nearest pad, and whether its middle is inside a part's F.Fab body
READ = """import json,sys,pcbnew
b=pcbnew.LoadBoard(sys.argv[1]); e=b.GetBoardEdgesBoundingBox(); fps=list(b.GetFootprints()); o=[]
def box(f):
    r=None
    for g in f.GraphicalItems():
        if b.GetLayerName(g.GetLayer())=="F.Fab" and not isinstance(g,pcbnew.PCB_TEXT):
            q=g.GetBoundingBox(); r=q if r is None else (r.Merge(q),r)[1]
    return r
bodies=[box(f) for f in fps]
for t in [*b.GetDrawings(),*[g for f in fps for g in f.GraphicalItems()]]:
    if not isinstance(t,pcbnew.PCB_TEXT) or not b.GetLayerName(t.GetLayer()).startswith("F.Silk") or not t.IsVisible(): continue
    q=t.GetBoundingBox(); c=q.GetCenter()
    _,near,net=min(((p.GetPosition()-c).EuclideanNorm(),f.GetReference(),p.GetNetname()) for f in fps for p in f.Pads())
    o.append({"text":t.GetText(),"part":near,"net":net,"height":t.GetTextHeight()/1e6,"off":not e.Contains(q),"under":any(x is not None and x.Contains(c) for x in bodies)})
print("@@"+json.dumps(o))"""
FIX = """import sys,pcbnew
b=pcbnew.LoadBoard(sys.argv[1]); at=lambda x,y: pcbnew.VECTOR2I(int(x*1e6),int(y*1e6))
for t in list(b.GetDrawings()):
    if isinstance(t,pcbnew.PCB_TEXT): b.Delete(t)
def put(s,x,y,a=0):
    t=pcbnew.PCB_TEXT(b); t.SetText(s); t.SetLayer(pcbnew.F_SilkS); t.SetTextSize(at(.8,.8)); t.SetTextThickness(100000); t.SetTextAngleDegrees(a); t.SetTextPos(at(x,y)); b.Add(t)
for i,s in enumerate(("VBAT","SDA","RESET","GND")): put(s,23.6,6+2.54*i)
put("VBAT",8,27,90); put("GND",13.08,27,90); put("RESET",4.1,5.925); put("GND",4.9,8.075)
b.Save(sys.argv[2])"""

def build(run):
    r = run.tool("build_project", {"spec": SPEC, "out_dir": str(run.tmp / "p"), "project_name": "x", "schematic": False, "silk_label_pins": "connectors"})
    if "_error" in r:
        raise RuntimeError(r["_error"][:500])
    return run.tmp / "p" / "x.kicad_pcb"

def judge(run, pcb):
    d = run.tmp / "j"; d.mkdir(); b = d / "x.kicad_pcb"; shutil.copy(pcb, b)
    p = json.loads(pcb.with_suffix(".kicad_pro").read_text())
    p.setdefault("board", {}).setdefault("design_settings", {}).setdefault("rule_severities", {}).update(silk_over_copper="warning", silk_overlap="warning")
    b.with_suffix(".kicad_pro").write_text(json.dumps(p))
    run.kicad("pcb", "drc", "--format", "json", "--severity-all", "-o", d / "drc.json", b)
    names = [f"'{n['name']}'" for n in SPEC["nets"]]
    rows = [v for v in json.loads((d / "drc.json").read_text())["violations"] if v["type"] in ("silk_overlap", "silk_over_copper")
            and any(n in i["description"] and "Silk" in i["description"] for i in v["items"] for n in names)]
    labels = [t for t in json.loads(M.run([M.kpy(), "-c", READ, b])[1].split("@@")[1]) if f"'{t['text']}'" in names]
    seen = [(t["part"], t["text"]) for t in labels]
    m = {"labels": len(labels), "off_the_board": sum(t["off"] for t in labels), "drc_rows_on_outline_or_pad": len(rows), "under_a_body": sum(t["under"] for t in labels),
         "beside_another_pin_or_tiny": sum(t["net"] != t["text"] or t["height"] < 0.79 for t in labels), "missing": sorted(f"{a} {t}" for a, t in WANT - set(seen))}
    return {"fixed": not any(v for k, v in m.items() if k != "labels"), "measured": m,
            "want": "each of the 8 contacts labelled beside its pin, on the board, clear of outlines, pads and bodies. "
                    "2026-12-29: 10 labels, 4 off the board, 2 under the terminal's body, 5 DRC rows"}

def check(run):
    return judge(run, build(run))

def control(run):
    """The same board, the labels placed by hand."""
    pcb = build(run); M.run([M.kpy(), "-c", FIX, pcb, run.tmp / "fixed.kicad_pcb"]); shutil.copy(run.tmp / "fixed.kicad_pcb", pcb)
    return judge(run, pcb)
