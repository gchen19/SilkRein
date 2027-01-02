"""SR-1892 — one read of a PLACED board for the placement tools.

``check_placement`` and the channel report both need the same facts off a
``.kicad_pcb``: every footprint's pose, pads (world rect, net, drill) and
courtyard, the Edge.Cuts outline, the pours, and the rules the board would be
routed at. This is that read, once, into plain dataclasses.

Both net dialects are read through :func:`pdn_parse._net_tables` (SR-1885/SR-1904):
our emitter's ``(net N "name")`` table and KiCad 10's own save, where a pad
carries ``(net "name")`` and there is no table. A board nothing could be read
from raises :class:`BoardUnreadable` — every caller turns that into
``ok: False`` with the reason, never an empty success.

Geometry conventions (the file's own):

* board frame is y-down; a footprint ``(at x y rot)`` puts a local point at
  ``origin + R(-rot)·local`` (:func:`footprint_geom._rotate2`);
* a pad's ``(at px py angle)`` angle is ABSOLUTE (it already includes the
  footprint rotation), so the pad's orientation in the footprint frame is
  ``angle - rot``;
* a flipped footprint's local geometry is stored already mirrored, so the same
  transform holds on B.Cu.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

from silkrein.core import sexpr
from silkrein.core.analysis.pdn_graphics import joined_ring
from silkrein.core.analysis.pdn_parse import (
    _extract_net_id,
    _footprint_ref,
    _net_tables,
    _num,
    _parse_at,
)
from silkrein.core.arc_geometry import arc_circle
from silkrein.core.authoring.pad_holes import PadHole, drill_sizes
from silkrein.core.copper_geometry import _pts as _outline_pts

# BoardUnreadable (the board gave the placement tools nothing to check) is
# core's since SR-3089, so the router's fanout catches it without importing layout.
from silkrein.core.escape_plan import BoardUnreadable
from silkrein.core.kicad_files import read_project
from silkrein.core.netclass_patterns import NetClasses
from silkrein.core.pad_copper import file_pad_box
from silkrein.core.pad_rect import pad_shape_offset
from silkrein.parts.authoring.pcb.pad_offsets import local_shape_offset

from .board_shape import curve_points, drawn_paths, loose_edges, read_shape
from .courtyard_outline import courtyard_pieces, framed_pieces
from .footprint_geom import COURTYARD_CLEARANCE_MM, _rotate2, body_centre_local

Rect = tuple[float, float, float, float]

# KiCad's Board Setup default when the project does not write the key.
KICAD_DEFAULT_EDGE_CLEARANCE_MM = 0.5
_FALLBACK_CLASS = {"name": "Default", "track_width": 0.2, "clearance": 0.2,
                   "via_diameter": 0.6, "via_drill": 0.3}
_GROUND_NAME = re.compile(r"^/?(?:[ADP]?GND\w*|VSS\w*)$", re.IGNORECASE)


@dataclass
class BoardPad:
    ref: str
    num: str
    net: str                      # "" = no net
    at: tuple[float, float]       # world POSITION (the hole, a net's node)
    rect: Rect                    # world AABB of the copper
    local_at: tuple[float, float]     # the position in the footprint frame
    local_size: tuple[float, float]   # (w, h) in the footprint frame
    layers: tuple[str, ...]       # copper layers; ("*.Cu",) for a through pad
    drill_mm: float = 0.0
    kind: str = "smd"             # smd | thru_hole | np_thru_hole | connect
    # The copper as ``core`` grown by ``radius``: a rect pad is its rect and 0,
    # a circle a point and r at any angle, an oval a segment and r. Exact for
    # an oval or roundrect pad at a multiple of 90 deg; any other angle keeps
    # the (conservative) AABB.
    core: Rect = (0.0, 0.0, 0.0, 0.0)
    radius: float = 0.0
    # KiCad's own save carries the symbol pin's electrical type and name on the
    # pad (``power_in``, ``VDD``); our emitter writes neither — "" then (SR-2545).
    pintype: str = ""
    pinfunction: str = ""
    # SR-3531: how far the copper's centre sits from ``local_at`` (footprint
    # frame) — the pad's drill ``(offset …)`` turned by the pad's own angle.
    # ``rect`` and ``core`` are already the copper's; ``at`` / ``local_at``
    # stay the position.
    shape_offset_local: tuple[float, float] = (0.0, 0.0)
    # #908: a slot is a hole of width ``2 * hole_radius`` whose centre line runs
    # this far to both sides of ``local_at`` (footprint frame); (0, 0) for a round one.
    slot_local: tuple[float, float] = (0.0, 0.0)
    # #908: the ``(clearance …)`` of the pad, else of its footprint; None or 0 for none.
    own_clearance_mm: float | None = None
    # #908: how far its opening in the solder mask reaches past the copper: the pad's own
    # ``(solder_mask_margin …)``, else its footprint's, else None; and the sides it is open on.
    mask_margin_mm: float | None = None
    mask_sides: tuple[str, ...] = ()
    # The pad as the file has it, for a reader that needs its shape and not a box.
    node: list | None = field(default=None, repr=False, compare=False)
    #: the hole as drilled, world mm; ``drill_mm`` is a slot's larger axis (#904)
    hole: PadHole | None = None

    def __post_init__(self) -> None:
        if self.hole is None and self.drill_mm > 0.0:
            self.hole = PadHole.round(self.at, self.drill_mm)

    def copper_gap(self, x: float, y: float) -> float:
        """Distance from ``(x, y)`` to the copper's edge; <= 0 inside it."""
        r = self.core
        return math.hypot(max(r[0] - x, 0.0, x - r[2]),
                          max(r[1] - y, 0.0, y - r[3])) - self.radius

    @property
    def copper_local_at(self) -> tuple[float, float]:
        """Centre of the pad's copper in the footprint frame."""
        return (self.local_at[0] + self.shape_offset_local[0],
                self.local_at[1] + self.shape_offset_local[1])

    @property
    def name(self) -> str:
        return f"{self.ref}.{self.num}"

    @property
    def through(self) -> bool:
        return self.drill_mm > 0.0

    @property
    def hole_radius(self) -> float:
        """Half the hole's width; ``drill_mm`` is its longer side."""
        return self.drill_mm / 2 - math.hypot(*self.slot_local)

    def gap_to(self, other: BoardPad) -> float:
        """Copper-to-copper distance (mm); negative = overlap depth."""
        a, b = self.core, other.core
        dx = max(a[0] - b[2], b[0] - a[2])
        dy = max(a[1] - b[3], b[1] - a[3])
        d = math.hypot(dx, dy) if dx > 0 and dy > 0 else max(dx, dy)
        return d - self.radius - other.radius

    def shares_layer(self, other: BoardPad) -> bool:
        if "*.Cu" in self.layers or "*.Cu" in other.layers:
            return bool(self.layers and other.layers)
        return bool(set(self.layers) & set(other.layers))


