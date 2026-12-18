"""Demo 6 — what a slot in the ground plane costs a fast trace, and the fix.

    kicad_mcp/.venv/bin/python docs/demos/record_return_path.py

Needs KiCad 10, Java 25 with the pinned Freerouting jar, and openEMS
(``.github/provision_openems.sh``), on an otherwise idle machine. Writes
``docs/demos/return_path/``. One 50-ohm-class trace crosses a 40 x 20 mm board,
built four times through the MCP: over a solid B.Cu ground, over a ground with
a 1 x 10 mm slot under the trace (``board.keepouts``), and twice over the same
slot with a GND pour on F.Cu stitched to B.Cu on both sides of it
(``generate_stitching``), at 4 mm and then 2.5 mm via pitch. Each is routed, DRC-graded and solved full-wave to
10 GHz. The slot's shape follows ``examples/phase_7c_openems/make_return_path.py``;
the board is 0.4 mm thick, the thinnest the fab profile accepts, not 0.27 mm.
The boundary is PML_8: MUR diverged on the slotted boards
(``design/openems_727_return_path_divergence_2026-07-31.md``).
"""
from __future__ import annotations

import asyncio
import shutil
import tempfile
from pathlib import Path

from mcp_recorder import Recorder

HERE = Path(__file__).resolve().parent
OUT = HERE / "return_path"
R0402 = "Resistor_SMD:R_0402_1005Metric"
SLOT = {"name": "PLANE_SLOT", "rect_mm": [19.5, 5, 20.5, 15], "layers": "B.Cu", "tracks": "allowed"}
# Holds the stitched build's top pour 0.6 mm off the trace, so it stays a microstrip.
TRACE_GAP = {"name": "TRACE_GAP", "rect_mm": [4.5, 9.1, 35.5, 10.9], "layers": "F.Cu", "tracks": "allowed"}


def spec(keepouts: list[dict]) -> dict:
    """A 0.6 mm trace between two 49.9 ohm terminations on 0.33 mm of FR4."""
    return {
        "board": {
            "layers": 2, "size_mm": [40, 20], "fab_profile": "jlcpcb_2layer",
            "stackup": [
                {"name": "F.Cu", "kind": "copper", "thickness_mm": 0.035},
                {"name": "dielectric 1", "kind": "dielectric", "thickness_mm": 0.33,
                 "material": "FR4", "epsilon_r": 4.4, "loss_tangent": 0.02},
                {"name": "B.Cu", "kind": "copper", "thickness_mm": 0.035}],
            "design_rules": {"default_track_width_mm": 0.6}, "keepouts": keepouts},
        "parts": [
            {"ref": "R1", "value": "49.9", "symbol": "Device:R", "footprint": R0402,
             "at_mm": [50, 50], "pcb_at_mm": [5, 10], "pcb_rotation_deg": 180},
            {"ref": "R2", "value": "49.9", "symbol": "Device:R", "footprint": R0402,
             "at_mm": [80, 50], "pcb_at_mm": [35, 10], "pcb_rotation_deg": 0}],
        "nets": [{"name": "SIG", "nodes": [["R1", "1"], ["R2", "1"]]},
                 {"name": "GND", "nodes": [["R1", "2"], ["R2", "2"]]}]}


# At 4 mm the stitched pour still resonates below 10 GHz; 2.5 mm is the retry. Each via adds
# mesh lines, so the last two solves take over half an hour each.
STITCH = {"generate_stitching": True}
BOARDS = [("solid", [], {}),
          ("slot", [SLOT], {}),
          ("stitched", [SLOT, TRACE_GAP], {**STITCH, "stitch_pitch_mm": 4}),
          ("stitched_fine", [SLOT, TRACE_GAP], {**STITCH, "stitch_pitch_mm": 2.5})]


async def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    renders = OUT / "renders"
    renders.mkdir(parents=True)
    work = Path(tempfile.mkdtemp(prefix="silkroute-demo-"))
    async with Recorder(OUT, work) as r:
        for label, keepouts, extra in BOARDS:
            proj = work / label
            await r.call("build_project", {"spec": spec(keepouts), "out_dir": str(proj),
                                           "project_name": label, "place_board": False,
                                           "generate_pours": True, **extra})
            routed = proj / f"{label}_routed.kicad_pcb"
            await r.call("autoroute", {"pcb_path": str(proj / f"{label}.kicad_pcb"), "out_pcb": str(routed)})
            await r.call("render_pcb", {"pcb_path": str(routed), "out_png": str(renders / f"{label}.png"),
                                        "crop": True, "dpi": 600, "per_layer": True},
                         images=[f"renders/{label}.png"])
            await r.call("openems_simulate_net", {
                "pcb_path": str(routed), "signal_net": "SIG", "anchor": "pads", "ref_layer": "B.Cu",
                "boundary": "PML_8", "f_max_hz": 10e9, "n_freq": 401, "nr_timesteps": 1_000_000,
                "loss_tangent": 0.02, "copper_conductivity_s_per_m": 5.8e7,
                "sim_dir": str(work / f"{label}_sim")})
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
