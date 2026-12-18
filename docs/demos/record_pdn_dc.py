"""Demo 4 — DC IR drop on a 5 V LED-strip splitter, fixed with a power plane.

    kicad_mcp/.venv/bin/python docs/demos/record_pdn_dc.py

Needs KiCad 10, Java 25 and the pinned Freerouting jar. Writes
``docs/demos/pdn_dc/``. Three strip outputs draw 1 A each from one input; the
agent allows 2 % (100 mV) of drop on the board. The 2-layer board is built,
routed and graded with ``analyze_pdn_tool`` (all sinks drawing at once); the
far outputs miss, so the agent rebuilds on 4 layers with a +5V plane, routes
and grades again. The plane passes, so the agent checks the vias that now carry
the current (``check_via_ampacity_tool``): the input pad's single via is over
its rating. No tool adds current-sized via arrays yet (issue #259).
"""
from __future__ import annotations

import asyncio
import shutil
import tempfile
from pathlib import Path

from mcp_recorder import Recorder
from pdn_board import STRIP_A, STRIPS, dc_spec

HERE = Path(__file__).resolve().parent
OUT = HERE / "pdn_dc"
LOAD = {"net": "+5V", "source": {"ref": "J1", "pad": "1"},
        "sinks": [{"ref": r, "pad": "1", "current_a": STRIP_A} for r in STRIPS],
        "rail_voltage_v": 5.0, "max_drop_pct": 2.0}


async def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    renders = OUT / "renders"
    renders.mkdir(parents=True)
    work = Path(tempfile.mkdtemp(prefix="silkroute-demo-"))
    async with Recorder(OUT, work) as r:
        for label, layers, extra in [("two", 2, {}),
                                     ("four", 4, {"generate_pours": True, "pour_power_planes": True})]:
            proj = work / label
            await r.call("build_project", {"spec": dc_spec(layers), "out_dir": str(proj),
                                           "project_name": "split", "place_board": True, **extra})
            routed = proj / "split_routed.kicad_pcb"
            await r.call("autoroute", {"pcb_path": str(proj / "split.kicad_pcb"), "out_pcb": str(routed)})
            await r.call("render_pcb", {"pcb_path": str(routed), "out_png": str(renders / f"{label}.png"),
                                        "crop": True, "dpi": 600, "per_layer": True},
                         images=[f"renders/{label}.png"])
            await r.call("analyze_pdn_tool", {"pcb_path": str(routed), "load": LOAD, "coupled": True})
        # The plane moved the current into the vias: check them too.
        await r.call("check_via_ampacity_tool", {
            "pcb_path": str(routed),
            "loads": {"+5V": {k: LOAD[k] for k in ("source", "sinks")}}})
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
