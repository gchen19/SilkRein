"""Read a ``.kicad_pcb``'s copper and outline as drawable shapes (SR-2594).

One pass over the board file gives, per copper layer, the shapes that are copper —
tracks, arcs, vias, pads, the STORED zone fills and copper graphics — and the board
outline as closed loops. It is the geometry half of the copper-balance report; the
drawing half is :mod:`kicad_mcp.copper_raster`.

What it does not read is named, not hidden: copper TEXT and anything on a shape it
does not know (a bezier without its four points among them) land in
``BoardCopper.not_counted`` so the report can say so.

**What the film carries decides (SR-3326).** A few degenerate items are copper to
KiCad's DRC, SVG plot and ``pcb export stats`` and yet draw NOTHING in its gerber
plot — and the gerber is what is manufactured. :func:`read_board_copper` leaves those
out and lists each one in ``BoardCopper.not_plotted``. Measured on KiCad 10.0.0
(``tests/test_copper_zero_length_3326.py`` pins every row against a live plot):

=====================================================  ==========  ==============
item (2 mm pen)                                        gerber      here
=====================================================  ==========  ==============
``segment``, start = end                               nothing     left out
track ``arc``, start = end, mid under 10 nm away       nothing     left out
``gr_line`` / ``fp_line``, start = end                 nothing     left out
``gr_rect`` / ``fp_rect``, start = end                 nothing     left out
``gr_poly`` / ``fp_poly`` of no area once simplified    nothing     left out
``gr_arc`` / ``fp_arc``, start = mid = end             the dot     counted
``gr_circle`` / ``fp_circle`` of radius 0              the dot     counted
``gr_curve``, four equal points                        the dot     counted
``gr_rect`` of zero height (a line)                    the line    counted
pad primitive ``gr_line`` / ``gr_poly``, degenerate    drawn       counted
=====================================================  ==========  ==============

"Equal" is equal in KiCad's own unit, the nanometre, in the item's own coordinates:
a 1 nm segment is plotted, one of 0.4 nm is not.

**The plot depends on the KiCad that plots it (#132).** Later 10.0.x releases plot
some of these items the way their DRC sees them: by 10.0.4 a zero-length stroke is
the round dot of its pen and a polygon is plotted as written (no simplification, so a
polygon on one line is its pen's stroke); 10.0.9 also plots an arc whose mid point is
one of its ends, or whose centre is out of range, as the straight run. A
zero-size rectangle and a polygon whose points all coincide still plot nothing.
:data:`PLOT_RULES` is that table and :func:`plot_rules_for` picks the row for a
``kicad-cli version``; the table above is the 10.0.0 row, and the default.

Three more readings follow the plot (``tests/test_copper_reader_plot_3479_3480_3481.py``
re-measures each): a copper graphic with no fill and a stroke width of 0 has a 0.1 mm
pen (SR-3479 — KiCad's DRC sees it too, so it is drawn in every mode); and, when
``as_plotted``, an arc whose mid point is one of its ends is the arc KiCad plots for it
(SR-3480, :func:`silkrein.core.arc_geometry.plotted_arc_circle`), and a polygon is
simplified first, so a spike goes with its pen (SR-3481, :func:`simplified_outline`).

**One item has no defined area on the film (#124).** A ``gr_arc`` / ``fp_arc`` so flat
that its centre is more than 2³¹ nm away can be plotted about a centre that is cut off, so
that its two ends do not fit one circle, or the long way round. What a CAM tool makes of
it is not known. No area is guessed: it is left out and listed in
``BoardCopper.plot_undefined``. :mod:`silkrein.core.flat_arc_plot` says which arcs those
are; the others that flat plot as the straight run, and are read so.
"""
from __future__ import annotations

import functools
import math
import os
import re
from collections import Counter
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Any

from . import sexpr
from .copper_raster import (
    Point,
    arc_points,
    bezier_points,
    circle_points,
    rot,
    shoelace,
)
from .flat_arc_plot import STRAIGHT, flat_arc_plot

#: The shape kinds a layer's copper is reported under.
KINDS = ("zones", "tracks", "pads", "vias", "graphics")

#: Endpoints closer than this are one outline corner (mm).
OUTLINE_JOIN_TOL_MM = 0.01


@dataclass
class Shape:
    """One drawable: ``op`` is ``circle`` | ``capsule`` | ``rrect`` | ``poly``."""
    op: str
    args: tuple


@dataclass
class BoardCopper:
    copper_layers: list[str]
    #: ``{layer: {kind: [Shape, ...]}}``
    shapes: dict[str, dict[str, list[Shape]]]
    #: Closed outline loops (outer boundary and cut-outs alike), board mm.
    outline_loops: list[list[Point]]
    outline_closed: bool
    outline_bbox: tuple[float, float, float, float] | None
    zones: int = 0
    zones_filled: int = 0
    keepout_zones: int = 0
    #: ``{layer: mm²}`` — shoelace area of the stored fill polygons (analytic).
    zone_fill_area: dict[str, float] = field(default_factory=dict)
    #: ``{layer: names}`` of zones that carry no fill on that layer.
    zones_unfilled: dict[str, list[str]] = field(default_factory=dict)
    not_counted: dict[str, int] = field(default_factory=dict)
    #: One record per item that is left out because KiCad's gerber plot draws no copper
    #: for it (SR-3326): ``kind`` (its key in :attr:`not_counted`), ``item``, ``layers``,
    #: ``at_mm``, ``width_mm`` and, where the file gives them, ``net`` / ``reference``
    #: / ``uuid``.
    not_plotted: list[dict[str, Any]] = field(default_factory=list)
    #: One record (same keys) per item that is left out because the gerber plot of it is
    #: not the arc in the file, so its copper is not known (#124).
    plot_undefined: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    #: ``{layer: mm}`` — length of item boundary that is (or may be) curved, zone
    #: fills left out. An area KiCad takes from its polygonised shapes falls short of
    #: the true one by at most its chord error times this length (SR-3327).
    curved_edge_mm: dict[str, float] = field(default_factory=dict)


