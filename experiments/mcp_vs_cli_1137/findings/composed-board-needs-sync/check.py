"""compose_sheets, then build_project(schematic=False) with nothing else said: does the board agree with the sheets beside it?
Judged by KiCad's parity test. Today two more calls are needed (compose_sheets again, sync_board_to_schematic).
One net has a slash in its name: compose_sheets writes HEAT/EN as HEAT_EN (names_on_pages), and the board must follow that too."""
import json
from pathlib import Path

TITLE = "the board built beside composed sheets does not take their net names, so the documented hand-over is four calls"
HDR = "Connector_PinHeader_2.54mm:PinHeader_1x05_P2.54mm_Vertical"
SPEC = {"parts": [*({"ref": r, "value": r, "footprint": HDR, "symbol": "Connector_Generic:Conn_01x05", "sheet": "IO"} for r in ("J1", "J2")),
                  *({"ref": r, "value": "27R", "footprint": "Resistor_SMD:R_0603_1608Metric", "symbol": "Device:R", "sheet": "IO"} for r in ("R1", "R2"))],
        "nets": [{"name": "+5V", "nodes": [["J1", "1"], ["J2", "1"]]}, {"name": "USB_D-", "nodes": [["J1", "2"], ["R1", "1"]]},
                 {"name": "USB_D+", "nodes": [["J1", "3"], ["R2", "1"]]}, {"name": "HEAT/EN", "current_a": 2.0, "nodes": [["J1", "4"], ["J2", "4"]]},
                 {"name": "MCU_DM", "nodes": [["R1", "2"], ["J2", "2"]]}, {"name": "MCU_DP", "nodes": [["R2", "2"], ["J2", "3"]]},
                 {"name": "GND", "nodes": [["J1", "5"], ["J2", "5"]]}],
        "sheets": [{"name": "IO", "title": "IO"}], "clusters": [{"name": "io", "title": "IO", "parts": ["J1", "J2", "R1", "R2"]}],
        "board": {"size_mm": [50, 30], "layers": 2, "fab_profile": "jlcpcb_2layer"}}

def judge(run, extra, spec=SPEC):
    out = run.tmp / "p"; out.mkdir(); (run.tmp / "spec.json").write_text(json.dumps(spec)); pcb = out / "p.kicad_pcb"
    c = run.tool("compose_sheets", {"spec_path": str(run.tmp / "spec.json"), "out_dir": str(out), "project_name": "p"}); assert c["ok"], c
    spec = json.loads(Path(c["spec_as_drawn"]).read_text())
    b = run.tool("build_project", {"spec": spec, "out_dir": str(out), "project_name": "p", "schematic": False, "place_board": True, **extra}); assert b["ok"], b
    run.kicad("pcb", "drc", "--schematic-parity", "--severity-all", "--format", "json", "-o", run.tmp / "o.json", pcb)
    par = json.loads((run.tmp / "o.json").read_text())["schematic_parity"]; conflicts = sum(v["type"] == "net_conflict" for v in par)
    text, pro = pcb.read_text(), json.loads(pcb.with_suffix(".kicad_pro").read_text())
    idle = [p["pattern"] for p in pro["net_settings"]["netclass_patterns"] if "*" not in p["pattern"] and f'"{p["pattern"]}"' not in text]
    return {"fixed": conflicts == 0 and not idle and len(par) == 0,
            "measured": {"net_conflict after two calls": conflicts, "parity items": len(par), "net class patterns without a net": idle, "pages in the project file": len(pro.get("sheets") or ())},
            "want": "0 parity items after compose_sheets + build_project (today 10 net_conflict, one per pad of the 5 signal nets, 2026-12-29)"}

def check(run):
    return judge(run, {})

def control(run):  # the option that already does it for names without a slash; neither compose_sheets nor the skill names it
    return judge(run, {"single_sheet_global_labels": "follow"}, json.loads(json.dumps(SPEC).replace("HEAT/EN", "HEATER")))
