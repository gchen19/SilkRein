"""verify on a project that compose_sheets has just drawn: a CAN transceiver on one sheet, its host on another.

KiCad finds nothing wrong on it. Two things on it are drawn as they should be, and verify counts them as defects:
CANH and CANL cross once or twice at right angles with nothing near (#966 settled that such a crossing on a
rule-drawn sheet is no lethal finding), and the wires of the top page end on the pins of the sheet boxes.
A copy of the project gets one stray wire on its top page: verify has to go on calling the ends of that one loose.
"""
import json
import re
import shutil

TITLE = "verify calls the pages compose_sheets draws LETHAL and HARD for plain crossings and for wires that end on sheet pins"

R = "Resistor_SMD:R_0603_1608Metric"


def _part(ref, value, symbol, footprint, sheet, **more):
    return {"ref": ref, "value": value, "symbol": symbol, "footprint": footprint, **({"sheet": sheet} if sheet else {}), **more}


def _spec(can, host):
    """The circuit, with the names of the two sheets (None: one sheet, no names)."""
    parts = [
        _part("J1", "CAN", "Connector:Screw_Terminal_01x04", "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-4-5.08_1x04_P5.08mm_Horizontal", can, role="edge_connector"),
        _part("U2", "SN65HVD230", "Interface_CAN_LIN:SN65HVD230", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", can, no_connect={"5": "Vref is not used"}),
        _part("D1", "NUP2105L", "Power_Protection:NUP2105L", "Package_TO_SOT_SMD:SOT-23", can, role="protection"),
        _part("R1", "10k", "Device:R", R, can), _part("R2", "120", "Device:R", R, can),
        _part("C4", "100nF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", can, role="decoupling"),
        _part("J2", "HOST", "Connector_Generic:Conn_01x04", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical", host),
        _part("R3", "10k", "Device:R", R, host)]
    nets = {"+3V3": "J1.1 U2.3 C4.1 J2.1 R3.1", "GND": "J1.2 U2.2 C4.2 R1.2 D1.3 J2.2", "CANH": "J1.3 U2.7 D1.1 R2.1",
            "CANL": "J1.4 U2.6 D1.2 R2.2", "CAN_RS": "U2.8 R1.1", "CAN_TX": "U2.1 J2.3", "CAN_RX": "U2.4 J2.4 R3.2"}
    return {"parts": parts, "nets": [{"name": n, "nodes": [p.split(".") for p in pins.split()]} for n, pins in nets.items()]}


def _crossings(folder):
    """How often two wires of a page cross inside both of them with no junction dot there."""
    n = 0
    for page in folder.glob("*.kicad_sch"):
        text = page.read_text()
        wires = [tuple(map(float, m)) for m in re.findall(
            r"\(wire\s+\(pts\s+\(xy ([\d.-]+) ([\d.-]+)\)\s*\(xy ([\d.-]+) ([\d.-]+)\)", text)]
        dots = {tuple(map(float, m)) for m in re.findall(r"\(junction\s+\(at ([\d.-]+) ([\d.-]+)\)", text)}
        level = [w for w in wires if w[1] == w[3]]
        upright = [w for w in wires if w[0] == w[2]]
        n += sum(min(a[0], a[2]) < u[0] < max(a[0], a[2]) and min(u[1], u[3]) < a[1] < max(u[1], u[3])
                 and (u[0], a[1]) not in dots for a in level for u in upright)
    return n


def _loose_ends_of_a_stray_wire(run, folder, name):
    """What verify counts on a copy whose top page has one more wire, 25 mm long, that touches nothing."""
    copy = run.tmp / "stray"
    shutil.copytree(folder, copy)
    page = copy / f"{name}.kicad_sch"
    stray = ('(wire (pts (xy 190.5 25.4) (xy 215.9 25.4)) (stroke (width 0) (type default)) '
             '(uuid "00000000-0000-4000-8000-000000001137"))\n')
    head, tail = page.read_text().rsplit(")", 1)
    page.write_text(f"{head}{stray}){tail}")
    return run.tool("verify", {"project_path": str(copy)})["legibility"]["kinds"].get("hard", {}).get("unconnected_wire_endpoint", 0)


def _judge(run, folder, name):
    crossings = _crossings(folder)
    erc = run.tmp / "erc.json"
    run.kicad("sch", "erc", "--format", "json", "--severity-all", "-o", erc, folder / f"{name}.kicad_sch")
    kicad = [v["type"] for s in json.loads(erc.read_text())["sheets"] for v in s["violations"]]
    got = run.tool("verify", {"project_path": str(folder)}).get("legibility", {})
    kinds = got.get("kinds", {})
    lethal = kinds.get("lethal", {}).get("inter_net_wire_crossing", 0)
    ends = kinds.get("hard", {}).get("unconnected_wire_endpoint", 0)
    if not crossings or "unconnected_wire_endpoint" in kicad or not got.get("sheets_scored"):
        raise RuntimeError(f"nothing to judge: {crossings} crossings, KiCad {kicad}, verify {got}")
    stray = _loose_ends_of_a_stray_wire(run, folder, name)
    return {"fixed": lethal == 0 and ends == 0 and stray == 2,
            "measured": {"kicad_erc": kicad, "crossings_drawn": crossings, "called_lethal": lethal, "wire_ends_called_loose": ends,
                         "loose_with_one_stray_wire": stray},
            "want": "no crossing called lethal and no wire end called unconnected, as KiCad's ERC has none; both ends of the stray wire still are"}


def check(run):
    spec = run.tmp / "spec.json"
    spec.write_text(json.dumps(_spec("can", "host")))
    out = run.tmp / "p"
    got = run.tool("compose_sheets", {"spec_path": str(spec), "out_dir": str(out), "project_name": "can", "effort": "preview"})
    if got.get("ok") is not True:
        raise RuntimeError(f"not composed: {str(got)[:500]}")
    return _judge(run, out, "can")


def control(run):
    # the same circuit on one sheet by build_project: its lock says that the drafting rules drew it
    out = run.tmp / "p"
    got = run.tool("build_project", {"spec": _spec(None, None), "out_dir": str(out), "project_name": "can", "sheet_layout": "rule"})
    if not (out / "can.kicad_sch").exists():
        raise RuntimeError(f"not built: {str(got)[:500]}")
    return _judge(run, out, "can")
