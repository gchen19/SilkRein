"""A voltage follower made of one half of a dual op-amp, its output used on another sheet. The sheet draws the loop
from output to inverting input and forgets the name that joins it to the other sheet. Judged on KiCad's netlist, not on the
build's own report of it."""
import xml.etree.ElementTree as ET

TITLE = "build_project: the output of a dual op-amp's follower is open when another sheet uses it, and the build is refused"

HEADER = {"ref": "J1", "value": "IO", "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x05_P2.54mm_Vertical",
          "symbol": "Connector:Conn_01x05_Pin", "sheet": "B"}
CAP = {"ref": "C1", "value": "100nF", "footprint": "Capacitor_SMD:C_0603_1608Metric", "symbol": "Device:C", "sheet": "A"}

def judge(run, amp, nets):
    s = {"parts": [{"ref": "U1", "sheet": "A", **amp}, CAP, HEADER], "nets": [{"name": n, "nodes": p} for n, p in nets.items()]}
    # strict_net_merge=False: an open is reported in the result, the build is not refused for it
    d = run.tool("build_project", {"spec": s, "out_dir": str(run.tmp / "p"), "project_name": "p", "strict_net_merge": False})
    xml = run.tmp / "p.xml"
    run.kicad("sch", "export", "netlist", "--format", "kicadxml", "-o", xml, run.tmp / "p" / "p.kicad_sch")
    if not xml.exists():
        return {"fixed": False, "measured": {"ok": d.get("ok"), "said": str(d)[:200]}, "want": "a schematic whose netlist KiCad can write"}
    drawn = [{f"{x.get('ref')}.{x.get('pin')}" for x in n.iter("node")} for n in ET.parse(xml).iter("net")]
    pins = {n: {".".join(x) for x in p} for n, p in nets.items()}
    split = {n: [sorted(g & p) for g in drawn if g & p] for n, p in pins.items() if not any(p <= g for g in drawn)}
    joined = [sorted(n for n, p in pins.items() if g & p) for g in drawn if sum(bool(g & p) for p in pins.values()) > 1]
    return {"fixed": bool(d.get("ok")) and not split and not joined, "measured": {"ok": d.get("ok"), "open_nets": split, "shorted_nets": joined},
            "want": "KiCad's netlist of the schematic has every net of the spec in one piece, and no two of them joined"}

def check(run):
    return judge(run, {"value": "LM358", "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "symbol": "Amplifier_Operational:LM358"},
                 {"+5V": [["U1", "8"], ["C1", "1"], ["J1", "1"]], "GND": [["U1", "4"], ["C1", "2"], ["J1", "2"]],
                  "IN": [["U1", "3"], ["J1", "3"]], "MID": [["U1", "1"], ["U1", "2"], ["U1", "5"], ["J1", "4"]],
                  "OUT": [["U1", "7"], ["U1", "6"], ["J1", "5"]]})

def control(run):
    """The same follower with a single op-amp."""
    return judge(run, {"value": "MCP6001", "footprint": "Package_TO_SOT_SMD:SOT-23-5", "symbol": "Amplifier_Operational:MCP6001-OT"},
                 {"+5V": [["U1", "5"], ["C1", "1"], ["J1", "1"]], "GND": [["U1", "2"], ["C1", "2"], ["J1", "2"]],
                  "IN": [["U1", "3"], ["J1", "3"]], "OUT": [["U1", "1"], ["U1", "4"], ["J1", "4"]]})