@dataclass
class BoardPart:
    ref: str
    footprint: str
    at: tuple[float, float]
    rot: float
    side: str                     # "F" | "B"
    through_hole: bool
    pads: list[BoardPad] = field(default_factory=list)
    courtyard_local: Rect = (0.0, 0.0, 0.0, 0.0)
    # "file" (a drawn outline) | "pads" (no CrtYd graphics: pads + clearance) |
    # "envelope" (SR-2085: the placer's envelope the catalog emitter wrote — the
    # clearance is already in it)
    courtyard_source: str = "file"
    # SR-2779: convex pieces (footprint frame) tiling the DRAWN courtyard outline,
    # or None when the CrtYd graphics close no outline (or there are none) —
    # then the overlap tests fall back to ``courtyard_local``, the box.
    courtyard_pieces_local: list | None = None
    # #908: the same of each side the courtyard is drawn on, "F" | "B": KiCad holds a
    # footprint's F.CrtYd against front courtyards and its B.CrtYd against back ones.
    courtyard_by_side: dict[str, list] = field(default_factory=dict)
    # #1207: of the sides where it is a frame, one outline in another, without the opening.
    courtyard_frames: dict[str, list] = field(default_factory=dict)
    # #162: the box of what is drawn on the fabrication and silkscreen layers — the only word
    # on the body of a footprint with no courtyard. ``None`` when nothing is drawn.
    body_local: Rect | None = None
    # #162: the box of copper drawn as graphics, not as pads: a printed antenna.
    drawn_copper_local: Rect | None = None
    # The same on the other side of the board.
    copper_behind_local: Rect | None = None
    # The shapes of either: ``(layer, polygon or line, half width round it)``.
    copper_art_local: list = field(default_factory=list)

    @property
    def courtyard_method(self) -> str:
        """``"polygon"`` (tested on the drawn outline) or ``"bbox"`` (SR-2779)."""
        return "polygon" if self.courtyard_pieces_local else "bbox"

    @property
    def courtyard_pieces(self) -> list[list[tuple[float, float]]]:
        """The courtyard in board coordinates as convex pieces: the drawn
        outline's when there is one, else the one box (SR-2779)."""
        if not self.courtyard_pieces_local:
            return [self.courtyard_poly]
        return [[self.to_world(x, y) for x, y in piece] for piece in self.courtyard_pieces_local]

    @property
    def framed_courtyard_pieces(self) -> list[list[tuple[float, float]]]:
        """:attr:`courtyard_pieces` without the opening of a frame: what KiCad holds against other
        parts and their holes. Against a rule area it holds the opening too (#1207)."""
        if not self.courtyard_frames:
            return self.courtyard_pieces
        drawn = {**self.courtyard_by_side, **self.courtyard_frames}
        return [[self.to_world(x, y) for x, y in piece]
                for pieces in drawn.values() for piece in pieces]

    def to_world(self, x: float, y: float) -> tuple[float, float]:
        rx, ry = _rotate2(x, y, self.rot)
        return (self.at[0] + rx, self.at[1] + ry)

    def to_local(self, x: float, y: float) -> tuple[float, float]:
        return _rotate2(x - self.at[0], y - self.at[1], -self.rot)

    @property
    def courtyard_poly(self) -> list[tuple[float, float]]:
        x0, y0, x1, y1 = self.courtyard_local
        return [self.to_world(x, y) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]

    @property
    def courtyard_rect(self) -> Rect:
        return _bbox(self.courtyard_poly)

    @property
    def body_centre(self) -> tuple[float, float]:
        """SR-1943 — the centre of the part's courtyard on the board: the point
        "which side of it" is measured from. The footprint origin for an
        origin-centred part, bit for bit; half a pin row away from it for a
        pin-1-origin one. Same point as :func:`footprint_geom.body_centre_world`."""
        cx, cy = body_centre_local(self.courtyard_local)
        if cx == 0.0 and cy == 0.0:
            return self.at
        return self.to_world(cx, cy)

    @property
    def copper_rect(self) -> Rect:
        return _bbox([c for p in self.pads for c in _corners(p.rect)]) if self.pads \
            else (*self.at, *self.at)