def _s(x: Any) -> str:
    v = sexpr._sym(x)
    return v if v is not None else str(x)


def _num(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _xy(node: list | None) -> Point | None:
    if node is None or len(node) < 3:
        return None
    return _num(node[1]), _num(node[2])


def _at(node: list) -> tuple[float, float, float]:
    at = sexpr.first(node, "at")
    if at is None:
        return 0.0, 0.0, 0.0
    rot_deg = at[3] if len(at) > 3 and isinstance(at[3], (int, float)) else 0.0
    return _num(at[1]), _num(at[2]), float(rot_deg)


def _stroke_width(node: list) -> float:
    stroke = sexpr.first(node, "stroke")
    if stroke is not None:
        return _num(sexpr.value_of(stroke, "width", 0.0))
    return _num(sexpr.value_of(node, "width", 0.0))


def _is_filled(node: list) -> bool:
    fill = sexpr.first(node, "fill")
    if fill is None or len(fill) < 2:
        return False
    return _s(fill[1]) not in ("no", "none")


def _pts(node: list, max_err: float) -> list[Point]:
    """The points of a ``(pts …)`` child, arcs flattened."""
    pts = sexpr.first(node, "pts")
    out: list[Point] = []
    for child in (pts or [])[1:]:
        tag = sexpr.tag_of(child)
        if tag == "xy":
            out.append((_num(child[1]), _num(child[2])))
        elif tag == "arc":
            a, m, e = (_xy(sexpr.first(child, k)) for k in ("start", "mid", "end"))
            if a and m and e:
                out.extend(arc_points(a, m, e, max_err))
    return out


def _layers_of(node: list) -> list[str]:
    lay = sexpr.first(node, "layers")
    if lay is not None:
        return [_s(x) for x in lay[1:]]
    one = sexpr.value_of(node, "layer")
    return [_s(one)] if one is not None else []


def _expand_copper(names: list[str], copper: list[str]) -> list[str]:
    out: list[str] = []
    for name in names:
        if name in ("*.Cu", "F&B.Cu"):
            picked = copper if name == "*.Cu" else [c for c in copper if c in ("F.Cu", "B.Cu")]
            out.extend(c for c in picked if c not in out)
        elif name in copper and name not in out:
            out.append(name)
    return out


def _curved_edge(op: str, args: tuple) -> float:
    """Length of one shape's boundary that KiCad would have to polygonise (mm).

    A polygon's whole perimeter counts: a filled circle and a polygon with arcs in it
    arrive here already flattened, and are not told apart from a straight-sided one.
    """
    if op == "circle":
        return 2.0 * math.pi * args[2]
    if op == "capsule":
        return math.pi * args[2]                        # the two round ends
    if op == "rrect":
        return 2.0 * math.pi * max(0.0, min(args[4], args[2] / 2.0, args[3] / 2.0))
    if op == "poly":
        pts = args[0]
        return sum(math.dist(a, b) for a, b in zip(pts, pts[1:] + pts[:1], strict=True))
    return 0.0


#: The ``not_counted`` kinds of an item KiCad's gerber plot draws no copper for (SR-3326).
NOT_PLOTTED_KINDS = ("track_zero_length", "arc_track_zero_length",
                     "copper_line_zero_length", "copper_rect_zero_size",
                     "copper_poly_zero_area")

#: The ``not_counted`` kind of a graphic arc so flat that the plot misdraws it (#124).
ARC_CENTRE_OUT_OF_RANGE = "copper_arc_centre_out_of_range"

#: KiCad plots a track arc whose mid point is within this many nm of both its ends as
#: the straight segment start → end (measured: 9 nm is, 10 nm is not).
ARC_TRACK_DEGENERATE_NM = 10


def _nm(p: Point) -> tuple[int, int]:
    """A point in KiCad's internal unit — where two points are, or are not, the same."""
    return round(p[0] * 1e6), round(p[1] * 1e6)


#: KiCad draws a copper graphic that has no fill and a stroke width of 0 with a pen of
#: this width (mm) — in its gerber plot and its DRC alike, whatever the board's plot or
#: default line-width settings say (SR-3479, measured on KiCad 10.0.0).
ZERO_WIDTH_PEN_MM = 0.1


@dataclass(frozen=True)
class PlotRules:
    """What one KiCad's gerber plot does with degenerate copper (#132). Every flag is
    a measurement: the truth-table tests re-measure each one on the live kicad-cli."""
    #: the first KiCad these rules were measured on
    kicad: str
    #: a segment, track arc, ``gr_line`` or ``fp_line`` of no length plots nothing
    #: (SR-3326); off: it plots the round dot of its pen
    drops_zero_length_strokes: bool
    #: a copper polygon is simplified before it is plotted — a spike goes, and one of
    #: no area plots nothing (SR-3481); off: it is plotted as written, pen and all
    simplifies_polygons: bool
    #: an arc whose mid point is one of its ends plots as a half circle (or so,
    #: SR-3480); off: as the straight run start → end
    half_circle_arcs: bool
    #: a roundrect pad's mask aperture is the pad offset by its margin: corner radius
    #: ``rratio * min(w, h) + margin`` (#100); off: the corner is recomputed from the
    #: grown size, ``rratio * min(w + 2m, h + 2m)`` — a squarer corner
    offsets_roundrect_mask: bool = True
    #: a graphic arc whose centre is out of range (2³¹ nm) plots as the straight run start
    #: → end (#124); off: about the centre cut off at the limit, which need not fit
    straightens_flat_arcs: bool = False


#: Measured, oldest first. The 10.0.4 row was measured on 10.0.4 (official AppImage)
#: and again on 10.0.8 (PPA), which plots the same. KiCad 10.0.1–10.0.3 and
#: 10.0.5–10.0.7 were not measured: :func:`plot_rules_for` reads each with the newest
#: row at or below it.
PLOT_RULES: tuple[PlotRules, ...] = (
    PlotRules("10.0.0", drops_zero_length_strokes=True, simplifies_polygons=True,
              half_circle_arcs=True, offsets_roundrect_mask=False),
    PlotRules("10.0.4", drops_zero_length_strokes=False, simplifies_polygons=False,
              half_circle_arcs=True),
    PlotRules("10.0.9", drops_zero_length_strokes=False, simplifies_polygons=False,
              half_circle_arcs=False, straightens_flat_arcs=True),
)


def _version_key(version: str) -> tuple[int, ...] | None:
    nums = re.findall(r"\d+", version.split("-")[0].split("+")[0])
    return tuple(int(n) for n in nums[:3]) if nums else None


def plot_rules_for(kicad_version: str | None) -> PlotRules:
    """The :data:`PLOT_RULES` row for a ``kicad-cli version`` string: the newest one
    measured at or below it. ``None``, an unreadable string or a KiCad older than
    10.0.0 gets the 10.0.0 row."""
    key = _version_key(kicad_version) if kicad_version else None
    if key is None:
        return PLOT_RULES[0]
    rows = [r for r in PLOT_RULES if _version_key(r.kicad) <= key]
    return rows[-1] if rows else PLOT_RULES[0]


@functools.lru_cache(maxsize=8)
def _installed_version(kicad_bin: str | None, path: str | None) -> str | None:
    from .cli import KiCadCli
    from .unrun_check import TOOL_FAILURES
    try:
        return KiCadCli().version() or None
    except TOOL_FAILURES:     # no kicad-cli, or one that will not run: the 10.0.0 row
        return None


def installed_plot_rules() -> PlotRules:
    """The :data:`PLOT_RULES` row of the installed kicad-cli (``$KICAD_BIN``, else the
    one on ``PATH``), asked once per process and binary; the 10.0.0 row without one."""
    return plot_rules_for(_installed_version(os.environ.get("KICAD_BIN"),
                                             os.environ.get("PATH")))


def _in_line(a: tuple[int, int], b: tuple[int, int], c: tuple[int, int]) -> bool:
    """``b`` on the straight line through ``a`` and ``c`` (or on ``a``), exactly."""
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) == 0


