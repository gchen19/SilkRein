"""Holes and fiducials asked for in spec["board"] are not circuit parts. KiCad's parity test and
sync_board_to_schematic must not report them, and must still report a footprint somebody really added (X9), so switching the test off is no repair."""
import json
import re

TITLE = "board.mounting_holes and fiducials are written without KiCad's 'not in schematic' flag, so each is a parity warning"
HDR = "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"
SPEC = {"parts": [{"ref": r, "value": r, "footprint": HDR, "symbol": "Connector_Generic:Conn_01x02"} for r in ("J1", "J2")],
        "nets": [{"name": "+5V", "nodes": [["J1", "1"], ["J2", "1"]]}, {"name": "GND", "nodes": [["J1", "2"], ["J2", "2"]]}],
        "board": {"size_mm": [50, 30], "layers": 2, "fab_profile": "jlcpcb_2layer"}}
HOLES = [{"at_mm": [x, y], "diameter_mm": 3.2} for x in (4, 46) for y in (4, 26)]
X9 = '''\t(footprint "Test:X9" (layer "F.Cu") (uuid "0b8c1f0e-1137-4000-8000-000000000009") (at 125 85) (attr smd)
\t\t(property "Reference" "X9" (at 0 0 0) (layer "F.Fab") (uuid "0b8c1f0e-1137-4000-8000-00000000000a") (effects (font (size 1 1) (thickness 0.15))))
\t\t(property "Value" "X9" (at 0 0 0) (layer "F.Fab") (uuid "0b8c1f0e-1137-4000-8000-00000000000b") (effects (font (size 1 1) (thickness 0.15))))
\t\t(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask") (uuid "0b8c1f0e-1137-4000-8000-00000000000c")))
'''

def judge(run, holes, fiducials):
    out = run.tmp / "p"; out.mkdir(); pcb = out / "p.kicad_pcb"
    spec = {**SPEC, "board": {**SPEC["board"], **({"mounting_holes": holes} if holes else {})}}
    b = run.tool("build_project", {"spec": spec, "out_dir": str(out), "project_name": "p", "place_board": True, "fiducials": fiducials})
    assert b["ok"], b
    t = pcb.read_text(); k = t.rindex(")"); pcb.write_text(t[:k] + X9 + t[k:])
    run.kicad("pcb", "drc", "--schematic-parity", "--severity-all", "--format", "json", "-o", run.tmp / "o.json", pcb)
    extra = sorted(i["description"].split()[-1] for v in json.loads((run.tmp / "o.json").read_text())["schematic_parity"]
                   if v["type"] == "extra_footprint" for i in v["items"])
    s = run.tool("sync_board_to_schematic", {"pcb_path": str(pcb), "verify": False}); assert s["ok"], s  # a dry run
    left = s["sync"]["extra_footprints"]
    n = len(re.findall(r"\bnp_thru_hole\b", t)); fid = len(re.findall(r'\(footprint "[^"]*[Ff]iducial', t))
    return {"fixed": extra == left == ["X9"] and n == len(holes) and bool(fid) == fiducials,
            "measured": {"extra_footprint": extra, "extra_footprints of the sync": left, "holes on the board": n, "fiducials on the board": fid},
            "want": "KiCad and the sync report only X9; 4 holes and the fiducials are on the board (today MH1 to MH4 and FID1 to FID3 are reported too, 2026-12-29)"}

def check(run):
    return judge(run, HOLES, True)

def control(run):
    return judge(run, [], False)
