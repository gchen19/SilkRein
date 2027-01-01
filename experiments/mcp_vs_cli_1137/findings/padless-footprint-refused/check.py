"""KiCad's own mounting hole as a part: a symbol without pins, a footprint without numbered pads.
Wanted: it is on the sheet and on the board, and KiCad's parity test finds no part missing on either side.
A net on a pad that the hole does not have must stay a refusal that names the part."""
import json
import re

TITLE = "a stock footprint without numbered pads (mounting hole) is refused as a part, so holes cannot be in schematic and board together"
HDR = "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"

def judge(run, footprint, symbol):
    out = run.tmp / "p"; out.mkdir(); pcb = out / "p.kicad_pcb"
    spec = {"parts": [*({"ref": r, "value": r, "footprint": HDR, "symbol": "Connector_Generic:Conn_01x02"} for r in ("J1", "J2")),
                      {"ref": "H1", "value": "M3", "footprint": footprint, "symbol": symbol, "pcb_at_mm": [6, 6]}],
            "nets": [{"name": "+5V", "nodes": [["J1", "1"], ["J2", "1"]]}, {"name": "GND", "nodes": [["J1", "2"], ["J2", "2"]]}],
            "board": {"size_mm": [50, 30], "layers": 2, "fab_profile": "jlcpcb_2layer"}}
    b = run.tool("build_project", {"spec": spec, "out_dir": str(out), "project_name": "p", "place_board": True})
    want = "H1 is on the sheet and on the board with its 3.2 mm hole (today the build is refused: 'parsed but has no numbered pads', 2026-12-29)"
    if not pcb.exists():
        why = str(b.get("reason") or b.get("error") or b.get("_error"))
        assert "H1" in why, b  # refused for another reason: this check would prove nothing
        return {"fixed": False, "measured": {"refused": b.get("error"), "says": re.sub(r"\s*\S*/\S*\.kicad_mod", " <library file>", why)[:260]}, "want": want}
    run.kicad("pcb", "drc", "--schematic-parity", "--severity-all", "--format", "json", "-o", run.tmp / "o.json", pcb)
    parity = [v["type"] for v in json.loads((run.tmp / "o.json").read_text())["schematic_parity"] if v["type"] in ("extra_footprint", "missing_footprint")]
    on_sheet = any('"Reference" "H1"' in p.read_text() for p in out.glob("*.kicad_sch"))
    on_board, hole = '"Reference" "H1"' in pcb.read_text(), "(drill 3.2)" in pcb.read_text()
    wired = {**spec, "nets": [*spec["nets"][:1], {"name": "GND", "nodes": [["J1", "2"], ["J2", "2"], ["H1", "2"]]}]}
    w = run.tool("build_project", {"spec": wired, "out_dir": str(run.tmp / "w"), "project_name": "w", "place_board": True})
    refused = not w.get("ok") and "H1" in json.dumps([w.get("reason"), w.get("error"), w.get("_error")]) and not (run.tmp / "w" / "w.kicad_pcb").exists()
    return {"fixed": on_sheet and on_board and hole and not parity and refused,
            "measured": {"on the sheet": on_sheet, "on the board": on_board, "3.2 mm hole": hole, "parity": parity, "a net on a missing pad is refused": refused}, "want": want}

def check(run):
    return judge(run, "MountingHole:MountingHole_3.2mm_M3", "Mechanical:MountingHole")

def control(run):  # the same hole with a copper ring has pad number 1 and is accepted
    return judge(run, "MountingHole:MountingHole_3.2mm_M3_Pad", "Mechanical:MountingHole_Pad")
