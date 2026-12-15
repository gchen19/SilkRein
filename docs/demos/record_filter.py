"""Demo 2 — a 1 kHz anti-alias filter held to a Bode mask, checked in ngspice.

    kicad_mcp/.venv/bin/python docs/demos/record_filter.py

Needs KiCad 10 (``kicad-cli``) and ngspice. Writes ``docs/demos/filter/``
(``transcript.jsonl`` + the schematic render). The agent first guesses a
2nd-order Sallen-Key, builds it and simulates the *built* schematic; it misses
the stopband, so it hands the mask to ``decide_architecture`` and
``synthesize_design``, which size, build, ERC and simulate the fix.
"""
from __future__ import annotations

import asyncio
import shutil
import tempfile
from pathlib import Path

from mcp_recorder import Recorder

HERE = Path(__file__).resolve().parent
OUT = HERE / "filter"
MASK = {"kind": "lowpass", "cutoff_hz": 1000, "ripple_db": 3.0,
        "stopband_hz": 5000, "stopband_atten_db": 40}
RAILS = {"vcc": 5.0, "vee": -5.0}
GENERIC_OPAMP = {"gbw_hz": 4e5, "aol": 2e4, "supply": RAILS}  # = kicad_builtin_opamp


def ac_args(sch: Path) -> dict:
    return {"source": str(sch),
            "analysis": {"kind": "ac", "start_hz": 10, "stop_hz": 1e5, "points_per_decade": 40},
            "sources": [{"ref": "VIN", "net_pos": "IN", "net_neg": "GND", "ac_mag_v": 1},
                        {"ref": "VP", "net_pos": "VCC", "net_neg": "GND", "dc_v": RAILS["vcc"]},
                        {"ref": "VN", "net_pos": "VEE", "net_neg": "GND", "dc_v": RAILS["vee"]}],
            "probes": ["OUT"], "models": ["opamp"]}


async def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    (OUT / "renders").mkdir(parents=True)
    work = Path(tempfile.mkdtemp(prefix="silkroute-demo-"))
    async with Recorder(OUT, work) as r:
        # Attempt 1: the agent's own guess, a 2nd-order Butterworth.
        f2 = await r.call("synthesize_filter", {"request": {
            "kind": "lowpass", "family": "butterworth", "topology": "sallen_key",
            "cutoff_hz": MASK["cutoff_hz"], "order": 2, "opamp": GENERIC_OPAMP}})
        await r.call("build_project", {"spec": f2["circuit_spec"], "out_dir": str(work / "lpf2"),
                                       "project_name": "lpf2"})
        await r.call("spice_simulate", ac_args(work / "lpf2" / "lpf2.kicad_sch"),
                     note="AC sweep of the built order-2 schematic")
        # Attempt 2: let the architect size it from the mask.
        req = {"bode_mask": MASK, "gain_db": 0,
               "constraints": {"supplies_v": [RAILS["vcc"], RAILS["vee"]]}}
        await r.call("decide_architecture", {"requirements": req})
        await r.call("synthesize_design", {"requirements": req, "out_dir": str(work / "aaf"),
                                           "project_name": "aaf"})
        await r.call("spice_simulate", ac_args(work / "aaf" / "aaf.kicad_sch"),
                     note="AC sweep of the built order-3 schematic, for the plot")
        await r.call("render_schematic", {"sch_path": str(work / "aaf" / "aaf.kicad_sch"),
                                          "out_png": str(OUT / "renders" / "schematic.png"),
                                          "crop": True, "dpi": 200},
                     images=["renders/schematic.png"])
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
