"""Demo 5 — a 2.4 GHz PCB antenna, synthesized and then judged on the board file.

    kicad_mcp/.venv/bin/python docs/demos/record_antenna.py

Needs KiCad 10 and openEMS (``.github/provision_openems.sh``), and an otherwise
idle machine: a solve takes minutes, and a loaded box only makes it longer.
Writes ``docs/demos/antenna/``. The agent checks the solver and its setup, then
tries the closed-form quarter-wave arm with tuning off (``max_iter=1``,
``polish=False``: one solve, no correction) and gates it. Then it has
``openems_synthesize_ifa`` tune an inverted-F on a 40 x 30 mm ground (FR4 loss,
copper loss and JLCPCB's solder mask all declared), looks at the board, and
gates it: ``openems_antenna_gate`` re-solves the emitted ``.kicad_pcb`` from
scratch. The gate's number is the verdict, not the tuner's. If the gate refuses
the board, the agent tunes the feed tap as well and gates again, once.
"""
from __future__ import annotations

import asyncio
import shutil
import tempfile
from pathlib import Path

from mcp_recorder import Recorder

HERE = Path(__file__).resolve().parent
OUT = HERE / "antenna"
F0, BAND, BAR_DB = 2.44e9, [2.4e9, 2.4835e9], -10.0
IFA = {"f0_hz": F0, "band_hz": BAND, "s11_max_db": BAR_DB,
       "eps_r": 4.4, "h_mm": 0.8, "height_mm": 5.0, "trace_width_mm": 0.6,
       "gnd_width_mm": 40, "gnd_len_mm": 30,
       "loss_tangent": 0.02, "copper_conductivity_s_per_m": 5.8e7,
       "fab_profile": "jlcpcb_2layer", "polish": True}


async def attempt(r: Recorder, work: Path, label: str, extra: dict) -> dict:
    """Synthesize, look, gate. Returns the gate's verdict."""
    pcb = work / f"{label}.kicad_pcb"
    await r.call("openems_synthesize_ifa", {**IFA, **extra, "out_pcb": str(pcb),
                                            "sim_dir": str(work / f"{label}_tune")},
                 files=("full_record",))
    await r.call("render_pcb", {"pcb_path": str(pcb), "out_png": str(OUT / "renders" / f"{label}.png"),
                                "crop": True, "dpi": 600, "per_layer": True},
                 images=[f"renders/{label}.png"])
    return await r.call("openems_antenna_gate", {
        "pcb_path": str(pcb), "antenna_ref": "AE1", "f0_hz": F0, "band_hz": BAND,
        "s11_max_db": BAR_DB, "sim_dir": str(work / f"{label}_gate")}, files=("zin_path",))


async def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    (OUT / "renders").mkdir(parents=True)
    work = Path(tempfile.mkdtemp(prefix="silkroute-demo-"))
    async with Recorder(OUT, work) as r:
        await r.call("openems_status", {})
        await r.call("openems_antenna_setup_check", {
            "f0_hz": F0, "air_margin_mm": 35, "z_air_above_mm": 35, "z_air_below_mm": 35,
            "boundary": "PML_8", "resolution_mm": 1.5, "end_criteria": 1e-5})
        # The first guess is meant to show the gate refusing a board. If it passes, the recording
        # says so (render_demo.py checks) rather than forcing a failure.
        await attempt(r, work, "ifa_guess", {"max_iter": 1, "polish": False})
        verdict = await attempt(r, work, "ifa", {})
        if not verdict.get("passed"):
            await attempt(r, work, "ifa_tap", {"tune_tap": True})
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
