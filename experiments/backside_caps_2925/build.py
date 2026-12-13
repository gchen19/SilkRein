"""SR-2925: board-only builds of the bga_2549 fixtures with board.backside_decouplers.

Usage (from kicad_mcp/): PYTHONPATH=$PWD .venv/bin/python ../experiments/backside_caps_2925/build.py WORK fx...
"""
import json
import os
import sys
import warnings
from pathlib import Path

WT = Path(__file__).resolve().parents[2]
from kicad_mcp.authoring import project_builder as pb
import kicad_mcp; assert str(WT) in kicad_mcp.__path__[0]
FX = WT / "kicad_mcp/tests/datasets/bga_2549"
out = Path(sys.argv[1])
for fx in sys.argv[2:]:
    spec = json.loads((FX / f"{fx}.spec.json").read_text())
    spec["board"]["backside_decouplers"] = True
    if os.environ.get("PLAN"):  # SR-2949: "ref_order" | "pitch_first"
        spec["board"]["backside_decoupler_plan"] = os.environ["PLAN"]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = pb.build_project(spec, out / fx / "build", project_name=fx, schematic=False,
                               generate_pours=True, pour_power_planes=True, pour_thermal=False)
    du = res["placement"]["decouplers_under"] if "placement" in res else None
    (out / fx / "build_result.json").write_text(json.dumps(res, indent=1, default=str))
    print(fx, res["ok"], du and {k: du[k] for k in ("requested", "placed")}, du and du["unfit"])
