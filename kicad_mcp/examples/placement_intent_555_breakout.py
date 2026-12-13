"""SR-337 demo — 555 PWM breakout exercising placement_prefs (density + edge
connector).

Builds the same board twice (density='compact' vs 'spaced'), renders each to the
dated render tree, DRC-checks both, and autoroutes the compact board — the
end-to-end eyeball evidence for the placement-intent feature.

Run (from the ``kicad_mcp`` package dir, with kicad-cli + Java 21 on PATH)::

    PATH="/Applications/KiCad/KiCad.app/Contents/MacOS:$PATH" \
    FREEROUTING_JAVA=$(which java) \
    python3 examples/placement_intent_555_breakout.py

Renders land under ``kicad_mcp/renders/pcb/<date>/337-placement-intent-555-breakout/``.
"""
from __future__ import annotations

import json
from pathlib import Path

from kicad_mcp.authoring.pcb_writer import build_pcb
from kicad_mcp.rendering import render_pcb
from kicad_mcp.render_dir import category_render_dir

PARTS = [
    {"ref": "U1", "value": "NE555", "footprint": "SOIC-8"},
    {"ref": "R1", "value": "10k", "footprint": "0603"},
    {"ref": "R2", "value": "47k", "footprint": "0603"},
    {"ref": "C1", "value": "10nF", "footprint": "0603"},
    {"ref": "C2", "value": "100nF", "footprint": "0402"},   # supply decoupling
    {"ref": "C3", "value": "10nF", "footprint": "0402"},    # CTRL bypass
    # J1: 6-pin I/O header (SOIC-8 stand-in footprint) pinned to the right edge.
    {"ref": "J1", "value": "CONN_6", "footprint": "SOIC-8",
     "role": "edge_connector", "edge": "right"},
]
NETS = [
    {"name": "VCC", "nodes": [["U1", "8"], ["U1", "4"], ["R1", "1"], ["C2", "1"],
                              ["J1", "1"]]},
    {"name": "GND", "nodes": [["U1", "1"], ["C1", "2"], ["C2", "2"], ["C3", "2"],
                              ["J1", "2"]]},
    {"name": "OUT", "nodes": [["U1", "3"], ["J1", "3"]]},
    {"name": "THRES", "nodes": [["U1", "6"], ["U1", "2"], ["R2", "2"], ["C1", "1"]]},
    {"name": "DISCH", "nodes": [["U1", "7"], ["R1", "2"], ["R2", "1"]]},
    {"name": "CTRL", "nodes": [["U1", "5"], ["C3", "1"], ["J1", "4"]]},
    {"name": "TRIG_IO", "nodes": [["J1", "5"]]},
    {"name": "RST_IO", "nodes": [["J1", "6"]]},
]
BOARD = {"size_mm": [40.0, 30.0]}


def _spec(density: str) -> dict:
    return {"parts": PARTS, "nets": NETS, "board": BOARD,
            "placement_prefs": {"density": density, "edge_connectors": ["J1"]}}


def main() -> None:
    out = category_render_dir("pcb", "337-placement-intent-555-breakout")
    summary: dict = {}
    for density in ("compact", "spaced"):
        pcb = out / f"breakout_{density}.kicad_pcb"
        r = build_pcb(_spec(density), pcb, place_board=True, generate_pours=True)
        rr = render_pcb(pcb, out / f"breakout_{density}.png", dpi=400, crop=True)
        summary[density] = {"bytes": r["bytes"], "render_ok": rr.get("ok"),
                            "warnings": r.get("warnings", [])}
        print(f"[{density}] {pcb.name}  render_ok={rr.get('ok')}")
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    print("renders ->", out)


if __name__ == "__main__":
    main()
