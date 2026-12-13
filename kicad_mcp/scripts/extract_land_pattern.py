#!/usr/bin/env python3
"""Measure a land pattern off the VECTOR ART of a datasheet package drawing.

SR-1463/SR-1275. A TI "LAND PATTERN EXAMPLE" sheet carries two descriptions of the
same land: the dimension CALLOUTS, and the drawing itself. Only the drawing is
unambiguous. ``(4.8) x (6.8)`` on the TPS546C23's sheet reads naturally as the
land's outer envelope; it is in fact the column/row centre-to-centre span, and
taking it for the envelope moves every pad 0.30 mm inboard and overlaps all four
corner pairs by 0.075 mm. Two sessions read those callouts and concluded the
land was unbuildable. The drawing says otherwise, to four decimal places.

So: don't read the callouts, and *certainly* don't eyeball the raster — convert
the page to SVG and measure the pads TI actually drew.

    pdftocairo -svg -f 98 -l 98 tests/datasets/tps546c23.pdf p98.svg
    python scripts/extract_land_pattern.py p98.svg --scale 12

How it works: ``pdftocairo`` explodes the drawing into individual line segments
and Bezier arcs, each with its own transform, so there are no rectangles to
find. But a land pad is the one shape on the sheet that closes as *4 straight
edges + 4 equal corner arcs* (the ``(R0.05) TYP`` fillet). Build the
endpoint-adjacency graph over every drawn element and keep the components with
exactly that census. No size, count or position is assumed anywhere, so a
corner pad that is shorter than its neighbours — the thing SR-1275 hypothesised —
would show up as one rather than being normalised away.

The sheet's own ``SCALE:nX`` converts points to millimetres, and the drawing
carries its own checks: the corner fillet must come back at the ``(R0.05)``
the sheet declares, and the thermal pad at its ``(3.3) x (5.3)`` callout. If
those two do not land, the scale is wrong and every other number is too.
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import re
import sys

PT_PER_MM = 72.0 / 25.4
NUM = r"-?\d+(?:\.\d+)?(?:[eE]-?\d+)?"


def _elements(svg_text: str) -> tuple[list, list]:
    """Return (straight segments, curved subpaths) in page points.

    Glyph outlines live in ``<defs>`` and are dropped. Every remaining path
    carries its own ``transform="matrix(...)"``, which is applied here so the
    whole drawing lands in one frame.
    """
    body = svg_text.split("</defs>", 1)[1]
    segs: list[tuple[float, float, float, float]] = []
    curves: list[list[tuple[float, float]]] = []
    for tag in re.findall(r"<path\b[^>]*>", body):
        dm = re.search(r'\bd="([^"]*)"', tag)
        if not dm:
            continue
        tm = re.search(r'transform="matrix\(([^)]*)\)"', tag)
        a, b, c, d, e, f = (
            [float(v) for v in tm.group(1).split(",")] if tm else (1, 0, 0, 1, 0, 0)
        )
        toks = re.findall(r"([MLCZmlcz])|(%s)" % NUM, dm.group(1))
        items = [t[0] or t[1] for t in toks]
        pts: list[tuple[float, float]] = []
        i, cmd, curved = 0, None, False
        while i < len(items):
            if items[i] in "MLCZmlcz":
                cmd, i = items[i], i + 1
                continue
            if cmd in "MmLl":
                x, y = float(items[i]), float(items[i + 1])
                i += 2
            elif cmd in "Cc":
                curved = True
                v = [float(items[i + k]) for k in range(6)]
                x, y, i = v[4], v[5], i + 6
            else:
                i += 1
                continue
            pts.append((a * x + c * y + e, b * x + d * y + f))
        if curved:
            curves.append(pts)
        else:
            segs += [(*pts[j], *pts[j + 1]) for j in range(len(pts) - 1)
                     if math.dist(pts[j], pts[j + 1]) > 1e-6]
    return segs, curves


def _components(elems: list[tuple[str, tuple, tuple]]) -> list[list[int]]:
    """Union-find over coincident endpoints (0.25 pt ~ 0.007 mm at 12X)."""
    grid = collections.defaultdict(list)

    def key(p):
        return (round(p[0] * 4), round(p[1] * 4))

    for i, (_k, p0, p1) in enumerate(elems):
        for p in (p0, p1):
            kx, ky = key(p)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    grid[(kx + dx, ky + dy)].append(i)
    par = list(range(len(elems)))

    def find(x):
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    for i, (_k, p0, p1) in enumerate(elems):
        for p in (p0, p1):
            for j in set(grid[key(p)]):
                if j != i and min(math.dist(p, elems[j][1]),
                                  math.dist(p, elems[j][2])) < 0.25:
                    ra, rb = find(i), find(j)
                    if ra != rb:
                        par[ra] = rb
    out = collections.defaultdict(list)
    for i in range(len(elems)):
        out[find(i)].append(i)
    return list(out.values())


def _fillet_size(curves: list) -> float:
    """The corner-fillet quarter-arc size in points, as the sheet drew it.

    A quarter arc comes through `pdftocairo` as a 2-point Bezier subpath whose
    bounding box is exactly radius x radius. Land pads are the most repeated
    shape on the sheet, so their fillet is the modal such box — which is what
    makes the scale recoverable rather than assumed.
    """
    square = [max(a[0] for a in c) - min(a[0] for a in c)
              for c in curves if len(c) == 2
              and abs((max(a[0] for a in c) - min(a[0] for a in c))
                      - (max(a[1] for a in c) - min(a[1] for a in c))) < 0.02
              and max(a[0] for a in c) - min(a[0] for a in c) > 0.05]
    if not square:
        sys.exit("no quarter-arc corner fillets on this page — wrong page?")
    # Group at 0.01 pt to find the fillet, then average the group: rounding the
    # radius costs three decimals on every dimension derived from it.
    modal = collections.Counter(round(v, 2) for v in square).most_common(1)[0][0]
    hits = [v for v in square if abs(v - modal) < 0.01]
    return sum(hits) / len(hits)


def extract(svg_text: str, scale: float | None = None, radius_mm: float = 0.05):
    """Measure every closed 4-edge/4-arc shape on the sheet, in millimetres.

    With no `scale`, the sheet's own ``(R…) TYP`` fillet sets it: the modal
    quarter-arc measures `radius_mm`, which fixes points-per-mm without
    trusting a ``SCALE:nX`` label — some sheets state it in a form this cannot
    parse, and a wrong scale silently rescales every number it reports.
    """
    segs, curves = _elements(svg_text)
    r_pt = _fillet_size(curves)
    ppm = r_pt / radius_mm if scale is None else PT_PER_MM * scale
    if scale is None:
        print(f"scale solved from the (R{radius_mm}) fillet: {ppm:.4f} pt/mm "
              f"= SCALE:{ppm / PT_PER_MM:.4g}X", file=sys.stderr)
    r_pt = radius_mm * ppm

    def is_fillet(p):
        return (len(p) == 2
                and abs(max(a[0] for a in p) - min(a[0] for a in p) - r_pt) < 0.1 * r_pt
                and abs(max(a[1] for a in p) - min(a[1] for a in p) - r_pt) < 0.1 * r_pt)

    elems = [("arc", tuple(p[0]), tuple(p[-1])) for p in curves if is_fillet(p)]
    elems += [("seg", (s[0], s[1]), (s[2], s[3])) for s in segs]
    if not any(k == "arc" for k, *_ in elems):
        sys.exit(f"no R{radius_mm} corner fillets found — wrong page, scale or radius")

    shapes, partial = [], []
    for g in _components(elems):
        census = collections.Counter(elems[i][0] for i in g)
        if census["arc"] < 2:
            continue
        xs = [c for i in g for c in (elems[i][1][0], elems[i][2][0])]
        ys = [c for i in g for c in (elems[i][1][1], elems[i][2][1])]
        box = (min(xs), min(ys), max(xs), max(ys))
        (shapes if census["arc"] == 4 and census["seg"] == 4 else partial).append(box)

    # Centre on the complete shapes only; a partial one's bbox is short by the
    # fillet radius on whichever side lost its edge to a neighbouring element.
    cx = (min(s[0] for s in shapes) + max(s[2] for s in shapes)) / 2
    cy = (min(s[1] for s in shapes) + max(s[3] for s in shapes)) / 2

    def row(box, complete):
        return {
            "x": round(((box[0] + box[2]) / 2 - cx) / ppm, 4),
            "y": round((cy - (box[1] + box[3]) / 2) / ppm, 4),   # SVG y is down
            "w": round((box[2] - box[0]) / ppm, 4),
            "h": round((box[3] - box[1]) / ppm, 4),
            "complete": complete,
        }

    return ([row(b, True) for b in shapes] + [row(b, False) for b in partial],
            len([1 for p in curves if is_fillet(p)]))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("svg", help="page converted with `pdftocairo -svg`")
    ap.add_argument("--scale", type=float, default=None,
                    help="the sheet's declared SCALE:nX; omit to solve it from "
                         "the corner fillet, which is the safer default")
    ap.add_argument("--radius", type=float, default=0.05,
                    help="the sheet's (R…) TYP corner fillet, mm (default 0.05)")
    ap.add_argument("--json", help="write the measured shapes here")
    args = ap.parse_args()

    shapes, fillets = extract(open(args.svg).read(), args.scale, args.radius)
    shapes.sort(key=lambda r: (r["x"], r["y"]))
    print(f"corner fillets: {fillets}   shapes: {len(shapes)} "
          f"({sum(1 for s in shapes if not s['complete'])} partially drawn)")
    print(f"\n{'x_mm':>9} {'y_mm':>9} {'w_mm':>8} {'h_mm':>8}")
    for s in shapes:
        print(f"{s['x']:9.4f} {s['y']:9.4f} {s['w']:8.4f} {s['h']:8.4f}"
              f"{'' if s['complete'] else '   (partially drawn)'}")
    if args.json:
        json.dump(shapes, open(args.json, "w"), indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
