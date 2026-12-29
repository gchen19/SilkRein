"""Solder-mask openings over routed tracks (SR-3150).

A stackup that declares a solder mask (SR-3120) says what the coat is, not where
it is. Where the board opens the mask over a trace — an exposed RF feed, an
ENIG launch, a test strip — the copper is bare, and the line's figure there is
the bare-copper one. This module reads the openings off the ``.kicad_pcb`` and
measures, per routed track, the length under one.

**What opens the mask** (each checked against KiCad 10's own ``F.Mask``
gerber, see ``tests/test_mask_openings_3150.py``):

* graphics on ``F.Mask`` / ``B.Mask`` — ``gr_line``, ``gr_rect``,
  ``gr_circle``, ``gr_arc``, ``gr_poly``, ``gr_curve`` and the ``fp_*`` forms
  inside a footprint — with their stroke width and their fill;
* a pad that lists the mask layer, grown by its ``solder_mask_margin`` (pad,
  else footprint, else the board's ``pad_to_mask_clearance``; KiCad applies no
  margin to a pad with no copper layer). A roundrect's grown corner depends on
  the KiCad that plots it (#100): the reader takes the installed kicad-cli's
  ``PLOT_RULES`` row unless it is handed one;
* a track that lists the mask layer itself (``(layers "F.Cu" "F.Mask")``, with
  its ``solder_mask_margin``) — KiCad 9's own way to expose a trace;
* the stored fill of a zone on a mask layer.

**What is not read**, counted in :attr:`MaskOpenings.not_read` so a result can
name it: text, text boxes, dimensions, tables and images on a mask layer; a
mask-layer zone with no stored fill (KiCad plots nothing for it either);
a trapezoid and a chamfered pad, read as its rectangle (:attr:`approximated`).
A custom pad is its copper — anchor ∪ every primitive — grown by a margin of
zero or more (#311) or eroded by a negative one (#384: convex corners stay
sharp, concave ones turn to arcs of the margin's radius, as KiCad 10.0.9 plots
it). KiCad stops a negative mask margin at half the anchor's smaller side
(:func:`_custom_mask_margin`); a pad that erodes to nothing opens nothing.
Vias are not read at all: an untented via opens the mask over its own
annular ring, which is a landing of its own net (below), not a line.

**A pad of the trace's own net is a landing, not an opening over a line.**
Every trace ends on pads, and a pad's aperture exposes the last few tenths of
a millimetre of it. That copper is the pad (``pad_launch_delay_ps`` is its
model), so the aperture of a pad that has copper on the track's layer and
carries the track's net does not count. An aperture-only pad, a pad of
another net, a graphic or a mask-exposed track does.

**The test is on the track's full width.** A station along the centreline is
*open* when the whole cross-section there — edge to edge, sampled at five
points — is inside the openings, *partly open* when only some of it is, and
*covered* otherwise. The mask's effect on a microstrip is in the coat on the
side walls and over the laminate beside them, where the field is strongest,
so a window narrower than the trace leaves the line closer to the masked
figure: partly-open length is reported and read as covered. Transitions are
located to :data:`TOL_MM`; an opening shorter than :data:`STEP_MM` along the
track can be missed. An arc track is measured on its chord, as the rest of
the reader measures it.
"""
from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import pairwise

from .. import sexpr
from ..arc_geometry import arc_circle
from ..copper_geometry import PlotRules, installed_plot_rules
from ..pad_copper import is_custom_pad, pad_node_copper
from ..pad_outline import boundary_rings, copper_polygons, eroded
from .pdn_parse import _extract_net_id, _net_tables, _num, _parse_at, _rotate, _Track

#: Geometric tolerance of every length here, mm.
TOL_MM = 1e-3
#: Station spacing along a track before the transitions are bisected, mm.
STEP_MM = 0.05

BASIS_MIXED = "mixed"
COVERAGE_OPEN = "open"
COVERAGE_MIXED = "mixed"
COVERAGE_PARTLY = "partly_open"

