"""Turn the cli arm's own circuits into build_project specs: KiCad's netlist of the drawing, plus only what the
brief states about the board (size, holes, which connector on which edge). No poses, roles or decoupling hints.
usage: make_specs.py RUNS_DIR   -> specs/<brief>.json"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOLES = lambda w, h: [{"at_mm": [x, y], "diameter_mm": 3.2} for x in (4, w - 4) for y in (4, h - 4)]
# brief -> size, holes stated in the brief?, {edge: words that identify the connector by value / footprint, in the cli arm}
BRIEF = {"b1_buck": ((45, 30), 0), "b2_sensor": ((30, 25), 0), "b3_photodiode": ((45, 25), 0), "b4_lipo": ((50, 30), 0),
         "b5_can": ((60, 40), 1), "b6_motor": ((65, 45), 1), "b7_esp32": ((60, 30), 0), "b8_relay": ((100, 80), 1)}

def main(runs):
    edges = json.loads((HERE / "brief_edges.json").read_text())
    (HERE / "specs").mkdir(exist_ok=True)
    for b, ((w, h), holes) in BRIEF.items():
        if b not in edges or not (runs / b / "cli/project" / f"{b}.kicad_sch").exists():
            print(b, "skipped"); continue
        with tempfile.TemporaryDirectory() as t:
            a, o = Path(t, "a.json"), Path(t, "o.json")
            a.write_text(json.dumps({"sch_path": str(runs / b / "cli/project" / f"{b}.kicad_sch"), "embed_symbols": False}))
            subprocess.run([sys.executable, str(HERE / "srmcp.py"), "call", "schematic_to_spec", str(a), str(o)], check=True, capture_output=True)
            r = json.loads(o.read_text())
        s = r["spec"]; hole = {p["ref"] for p in s["parts"] if "MountingHole" in (p.get("footprint") or "")}
        s = {"parts": [{k: v for k, v in p.items() if v is not None and k in ("ref", "value", "footprint", "symbol", "unit")} for p in s["parts"] if p["ref"] not in hole],
             "nets": [{"name": n["name"].lstrip("/"), "nodes": n["nodes"]} for n in s["nets"] if len(n["nodes"]) > 1]}
        for p in s["parts"]:
            if p["ref"] in edges[b]:
                p["edge"] = edges[b][p["ref"]]
        s["board"] = {"size_mm": [w, h], "layers": 2, "fab_profile": "jlcpcb_2layer"} | ({"mounting_holes": HOLES(w, h)} if holes else {})
        (HERE / "specs" / f"{b}.json").write_text(json.dumps(s, indent=1) + "\n")
        print(b, len(s["parts"]), "parts", len(s["nets"]), "nets; exact", (r.get("netlist_check") or {}).get("exact"), "edges", edges[b])

main(Path(sys.argv[1]).resolve())