@dataclass
class BoardKeepout:
    """One rule area ``(zone … (keepout …))`` of the board (SR-3528): a root-level
    one, or one a FOOTPRINT carries (a module's antenna keep-out, a connector's
    no-part area). Either way the file stores its outline in board coordinates
    (SR-3511), so nothing here is moved by the owner's pose."""
    name: str
    owner: str                    # ref of the footprint it belongs to; "" = the board's
    layers: tuple[str, ...]       # as the file lists them (``*.Cu`` not expanded)
    outline: list[tuple[float, float]]    # board mm, arcs flattened, holes joined to it
    bars: frozenset[str]          # of tracks | vias | pads | copperpour | footprints
    curved: bool = False          # the outline has arcs, so ``outline`` strays from it
    nth: int = 0                  # of the footprints called ``owner``, the how-manieth has it

    def bars_footprints_on(self, side: str) -> bool:
        """Does it bar a footprint on ``side`` ("F" | "B")? KiCad 10.0.4's DRC
        (``items_not_allowed``) flags a footprint only when the area is on that
        side's OUTER COPPER layer: an area on ``F.Cu`` does not bar a back-side
        part, and one on ``F.CrtYd``, ``Edge.Cuts`` or inner copper alone bars
        none (measured, SR-3528)."""
        if "footprints" not in self.bars:
            return False
        return any(ly in (f"{side}.Cu", "*.Cu", "F&B.Cu") for ly in self.layers)


@dataclass
class PlacedBoard:
    path: Path
    parts: dict[str, BoardPart]
    outline: Rect | None                  # Edge.Cuts bbox
    outline_polygon: list[tuple[float, float]] | None
    pours: list[dict]                     # [{"net", "layers": [...]}]
    copper_layers: list[str]
    classes: dict[str, dict]              # name -> {track_width, clearance, via_*}
    net_classes: NetClasses               # which of them a net is in, as KiCad resolves it
    min_clearance_mm: float
    edge_clearance_mm: float
    rules_source: str                     # "project" | "default"
    # SR-3528: every rule area, the board's and each footprint's own.
    keepouts: list[BoardKeepout] = field(default_factory=list)
    # #705: the holes milled through the board, as polygons.
    cutouts: list[list[tuple[float, float]]] = field(default_factory=list)
    # #162: footprints whose reference another one has as well (``parts`` holds the last), and
    # what is drawn on the Margin layer: KiCad holds copper off it as off Edge.Cuts. With them the
    # lines on Edge.Cuts when they make no outline, and ``outline_polygon`` is None for that.
    namesakes: list[BoardPart] = field(default_factory=list)
    margin: list[list[tuple[float, float]]] = field(default_factory=list)
    # copper drawn on the board itself, lettering or a logo: ``(layer, polygon)``.
    copper_art: list[tuple[str, list[tuple[float, float]]]] = field(default_factory=list)

    @property
    def pads(self) -> list[BoardPad]:
        return [p for part in self.parts.values() for p in part.pads]

    def net_class(self, net: str) -> dict:
        """What ``net`` is drawn with, each figure from its first class that states it;
        ``name`` is its first class."""
        said = self.net_classes.figures(net)
        usual = self.classes["Default"]
        return {**usual, **{k: float(said[k]) for k in usual
                            if k != "name" and said.get(k) is not None},
                "name": next(c for c in self.net_classes.names(net) if c in self.classes)}

    def poured_nets(self) -> set[str]:
        """Nets a pour carries — they make no lateral routing demand. With no
        zone on the board, ground nets by name (a placement board is usually
        checked before its pours are generated)."""
        nets = {z["net"] for z in self.pours if z["net"]}
        if nets:
            return nets
        return {p.net for p in self.pads if p.net and _GROUND_NAME.match(p.net)}

    def pour_layers(self, net: str) -> set[str]:
        return {ly for z in self.pours if z["net"] == net for ly in z["layers"]}

    def power_nets(self) -> set[str]:
        """Nets the project files under a power/ground class, plus poured nets."""
        out = set(self.poured_nets())
        names = {p.net for p in self.pads if p.net}
        return out | {n for n in names if any(
            re.search(r"power|ground|current|wide", c, re.IGNORECASE)
            for c in self.net_classes.names(n))}


def _bbox(points) -> Rect:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


# An arc's axis extreme counts only when it lies this far (mm) outside the arc's
# own three points (SR-3355). A rounded corner ends ON two extremes, and the circle
# through its 6-decimal mid point puts them a little outside: 0.45 nm on this
# repo's rounded board outlines, up to 21 nm on KiCad 10's stock courtyards. The
# smallest real bulge among those 580 stock courtyard arcs is 12 um; the checks
# that read these boxes work to 1 um (``placement_check._TOL_MM``).
ARC_BULGE_MIN_MM = 1e-4


def _beyond(points, rect: Rect) -> list[tuple[float, float]]:
    """The ``points`` more than :data:`ARC_BULGE_MIN_MM` outside ``rect``."""
    x0, y0, x1, y1 = rect
    e = ARC_BULGE_MIN_MM
    return [(x, y) for x, y in points if x < x0 - e or x > x1 + e or y < y0 - e or y > y1 + e]


def _corners(rect: Rect):
    x0, y0, x1, y1 = rect
    return ((x0, y0), (x1, y0), (x1, y1), (x0, y1))