_SIDES = {"F.Cu": "F.Mask", "B.Cu": "B.Mask"}
_SHAPES = ("line", "rect", "circle", "arc", "poly", "curve")
#: Mask-layer items KiCad plots that this module does not read.
_NOT_READ_TAGS = ("gr_text", "fp_text", "gr_text_box", "fp_text_box", "dimension",
                  "table", "image")
_CELL_MM = 2.0

RULE = (
    "a track is under the mask unless something opens it: graphics on F.Mask / "
    "B.Mask (board or footprint), the stored fill of a mask-layer zone, a pad "
    "aperture with its solder_mask_margin, or a track that lists the mask layer. "
    "The aperture of a pad of the track's own net is its landing and does not "
    "count; vias are not read. A length is open when the track's full width is "
    "inside an opening; a window narrower than the track is reported as partly "
    "open and read as covered")


@dataclass
class _Opening:
    """One aperture: filled rings and / or stroked polylines of half-width
    ``hw``, less any ``holes`` (an eroded custom pad's, #384)."""
    source: str
    rings: list[list[tuple[float, float]]]
    lines: list[list[tuple[float, float]]]
    hw: float
    #: for a pad with copper: its net and the copper layers it is on
    net_id: int | None = None
    copper: tuple[str, ...] = ()
    holes: list[list[tuple[float, float]]] = field(default_factory=list)
    bbox: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    #: the file's id of a graphic, or of a pad with no copper (#143)
    uuid: str | None = None

    def __post_init__(self) -> None:
        pts = [p for r in self.rings for p in r] + [p for ln in self.lines for p in ln]
        grow = max(self.hw, 0.0)
        self.bbox = (min(p[0] for p in pts) - grow, min(p[1] for p in pts) - grow,
                     max(p[0] for p in pts) + grow, max(p[1] for p in pts) + grow)

    def contains(self, x: float, y: float) -> bool:
        b = self.bbox
        if x < b[0] or x > b[2] or y < b[1] or y > b[3]:
            return False
        if any(_in_ring(h, x, y) for h in self.holes):
            return False
        if any(_in_ring(r, x, y) for r in self.rings):
            return True
        if self.hw <= 0:
            return False
        outlines = self.lines + [r + r[:1] for r in self.rings]
        return any(_dist_polyline(ln, x, y) <= self.hw for ln in outlines)


def _in_ring(ring: list[tuple[float, float]], x: float, y: float) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _dist_polyline(line: list[tuple[float, float]], x: float, y: float) -> float:
    if len(line) == 1:
        return math.hypot(x - line[0][0], y - line[0][1])
    best = math.inf
    for (ax, ay), (bx, by) in pairwise(line):
        dx, dy = bx - ax, by - ay
        den = dx * dx + dy * dy
        t = 0.0 if den == 0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / den))
        best = min(best, math.hypot(x - ax - t * dx, y - ay - t * dy))
    return best


# --- reading the board ------------------------------------------------------

def _xy(node: list | None) -> tuple[float, float] | None:
    return None if node is None or len(node) < 3 else (_num(node[1]), _num(node[2]))


def _stroke_width(node: list) -> float:
    stroke = sexpr.first(node, "stroke")
    w = sexpr.value_of(stroke, "width") if stroke else sexpr.value_of(node, "width")
    return _num(w) if w is not None else 0.0


def _filled(node: list) -> bool:
    fill = sexpr.first(node, "fill")
    if fill is None or len(fill) < 2:
        return False
    v = fill[1]
    if isinstance(v, list):               # (fill (type solid)) — schematic-style
        v = v[1] if len(v) > 1 else None
    return str(v) in ("yes", "solid")


def _layer_names(node: list) -> list[str]:
    out: list[str] = []
    for tag in ("layer", "layers"):
        spec = sexpr.first(node, tag)
        if spec is not None:
            out.extend(str(x).strip('"') for x in spec[1:] if not isinstance(x, list))
    return out


def _mask_sides(names: Iterable[str], kind: str = "Mask") -> set[str]:
    """The mask layers a KiCad layer list opens (``*.Mask`` / ``F&B.Mask``)."""
    out: set[str] = set()
    both = (f"F.{kind}", f"B.{kind}")
    for n in names:
        if n in (f"*.{kind}", f"F&B.{kind}"):
            out.update(both)
        elif n in both:
            out.add(n)
    return out