def simplified_outline(pts: list[Point]) -> list[Point]:
    """A closed point list as KiCad's gerber plot draws a copper polygon (SR-3481).

    It simplifies the outline first: a repeated point goes, and so does every point
    on the straight line through its two neighbours — which takes the tip of a spike
    (``… b, c, b …``) with it, and then the repeated ``b``. Repeated until nothing
    changes; exact, in nm. Fewer than three points left is a polygon of no area, which
    the plot draws nothing for — fill and pen alike (SR-3326). A pad primitive is not
    simplified: its spike is plotted.
    """
    out: list[Point] = []
    q: list[tuple[int, int]] = []
    for p in pts:
        out.append(p)
        q.append(_nm(p))
        while len(q) >= 3 and _in_line(q[-3], q[-2], q[-1]):
            del out[-2], q[-2]
        if len(q) == 2 and q[0] == q[1]:
            del out[-1], q[-1]
    while len(q) >= 3:                       # the seam between the last and the first
        if _in_line(q[-2], q[-1], q[0]):
            del out[-1], q[-1]
        elif _in_line(q[-1], q[0], q[1]):
            del out[0], q[0]
        else:
            break
    return out


def _graphic_not_plotted(tag: str, node: list, max_err: float,
                         rules: PlotRules) -> str | None:
    """The ``not_counted`` kind of a stroked copper graphic KiCad's gerber plot draws
    nothing for, else ``None``. Coordinates are the item's own: a footprint's turn
    does not make a zero-length line any longer."""
    if tag in ("line", "rect"):
        a, b = _xy(sexpr.first(node, "start")), _xy(sexpr.first(node, "end"))
        if a and b and _nm(a) == _nm(b) and (tag == "rect" or rules.drops_zero_length_strokes):
            return "copper_line_zero_length" if tag == "line" else "copper_rect_zero_size"
    elif tag == "poly":
        pts = _pts(node, max_err)
        if len(pts) >= 3 and (len(simplified_outline(pts)) < 3 if rules.simplifies_polygons
                              else len({_nm(p) for p in pts}) == 1):
            return "copper_poly_zero_area"
    return None


