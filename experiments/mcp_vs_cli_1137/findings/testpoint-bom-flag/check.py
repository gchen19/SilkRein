"""KiCad marks a part that is only copper "Exclude from bill of materials": a solder jumper on its symbol and on its
footprint, a bare test pad on its footprint only. The build writes every symbol as a part to buy, so KiCad reports that
board and schematic differ, and the solder jumper is on the bill of materials. For the test pad either side may give way."""
import json

TITLE = "build_project: every symbol is written as a part to buy, also a solder jumper and a bare test pad that KiCad marks as not"

def judge(run, test_point, not_bought=()):
    """``not_bought``: extra parts that KiCad's own symbol and footprint both keep off the bill of materials."""
    s = {"parts": [{"ref": "R1", "value": "10k", "footprint": "Resistor_SMD:R_0603_1608Metric", "symbol": "Device:R"},
                   {"ref": "TP1", "value": "SIG", "footprint": test_point, "symbol": "Connector:TestPoint"},
                   {"ref": "TP2", "value": "GND", "footprint": test_point, "symbol": "Connector:TestPoint"}, *not_bought],
         "nets": [{"name": "SIG", "nodes": [["R1", "1"], ["TP1", "1"], *([p["ref"], "1"] for p in not_bought)]},
                  {"name": "GND", "nodes": [["R1", "2"], ["TP2", "1"], *([p["ref"], "2"] for p in not_bought)]}]}
    d = run.tool("build_project", {"spec": s, "out_dir": str(run.tmp / "p"), "project_name": "p"})
    if not d.get("ok"):
        raise RuntimeError(f"the build failed: {str(d)[:300]}")
    out = run.tmp / "drc.json"
    run.kicad("pcb", "drc", "--schematic-parity", "--severity-all", "--format", "json", "-o", out, run.tmp / "p" / "p.kicad_pcb")
    run.kicad("sch", "export", "bom", "-o", run.tmp / "bom.csv", run.tmp / "p" / "p.kicad_sch")
    rows = [x["items"][0]["description"] for x in json.loads(out.read_text())["schematic_parity"] if x["type"] == "footprint_symbol_mismatch"]
    bom = (run.tmp / "bom.csv").read_text()
    if "R1" not in bom:
        raise RuntimeError(f"no bill of materials: {bom[:200]}")
    listed = [p["ref"] for p in s["parts"] if f'"{p["ref"]}' in bom or f',{p["ref"]}' in bom]
    return {"fixed": not rows and not any(p["ref"] in listed for p in not_bought), "measured": {"flags_differ": rows, "in_schematic_bom": listed},
            "want": "KiCad's own comparison finds the same flags on symbol and footprint, and no solder jumper is on the bill of materials"}

def check(run):
    return judge(run, "TestPoint:TestPoint_Pad_D1.5mm", [{"ref": "JP1", "value": "ADDR", "symbol": "Jumper:SolderJumper_2_Open",
                                                          "footprint": "Jumper:SolderJumper-2_P1.3mm_Open_RoundedPad1.0x1.5mm"}])

def control(run):
    """Test points that are parts to buy: wire loops, whose footprint is not marked."""
    return judge(run, "TestPoint:TestPoint_Loop_D2.50mm_Drill1.0mm")
