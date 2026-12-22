"""The board's outline box, read from its Edge.Cuts graphics (SR-3088, epic SR-3084).

Moved out of ``enclosure.py`` (fab) so the openEMS exporter (em) can size its
simulation box without importing the fab package: it is board parsing, which
is core's. ``kicad_mcp.enclosure`` re-exports it.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

from . import sexpr

__all__ = ["board_outline_bbox"]


def board_outline_bbox(pcb_path: Path | str,
                       ) -> Optional[tuple[float, float, float, float]]:
    """Board-frame AABB of every Edge.Cuts graphic (gr_line/rect/poly/arc/
    circle). Arcs contribute their start/mid/end sample points — exact for
    the emitted rect outlines, slightly loose for arc bulges."""
    doc = sexpr.load(pcb_path)
    xs: list[float] = []
    ys: list[float] = []
    for tag in ("gr_line", "gr_rect", "gr_poly", "gr_arc", "gr_circle"):
        for g in sexpr.find_all(doc, tag):
            if str(sexpr.value_of(g, "layer")) != "Edge.Cuts":
                continue
            if tag == "gr_circle":
                c = sexpr.first(g, "center")
                e = sexpr.first(g, "end")
                if c is not None and e is not None:
                    cx, cy = float(c[1]), float(c[2])
                    r = math.hypot(float(e[1]) - cx, float(e[2]) - cy)
                    xs.extend((cx - r, cx + r))
                    ys.extend((cy - r, cy + r))
                continue
            for sub in ("start", "end", "mid"):
                node = sexpr.first(g, sub)
                if node is not None and len(node) >= 3:
                    xs.append(float(node[1]))
                    ys.append(float(node[2]))
            pts = sexpr.first(g, "pts")
            if pts is not None:
                for xy in pts:
                    if isinstance(xy, list) and sexpr.tag_of(xy) == "xy":
                        xs.append(float(xy[1]))
                        ys.append(float(xy[2]))
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))