def _copper_of(names: Iterable[str]) -> tuple[str, ...]:
    out: list[str] = []
    for n in names:
        if n == "*.Cu":
            return ("*",)
        if n == "F&B.Cu":
            out.extend(("F.Cu", "B.Cu"))
        elif n.endswith(".Cu"):
            out.append(n)
    return tuple(out)


def _arc_points(s, m, e) -> list[tuple[float, float]]:
    """A start / mid / end arc as a polyline (chord error under 1 um)."""
    arc = arc_circle(s, m, e)
    if arc is None:                       # a straight run, or a dot
        return [s, m, e]
    # start == end is the whole circle on the diameter start-mid, which is what
    # KiCad plots on a mask layer (SR-3346); ``arc_circle`` carries that rule
    return arc.fan(max(8, int(abs(arc.sweep) / math.radians(2.0)) + 1))


def _circle_ring(c, r: float, n: int = 180) -> list[tuple[float, float]]:
    return [(c[0] + r * math.cos(2 * math.pi * i / n), c[1] + r * math.sin(2 * math.pi * i / n))
            for i in range(n)]


def _bezier(pts: list[tuple[float, float]], n: int = 32) -> list[tuple[float, float]]:
    p0, p1, p2, p3 = pts
    out = []
    for i in range(n + 1):
        t = i / n
        a, b, c, d = (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t ** 3
        out.append((a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0],
                    a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1]))
    return out


def _graphic(node: list, shape: str, margin: float, place) -> _Opening | None:
    """A ``gr_*`` / ``fp_*`` shape as an opening; ``place`` maps its points to
    the board frame. ``None`` when it draws nothing (no fill, no stroke)."""
    hw = _stroke_width(node) / 2.0 + margin
    filled = _filled(node)
    rings: list = []
    lines: list = []
    if shape == "line":
        a, b = _xy(sexpr.first(node, "start")), _xy(sexpr.first(node, "end"))
        if a and b:
            lines = [[a, b]]
    elif shape == "rect":
        a, b = _xy(sexpr.first(node, "start")), _xy(sexpr.first(node, "end"))
        if a and b:
            ring = [a, (b[0], a[1]), b, (a[0], b[1])]
            rings, lines = ([ring], []) if filled else ([], [ring + ring[:1]])
    elif shape == "poly":
        pts = sexpr.first(node, "pts")
        ring = [p for p in (_xy(n) for n in (pts or [])[1:] if isinstance(n, list)
                            and sexpr.tag_of(n) == "xy") if p]
        if len(ring) >= 3:
            rings, lines = ([ring], []) if filled else ([], [ring + ring[:1]])
    elif shape == "circle":
        c, e = _xy(sexpr.first(node, "center")), _xy(sexpr.first(node, "end"))
        if c and e:
            r = math.hypot(e[0] - c[0], e[1] - c[1])
            if filled:                     # a disc: every point within r + stroke
                lines, hw = [[c]], hw + r
            else:
                ring = _circle_ring(c, r)
                lines = [ring + ring[:1]]
    elif shape == "arc":
        s, m, e = (_xy(sexpr.first(node, t)) for t in ("start", "mid", "end"))
        if s and m and e:
            lines = [_arc_points(s, m, e)]
    elif shape == "curve":
        pts = sexpr.first(node, "pts")
        ctl = [p for p in (_xy(n) for n in (pts or [])[1:] if isinstance(n, list)) if p]
        if len(ctl) == 4:
            lines = [_bezier(ctl)]
    if not rings and (not lines or hw <= 0):
        return None
    return _Opening(source=f"graphic_{shape}", rings=[[place(p) for p in r] for r in rings],
                    lines=[[place(p) for p in ln] for ln in lines], hw=max(hw, 0.0))


def _margin_of(node: list) -> float | None:
    for child in node:
        if isinstance(child, list) and sexpr.tag_of(child) == "solder_mask_margin" \
                and len(child) > 1:
            return _num(child[1])
    return None


