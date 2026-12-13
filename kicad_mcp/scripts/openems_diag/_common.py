"""Shared CLI plumbing for the openEMS diagnostic probes (issue SR-301 scope 2).

Every probe takes the same board/net/knob arguments (defaults = the SR-288
solar gate net, preserving the toolkit's original behavior when run bare)
and builds the same plan + ports the product solve would use.
"""
from __future__ import annotations

import argparse
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SOLAR = REPO / "solar_charger" / "solar_charger.kicad_pcb"
GATE_NET = "/MCU_Touch_Display_GDEY0213B74-T11/MCU_LPUART_TX"


def probe_parser(description: str) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=description)
    p.add_argument("--pcb", default=str(SOLAR), help="board path")
    p.add_argument("--net", default=GATE_NET, help="signal net")
    p.add_argument("--ref-nets", nargs="*", default=["GND"],
                   help="reference nets (connectivity gate / stitching)")
    p.add_argument("--f-max", type=float, default=5e9, help="f_max in Hz")
    p.add_argument("--ref-layer", default="In2.Cu", help="port reference layer")
    p.add_argument("--anchor", default="pads",
                   choices=["pads", "open_ends", "both"])
    p.add_argument("--margin", type=float, default=2.0,
                   help="region margin around the net's copper (mm)")
    p.add_argument("--region", type=float, nargs=4, default=None,
                   metavar=("XMIN", "YMIN", "XMAX", "YMAX"),
                   help="explicit crop region (mm); overrides --margin")
    p.add_argument("--corridor-cells", type=int, default=3)
    p.add_argument("--stitch", action=argparse.BooleanOptionalAction,
                   default=False, help="draw crop-perimeter stitch barrels")
    return p


def plan_and_ports(args) -> dict:
    """Region + mesh plan + auto ports for the probe's board/net."""
    from kicad_mcp.openems.region import plan_region_mesh, region_of_net
    from kicad_mcp.openems.run import auto_ports

    pcb = str(Path(args.pcb).resolve())
    reg = (tuple(args.region) if args.region
           else region_of_net(pcb, args.net, margin_mm=args.margin))
    draw_pads = args.anchor in ("pads", "both")
    plan = plan_region_mesh(pcb, reg, f_max_hz=args.f_max,
                            resolve_traces=True, draw_pads=draw_pads,
                            corridor_net=args.net,
                            corridor_cells=args.corridor_cells)
    assert plan["ok"], plan
    ports = auto_ports(pcb, args.net, ref_layer=args.ref_layer,
                       anchor=args.anchor)
    return {"pcb": pcb, "region": reg, "plan": plan, "ports": ports,
            "draw_pads": draw_pads,
            "stitch": list(args.ref_nets) if args.stitch else None}
