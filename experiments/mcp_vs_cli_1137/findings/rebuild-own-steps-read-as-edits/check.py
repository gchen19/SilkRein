"""Two questions with one judgement: after SilkRein's own steps a rebuild keeps no backup and speaks of no edit,
and real edits by hand of the board and of the project file, made before those same steps run, are still kept when the board is built again."""
# SIG_IN has a net class of its own: a sync that carries the class to the new net name rewrites the .kicad_pro as well
import json
from pathlib import Path

TITLE = "build_project takes compose_sheets and sync_board_to_schematic for edits by hand and leaves a .bak pair at every rebuild"
HDR = "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical"
SPEC = {"parts": [*({"ref": r, "value": r, "footprint": HDR, "symbol": "Connector_Generic:Conn_01x03", "sheet": "IO"} for r in ("J1", "J2")),
                  {"ref": "R1", "value": "27R", "footprint": "Resistor_SMD:R_0603_1608Metric", "symbol": "Device:R", "sheet": "IO"}],
        "nets": [{"name": "+5V", "nodes": [["J1", "1"], ["J2", "1"]]}, {"name": "SIG_IN", "current_a": 2.0, "nodes": [["J1", "2"], ["R1", "1"]]},
                 {"name": "SIG_OUT", "nodes": [["R1", "2"], ["J2", "2"]]}, {"name": "GND", "nodes": [["J1", "3"], ["J2", "3"]]}],
        "sheets": [{"name": "IO", "title": "IO"}], "clusters": [{"name": "io", "title": "IO", "parts": ["J1", "J2", "R1"]}],
        "board": {"size_mm": [50, 30], "layers": 2, "fab_profile": "jlcpcb_2layer"}}
NOTE = '\t(gr_text "DRAWN BY HAND" (at 125 85) (layer "F.SilkS") (uuid "0b8c1f0e-1137-4000-8000-000000000001")\n\t\t(effects (font (size 1 1) (thickness 0.15))))\n'

def judge(run, own_steps):
    out = run.tmp / "p"; out.mkdir(); (run.tmp / "spec.json").write_text(json.dumps(SPEC)); pcb = out / "p.kicad_pcb"
    comp = {"spec_path": str(run.tmp / "spec.json"), "out_dir": str(out), "project_name": "p"}
    spec = json.loads(Path(run.tool("compose_sheets", comp)["spec_as_drawn"]).read_text())
    def build():
        b = run.tool("build_project", {"spec": spec, "out_dir": str(out), "project_name": "p", "schematic": False, "place_board": True})
        assert b["ok"], b
        return [w for w in b["warnings"] if "edited outside" in w] + [str(e) for e in b.get("board_preserved") or ()]
    def after():  # the rest of the documented order
        if own_steps:
            c = run.tool("compose_sheets", comp); assert c["ok"], c
            s = run.tool("sync_board_to_schematic", {"pcb_path": str(pcb), "in_place": True, "verify": False}); assert s["ok"], s
    build(); after(); said = build(); baks = sorted(p.name.split(".")[1] for p in out.glob("*.bak"))
    t = pcb.read_text(); k = t.rindex(")"); pcb.write_text(t[:k] + NOTE + t[k:])
    pro = out / "p.kicad_pro"; d = json.loads(pro.read_text()); d["text_variables"] = {"SET_BY_HAND": "1137"}; pro.write_text(json.dumps(d, indent=2))
    after(); told = build()
    def kept(name, mark):  # named by the build, and still in the file or in a copy of it
        return any(name in w for w in told) and any(mark in p.read_text(errors="replace") for p in out.glob(name + "*"))
    real = kept("p.kicad_pcb", "DRAWN BY HAND") and kept("p.kicad_pro", "SET_BY_HAND")
    return {"fixed": not said and not baks and real,
            "measured": {"backups after SilkRein's own steps": baks, "edit warnings": sum("edited outside" in w for w in said), "real edits kept and named": real},
            "want": "0 backups and 0 warnings after own steps, and real edits of both files still kept and named (today: 2 backups, 2 warnings, 2026-12-29)"}

def check(run):
    return judge(run, own_steps=True)

def control(run):
    return judge(run, own_steps=False)