class _Reader:
    """``as_plotted``: leave out, and list in :attr:`not_plotted`, the degenerate
    items KiCad's gerber plot draws no copper for (SR-3326). Off by default — a caller
    that keeps clear of copper, or mirrors KiCad's DRC, wants them drawn. ``rules``:
    which KiCad's plot (#132; default the 10.0.0 row)."""

    def __init__(self, doc: list, max_err: float, *, as_plotted: bool = False,
                 rules: PlotRules | None = None):
        self.doc = doc
        self.max_err = max_err
        self.as_plotted = as_plotted
        self.rules = rules or PLOT_RULES[0]
        #: An arc whose mid point is one of its ends: the half circle (or so) KiCad's
        #: gerber plot draws when ``as_plotted`` (up to 10.0.8), else the straight run
        #: (SR-3480).
        self.arc_rule: str | None = \
            "shape" if as_plotted and self.rules.half_circle_arcs else None
        self.not_plotted: list[dict[str, Any]] = []
        self.plot_undefined: list[dict[str, Any]] = []
        self.nets: dict[int, str] = {
            n[1]: _s(n[2]) for n in doc
            if sexpr.tag_of(n) == "net" and len(n) >= 3 and isinstance(n[1], int)}
        self.reference: str | None = None       # of the footprint being read
        self.footprint_at = (0.0, 0.0, 0.0)     # its (x, y, angle); zeros on the board
        self.copper: list[str] = []
        for layer in (sexpr.first(doc, "layers") or [])[1:]:
            if isinstance(layer, list) and len(layer) >= 3 and \
                    _s(layer[2]) in ("signal", "power", "mixed", "jumper"):
                self.copper.append(_s(layer[1]))
        self.shapes: dict[str, dict[str, list[Shape]]] = {
            c: {k: [] for k in KINDS} for c in self.copper}
        self.edge_open: list[list[Point]] = []
        self.edge_loops: list[list[Point]] = []
        self.not_counted: Counter = Counter()
        self.curved: dict[str, float] = dict.fromkeys(self.copper, 0.0)

    def add(self, layer: str, kind: str, op: str, *args) -> None:
        if layer in self.shapes:
            self.shapes[layer][kind].append(Shape(op, args))
            if kind != "zones":         # a stored fill is KiCad's own polygon already
                self.curved[layer] = self.curved.get(layer, 0.0) + _curved_edge(op, args)

    def leave_out(self, kind: str, node: list, layers: list[str], at: Point,
                  width: float) -> None:
        """Name one item the gerber plot draws no copper for (SR-3326), or draws in a
        way that is not the arc in the file (#124)."""
        self.not_counted[kind] += 1
        rec: dict[str, Any] = {"kind": kind, "item": sexpr.tag_of(node), "layers": layers,
                               "at_mm": [round(at[0], 6), round(at[1], 6)],
                               "width_mm": width}
        net = sexpr.value_of(node, "net")
        if net is not None:
            rec["net"] = self.nets.get(net, net) if isinstance(net, int) else _s(net)
        if self.reference is not None:
            rec["reference"] = self.reference
        uuid = sexpr.value_of(node, "uuid")
        if uuid is not None:
            rec["uuid"] = _s(uuid)
        (self.plot_undefined if kind == ARC_CENTRE_OUT_OF_RANGE
         else self.not_plotted).append(rec)

    def stroke(self, layer: str, kind: str, pts: list[Point], width: float,
               bent: bool = False) -> None:
        """The pen of ``width`` along ``pts``. ``bent``: ``pts`` is a flattened arc,
        circle or bezier, whose curved boundary is its two sides and one pen's ends —
        not a pair of round ends per chord."""
        if not bent:
            for a, b in pairwise(pts):
                self.add(layer, kind, "capsule", a, b, width)
        elif layer in self.shapes:
            self.shapes[layer][kind].extend(
                Shape("capsule", (a, b, width)) for a, b in pairwise(pts))
            self.curved[layer] = self.curved.get(layer, 0.0) + math.pi * width \
                + 2.0 * sum(math.dist(a, b) for a, b in pairwise(pts))

    # -- graphics (board level and inside a footprint) -------------------------
    def open_run(self, tag: str, node: list, tf, *, counted: bool) -> list[Point] | None:
        """The points a ``line`` / ``arc`` / ``curve`` item's pen runs along, in board
        mm. A cubic bezier (SR-3426) is stroked like an arc and never filled; one
        without its four points is named in :attr:`not_counted` when ``counted``."""
        if tag == "line":
            a, b = _xy(sexpr.first(node, "start")), _xy(sexpr.first(node, "end"))
            return [tf(*a), tf(*b)] if a and b else None
        if tag == "arc":
            a, m, e = (_xy(sexpr.first(node, k)) for k in ("start", "mid", "end"))
            return [tf(*p) for p in arc_points(a, m, e, self.max_err, plotted=self.arc_rule)] \
                if a and m and e else None
        pts = _pts(node, self.max_err)
        if len(pts) != 4:
            if counted:
                self.not_counted["copper_curve"] += 1
            return None
        return [tf(*p) for p in bezier_points(*pts, self.max_err)]

    def flat_arc(self, node: list) -> str | None:
        """What the plot makes of an arc whose centre is out of range (#124)."""
        a, m, e = (_xy(sexpr.first(node, k)) for k in ("start", "mid", "end"))
        return flat_arc_plot(a, m, e, self.footprint_at,
                             straightens=self.rules.straightens_flat_arcs)

    def closed_run(self, tag: str, node: list, tf) -> list[Point] | None:
        """The outline of a ``rect`` / ``circle`` / ``poly`` item in board mm — a
        polygon's raw point list, as KiCad's DRC sees it."""
        if tag == "rect":
            a, b = _xy(sexpr.first(node, "start")), _xy(sexpr.first(node, "end"))
            return [tf(a[0], a[1]), tf(b[0], a[1]), tf(b[0], b[1]), tf(a[0], b[1])] \
                if a and b else None
        if tag == "circle":
            c, e = _xy(sexpr.first(node, "center")), _xy(sexpr.first(node, "end"))
            if not (c and e):
                return None
            r = math.hypot(e[0] - c[0], e[1] - c[1])
            return [tf(*p) for p in circle_points(c[0], c[1], r, self.max_err)]
        pts = _pts(node, self.max_err)
        return [tf(*p) for p in pts] if len(pts) >= 3 else None

    def graphic(self, node: list, tf, kind: str = "graphics") -> None:
        """One ``gr_*`` / ``fp_*`` item. ``tf`` maps item coordinates to board mm."""
        tag = (sexpr.tag_of(node) or "")[3:]
        layers = _layers_of(node)
        on_edge = "Edge.Cuts" in layers
        cu = _expand_copper(layers, self.copper)
        if not on_edge and not cu:
            return
        # a polygon without a ``(fill …)`` is a filled one
        filled = _is_filled(node) or (tag == "poly" and sexpr.first(node, "fill") is None)
        width = _stroke_width(node)
        if width <= 0 and not filled:
            width = ZERO_WIDTH_PEN_MM           # an outline is never invisible (SR-3479)
        loop: list[Point] | None = None
        line: list[Point] | None = None
        if tag in ("line", "arc", "curve"):
            line = self.open_run(tag, node, tf, counted=bool(cu))
        elif tag in ("rect", "circle", "poly"):
            loop = self.closed_run(tag, node, tf)
        elif tag in ("text", "text_box"):
            if cu:
                self.not_counted["copper_text"] += 1
            return
        else:
            if cu:
                self.not_counted[f"copper_{tag or 'item'}"] += 1
            return
        if on_edge:
            if loop:
                self.edge_loops.append(loop)
            elif line:
                self.edge_open.append(line)
        if cu and width > 0 and self.as_plotted and (loop or line):
            gone = _graphic_not_plotted(tag, node, self.max_err, self.rules)
            flat = self.flat_arc(node) if tag == "arc" else None
            if flat == STRAIGHT:
                line = [line[0], line[-1]]
            elif flat:
                gone = ARC_CENTRE_OUT_OF_RANGE
            if gone:
                self.leave_out(gone, node, cu, (loop or line)[0], width)
                return
        if cu and loop and tag == "poly" and self.as_plotted and self.rules.simplifies_polygons:
            loop = [tf(*p) for p in simplified_outline(_pts(node, self.max_err))]
            if len(loop) < 3:                   # no area and no pen: nothing (SR-3481)
                return
        for layer in cu:
            if loop:
                if filled:
                    self.add(layer, kind, "poly", loop)
                if width > 0:
                    self.stroke(layer, kind, loop + loop[:1], width, bent=tag == "circle")
            elif line and width > 0:
                self.stroke(layer, kind, line, width,
                            bent=tag == "arc" or (tag == "curve" and len(line) > 2))

    # -- tracks / vias ---------------------------------------------------------
    def track(self, node: list) -> None:
        a, b = _xy(sexpr.first(node, "start")), _xy(sexpr.first(node, "end"))
        layer = _s(sexpr.value_of(node, "layer", ""))
        width = _num(sexpr.value_of(node, "width", 0.0))
        if not (a and b) or width <= 0:
            return
        is_arc = sexpr.tag_of(node) == "arc"
        m = _xy(sexpr.first(node, "mid")) if is_arc else None
        if self.as_plotted and self.rules.drops_zero_length_strokes and \
                layer in self.shapes and _nm(a) == _nm(b) and (
                m is None or round(math.dist(_nm(m), _nm(a))) < ARC_TRACK_DEGENERATE_NM):
            self.leave_out("arc_track_zero_length" if is_arc else "track_zero_length",
                           node, [layer], a, width)
            return
        pts = arc_points(a, m, b, self.max_err, plotted=self.arc_rule and "track") \
            if m else [a, b]
        self.stroke(layer, "tracks", pts, width, bent=len(pts) > 2)

    def via(self, node: list) -> None:
        at = _xy(sexpr.first(node, "at"))
        size = _num(sexpr.value_of(node, "size", 0.0))
        span = [_s(x) for x in (sexpr.first(node, "layers") or [])[1:]]
        if at is None or size <= 0 or len(span) < 2:
            return
        idx = [self.copper.index(n) for n in span if n in self.copper]
        if len(idx) < 2:
            return
        if sexpr.first(node, "remove_unused_layers") is not None:
            self.not_counted["via_remove_unused_layers"] += 1
        if sexpr.first(node, "padstack") is not None:
            self.not_counted["via_custom_padstack"] += 1
        for layer in self.copper[min(idx):max(idx) + 1]:
            self.add(layer, "vias", "circle", at[0], at[1], size / 2.0)

    # -- pads ------------------------------------------------------------------
    def pad(self, node: list, fx: float, fy: float, frot: float) -> None:
        if len(node) < 4:
            return
        ptype, shape = _s(node[2]), _s(node[3])
        layers = _expand_copper(_layers_of(node), self.copper)
        if not layers:
            return
        px, py, prot = _at(node)
        size = sexpr.first(node, "size")
        w = _num(size[1]) if size is not None and len(size) > 1 else 0.0
        h = _num(size[2]) if size is not None and len(size) > 2 else w
        drill = sexpr.first(node, "drill")
        if ptype == "np_thru_hole":
            dnum = [float(x) for x in (drill or [])[1:] if isinstance(x, (int, float))]
            dw = dnum[0] if dnum else 0.0
            dh = dnum[1] if len(dnum) > 1 else dw
            if w <= dw + 1e-9 and h <= dh + 1e-9:
                return                      # a bare mechanical hole: no copper
        if sexpr.first(node, "remove_unused_layers") is not None:
            self.not_counted["pad_remove_unused_layers"] += 1
        if sexpr.first(node, "padstack") is not None:
            self.not_counted["pad_custom_padstack"] += 1
        # shape centre, and the frame the primitives are drawn in (SR-3503: a
        # custom pad's primitives move with the drill offset, like its anchor)
        sx, sy, tf = _pad_frame(px, py, prot, fx, fy, frot, _drill_offset(node))
        for layer in layers:
            self._pad_shape(layer, shape, node, sx, sy, w, h, prot)
            if shape == "custom":
                # A primitive has no layer of its own: draw it on each pad layer.
                for prim in (sexpr.first(node, "primitives") or [])[1:]:
                    if isinstance(prim, list):
                        self._pad_primitive(prim, tf, layer)

    def _pad_shape(self, layer: str, shape: str, node: list, sx: float, sy: float,
                   w: float, h: float, prot: float) -> None:
        """The pad's own outline (for ``custom``, its anchor) on one layer."""
        if shape == "circle":
            self.add(layer, "pads", "circle", sx, sy, w / 2.0)
        elif shape == "oval":
            half = abs(w - h) / 2.0
            a, b = ((-half, 0.0), (half, 0.0)) if w >= h else ((0.0, -half), (0.0, half))
            du, dv = rot(*a, -prot)
            eu, ev = rot(*b, -prot)
            self.add(layer, "pads", "capsule", (sx + du, sy + dv), (sx + eu, sy + ev),
                     min(w, h))
        elif shape == "rect":
            self.add(layer, "pads", "rrect", sx, sy, w, h, 0.0, prot)
        elif shape == "roundrect":
            ratio = _num(sexpr.value_of(node, "roundrect_rratio", 0.25))
            if _num(sexpr.value_of(node, "chamfer_ratio", 0.0)) > 0 and \
                    sexpr.first(node, "chamfer") is not None:
                self.not_counted["pad_chamfer_drawn_unchamfered"] += 1
            self.add(layer, "pads", "rrect", sx, sy, w, h, ratio * min(w, h), prot)
        elif shape == "trapezoid":
            self.add(layer, "pads", "poly",
                     trapezoid_corners(sx, sy, w, h, rect_delta(node), prot))
        elif shape == "custom":
            opts = sexpr.first(node, "options")
            anchor = _s(sexpr.value_of(opts, "anchor", "circle")) if opts else "circle"
            if anchor == "rect":
                self.add(layer, "pads", "rrect", sx, sy, w, h, 0.0, prot)
            else:
                self.add(layer, "pads", "circle", sx, sy, w / 2.0)
        else:
            self.not_counted[f"pad_shape_{shape}"] += 1

    def _pad_primitive(self, prim: list, tf, layer: str) -> None:
        tag = (sexpr.tag_of(prim) or "")[3:]
        width = _num(sexpr.value_of(prim, "width", 0.0))
        # a polygon without a ``(fill …)`` is a filled one, as on the board (#124)
        filled = _is_filled(prim) or (tag == "poly" and sexpr.first(prim, "fill") is None)
        if width <= 0 and (tag in ("line", "arc") or
                           (tag in ("circle", "rect", "poly") and not filled)):
            width = ZERO_WIDTH_PEN_MM           # as for a board graphic (SR-3479)
        if tag == "poly":
            pts = [tf(*p) for p in _pts(prim, self.max_err)]
            if len(pts) >= 3:
                if filled:
                    self.add(layer, "pads", "poly", pts)
                if width > 0:
                    for a, b in zip(pts, pts[1:] + pts[:1], strict=True):
                        self.add(layer, "pads", "capsule", a, b, width)
        elif tag == "line":
            a, b = _xy(sexpr.first(prim, "start")), _xy(sexpr.first(prim, "end"))
            if a and b and width > 0:
                self.add(layer, "pads", "capsule", tf(*a), tf(*b), width)
        elif tag == "arc":
            a, m, e = (_xy(sexpr.first(prim, k)) for k in ("start", "mid", "end"))
            if a and m and e and width > 0:
                # KiCad polygonises a pad primitive, and there an arc whose start is
                # its end has no sweep: it plots the pen put down once (SR-3325)
                pts = [tf(*a), tf(*a)] if math.dist(a, e) < 1e-9 else \
                    [tf(*p) for p in arc_points(a, m, e, self.max_err,
                                                plotted=self.arc_rule and "pad")]
                self.stroke(layer, "pads", pts, width, bent=len(pts) > 2)
        elif tag == "circle":
            c, e = _xy(sexpr.first(prim, "center")), _xy(sexpr.first(prim, "end"))
            if c and e:
                r = math.hypot(e[0] - c[0], e[1] - c[1])
                wc = tf(*c)
                if filled:
                    self.add(layer, "pads", "circle", wc[0], wc[1], r + width / 2.0)
                elif width > 0:
                    pts = [tf(*p) for p in circle_points(c[0], c[1], r, self.max_err)]
                    self.stroke(layer, "pads", pts + pts[:1], width, bent=True)
        elif tag == "rect":
            a, b = _xy(sexpr.first(prim, "start")), _xy(sexpr.first(prim, "end"))
            if a and b:
                pts = [tf(a[0], a[1]), tf(b[0], a[1]), tf(b[0], b[1]), tf(a[0], b[1])]
                if filled:
                    self.add(layer, "pads", "poly", pts)
                if width > 0:
                    for p, q in zip(pts, pts[1:] + pts[:1], strict=True):
                        self.add(layer, "pads", "capsule", p, q, width)
        else:
            self.not_counted[f"pad_primitive_{tag or 'item'}"] += 1

    def footprint(self, node: list) -> None:
        fx, fy, frot = _at(node)
        self.reference = _footprint_reference(node)
        self.footprint_at = (fx, fy, frot)

        def tf(u: float, v: float) -> Point:
            du, dv = rot(u, v, -frot)
            return fx + du, fy + dv

        for child in node:
            tag = sexpr.tag_of(child)
            if tag == "pad":
                self.pad(child, fx, fy, frot)
            elif tag and tag.startswith("fp_"):
                self.graphic(child, tf)
            elif tag == "zone":
                self.not_counted["footprint_zone"] += 1
        self.reference = None
        self.footprint_at = (0.0, 0.0, 0.0)


