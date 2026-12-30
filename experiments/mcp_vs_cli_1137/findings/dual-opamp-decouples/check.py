"""`decouples` says which chip a bypass capacitor serves. With two chips on a supply the build guesses and asks for it. On a
dual op-amp it then refuses the build, check_spec having called the spec good. Here the two capacitors are declared the
other way round than the build guesses, so a build that only ignores the key does not pass."""
import math
import re

TITLE = "build_project: `decouples` on a dual op-amp refuses the build, in both ways of listing the part, and check_spec says ok"

WANT = {"C1": "U2", "C2": "U1"}
HEADER = {"ref": "J1", "value": "IO", "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical", "symbol": "Connector:Conn_01x04_Pin"}

def places(pcb):
    """{ref: (x, y)} of the board's footprints."""
    out = {}
    for block in pcb.read_text().split("\n\t(footprint ")[1:]:
        at = re.search(r"\n\t\t\(at ([-\d.]+) ([-\d.]+)", block)
        out[re.search(r'"Reference" "([^"]+)"', block)[1]] = (float(at[1]), float(at[2]))
    return out

def judge(run, amps, supply, nets):
    """``amps``: ways to list the op-amps; good when each builds, puts each capacitor by its chip, and check_spec agrees."""
    caps = [{"ref": c, "value": "100nF", "footprint": "Capacitor_SMD:C_0603_1608Metric", "symbol": "Device:C", "decouples": f"{u}.{supply}"}
            for c, u in WANT.items()]
    rows, good = {}, True
    for how, entries in amps.items():
        s = {"parts": [*entries, *caps, HEADER], "nets": [{"name": n, "nodes": p} for n, p in nets.items()]}
        c = run.tool("check_spec", {"spec": s})
        b = run.tool("build_project", {"spec": s, "out_dir": str(run.tmp / how), "project_name": "p"})
        rows[how] = {"check_spec_ok": c.get("ok"), "build_ok": b.get("ok")}
        if b.get("ok"):
            at = places(run.tmp / how / "p.kicad_pcb")
            near = {k: min(("U1", "U2"), key=lambda u: math.dist(at[k], at[u])) for k in WANT}
            rows[how]["capacitor_is_by"] = near
        else:
            near, rows[how]["said"] = None, str(b.get("reason") or b.get("error") or b)[:110]
        good &= bool(c.get("ok")) and near == WANT and (b.get("netlist_partition") or {}).get("ok") is True
    return {"fixed": good, "measured": rows, "want": f"the build succeeds, each capacitor is by the chip it names ({WANT}), and check_spec says ok"}

def check(run):
    u = [{"ref": r, "value": "LM358", "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "symbol": "Amplifier_Operational:LM358"} for r in ("U1", "U2")]
    return judge(run, {"listed_once": u, "once_per_unit": [{**x, "unit": i} for x in u for i in (1, 2, 3)]}, "8",
                 {"+5V": [["U1", "8"], ["U2", "8"], ["C1", "1"], ["C2", "1"], ["J1", "1"]],
                  "GND": [["U1", "4"], ["U2", "4"], ["C1", "2"], ["C2", "2"], ["J1", "2"]],
                  "IN": [["U1", "3"], ["J1", "3"]], "A": [["U1", "1"], ["U1", "2"], ["U1", "5"]], "B": [["U1", "7"], ["U1", "6"], ["U2", "3"]],
                  "D": [["U2", "1"], ["U2", "2"], ["U2", "5"]], "OUT": [["U2", "7"], ["U2", "6"], ["J1", "4"]]})

def control(run):
    """Two single op-amps with the same two capacitors."""
    u = [{"ref": r, "value": "MCP6001", "footprint": "Package_TO_SOT_SMD:SOT-23-5", "symbol": "Amplifier_Operational:MCP6001-OT"} for r in ("U1", "U2")]
    return judge(run, {"listed_once": u}, "5",
                 {"+5V": [["U1", "5"], ["U2", "5"], ["C1", "1"], ["C2", "1"], ["J1", "1"]],
                  "GND": [["U1", "2"], ["U2", "2"], ["C1", "2"], ["C2", "2"], ["J1", "2"]],
                  "IN": [["U1", "3"], ["J1", "3"]], "B": [["U1", "1"], ["U1", "4"], ["U2", "3"]], "OUT": [["U2", "1"], ["U2", "4"], ["J1", "4"]]})
