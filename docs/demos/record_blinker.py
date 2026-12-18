"""Demo 1 — a 9 V LED blinker, from one template call to a fab package.

    kicad_mcp/.venv/bin/python docs/demos/record_blinker.py

Needs KiCad 10 (``kicad-cli``), Java 25 and the pinned Freerouting jar
(``.github/provision_freerouting.py``). Writes ``docs/demos/blinker/``:
``transcript.jsonl`` (every MCP call, verbatim) and the renders it points at.
The KiCad project and fab bundle go to a scratch directory and are not kept.

The agent's side is fixed here so the recording is reproducible: what it adds
to the template (LED, its resistor, a battery header) and how it reacts to
the first build's refusal (re-run with the board placer on).
"""
from __future__ import annotations

import asyncio
import shutil
import tempfile
from pathlib import Path

from mcp_recorder import Recorder

HERE = Path(__file__).resolve().parent
OUT = HERE / "blinker"
THT_R = "Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P7.62mm_Horizontal"


def add_led_and_battery(spec: dict) -> dict:
    """The agent's edit: drive a red LED from OUT and take power from a 9 V header."""
    spec["parts"] += [
        {"ref": "R3", "value": "680", "symbol": "Device:R", "footprint": THT_R, "at_mm": [140, 40]},
        {"ref": "D1", "value": "RED", "symbol": "Device:LED", "footprint": "LED_THT:LED_D5.0mm",
         "at_mm": [140, 60]},
        {"ref": "J1", "value": "9V", "symbol": "Connector_Generic:Conn_01x02",
         "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical", "at_mm": [50, 50]},
    ]
    nets = {n["name"]: n for n in spec["nets"]}
    nets["OUT"]["nodes"].append(["R3", "1"])
    nets["OUT"].pop("direction", None)
    nets["GND"]["nodes"] += [["D1", "1"], ["J1", "2"]]
    nets["VCC"]["nodes"].append(["J1", "1"])
    spec["nets"].append({"name": "LED_A", "nodes": [["R3", "2"], ["D1", "2"]]})
    spec["board"] = {"size_mm": [40, 30]}
    return spec


async def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    renders = OUT / "renders"
    renders.mkdir(parents=True)
    work = Path(tempfile.mkdtemp(prefix="silkroute-demo-"))
    proj = work / "blinker"
    async with Recorder(OUT, work) as r:
        t = await r.call("synthesize_from_template",
                         {"name": "ne555_astable", "params": {"vcc": 9.0, "freq": 2.0, "duty": 0.6}})
        spec = add_led_and_battery(t["spec"])
        base = {"spec": spec, "out_dir": str(proj), "project_name": "blinker"}
        first = await r.call("build_project", base, note="as specified: template coordinates, 40x30 mm board")
        if first.get("ok"):
            raise SystemExit("expected the first build to refuse the off-board placement")
        await r.call("build_project", {**base, "place_board": True}, note="retry with the board placer")
        await r.call("verify", {"project_path": str(proj / "blinker.kicad_pro")})
        sch = renders / "schematic.png"
        await r.call("render_schematic", {"sch_path": str(proj / "blinker.kicad_sch"),
                                          "out_png": str(sch), "crop": True, "dpi": 200},
                     images=["renders/schematic.png"])
        await r.call("render_pcb", {"pcb_path": str(proj / "blinker.kicad_pcb"),
                                    "out_png": str(renders / "placed.png"), "crop": True, "dpi": 600},
                     images=["renders/placed.png"])
        routed = proj / "blinker_routed.kicad_pcb"
        await r.call("autoroute", {"pcb_path": str(proj / "blinker.kicad_pcb"), "out_pcb": str(routed)})
        await r.call("render_pcb", {"pcb_path": str(routed), "out_png": str(renders / "routed.png"),
                                    "crop": True, "dpi": 600, "per_layer": True},
                     images=["renders/routed.png", "renders/routed_F_Cu.png", "renders/routed_B_Cu.png"])
        # Ship the routed board: it replaces the unrouted one beside the project file.
        shutil.copy(routed, proj / "blinker.kicad_pcb")
        await r.call("export_fab_package", {"project": str(proj / "blinker.kicad_pro"),
                                            "out_dir": str(work / "fab"), "bom_variants": ["raw", "jlcpcb"],
                                            "zip_bundle": True})
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