def _drill_offset(pad: list) -> Point | None:
    """A pad's ``(drill … (offset dx dy))``, or None."""
    drill = sexpr.first(pad, "drill")
    return _xy(sexpr.first(drill, "offset")) if drill is not None else None


def rect_delta(pad: list) -> Point:
    """A ``trapezoid`` pad's ``(rect_delta dx dy)``; ``(0, 0)`` without one."""
    d = sexpr.first(pad, "rect_delta")
    return (_num(d[1]) if d is not None and len(d) > 1 else 0.0,
            _num(d[2]) if d is not None and len(d) > 2 else 0.0)


def trapezoid_corners(sx: float, sy: float, w: float, h: float, delta: Point,
                      prot: float) -> list[Point]:
    """The four corners of a ``trapezoid`` pad in board mm: shape centre
    ``(sx, sy)``, ``(size w h)``, ``(rect_delta dx dy)`` and the pad's absolute
    angle. In the pad's frame (y down) the left side is ``h + dx`` long and the
    right ``h - dx``; the bottom side is ``w + dy`` and the top ``w - dy`` — each
    corner moves by half the delta. DRC-measured, SR-3503."""
    ddx, ddy = delta[0] / 2.0, delta[1] / 2.0
    hw, hh = w / 2.0, h / 2.0
    corners = []
    for u, v in ((-hw + ddy, -hh - ddx), (hw - ddy, -hh + ddx),
                 (hw + ddy, hh - ddx), (-hw - ddy, hh + ddx)):
        du, dv = rot(u, v, -prot)
        corners.append((sx + du, sy + dv))
    return corners


