#!/usr/bin/env python3
"""Connect a routed board's pads to its EXISTING copper pours with vias.

After the signals are routed, the power and ground nets still read as open: their
pads join only through a filled pour, and nothing has dropped a via from a pad on
another layer down to that pour. This tool does that, without making a new pour.
For every net that owns a pour it lays stitching vias and short tracks through
KiCadRoutingTools' ``route_planes.create_plane(skip_existing_zones=True)``, then
runs ``plane_escape.py`` for the fine-pitch pads a normal via does not fit. A
board without pours comes out unchanged.

    python stitch_planes.py in.kicad_pcb out.kicad_pcb [--via-size 0.45] ...

Prints one ``STITCH_SUMMARY:`` line with the counts as JSON. Needs the
KiCadRoutingTools tree named by ``$KICAD_ROUTING_TOOLS_DIR`` (krt_adapter.py).
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time

import krt_adapter as krt
import plane_escape

# The stitch via when neither the caller nor the board asks for a larger one (mm).
STITCH_VIA_SIZE = 0.45
STITCH_VIA_DRILL = 0.25


def detect_plane_nets(pcb_data) -> tuple[list[str], list[str]]:
    """Two lists side by side, net names and layers, one entry per existing pour.

    A net poured on two layers gives two entries, which is how ``create_plane``
    wants them. The order is the order in the file, so a run is repeatable."""
    pours = dict.fromkeys((z.net_name, z.layer) for z in pcb_data.zones
                          if z.net_name and z.layer.endswith(".Cu"))
    return [net for net, _ in pours], [layer for _, layer in pours]


def stitch_planes_to_file(in_path: str, out_path: str, *, track_width: float,
                          clearance: float, via_size: float | None = None,
                          via_drill: float | None = None,
                          hole_to_hole_clearance: float = 0.25,
                          grid_step: float = 0.1, verbose: bool = False,
                          plane_via_size: float | None = None,
                          plane_via_drill: float | None = None) -> dict:
    """Stitch the pours of ``in_path``, write ``out_path``, return the counts. A via
    that cannot be laid is refused before anything is written."""
    pcb = krt.parse_kicad_pcb(in_path)
    net_names, plane_layers = detect_plane_nets(pcb)
    if not net_names:
        if in_path != out_path:
            shutil.copyfile(in_path, out_path)
        return {"pours": 0, "plane_nets": [], "vias": 0, "traces": 0,
                "pads_needing_vias": 0, "pads_off_pour": {}, "fill_not_known": []}

    via_size, via_drill = plane_escape.via_to_lay(
        via_size, via_drill, (STITCH_VIA_SIZE, STITCH_VIA_DRILL),
        plane_escape.board_via_floor(in_path))
    plane_via_size, plane_via_drill = plane_escape.escape_via(
        plane_via_size, plane_via_drill, len(plane_escape.copper_layers(pcb)), in_path)
    laid = krt.create_plane(
        in_path, out_path, net_names, plane_layers,
        via_size=via_size, via_drill=via_drill, track_width=track_width,
        clearance=clearance, hole_to_hole_clearance=hole_to_hole_clearance,
        grid_step=grid_step, all_layers=list(pcb.board_info.copper_layers),
        skip_existing_zones=True, verbose=verbose)

    escaped = plane_escape.escape_planes_to_file(
        out_path, out_path, track_width=track_width, clearance=clearance,
        hole_to_hole_clearance=hole_to_hole_clearance,
        plane_via_size=plane_via_size, plane_via_drill=plane_via_drill,
        board_path=in_path, verbose=verbose)
    return {
        "pours": len(net_names),
        "plane_nets": sorted(set(net_names)),
        "vias": laid[0],
        "traces": laid[1],
        "pads_needing_vias": laid[2],
        "escaped_pads": escaped["escaped_pads"],
        "escape_vias": escaped["vias"],
        "pads_off_pour": escaped["pads_off_pour"],
        "fill_not_known": escaped["fill_not_known"],
        "via_geometry": {"via_size": via_size, "via_drill": via_drill,
                         "plane_via_size": escaped.get("plane_via_size"),
                         "plane_via_drill": escaped.get("plane_via_drill")},
    }


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Via-stitch a routed board's pads to its existing copper pours "
                    "(no new pours created). No-op if the board has no pours.")
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("--track-width", type=float, default=0.15)
    ap.add_argument("--clearance", type=float, default=0.15)
    ap.add_argument("--via-size", type=float, default=None,
                    help="Stitch via diameter (mm). Default 0.45, raised to the "
                         "board's min via diameter / min drill + 2 x min ring")
    ap.add_argument("--via-drill", type=float, default=None,
                    help="Stitch via drill (mm). Default 0.25, raised to the "
                         "board's min through-hole")
    ap.add_argument("--grid-step", type=float, default=0.1)
    plane_escape.add_plane_via_args(ap)
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    # What both halves use, before the first one writes a board.
    krt.need("create_plane", *plane_escape.KRT_NAMES)

    t0 = time.time()
    summary = stitch_planes_to_file(
        args.input, args.output, track_width=args.track_width,
        clearance=args.clearance, via_size=args.via_size, via_drill=args.via_drill,
        hole_to_hole_clearance=plane_escape.hole_spacing(args), grid_step=args.grid_step,
        verbose=args.verbose, plane_via_size=args.plane_via_size,
        plane_via_drill=args.plane_via_drill)
    summary["total_time"] = round(time.time() - t0, 1)
    if summary["pours"] == 0:
        print("stitch_planes: no copper pours on board -> no-op")
    else:
        print(f"stitch_planes: {summary['pours']} pour(s) over {summary['plane_nets']} "
              f"-> {summary['vias']} via(s), {summary['traces']} tap(s), "
              f"{summary['pads_needing_vias']} pad(s) needed vias")
    for net_name, pads in summary["pads_off_pour"].items():
        print(f"  still off the pour of {net_name}: {', '.join(pads)}")
    print("STITCH_SUMMARY: " + json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(krt.run(main))
