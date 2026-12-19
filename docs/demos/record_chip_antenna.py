"""Demo 7 — a catalog chip antenna, laid out and held to its vendor's rules.

    kicad_mcp/.venv/bin/python docs/demos/record_chip_antenna.py

Needs nothing beyond the ``kicad_mcp/.venv``: no KiCad call, no field solver. Writes
``docs/demos/chip_antenna/``. The agent looks up 2.4 GHz chip antennas in the
catalog (``find_antennas``), takes the Johanson 2450AT18A, and has
``openems_emit_chip_antenna_board`` lay it out on a board the size of the
vendor's evaluation board. To save space it trims the copper-free keepout
around the chip, and ``openems_chip_antenna_check`` (rules stage, ~1 s)
refuses the board. It then lays the part out with the catalog's keepout and
checks again. The rules stage is the whole demo: the solve stage's surrogate
does not meet the return-loss bar yet (#3), so no S11 is shown. The storyboard
draws the board to scale from the geometry the tool returns: the pours are
written as unfilled zones, so a ``render_pcb`` of this board shows neither the
ground nor the keepout.
"""
from __future__ import annotations

import asyncio
import shutil
import tempfile
from pathlib import Path

from mcp_recorder import Recorder

HERE = Path(__file__).resolve().parent
OUT = HERE / "chip_antenna"
MPN = "2450AT18A0100001E"
BOARD = {"mpn": MPN, "board_mm": [46, 20], "fab_profile": "jlcpcb_2layer"}
ATTEMPTS = [("trimmed", {"clearance_mm": [3.5, 2.0]}), ("catalog", {})]


async def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    work = Path(tempfile.mkdtemp(prefix="silkroute-demo-"))
    async with Recorder(OUT, work) as r:
        found = await r.call("find_antennas", {"band": "2.4GHz", "antenna_type": "chip",
                                               "verified_only": True, "limit": 5})
        assert any(m["mpn"] == MPN for m in found["matches"]), "the catalog no longer lists the part"
        for label, extra in ATTEMPTS:
            pcb = work / f"{label}.kicad_pcb"
            await r.call("openems_emit_chip_antenna_board", {**BOARD, **extra, "out_pcb": str(pcb)})
            await r.call("openems_chip_antenna_check", {"pcb_path": str(pcb), "mpn": MPN,
                                                        "antenna_ref": "AE1", "stage": "rules"})
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