def _layer_names(node) -> list[str]:
    out: list[str] = []
    for tag in ("layer", "layers"):
        spec = sexpr.first(node, tag)
        if spec is not None:
            out.extend(str(v).strip('"') for v in spec[1:])
    return out


def _start_end_mid(node) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for key in ("start", "end", "mid"):
        v = sexpr.first(node, key)
        if v is not None and len(v) >= 3:
            pts.append((_num(v[1]), _num(v[2])))
    return pts


def _arc_box_points(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """``pts`` = an arc's start, end, mid; returns them plus each axis extreme
    of its circle that the arc passes and that lies outside those three by more
    than :data:`ARC_BULGE_MIN_MM` (SR-3355). A whole circle (start == end, SR-3346)
    is its box's two corners."""
    arc = arc_circle(pts[0], pts[2], pts[1])
    if arc is not None and arc.whole:
        return [(arc.cx - arc.r, arc.cy - arc.r), (arc.cx + arc.r, arc.cy + arc.r)]
    if arc is not None:
        return pts + _beyond(arc.axis_extremes(), _bbox(pts))
    return pts


def _poly_xy(node) -> list[tuple[float, float]]:
    """The ``xy`` corners of a polygon's ``pts``, in file order."""
    poly = sexpr.first(node, "pts")
    if poly is None:
        return []
    return [(_num(xy[1]), _num(xy[2])) for xy in poly[1:]
            if isinstance(xy, list) and sexpr.tag_of(xy) == "xy" and len(xy) >= 3]


def _poly_arc_points(node) -> list[tuple[float, float]]:
    """Box points of the ``arc`` edges inside a polygon's ``pts`` (SR-3372)."""
    poly = sexpr.first(node, "pts")
    out: list[tuple[float, float]] = []
    for child in (poly or [])[1:]:
        if isinstance(child, list) and sexpr.tag_of(child) == "arc":
            three = _start_end_mid(child)
            if len(three) == 3:
                out.extend(_arc_box_points(three))
    return out


def _graphic_points(node) -> list[tuple[float, float]]:
    """Points whose box bounds one ``fp_*`` / ``gr_*`` graphic. A circle is its
    centre ± radius. An arc is :func:`_arc_box_points`: a three-quarter arc
    bulges well past its three points, a rounded corner does not, and keeps the
    numbers in the file (SR-3355). A polygon is its ``xy`` corners plus the same
    for each ``arc`` edge in its ``pts`` (SR-3372)."""
    tag = sexpr.tag_of(node) or ""
    pts = _start_end_mid(node)
    if tag.endswith("arc") and len(pts) == 3:
        pts = _arc_box_points(pts)
        if len(pts) == 2:                      # a whole circle
            return pts
    if tag.endswith("circle"):
        c, e = sexpr.first(node, "center"), sexpr.first(node, "end")
        if c is not None and e is not None:
            cx, cy = _num(c[1]), _num(c[2])
            r = math.hypot(_num(e[1]) - cx, _num(e[2]) - cy)
            return [(cx - r, cy - r), (cx + r, cy + r)]
    pts.extend(_poly_xy(node))
    pts.extend(_poly_arc_points(node))
    return pts


def _rotated_size(w: float, h: float, deg: float) -> tuple[float, float]:
    r = math.radians(deg)
    c, s = abs(math.cos(r)), abs(math.sin(r))
    return (w * c + h * s, w * s + h * c)


def _slot(nums: list[float], turn: float) -> tuple[float, float]:
    """:attr:`BoardPad.slot_local` of a ``(drill oval w h)``, ``turn`` degrees from the
    footprint's own axes."""
    if len(nums) < 2 or nums[0] == nums[1]:
        return (0.0, 0.0)
    half = abs(nums[0] - nums[1]) / 2
    return _rotate2(*((half, 0.0) if nums[0] > nums[1] else (0.0, half)), turn)


def _read_pad(pad, part: BoardPart, net_names, name_to_id) -> BoardPad | None:
    if len(pad) < 3:
        return None
    px, py, prot = _parse_at(pad)
    size = sexpr.first(pad, "size")
    w, h = (_num(size[1]), _num(size[2])) if size is not None and len(size) >= 3 else (0.0, 0.0)
    drill = sexpr.first(pad, "drill")
    drill_mm, slot = 0.0, (0.0, 0.0)
    if drill is not None:
        nums = [_num(v) for v in drill[1:] if isinstance(v, (int, float))]
        drill_mm = max(nums) if nums else 0.0
        slot = _slot(nums, prot - part.rot)
    layers = tuple(ly if ly != "*.Cu" else "*.Cu"
                   for ly in _layer_names(pad) if ly.endswith(".Cu"))
    nid = _extract_net_id(pad, name_to_id)
    cx, cy = part.to_world(px, py)
    shape = str(sexpr._sym(pad[3]) or pad[3]) if len(pad) >= 4 else "rect"
    box = None
    if shape == "custom":
        # #310: a custom pad's ``(size …)`` is only its anchor. Read its copper
        # (anchor ∪ primitives, :mod:`silkrein.core.pad_copper`) and take the
        # box at the pad's angle that holds it — size AND centre from that one
        # box. BOX ONLY: ``core`` / ``gap_to`` / the courtyard fallback take a
        # rectangle, so a comb pad's notches read as copper.
        box = file_pad_box((*part.at, part.rot), pad)
        w, h = box.w, box.h
    if shape == "circle":
        # A circle is the same at every angle: unlike a rectangle, turning it
        # does not grow its box (#1320).
        lw = lh = ww = wh = min(w, h)
        radius = ww / 2
    else:
        lw, lh = _rotated_size(w, h, prot - part.rot)
        ww, wh = _rotated_size(w, h, prot)
        radius = 0.0
        if abs(prot / 90.0 - round(prot / 90.0)) < 1e-6:
            if shape == "oval":
                radius = min(ww, wh) / 2
            elif shape == "roundrect":
                radius = _num(sexpr.value_of(pad, "roundrect_rratio", 0.0) or 0.0) * min(ww, wh)
    hx, hy = ww / 2 - radius, wh / 2 - radius
    # SR-3531: a drill ``(offset …)`` moves the copper off the pad's position.
    # The file writes it in the pad's frame (absolute angle ``prot``), so it
    # is ``R(-(prot - rot))·offset`` in the footprint's.
    off = pad_shape_offset(pad)
    local_off = (local_shape_offset(off, prot - part.rot)
                 if off[0] or off[1] else (0.0, 0.0))
    sx, sy = part.to_world(px + local_off[0], py + local_off[1]) if off[0] or off[1] else (cx, cy)
    if box is not None:
        sx, sy = box.cx, box.cy
        bx, by = part.to_local(sx, sy)
        local_off = (bx - px, by - py)
    return BoardPad(
        core=(sx - hx, sy - hy, sx + hx, sy + hy), radius=radius,
        ref=part.ref, num=str(pad[1]), net=net_names.get(nid or 0, "") if nid else "",
        at=(cx, cy), rect=(sx - ww / 2, sy - wh / 2, sx + ww / 2, sy + wh / 2),
        shape_offset_local=local_off, slot_local=slot,
        local_at=(px, py), local_size=(lw, lh), layers=layers, drill_mm=drill_mm,
        hole=PadHole.drilled((cx, cy), drill_sizes(pad), prot),
        kind=str(sexpr._sym(pad[2]) or pad[2]),
        pintype=str(sexpr.value_of(pad, "pintype", "") or ""),
        pinfunction=str(sexpr.value_of(pad, "pinfunction", "") or ""),
        own_clearance_mm=_own_clearance(pad),
        mask_margin_mm=_number(pad, "solder_mask_margin"),
        mask_sides=tuple(s for s in "FB" if {f"{s}.Mask", "*.Mask", "F&B.Mask"}
                         & set(_layer_names(pad))), node=pad)


def _own_clearance(node) -> float | None:
    """The ``(clearance …)`` of a pad or a footprint; 0.0 for one that asks for nothing.
    Older files write -0.000001 there, and KiCad 10.0.9's DRC holds such a pad to 0 or to
    the net class by the order of the two items: the class is what always passes (#1069)."""
    own = _number(node, "clearance")
    return None if own is None else max(own, 0.0)


def _number(node, tag: str) -> float | None:
    own = sexpr.first(node, tag)
    return _num(own[1]) if own is not None and len(own) > 1 else None


def _courtyard_by_side(nodes: list, whole: list | None) -> dict[str, list]:
    """:attr:`BoardPart.courtyard_by_side`; the box of a side's graphics that close no
    outline. ``whole``: the pieces of all of them together."""
    sides = {s: [n for n in nodes if f"{s}.CrtYd" in _layer_names(n)] for s in "FB"}
    return {s: (whole if len(of) == len(nodes) else courtyard_pieces(of))
            or [list(_corners(_bbox([p for n in of for p in _graphic_points(n)])))]
            for s, of in sides.items() if of}


_DRAWN = ("fp_line", "fp_rect", "fp_circle", "fp_arc", "fp_poly")


def _read_part(fp, net_names, name_to_id, ref: str | None = None) -> BoardPart | None:
    """``ref``: the name to file the part under; its own reference when not given, and
    ``None`` for a footprint that has none."""
    ref = _footprint_ref(fp) if ref is None else ref
    if ref is None:
        return None
    x, y, rot = _parse_at(fp)
    layer = str(sexpr.value_of(fp, "layer", "F.Cu")).strip('"')
    attr = sexpr.first(fp, "attr") or []
    part = BoardPart(ref=ref, footprint=str(fp[1]), at=(x, y), rot=rot,
                     side="B" if layer.startswith("B.") else "F",
                     through_hole=any(str(a) == "through_hole" for a in attr[1:]))
    crt: list[tuple[float, float]] = []
    crt_uuids: list[str] = []
    crt_nodes: list = []
    body: list[tuple[float, float]] = []
    for node in fp:
        if not isinstance(node, list):
            continue
        tag = sexpr.tag_of(node) or ""
        if tag == "pad":
            pad = _read_pad(node, part, net_names, name_to_id)
            # A paste-only aperture (no copper layer, no hole) is not a pad to place by.
            if pad is not None and (pad.layers or pad.through):
                if pad.own_clearance_mm is None:
                    pad.own_clearance_mm = _own_clearance(fp)
                if pad.mask_margin_mm is None:
                    pad.mask_margin_mm = _number(fp, "solder_mask_margin")
                part.pads.append(pad)
        elif tag.startswith("fp_") and any(ly.endswith(".CrtYd") for ly in _layer_names(node)):
            crt.extend(_graphic_points(node))
            crt_nodes.append(node)
            crt_uuids.append(str(sexpr.value_of(node, "uuid", "")).strip('"'))
        elif tag in _DRAWN and any(ly.endswith((".Fab", ".SilkS")) for ly in _layer_names(node)):
            body.extend(_graphic_points(node))
        elif tag in _DRAWN and any(ly.endswith(".Cu") for ly in _layer_names(node)):
            part.copper_art_local += [(ly, *p) for ly in _layer_names(node) if ly.endswith(".Cu")
                                      for p in _art_strokes(node)]
    part.body_local = _bbox(body) if body else None
    behind = f"{'F' if part.side == 'B' else 'B'}.Cu"
    back, copper = ([(x + d, y + d) for ly, p, half in part.copper_art_local
                     if (ly == behind) is there for x, y in p for d in (-half, half)]
                    for there in (True, False))
    part.drawn_copper_local = _bbox(copper) if copper else None
    part.copper_behind_local = _bbox(back) if back else None
    if crt:
        part.courtyard_local = _bbox(crt)
        part.courtyard_pieces_local = courtyard_pieces(crt_nodes)
        part.courtyard_by_side = _courtyard_by_side(crt_nodes, part.courtyard_pieces_local)
        part.courtyard_frames = {
            s: pieces for s in part.courtyard_by_side if (pieces := framed_pieces(
                [n for n in crt_nodes if f"{s}.CrtYd" in _layer_names(n)]))}
        if _is_emitted_envelope(ref, crt_uuids):
            part.courtyard_source = "envelope"
    elif part.pads:
        pts = [(p.copper_local_at[0] + sx * p.local_size[0] / 2,
                p.copper_local_at[1] + sy * p.local_size[1] / 2)
               for p in part.pads for sx in (-1, 1) for sy in (-1, 1)]
        x0, y0, x1, y1 = _bbox(pts)
        c = COURTYARD_CLEARANCE_MM
        part.courtyard_local = (x0 - c, y0 - c, x1 + c, y1 + c)
        part.courtyard_source = "pads"
    if not part.through_hole:
        part.through_hole = any(p.kind == "thru_hole" for p in part.pads)
    return part


def read_footprint(source: str) -> BoardPart:
    """A library footprint (the text of its ``.kicad_mod``) as a placed part is read, at the
    origin and not turned."""
    return _read_part(sexpr.loads(source), {}, {}, "")


def _is_emitted_envelope(ref: str, crt_uuids: list[str]) -> bool:
    """SR-2085: is this footprint's only ``*.CrtYd`` graphic the rectangle the
    catalog emitter writes (:func:`sexpr_emit._courtyard_block`)? That one is
    the placer's spacing envelope — pads ∪ body PLUS the clearance — where a
    library footprint's drawn courtyard is the outline the clearance is added
    to. Known by the emitter's deterministic uuid for the ref."""
    if len(crt_uuids) != 1:
        return False
    from .sexpr_emit import _deterministic_uuid
    return crt_uuids[0] == _deterministic_uuid(f"{ref}:courtyard")


def body_centres(pcb: Path | str | list) -> dict[str, tuple[float, float]]:
    """SR-1943 — ref → body centre (:attr:`BoardPart.body_centre`) for every
    footprint on a board, given its path, its text or its parsed s-expression.
    Reads nothing but the footprints, so it works on any board the graders see
    (no outline, no nets needed)."""
    if isinstance(pcb, list):
        root = pcb
    elif isinstance(pcb, Path) or "\n" not in str(pcb):
        root = sexpr.load(Path(pcb))
    else:
        root = sexpr.loads(str(pcb))
    out: dict[str, tuple[float, float]] = {}
    for fp in sexpr.find_all(root, "footprint"):
        part = _read_part(fp, {}, {})
        if part is not None:
            out[part.ref] = part.body_centre
    return out


def _read_outline(root) -> tuple[Rect | None, list | None]:
    pts: list[tuple[float, float]] = []
    polys: list[list[tuple[float, float]]] = []
    n_graphics = 0
    for node in root:
        if not isinstance(node, list) or not (sexpr.tag_of(node) or "").startswith("gr_"):
            continue
        if "Edge.Cuts" not in _layer_names(node):
            continue
        # a curve stays well inside the box of its control points (#1117)
        curve = curve_points(node) if sexpr.tag_of(node) == "gr_curve" else None
        pts.extend(curve or _graphic_points(node))
        n_graphics += 1
        if sexpr.tag_of(node) == "gr_poly":
            polys.append(_poly_xy(node))       # the corners only: arc points are box-only (SR-3372)
    if not pts:
        return None, None
    return _bbox(pts), (polys[0] if len(polys) == 1 and n_graphics == 1 else None)


def _read_edges(root) -> tuple[Rect | None, list | None, list]:
    """``(box, polygon, cutouts)``: :func:`_read_outline`, and for an outline that is not one
    ``gr_poly`` of straight sides the shape its graphics close into (#705), one circle or
    curve too (#1120)."""
    box, polygon = _read_outline(root)
    drawn = [n for n in root if isinstance(n, list) and (sexpr.tag_of(n) or "").startswith("gr_")
             and "Edge.Cuts" in _layer_names(n)]
    if polygon is not None and not any(map(_poly_arc_points, drawn)):
        return box, polygon, []
    return (box, *read_shape(drawn))


def _read_pours(root, net_names, name_to_id) -> list[dict]:
    out: list[dict] = []
    for zone in root:
        if not isinstance(zone, list) or sexpr.tag_of(zone) != "zone":
            continue
        if sexpr.first(zone, "keepout") is not None:
            continue
        nid = _extract_net_id(zone, name_to_id)
        net = net_names.get(nid or 0, "") if nid else ""
        layers = [ly for ly in _layer_names(zone) if ly.endswith(".Cu")]
        if net and layers:
            out.append({"net": net, "layers": layers})
    return out


_KEEPOUT_FLAGS = ("tracks", "vias", "pads", "copperpour", "footprints")
# Arc segments of a rule-area outline are flattened to this chord error (mm).
_KEEPOUT_ARC_ERR_MM = 0.005


def _keepout_of(zone, owner: str) -> BoardKeepout | None:
    ko = sexpr.first(zone, "keepout")
    polys = [n for n in zone if isinstance(n, list) and sexpr.tag_of(n) == "polygon"]
    if ko is None or not polys:
        return None
    # the first is the outline, the others are holes in it (#1069)
    outline = joined_ring([_outline_pts(p, _KEEPOUT_ARC_ERR_MM) for p in polys])
    if len(outline) < 3:
        return None
    bars = frozenset(
        flag for flag in _KEEPOUT_FLAGS
        if (node := sexpr.first(ko, flag)) is not None and len(node) > 1
        and str(sexpr._sym(node[1]) or node[1]) == "not_allowed")
    return BoardKeepout(name=str(sexpr.value_of(zone, "name", "") or ""), owner=owner,
                        layers=tuple(_layer_names(zone)), outline=outline, bars=bars,
                        curved=any(map(_poly_arc_points, polys)))


def _read_keepouts(root) -> list[BoardKeepout]:
    """SR-3528: the board's rule areas AND each footprint's own. A footprint's
    zones are children of its ``(footprint …)`` node; a walk of the root's
    ``zone`` nodes alone never sees them."""
    out: list[BoardKeepout] = []
    seen: dict[str | None, int] = {}
    for node in root:
        if not isinstance(node, list):
            continue
        tag = sexpr.tag_of(node)
        zones, nth = [(node, "")] if tag == "zone" else [], 0
        if tag == "footprint":
            owner = _footprint_ref(node)
            nth = seen.get(owner, 0)
            seen[owner] = nth + 1
            owner = owner or ""
            zones = [(z, owner) for z in node
                     if isinstance(z, list) and sexpr.tag_of(z) == "zone"]
        for zone, owner in zones:
            area = _keepout_of(zone, owner)
            if area is not None:
                area.nth = nth
                out.append(area)
    return out


def _read_margin(root) -> list[list[tuple[float, float]]]:
    """The lines on the Margin layer, curves flattened."""
    return drawn_paths([
        n for n in root if isinstance(n, list) and "Margin" in _layer_names(n) and sexpr.tag_of(n)
        in ("gr_line", "gr_rect", "gr_arc", "gr_circle", "gr_poly", "gr_curve")])


def _text_box(node) -> list[tuple[float, float]]:
    """About the room of a ``gr_text``: KiCad's letters are nearly as wide as the font size
    says, its lines 1.6 apart."""
    x, y, turn = _parse_at(node)
    effects = sexpr.first(node, "effects") or []
    font = sexpr.first(effects, "font") or []
    size = sexpr.first(font, "size") or [None, 1.0, 1.0]
    said = [str(w) for w in (sexpr.first(effects, "justify") or [])[1:]]
    text = node[2] if str(node[1]) == "locked" and isinstance(node[2], str) else node[1]
    rows = str(text).strip('"').replace("\\n", "\n").split("\n")
    w, h = max(map(len, rows)) * _num(size[2]), (1.6 * (len(rows) - 1) + 1.2) * _num(size[1])
    flip = -1 if "mirror" in said else 1
    x0 = 0.0 if "left" in said else -w if "right" in said else -w / 2
    y0 = 0.0 if "top" in said else -h if "bottom" in said else -h / 2
    box = ((x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h))
    return [(x + a, y + b) for a, b in (_rotate2(flip * u, v, turn) for u, v in box)]


_DRAWN_ON_BOARD = ("gr_text", "gr_line", "gr_rect", "gr_arc", "gr_circle", "gr_poly", "gr_curve")


def _strip(a, b, half: float) -> list[tuple[float, float]]:
    """The outline of a line of twice ``half``, square at its ends."""
    long = math.dist(a, b)
    u, v = ((b[0] - a[0]) / long * half, (b[1] - a[1]) / long * half) if long else (half, 0.0)
    return [(a[0] - u - v, a[1] - v + u), (b[0] + u - v, b[1] + v + u),
            (b[0] + u + v, b[1] + v - u), (a[0] - u + v, a[1] - v - u)]


def _read_copper_art(root) -> list[tuple[str, list[tuple[float, float]]]]:
    out = []
    for node in root:
        tag = (sexpr.tag_of(node) or "") if isinstance(node, list) else ""
        if tag not in _DRAWN_ON_BOARD or not any(ly.endswith(".Cu") for ly in _layer_names(node)):
            continue
        try:
            shapes = _art_shapes(node, tag)
        except (ValueError, IndexError, TypeError):      # KiCad would not load it either
            continue
        out += [(ly, p) for ly in _layer_names(node) if ly.endswith(".Cu") for p in shapes]
    return out


def _art_strokes(node) -> list[tuple[list[tuple[float, float]], float]]:
    """The copper of a drawn shape: polygons and lines, each with the half width round it."""
    stroke = _number(sexpr.first(node, "stroke") or [], "width")
    half = max(stroke or _number(node, "width") or 0.0, 0.0) / 2
    paths = drawn_paths([node])
    if str(sexpr.value_of(node, "fill", "no")).strip('"') not in ("no", "none"):
        return [(path, half) for path in paths]
    return [([a, b], max(half, 0.05)) for path in paths for a, b in pairwise(path)]


def _art_shapes(node, tag: str) -> list[list[tuple[float, float]]]:
    if tag == "gr_text":
        return [_text_box(node)]
    shapes = drawn_paths([node])
    filled = str(sexpr.value_of(node, "fill", "no")).strip('"') not in ("no", "none")
    # KiCad fills these only: of a line, an arc or a curve it plots the stroke (#1121, #1143)
    if filled and tag in ("gr_rect", "gr_circle", "gr_poly"):
        return shapes
    stroke = _number(sexpr.first(node, "stroke") or [], "width")
    half = max(stroke or _number(node, "width") or 0.0, 0.1) / 2
    return [_strip(a, b, half) for path in shapes for a, b in pairwise(path)]


def _read_rules(pcb: Path) -> tuple[dict, NetClasses, float, float, str]:
    """Net classes + who is in them + (min clearance, edge clearance) from the sibling
    ``.kicad_pro``; KiCad-like defaults, and ``rules_source: "default"``, when
    there is none."""
    classes = {"Default": dict(_FALLBACK_CLASS)}
    pro = pcb.with_suffix(".kicad_pro")
    try:
        data = read_project(pro)
    except (OSError, ValueError):
        return classes, NetClasses(None), 0.2, KICAD_DEFAULT_EDGE_CLEARANCE_MM, "default"
    ns = data.get("net_settings") or {}
    for cls in ns.get("classes") or []:
        name = cls.get("name")
        if name:
            classes[name] = {k: float(cls.get(k, _FALLBACK_CLASS[k]))
                             for k in ("track_width", "clearance", "via_diameter", "via_drill")}
            classes[name]["name"] = name
    rules = ((data.get("board") or {}).get("design_settings") or {}).get("rules") or {}
    return (classes, NetClasses(ns),
            float(rules.get("min_clearance", classes["Default"]["clearance"])),
            float(rules.get("min_copper_edge_clearance", KICAD_DEFAULT_EDGE_CLEARANCE_MM)),
            "project")


def _why(kind: str, pcb: Path, detail: str = "") -> str:
    """The reason a board is unreadable, in the words a caller will see."""
    return {
        "missing": f"no such board file: {pcb}",
        "parse": f"could not parse {pcb.name}: {detail}",
        "kind": f"{pcb.name} is not a kicad_pcb file",
        "empty": f"{pcb.name} has {detail} — nothing to check",
        "nets": (f"{pcb.name}: {detail} pads but none resolves to a named net — "
                 "the board's nets could not be read"),
    }[kind]


def read_placed_board(pcb_path: Path | str) -> PlacedBoard:
    """Parse ``pcb_path`` into a :class:`PlacedBoard`.

    Raises :class:`BoardUnreadable` when the file is missing or unparsable, has
    no footprints or pads, or has pads of which none resolves to a named net."""
    return read_placed_board_doc(pcb_path)[0]


def read_placed_board_doc(pcb_path: Path | str) -> tuple[PlacedBoard, list]:
    """:func:`read_placed_board` plus the parsed document it was read from, for a
    caller that also needs what a placement does not (tracks, vias, zone
    outlines — SR-2545) without parsing the file a second time."""
    pcb = Path(pcb_path)
    if not pcb.is_file():
        raise BoardUnreadable(_why("missing", pcb))
    try:
        doc = sexpr.load(pcb)
    except Exception as exc:
        raise BoardUnreadable(_why("parse", pcb, f"{type(exc).__name__}: {exc}")) from exc
    nested = doc and isinstance(doc[0], list) and sexpr.tag_of(doc[0]) == "kicad_pcb"
    root = doc[0] if nested else doc
    if sexpr.tag_of(root) != "kicad_pcb":
        raise BoardUnreadable(_why("kind", pcb))
    net_names, name_to_id = _net_tables(doc)
    parts: dict[str, BoardPart] = {}
    namesakes: list[BoardPart] = []
    for fp in root:
        if isinstance(fp, list) and sexpr.tag_of(fp) == "footprint":
            part = _read_part(fp, net_names, name_to_id)
            if part is not None:
                if part.ref in parts:
                    namesakes.append(parts[part.ref])
                parts[part.ref] = part
    n_pads = sum(len(p.pads) for p in parts.values())
    if not parts or not n_pads:
        raise BoardUnreadable(_why("empty", pcb, f"{len(parts)} footprint(s) and {n_pads} pad(s)"))
    if not any(pad.net for p in parts.values() for pad in p.pads):
        raise BoardUnreadable(_why("nets", pcb, str(n_pads)))
    outline, polygon, cutouts = _read_edges(root)
    copper = [str(ly[1]).strip('"') for ly in (sexpr.first(root, "layers") or [])[1:]
              if isinstance(ly, list) and len(ly) >= 3 and str(ly[1]).strip('"').endswith(".Cu")]
    classes, net_classes, min_clr, edge_clr, source = _read_rules(pcb)
    return PlacedBoard(
        path=pcb, parts=parts, outline=outline, outline_polygon=polygon,
        pours=_read_pours(root, net_names, name_to_id), copper_layers=copper,
        classes=classes, net_classes=net_classes, min_clearance_mm=min_clr,
        edge_clearance_mm=edge_clr, rules_source=source,
        keepouts=_read_keepouts(root), cutouts=cutouts, namesakes=namesakes,
        margin=[*_read_margin(root), *loose_edges(root)], copper_art=_read_copper_art(root)), doc
