"""One reference lies on the pad of the next part; the fab clips it there. KiCad has a check for this (silk_over_copper,
"Silkscreen clipped by solder mask"). Does `verify`, the tool an agent is told to check with, say so? And does it stay
silent about that reference once it stands clear?"""
import json
import re
import shutil

import measure as M

TITLE = "verify says nothing about a reference printed on a pad: the build switches KiCad's check for it off"
F = "Resistor_SMD:R_0603_1608Metric"
SPEC = {"parts": [{"ref": "R1", "value": "10k", "footprint": F, "symbol": "Device:R", "pcb_at_mm": [10, 10]},
                  {"ref": "R2", "value": "10k", "footprint": F, "symbol": "Device:R", "pcb_at_mm": [11.4, 11.5]}],
        "nets": [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]}, {"name": "B", "nodes": [["R1", "2"], ["R2", "2"]]}],
        "board": {"size_mm": [20, 20]}}
# where the library puts R2's reference; set again, so that a build which places references better still has the fault
MOVE = """import sys,pcbnew
b=pcbnew.LoadBoard(sys.argv[1]); f=b.FindFootprintByReference("R2"); f.Reference().SetVisible(True); f.Reference().SetTextPos(pcbnew.VECTOR2I(11400000,int(float(sys.argv[3])*1e6))); b.Save(sys.argv[2])"""

def severity(pro, value):
    p = json.loads(pro.read_text()); p.setdefault("board", {}).setdefault("design_settings", {}).setdefault("rule_severities", {})["silk_over_copper"] = value
    return json.dumps(p)

def strings(o):
    if isinstance(o, str):
        yield o
    for v in o.values() if isinstance(o, dict) else o if isinstance(o, list) else ():
        yield from strings(v)

def asked(run, d):
    r = run.tool("verify", {"project_path": str(d), "max_rows": 0})
    if "drc" not in r:
        raise RuntimeError(str(r)[:500])
    said = [s for s in strings(r) if "R2" in s and re.search(r"silk|designator|reference", s, re.IGNORECASE)]
    return said, len(r["drc"]["report"]["violations"])

def judge(run, switch_on):
    d = run.tmp / "p"
    run.tool("build_project", {"spec": SPEC, "out_dir": str(d), "project_name": "x", "schematic": False})
    pcb, pro = d / "x.kicad_pcb", d / "x.kicad_pro"
    M.run([M.kpy(), "-c", MOVE, pcb, run.tmp / "moved.kicad_pcb", 10.07]); shutil.copy(run.tmp / "moved.kicad_pcb", pcb)
    t = run.tmp / "truth"; t.mkdir(); shutil.copy(pcb, t); (t / "x.kicad_pro").write_text(severity(pro, "warning"))
    run.kicad("pcb", "drc", "--format", "json", "--severity-all", "-o", t / "drc.json", t / "x.kicad_pcb")
    truth = sum(v["type"] == "silk_over_copper" for v in json.loads((t / "drc.json").read_text())["violations"])
    if not truth:
        raise RuntimeError("the input no longer holds the fault")
    if switch_on:
        pro.write_text(severity(pro, "warning"))
    said, rows = asked(run, d)
    M.run([M.kpy(), "-c", MOVE, pcb, run.tmp / "clear.kicad_pcb", 14]); shutil.copy(run.tmp / "clear.kicad_pcb", pcb)
    clear, _ = asked(run, d)
    return {"fixed": bool(said) and not clear, "measured": {"kicad_with_the_check_on": truth, "verify_says": said[:3], "verify_violations": rows, "says_so_of_a_clear_one": clear[:3]},
            "want": "verify names the reference that lies on a pad, and not the same one in the clear. 2026-12-29: 0 violations; the check is only listed by its key in ignored_checks"}

def check(run):
    return judge(run, False)

def control(run):
    """The same board, the check switched on by hand in the project."""
    return judge(run, True)
