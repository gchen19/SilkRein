"""Demo 3 — decoupling an ESP32-C3's 3.3 V rail to a target impedance.

    kicad_mcp/.venv/bin/python docs/demos/record_pdn_ac.py

Needs KiCad 10 (``kicad-cli``); no field solver. Writes ``docs/demos/pdn_ac/``.
The agent states the load (a 0.5 A Wi-Fi burst, 50 mV of allowed ripple, so
Z_target = 0.1 Ω up to 100 MHz) and builds the board three times: with the
LDO's output cap alone, with the 'classic' 100 nF + 10 nF mix, and with
1 µF + 100 nF in 0402. ``analyze_ac_pdn_tool`` grades each built board.
"""
from __future__ import annotations

import asyncio
import shutil
import tempfile
from pathlib import Path

from mcp_recorder import Recorder
from pdn_board import C0402, ac_spec

HERE = Path(__file__).resolve().parent
OUT = HERE / "pdn_ac"
LOAD = {"rail": "+3V3", "v_ripple_v": 0.05, "i_transient_a": 0.5, "f_stop_hz": 1e8}
ATTEMPTS = [
    ("bulk", []),
    ("mixed", [("C3", "100n", C0402), ("C4", "100n", C0402), ("C5", "10n", C0402), ("C6", "10n", C0402)]),
    ("graded", [("C3", "1u", C0402), ("C4", "1u", C0402), ("C5", "1u", C0402),
                ("C6", "100n", C0402), ("C7", "100n", C0402), ("C8", "100n", C0402)]),
]


async def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    (OUT / "renders").mkdir(parents=True)
    work = Path(tempfile.mkdtemp(prefix="silkroute-demo-"))
    async with Recorder(OUT, work) as r:
        for label, caps in ATTEMPTS:
            proj = work / label
            await r.call("build_project", {"spec": ac_spec(caps), "out_dir": str(proj),
                                           "project_name": "esp", "place_board": True},
                         note=f"decoupling: {label}")
            await r.call("analyze_ac_pdn_tool", {"pcb_path": str(proj / "esp.kicad_pcb"), **LOAD})
        await r.call("render_pcb", {"pcb_path": str(work / "graded" / "esp.kicad_pcb"),
                                    "out_png": str(OUT / "renders" / "graded.png"), "crop": True, "dpi": 600},
                     images=["renders/graded.png"])
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