def _pad_frame(px: float, py: float, prot: float, fx: float, fy: float, frot: float,
               off: Point | None = None):
    """``(cx, cy, tf)``: the centre of a pad's SHAPE in board mm and the map from
    the shape's own frame (where its ``primitives`` are written) to the board. The
    footprint's rotation places the pad; the pad's angle — absolute in a board
    file — alone turns the frame, and the drill ``off`` set, written in that
    turned frame, moves the shape (anchor and primitives alike, SR-3503) off the
    pad's position. A back-side pad is stored already mirrored, so nothing is
    negated (DRC-measured on a custom pad, F.Cu and B.Cu, SR-3462)."""
    ox, oy = rot(px, py, -frot)
    cx, cy = fx + ox, fy + oy
    if off and (off[0] or off[1]):
        du, dv = rot(off[0], off[1], -prot)
        cx, cy = cx + du, cy + dv

    def tf(u: float, v: float) -> Point:
        du, dv = rot(u, v, -prot)
        return cx + du, cy + dv

    return cx, cy, tf


def pad_primitive_shapes(pad: list, fp_at: tuple[float, float, float], *,
                         max_err_mm: float = 0.001) -> tuple[list[Shape], dict[str, int]]:
    """The ``(primitives …)`` copper of ONE pad node as board-mm :class:`Shape` s,
    plus ``{kind: count}`` of the primitives that could not be read (SR-3462).

    The same reading :func:`read_board_copper` draws — one transform, one set of
    primitive rules — for a caller that needs the copper of a single pad rather than
    a layer (the via pad guard). The pad's own outline or anchor is NOT included:
    that is :mod:`silkrein.core.pad_rect`'s. A pad that is not ``custom`` has no
    primitives and gives ``([], {})``.

    One thing more than the layer reader: a ``gr_curve`` primitive is stroked as its
    flattened bezier (the layer reader names it in ``not_counted`` instead).
    """
    rd = _Reader([], max_err_mm)
    rd.shapes = {"pad": {k: [] for k in KINDS}}
    px, py, prot = _at(pad)
    _cx, _cy, tf = _pad_frame(px, py, prot, *fp_at, _drill_offset(pad))
    for prim in (sexpr.first(pad, "primitives") or [])[1:]:
        if not isinstance(prim, list) or not (sexpr.tag_of(prim) or "").startswith("gr_"):
            continue                    # ``(width …)`` / ``(fill …)`` of the group
        if sexpr.tag_of(prim) == "gr_curve":
            pts = _pts(prim, max_err_mm)
            width = _num(sexpr.value_of(prim, "width", 0.0))
            if len(pts) == 4 and width > 0:
                run = [tf(*p) for p in bezier_points(*pts, max_err_mm)]
                rd.stroke("pad", "pads", run, width, bent=True)
                continue
        rd._pad_primitive(prim, tf, "pad")
    return rd.shapes["pad"]["pads"], dict(rd.not_counted)