def _pad_opening(pad: list, world, margin: float, net_id, copper, *,
                 offset_roundrect: bool = True) -> tuple[_Opening, bool]:
    """``(the aperture, approximated?)`` of one pad: its shape grown by
    ``margin`` the way KiCad plots it (a rectangle grows round corners).
    ``offset_roundrect`` is :attr:`PlotRules.offsets_roundrect_mask` (#100)."""
    shape = sexpr._sym(pad[3]) if len(pad) > 3 else "rect"
    size = sexpr.first(pad, "size")
    sx, sy = (_num(size[1]), _num(size[2])) if size and len(size) >= 3 else (0.0, 0.0)
    rot = _parse_at(pad)[2]                # absolute in the board frame
    approximated = shape in ("custom", "trapezoid")
    if shape == "roundrect" and sexpr.first(pad, "chamfer") is not None:
        approximated = True
    if shape == "circle":
        hx = hy = 0.0
        r = sx / 2.0 + margin
    elif shape == "oval":
        r0 = min(sx, sy) / 2.0
        hx, hy, r = sx / 2.0 - r0, sy / 2.0 - r0, r0 + margin
    elif shape == "roundrect":
        ratio = _num(sexpr.value_of(pad, "roundrect_rratio", 0.25))
        gx, gy = sx + 2 * margin, sy + 2 * margin
        r = max(0.0, ratio * min(sx, sy) + margin if offset_roundrect
                else ratio * min(gx, gy))
        hx, hy = gx / 2.0 - r, gy / 2.0 - r
    else:                                  # rect, and the anchor of the rest
        grow = min(margin, 0.0)            # a negative margin shrinks the box
        hx, hy, r = sx / 2.0 + grow, sy / 2.0 + grow, max(margin, 0.0)
    hx, hy = max(hx, 0.0), max(hy, 0.0)
    # (drill D (offset x y)): the shape sits off the hole, in the pad's frame
    offset = _xy(sexpr.first(sexpr.first(pad, "drill") or [], "offset")) or (0.0, 0.0)

    def place(u: float, v: float) -> tuple[float, float]:
        dx, dy = _rotate(u + offset[0], v + offset[1], -rot)
        return (world[0] + dx, world[1] + dy)

    if hx == 0.0 and hy == 0.0:
        rings, lines = [], [[place(0.0, 0.0)]]
    elif hx == 0.0 or hy == 0.0:
        rings, lines = [], [[place(-hx, -hy), place(hx, hy)]]
    else:
        rings, lines = [[place(-hx, -hy), place(hx, -hy), place(hx, hy), place(-hx, hy)]], []
    return (_Opening(source="pad", rings=rings, lines=lines, hw=max(r, 0.0),
                     net_id=net_id, copper=copper), approximated)


def _custom_opening(rings: list, margin: float, net_id, copper) -> _Opening | None:
    """A ``custom`` pad's aperture (#311): its copper ``rings`` — the anchor and
    every primitive, as :mod:`silkrein.core.pad_copper` reads them — grown by
    a ``margin`` ≥ 0 (the opening's half-width round every ring is the
    Minkowski sum with a disc, which is how KiCad inflates a pad's polygon) or
    eroded by a negative one (#384, :func:`~silkrein.core.pad_outline.eroded`).
    ``None`` when it erodes to nothing."""
    if margin >= 0.0:
        return _Opening(source="pad", rings=rings, lines=[], hw=margin,
                        net_id=net_id, copper=copper)
    left = boundary_rings(eroded(rings, -margin))
    outer = [r for r in left if _ring_area(r) > 0.0]
    if not outer:
        return None
    return _Opening(source="pad", rings=outer, lines=[], hw=0.0, net_id=net_id,
                    copper=copper, holes=[r for r in left if _ring_area(r) < 0.0])


