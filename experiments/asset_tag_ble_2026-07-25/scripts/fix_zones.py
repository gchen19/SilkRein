"""Two post-emit fixes on the generated board.

1. SOLID pad-to-zone connection instead of thermal reliefs. The generated GND
   pours use thermal spokes; on 0402/0603 pads there is not enough pad perimeter
   for KiCad's minimum 2 spokes, so every one reports ``starved_thermal``. A
   ground *return* plane on a battery-powered tag wants the lowest-impedance
   connection anyway — solid is both correct here and DRC-clean.

2. Drop stitching vias that landed somewhere they must not be: inside the
   antenna keep-out (they would be dangling, since the pour is excluded there,
   and they violate the keep-out rule) or on top of a mounting hole.

``build_project`` exposes ``generate_pours`` / ``generate_stitching`` but not
``pour_thermal``, hence doing it here rather than at emission.
"""
from __future__ import annotations

import math
import re
from pathlib import Path


def solidify_zone_connections(text: str) -> tuple[str, int]:
    """Turn thermal-relief zone connections into solid ones."""
    pat = re.compile(r"\(connect_pads\n(\s*)\(clearance ([\d.]+)\)\n(\s*)\)")
    n = 0

    def repl(m: re.Match) -> str:
        nonlocal n
        n += 1
        return f"(connect_pads yes\n{m.group(1)}(clearance 0)\n{m.group(3)})"

    return pat.sub(repl, text), n


def _hole_centres(text: str) -> list[tuple[float, float, float]]:
    """(x, y, drill_radius) for every through hole on the board."""
    out = []
    for fb in re.finditer(r"\n\t\(footprint [\s\S]*?(?=\n\t\(footprint |\n\t\(zone|\n\t\(gr_|\n\)$)", text):
        block = fb.group(0)
        pl = re.search(r"\(at\s+(-?[\d.]+)\s+(-?[\d.]+)", block)
        if not pl:
            continue
        fx, fy = float(pl.group(1)), float(pl.group(2))
        for pm in re.finditer(
                r'\(pad "[^"]*"\s+(?:np_)?thru_hole[\s\S]{0,240}?\(at\s+(-?[\d.]+)\s+(-?[\d.]+)[^)]*\)'
                r'[\s\S]{0,240}?\(drill\s+([\d.]+)\)', block):
            px, py, dr = float(pm.group(1)), float(pm.group(2)), float(pm.group(3))
            out.append((fx + px, fy + py, dr / 2.0))
    return out


def prune_vias(text: str, keepout_rect=None, hole_clearance_mm: float = 0.30
               ) -> tuple[str, dict]:
    """Remove standalone ``(via …)`` items inside the keep-out or clashing with holes."""
    holes = _hole_centres(text)
    removed = {"in_keepout": 0, "near_hole": 0}
    out_parts = []
    idx = 0
    token = "\n\t(via"
    while True:
        start = text.find(token, idx)
        if start == -1:
            out_parts.append(text[idx:])
            break
        # find the end of this via s-expression
        i = start + 2
        depth = 0
        while i < len(text):
            if text[i] == "(":
                depth += 1
            elif text[i] == ")":
                depth -= 1
                if depth == 0:
                    i += 1
                    break
            i += 1
        block = text[start:i]
        at = re.search(r"\(at\s+(-?[\d.]+)\s+(-?[\d.]+)\)", block)
        size = re.search(r"\(size\s+([\d.]+)\)", block)
        drop = False
        if at:
            vx, vy = float(at.group(1)), float(at.group(2))
            vr = (float(size.group(1)) / 2.0) if size else 0.3
            if keepout_rect:
                x0, y0, x1, y1 = keepout_rect
                if x0 <= vx <= x1 and y0 <= vy <= y1:
                    drop = True
                    removed["in_keepout"] += 1
            if not drop:
                for hx, hy, hr in holes:
                    if math.hypot(vx - hx, vy - hy) < hr + vr + hole_clearance_mm:
                        drop = True
                        removed["near_hole"] += 1
                        break
        out_parts.append(text[idx:start] if not drop else text[idx:start])
        if not drop:
            out_parts.append(block)
        idx = i
    return "".join(out_parts), removed


def fix(pcb_path: Path | str, keepout_rect=None) -> dict:
    p = Path(pcb_path)
    text = p.read_text()
    # SR-495 (PR SR-506) merged: pour_thermal=False is forwardable from build_project,
    # so solidify_zone_connections() is no longer needed and is left in only for
    # boards emitted before that landed. Skip it when the pour is already solid.
    n_solid = 0
    if "(connect_pads\n" in text:
        text, n_solid = solidify_zone_connections(text)
    text, removed = prune_vias(text, keepout_rect=keepout_rect)
    p.write_text(text)
    return {"zones_solidified": n_solid, "vias_removed": removed}


if __name__ == "__main__":
    import sys
    print(fix(sys.argv[1]))