def _footprint_reference(node: list) -> str | None:
    for child in node:
        tag = sexpr.tag_of(child)
        if tag in ("property", "fp_text") and len(child) >= 3 and \
                _s(child[1]) == ("Reference" if tag == "property" else "reference"):
            return _s(child[2])
    return None


def _close_outline(open_runs: list[list[Point]], tol: float):
    """Chain open runs end-to-end into closed loops. Returns ``(loops, leftovers)``."""
    runs = [list(r) for r in open_runs if len(r) >= 2]
    loops: list[list[Point]] = []
    left = 0
    while runs:
        cur = runs.pop()
        grew = True
        while grew and math.dist(cur[0], cur[-1]) > tol:
            grew = False
            for k, other in enumerate(runs):
                if math.dist(cur[-1], other[0]) <= tol:
                    cur += other[1:]
                elif math.dist(cur[-1], other[-1]) <= tol:
                    cur += other[::-1][1:]
                else:
                    continue
                runs.pop(k)
                grew = True
                break
        if math.dist(cur[0], cur[-1]) <= tol and len(cur) >= 4:
            loops.append(cur[:-1])
        else:
            left += 1
    return loops, left


def read_board_copper(pcb: Path | str, *, max_err_mm: float = 0.001,
                      as_plotted: bool = True,
                      plot_rules: PlotRules | None = None) -> BoardCopper:
    """Parse ``pcb`` into per-layer copper shapes and the board outline.

    ``as_plotted`` (default): an item KiCad's gerber plot draws no copper for — a
    zero-length stroke, a zero-size rectangle, a zero-area polygon — is left out and
    listed in ``not_plotted`` (SR-3326). ``False`` draws them as KiCad's DRC sees them.
    ``plot_rules``: whose plot — :func:`plot_rules_for` of the KiCad that will plot the
    gerbers (#132); ``None`` is the KiCad 10.0.0 row.
    """
    doc = sexpr.load(pcb)
    rd = _Reader(doc, max_err_mm, as_plotted=as_plotted, rules=plot_rules)
    zones = filled = keepouts = 0
    fill_area: dict[str, float] = dict.fromkeys(rd.copper, 0.0)
    unfilled: dict[str, list[str]] = {}

    def ident(x: float, y: float) -> Point:
        return x, y

    for node in doc:
        tag = sexpr.tag_of(node)
        if tag in ("segment", "arc"):
            rd.track(node)
        elif tag == "via":
            rd.via(node)
        elif tag == "footprint":
            rd.footprint(node)
        elif tag and tag.startswith("gr_"):
            rd.graphic(node, ident)
        elif tag == "zone":
            if sexpr.first(node, "keepout") is not None:
                keepouts += 1
                continue
            zones += 1
            zlayers = _expand_copper(_layers_of(node), rd.copper)
            name = _s(sexpr.value_of(node, "net_name", "") or
                      sexpr.value_of(node, "name", "") or "<no net>")
            got: set[str] = set()
            for fp in node:
                if sexpr.tag_of(fp) != "filled_polygon":
                    continue
                layer = _s(sexpr.value_of(fp, "layer", zlayers[0] if zlayers else ""))
                pts = _pts(fp, max_err_mm)
                if len(pts) < 3 or layer not in rd.shapes:
                    continue
                got.add(layer)
                rd.add(layer, "zones", "poly", pts)
                fill_area[layer] += shoelace(pts)
            if got:
                filled += 1
            for layer in zlayers:
                if layer not in got:
                    unfilled.setdefault(layer, []).append(name)

    loops, left = _close_outline(rd.edge_open, OUTLINE_JOIN_TOL_MM)
    all_loops = rd.edge_loops + loops
    bbox = None
    if all_loops or rd.edge_open:
        pts = [p for lp in all_loops for p in lp] or [p for r in rd.edge_open for p in r]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        bbox = (min(xs), min(ys), max(xs), max(ys))
    notes: list[str] = []
    if left:
        notes.append(f"{left} Edge.Cuts run(s) do not close into a loop")
    return BoardCopper(
        copper_layers=rd.copper, shapes=rd.shapes, outline_loops=all_loops,
        outline_closed=bool(all_loops) and not left, outline_bbox=bbox,
        zones=zones, zones_filled=filled, keepout_zones=keepouts,
        zone_fill_area={k: round(v, 4) for k, v in fill_area.items()},
        zones_unfilled=unfilled, not_counted=dict(rd.not_counted),
        not_plotted=rd.not_plotted, plot_undefined=rd.plot_undefined, notes=notes,
        curved_edge_mm=rd.curved)


__all__ = ["ARC_CENTRE_OUT_OF_RANGE", "KINDS", "NOT_PLOTTED_KINDS", "PLOT_RULES",
           "ZERO_WIDTH_PEN_MM", "BoardCopper", "PlotRules", "Shape", "pad_primitive_shapes",
           "plot_rules_for", "read_board_copper", "rect_delta", "simplified_outline",
           "trapezoid_corners"]