def _custom_mask_margin(pad: list, margin: float) -> float:
    """A custom pad's mask margin as KiCad 10.0.9 plots it (#384): a negative
    one stops at half the ANCHOR's smaller side, as for any pad, however much
    wider the primitives are (measured: -0.15 on a 0.2 mm anchor erodes the
    comb by 0.1)."""
    size = sexpr.first(pad, "size")
    if margin >= 0.0 or not size or len(size) < 3:
        return margin
    return max(margin, -min(_num(size[1]), _num(size[2])) / 2.0)


def _ring_area(ring: list[tuple[float, float]]) -> float:
    return sum(xa * yb - xb * ya for (xa, ya), (xb, yb)
               in zip(ring, [*ring[1:], ring[0]], strict=True)) / 2.0


@dataclass
class MaskOpenings:
    """Every opening on ``F.Mask`` / ``B.Mask`` of one board (``kind`` "Paste": the
    stencil's, on ``F.Paste`` / ``B.Paste``)."""
    by_side: dict[str, list[_Opening]] = field(default_factory=dict)
    not_read: dict[str, int] = field(default_factory=dict)
    approximated: dict[str, int] = field(default_factory=dict)
    _grid: dict = field(default_factory=dict, repr=False)
    kind: str = "Mask"

    def __post_init__(self) -> None:
        for side in ("F", "B"):
            self.by_side.setdefault(f"{side}.{self.kind}", [])

    def add(self, side: str, opening: _Opening | None) -> None:
        if opening is None:
            return
        self.by_side[side].append(opening)
        b = opening.bbox
        for i in range(int(b[0] // _CELL_MM), int(b[2] // _CELL_MM) + 1):
            for j in range(int(b[1] // _CELL_MM), int(b[3] // _CELL_MM) + 1):
                self._grid.setdefault((side, i, j), []).append(opening)

    def near(self, side: str, box: tuple[float, float, float, float]) -> list[_Opening]:
        seen: dict[int, _Opening] = {}
        for i in range(int(box[0] // _CELL_MM), int(box[2] // _CELL_MM) + 1):
            for j in range(int(box[1] // _CELL_MM), int(box[3] // _CELL_MM) + 1):
                for o in self._grid.get((side, i, j), ()):
                    b = o.bbox
                    if b[0] <= box[2] and b[2] >= box[0] and b[1] <= box[3] and b[3] >= box[1]:
                        seen[id(o)] = o
        return list(seen.values())

    def counts(self) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {}
        for side, items in self.by_side.items():
            kinds: dict[str, int] = {}
            for o in items:
                kinds[o.source] = kinds.get(o.source, 0) + 1
            out[side] = dict(sorted(kinds.items()))
        return out

    def _count(self, bucket: dict[str, int], key: str) -> None:
        bucket[key] = bucket.get(key, 0) + 1


def _uuid_of(node: list) -> str | None:
    got = sexpr.value_of(node, "uuid", None) or sexpr.value_of(node, "tstamp", None)
    return str(got) if got else None


def _read_graphics(node: list, prefix: str, place, out: MaskOpenings) -> None:
    for child in node:
        if not isinstance(child, list):
            continue
        tag = sexpr.tag_of(child)
        if tag is None:
            continue
        if tag in _NOT_READ_TAGS:
            for _side in _mask_sides(_layer_names(child), out.kind):
                out._count(out.not_read, tag)
            continue
        if not tag.startswith(prefix) or tag[len(prefix):] not in _SHAPES:
            continue
        names = _layer_names(child)
        sides = _mask_sides(names, out.kind)
        if not sides:
            continue
        # a shape drawn ON the mask layer is plotted as drawn; a copper shape
        # that also lists the mask layer is grown by its own margin
        margin = (_margin_of(child) or 0.0) if _copper_of(names) else 0.0
        for side in sides:
            opening = _graphic(child, tag[len(prefix):], margin, place)
            if opening is not None:
                opening.uuid = _uuid_of(child)
            out.add(side, opening)


def read_mask_openings(doc: list, name_to_id: dict[str, int] | None = None,
                       rules: PlotRules | None = None) -> MaskOpenings:
    """Every mask opening of a parsed ``.kicad_pcb`` (see the module docstring
    for what is read and what is counted in ``not_read``). ``name_to_id`` is
    the board's net table when the caller already has it. ``rules`` is the
    KiCad whose plot is read (:data:`~silkrein.core.copper_geometry.PLOT_RULES`;
    default: the installed kicad-cli's row)."""
    if rules is None:
        rules = installed_plot_rules()
    out = MaskOpenings()
    if name_to_id is None:
        _, name_to_id = _net_tables(doc)
    setup = sexpr.first(doc, "setup") or []
    board_margin = _num(sexpr.value_of(setup, "pad_to_mask_clearance", 0.0) or 0.0)

    _read_graphics(doc, "gr_", lambda p: p, out)
    _read_footprints(doc, name_to_id, board_margin, out,
                     offset_roundrect=rules.offsets_roundrect_mask)
    _read_tracks(doc, out)
    _read_zones(doc, out)
    return out


def read_paste_openings(doc: list, name_to_id: dict[str, int] | None = None) -> MaskOpenings:
    """The stencil openings of a parsed ``.kicad_pcb``, read as the mask's are: pads and
    graphics on ``F.Paste`` / ``B.Paste``. They say WHERE paste is printed. A pad's paste
    margin and ratio are not applied, so they do not say how much (#859)."""
    out = MaskOpenings(kind="Paste")
    if name_to_id is None:
        _, name_to_id = _net_tables(doc)
    _read_graphics(doc, "gr_", lambda p: p, out)
    _read_footprints(doc, name_to_id, 0.0, out)
    return out


def _read_footprints(doc: list, name_to_id: dict[str, int], board_margin: float,
                     out: MaskOpenings, *, offset_roundrect: bool = True) -> None:
    """Footprint graphics on a mask layer, and every pad aperture."""
    for fp in doc:
        if not isinstance(fp, list) or sexpr.tag_of(fp) != "footprint":
            continue
        fx, fy, frot = _parse_at(fp)

        def place(p, fx=fx, fy=fy, frot=frot):
            dx, dy = _rotate(p[0], p[1], -frot)
            return (fx + dx, fy + dy)

        _read_graphics(fp, "fp_", place, out)
        fp_margin = _margin_of(fp)
        for pad in fp:
            if not isinstance(pad, list) or sexpr.tag_of(pad) != "pad" or len(pad) < 4:
                continue
            names = _layer_names(pad)
            sides = _mask_sides(names, out.kind)
            if not sides:
                continue
            copper = _copper_of(names)
            pad_margin = _margin_of(pad)
            margin = 0.0 if not copper or out.kind != "Mask" else (
                pad_margin if pad_margin is not None
                else fp_margin if fp_margin is not None else board_margin)
            px, py, _ = _parse_at(pad)
            rings = (copper_polygons(pad_node_copper((fx, fy, frot), pad))
                     if is_custom_pad(pad) else [])
            if rings:
                custom = _custom_opening(rings, _custom_mask_margin(pad, margin),
                                         _extract_net_id(pad, name_to_id) if copper else None,
                                         copper)
                if custom is not None and not copper:
                    custom.uuid = _uuid_of(pad)
                for side in sides:
                    out.add(side, custom)
                continue
            opening, approx = _pad_opening(
                pad, place((px, py)), margin,
                _extract_net_id(pad, name_to_id) if copper else None, copper,
                offset_roundrect=offset_roundrect)
            if approx:
                out._count(out.approximated, f"pad_{sexpr._sym(pad[3])}")
            if opening is not None and not copper:
                opening.uuid = _uuid_of(pad)
            for side in sides:
                out.add(side, opening)


def _read_tracks(doc: list, out: MaskOpenings) -> None:
    """Tracks that list a mask layer: open over their own width + margin."""
    for tag in ("segment", "arc"):
        for seg in doc:
            if not isinstance(seg, list) or sexpr.tag_of(seg) != tag:
                continue
            sides = _mask_sides(_layer_names(seg), out.kind)
            a, b = _xy(sexpr.first(seg, "start")), _xy(sexpr.first(seg, "end"))
            if not sides or not a or not b:
                continue
            hw = _num(sexpr.value_of(seg, "width", 0.2)) / 2.0 + (_margin_of(seg) or 0.0)
            mid = _xy(sexpr.first(seg, "mid")) if tag == "arc" else None
            # an arc track is MEASURED on its chord, so its own opening covers
            # the chord as well as the arc
            lines = [_arc_points(a, mid, b), [a, b]] if mid else [[a, b]]
            for side in sides:
                out.add(side, _Opening(source="track", rings=[], lines=lines, hw=hw))


def _read_zones(doc: list, out: MaskOpenings) -> None:
    """The stored fills of zones on a mask layer."""
    for zone in doc:
        if not isinstance(zone, list) or sexpr.tag_of(zone) != "zone":
            continue
        sides = _mask_sides(_layer_names(zone), out.kind)
        if not sides or sexpr.first(zone, "keepout") is not None:
            continue
        filled: set[str] = set()
        for fill in zone:
            if not isinstance(fill, list) or sexpr.tag_of(fill) != "filled_polygon":
                continue
            side = str(sexpr.value_of(fill, "layer", ""))
            pts = sexpr.first(fill, "pts")
            ring = [p for p in (_xy(n) for n in (pts or [])[1:] if isinstance(n, list)
                                and sexpr.tag_of(n) == "xy") if p]
            if side in sides and len(ring) >= 3:
                out.add(side, _Opening(source="zone_fill", rings=[ring], lines=[], hw=0.0))
                filled.add(side)
        for _side in sides - filled:
            out._count(out.not_read, "zone_without_stored_fill")


# --- measuring a track ------------------------------------------------------

def _is_landing(opening: _Opening, track: _Track) -> bool:
    return (opening.source == "pad" and opening.net_id is not None
            and opening.net_id == track.net_id
            and ("*" in opening.copper or track.layer in opening.copper))


def track_open_lengths(track: _Track, openings: MaskOpenings) -> tuple[float, float]:
    """``(open mm, partly open mm)`` of one track under the openings on its
    side of the board; ``(0, 0)`` for a track on an inner layer."""
    side = _SIDES.get(track.layer)
    (x0, y0), (x1, y1) = track.start, track.end
    length = math.hypot(x1 - x0, y1 - y0)
    if side is None or length <= 0 or track.width_mm <= 0:
        return 0.0, 0.0
    half = track.width_mm / 2.0
    box = (min(x0, x1) - half, min(y0, y1) - half, max(x0, x1) + half, max(y0, y1) + half)
    near = [o for o in openings.near(side, box) if not _is_landing(o, track)]
    if not near:
        return 0.0, 0.0
    ux, uy = (x1 - x0) / length, (y1 - y0) / length
    edge = max(half - TOL_MM, 0.0)
    offsets = (0.0, edge, -edge, edge / 2.0, -edge / 2.0)

    def state(s: float) -> int:
        """2 open (the whole cross-section), 1 partly open, 0 covered."""
        cx, cy = x0 + ux * s, y0 + uy * s
        hits = sum(any(o.contains(cx - uy * d, cy + ux * d) for o in near) for d in offsets)
        return 2 if hits == len(offsets) else (1 if hits else 0)

    n = max(8, math.ceil(length / STEP_MM))
    totals = [0.0, 0.0, 0.0]
    prev_s, prev = 0.0, state(0.0)
    for i in range(1, n + 1):
        s = length * i / n
        cur = state(s)
        if cur == prev:
            totals[cur] += s - prev_s
        else:                              # bisect the change to the tolerance
            lo, hi = prev_s, s
            while hi - lo > TOL_MM / 8.0:
                mid = (lo + hi) / 2.0
                if state(mid) == prev:
                    lo = mid
                else:
                    hi = mid
            cut = (lo + hi) / 2.0
            totals[prev] += cut - prev_s
            totals[cur] += s - cut
        prev_s, prev = s, cur
    return totals[2], totals[1]


class MaskCoverage:
    """Per-net open / covered lengths on the outer layers whose stackup
    declares a solder mask. Build it with :func:`mask_coverage`."""

    def __init__(self, tracks: list[_Track], openings: MaskOpenings,
                 masked_layers: set[str]) -> None:
        self._tracks = tracks
        self.openings = openings
        self.masked_layers = masked_layers
        self._nets: dict[int, dict] = {}

    def net(self, net_id: int) -> dict:
        """``{"open_mm", "partly_open_mm", "outer_mm"}``: the net's length with
        its full width under an opening, the length only partly under one, and
        its whole length on the masked outer layers. Unrounded."""
        got = self._nets.get(net_id)
        if got is None:
            open_mm = partly = outer = 0.0
            for tr in self._tracks:
                if tr.net_id != net_id or tr.width_mm <= 0 \
                        or tr.layer not in self.masked_layers:
                    continue
                outer += math.hypot(tr.end[0] - tr.start[0], tr.end[1] - tr.start[1])
                o, p = track_open_lengths(tr, self.openings)
                open_mm += o
                partly += p
            got = self._nets[net_id] = {
                "open_mm": open_mm, "partly_open_mm": partly, "outer_mm": outer}
        return got

    def summary(self, open_nets: list[str]) -> dict:
        """The ``mask_openings`` block of a report."""
        out: dict = {"checked": True, "layers": sorted(self.masked_layers),
                     "openings": {side: kinds for side, kinds in self.openings.counts().items()
                                  if _layer_of(side) in self.masked_layers},
                     "nets_under_an_opening": open_nets, "rule": RULE}
        if self.openings.not_read:
            out["not_read"] = dict(sorted(self.openings.not_read.items()))
        if self.openings.approximated:
            out["approximated"] = dict(sorted(self.openings.approximated.items()))
        return out


def _layer_of(side: str) -> str:
    return next(cu for cu, mask in _SIDES.items() if mask == side)


def mask_coverage(pcb_path, tracks: list[_Track], stackup: list,
                  net_names: dict[int, str] | None = None) -> MaskCoverage | None:
    """The board's :class:`MaskCoverage`, or ``None`` when no outer layer of
    ``stackup`` declares a solder mask (nothing is read, nothing changes).
    ``net_names`` is ``_parse_pcb``'s ``id -> name`` table of the same board."""
    masked = {ly.name for ly in stackup
              if ly.kind == "copper" and getattr(ly, "mask", None) is not None
              and ly.name in _SIDES}
    if not masked:
        return None
    name_to_id = (None if net_names is None
                  else {name: nid for nid, name in net_names.items()})
    return MaskCoverage(tracks, read_mask_openings(sexpr.load(pcb_path), name_to_id), masked)


# --- what a reader reports --------------------------------------------------

def open_length_mm(cov: dict | None) -> float:
    """The net's length read on the bare figure: its full-width-open length,
    ``0.0`` under the tolerance."""
    return cov["open_mm"] if cov and cov["open_mm"] > TOL_MM else 0.0


def section_keys(cov: dict | None) -> dict:
    """The keys a report row carries when its net runs under an opening:

    * ``mask_coverage`` — ``"open"`` (all of its masked-layer length is),
      ``"mixed"``, or ``"partly_open"`` (only windows narrower than the trace:
      nothing is read differently);
    * ``mask_open_length_mm`` — read on the bare-copper figure;
    * ``mask_covered_length_mm`` — the rest of its masked-layer length;
    * ``mask_partly_open_length_mm`` — when there is any; inside the covered
      length.

    ``{}`` when nothing is open: a covered net's row is what it was."""
    if not cov or (cov["open_mm"] <= TOL_MM and cov["partly_open_mm"] <= TOL_MM):
        return {}
    open_mm = open_length_mm(cov)
    covered = max(cov["outer_mm"] - open_mm, 0.0)
    out = {"mask_coverage": (COVERAGE_PARTLY if open_mm <= 0 else
                             COVERAGE_OPEN if covered <= TOL_MM else COVERAGE_MIXED),
           "mask_open_length_mm": round(open_mm, 3),
           "mask_covered_length_mm": round(covered, 3)}
    if cov["partly_open_mm"] > TOL_MM:
        out["mask_partly_open_length_mm"] = round(cov["partly_open_mm"], 3)
    return out
