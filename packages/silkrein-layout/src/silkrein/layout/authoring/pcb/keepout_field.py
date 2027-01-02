"""Rule areas that bar footprints, as the placer and the score see them (SR-3528).

A library footprint can carry rule areas of its own — a radio module's antenna
keep-out, a card connector's slot, a power module's mounting-hole ring — and a
spec can declare board-level ones (``board.keepouts``). KiCad's DRC
(``items_not_allowed``, measured on 10.0.4 in SR-3557) flags a footprint whose
courtyard overlaps such an area when the area bars footprints and is on the
OUTER COPPER layer of the footprint's side; a shared edge is clear, and a
footprint is never in its own area.

This module is that rule on catalog geometry, before a board file exists:

* :func:`library_areas` — the areas a library footprint draws, footprint-local,
  as the FRONT-side library stores them;
* :class:`KeepoutField` — every area of one circuit. :meth:`KeepoutField.obstacles`
  puts each at its owner's pose and side with SR-3511's board-frame transform
  (:func:`board_frame.local_to_board`, the back-side mirror of SR-3506 included)
  and swaps the side it bars for an owner on the back;
  :meth:`KeepoutField.intrusions` lists the parts inside one.

A part is tested on its spacing-envelope box (``courtyard_rect_world``), which
contains the courtyard KiCad tests, against the area's own polygon (convex
pieces, separating axes). So a placement with no intrusion here has none in
``check_placement`` or KiCad; the reverse does not hold for a part whose drawn
courtyard is smaller than its box. The verdict on a placed board asks for the
drawn part (``drawn``, #162): a corner of a part turned by 45 degrees can be out
of its box, by 1.3 mm for a generated SOT-223.

#633: the board's mounting holes and the off-board part of an outline polygon
(:mod:`.board_walls`) are fixed obstacles here too, on both sides. Their
``kind`` tells them from a rule area.

It has no placer imports: the score reads it too.
"""
from __future__ import annotations

from copy import copy
from typing import NamedTuple

from silkrein.core import sexpr
from silkrein.parts.authoring.pcb.back_side import is_back
from silkrein.parts.authoring.pcb.board_frame import local_to_board
from silkrein.parts.authoring.pcb.hole_keepout import area_name, keepout_outline

from ..pcb_writer import FOOTPRINT_CATALOG
from . import footprint_geom as geom
from .board_features import _board_keepout_layers
from .board_walls import OUTLINE_NAME, hole_name, hole_outline, off_board
from .courtyard_outline import polygon_pieces
from .drawn_shape import distance_to_part
from .placement_board import _keepout_of
from .placement_check import _sat_depth

Rect = tuple[float, float, float, float]

#: Box overlaps up to this deep (mm) are contact, not intrusion. KiCad and
#: ``check_placement`` allow a shared edge (the latter to 1 um).
TOL_MM = 1e-6
#: How far past its box a drawn curve is still looked at.
_CURVE_MM = 0.01
_AXIS_EPS = 1e-9


class Area(NamedTuple):
    """One footprint-barring rule area of a library footprint, footprint-local
    as the front-side library draws it. ``sides`` are the sides it bars for an
    owner on the FRONT."""
    name: str
    sides: frozenset
    outline: tuple


class Piece(NamedTuple):
    """One convex piece of a posed area. ``poly`` is ``None`` for an
    axis-aligned rectangle, where ``box`` is the piece."""
    box: Rect
    poly: tuple | None


class Obstacle(NamedTuple):
    """A rule area on the board: ``owner`` is the ref of the part it belongs to
    (``""`` = the board's own), ``sides`` the sides it bars ("F" / "B").

    ``kind`` is ``AREA``, or for a place with no board under it ``HOLE`` or
    ``OUTLINE`` (#633). ``margin`` is the room a part is asked to leave round it
    (mm); the obstacles a placement is judged on have none. ``ruled``: it is a rule
    area in the board file, as the keep-out round a hole is and the hole is not."""
    owner: str
    name: str
    sides: frozenset
    pieces: tuple
    box: Rect
    kind: str = "area"
    margin: float = 0.0
    ruled: bool = True


AREA, HOLE, OUTLINE = "area", "mounting_hole", "outline"


_AREA_CACHE: dict[str, tuple[str, tuple]] = {}


def _sides(keepout) -> frozenset:
    return frozenset(s for s in "FB" if keepout.bars_footprints_on(s))


def library_areas(footprint_key: str) -> tuple:
    """The :class:`Area` s of a library pass-through catalog entry; ``()`` for a
    footprint with none, or one the catalog emits from pads (which carries no
    zone to the board). Cached per key on the source text, as the envelope is."""
    cat = FOOTPRINT_CATALOG.get(footprint_key)
    src = cat.get("library_source_text") if cat else None
    if not src:
        return ()
    cached = _AREA_CACHE.get(footprint_key)
    if cached is not None and cached[0] is src:
        return cached[1]
    areas: list[Area] = []
    if "(zone" in src and "not_allowed" in src:
        root = sexpr.loads(src)
        for node in (root if sexpr.tag_of(root) == "footprint" else ()):
            if not isinstance(node, list) or sexpr.tag_of(node) != "zone":
                continue
            keepout = _keepout_of(node, "")
            sides = _sides(keepout) if keepout is not None else frozenset()
            if sides:
                areas.append(Area(keepout.name, sides, tuple(keepout.outline)))
    out = tuple(areas)
    _AREA_CACHE[footprint_key] = (src, out)
    return out


def part_areas(part) -> tuple:
    """The areas of a part: its footprint's own, and the one round a hole whose spec asks for
    room for a screw head (#1302)."""
    outline = keepout_outline(part)
    own = (Area(area_name(part), frozenset("FB"), tuple(outline)),) if outline else ()
    return (*library_areas(part.footprint), *own)


def _box(points) -> Rect:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


def _piece(poly) -> Piece:
    n = len(poly)
    rect = n == 4 and all(
        abs(poly[i][0] - poly[(i + 1) % n][0]) <= _AXIS_EPS
        or abs(poly[i][1] - poly[(i + 1) % n][1]) <= _AXIS_EPS for i in range(n))
    return Piece(_box(poly), None if rect else tuple(poly))


def _pieces(outline) -> tuple:
    return tuple(_piece(p) for p in polygon_pieces(list(outline)))


def _shift(piece: Piece, dx: float, dy: float) -> Piece:
    x0, y0, x1, y1 = piece.box
    poly = piece.poly
    return Piece((x0 + dx, y0 + dy, x1 + dx, y1 + dy),
                 None if poly is None else tuple((x + dx, y + dy) for x, y in poly))


def side_of(part) -> str:
    return "B" if is_back(part) else "F"


def box_depth(a: Rect, b: Rect) -> float:
    """How far two boxes interpenetrate (the shorter axis); 0.0 at contact."""
    dx = min(a[2], b[2]) - max(a[0], b[0])
    dy = min(a[3], b[3]) - max(a[1], b[1])
    return min(dx, dy) if dx > TOL_MM and dy > TOL_MM else 0.0


def piece_depth(rect: Rect, piece: Piece) -> float:
    """How deep the box ``rect`` is in one piece of an area; 0.0 when clear."""
    depth = box_depth(rect, piece.box)
    if depth <= 0.0 or piece.poly is None:
        return depth
    x0, y0, x1, y1 = rect
    return _sat_depth([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], list(piece.poly))


def grown(rect: Rect, by: float) -> Rect:
    return (rect[0] - by, rect[1] - by, rect[2] + by, rect[3] + by) if by else rect


def depth_in(rect: Rect, obstacle: Obstacle) -> float:
    """How deep ``rect`` (with the obstacle's margin round it) is in ``obstacle``
    (its deepest piece); 0.0 when clear."""
    rect = grown(rect, obstacle.margin)
    if box_depth(rect, obstacle.box) <= 0.0:
        return 0.0
    return max((piece_depth(rect, p) for p in obstacle.pieces), default=0.0)


class KeepoutField:
    """The footprint-barring rule areas of one circuit: each part's own, and the
    board's (``board.keepouts`` with ``footprints: "not_allowed"``), with its
    mounting holes and the outside of its outline polygon (#633).

    Falsy when there is none — every caller skips its work then, which is what
    keeps a board with no such area byte-identical."""

    def __init__(self, parts, board=None):
        self.local = {p.ref: areas for p in parts
                      if (areas := part_areas(p))}
        self.fixed = (*self._board_obstacles(board), *_board_walls(board))
        self._posed: dict[tuple, tuple] = {}

    def __bool__(self) -> bool:
        return bool(self.local or self.fixed)

    def with_margin(self, mm: float) -> KeepoutField:
        """This field, asking for ``mm`` of room at a hole or the board's edge:
        what a part is moved by, never what a placement is judged on. Itself
        when the board has neither."""
        if not mm or all(ob.kind == AREA for ob in self.fixed):
            return self
        roomy = copy(self)
        roomy.fixed = tuple(ob if ob.kind == AREA else ob._replace(margin=mm)
                            for ob in self.fixed)
        return roomy

    def rule_areas(self, holes=()) -> KeepoutField:
        """This field without the board's walls, but with the keep-out of each of its mounting
        ``holes`` that has one: the board file has it as a rule area on both sides."""
        areas = copy(self)
        areas.fixed = tuple(ob for ob in self.fixed if ob.kind == AREA)
        for i, hole in enumerate(holes):
            if hole.has_keepout:
                ring = hole_outline(hole)
                areas.fixed += (Obstacle("", f"{hole_name(i, hole)} keepout", frozenset("FB"),
                                         _pieces(ring), _box(ring)),)
        return areas

    @staticmethod
    def _board_obstacles(board) -> list[Obstacle]:
        out: list[Obstacle] = []
        for ko in (getattr(board, "keepouts", None) or ()):
            if getattr(ko, "footprints", "allowed") != "not_allowed":
                continue
            layers = _board_keepout_layers(ko, getattr(board, "layers", 2) or 2)
            sides = frozenset(s for s in "FB" if f"{s}.Cu" in layers)
            if sides:
                x0, y0, x1, y1 = ko.rect_mm
                box = (float(x0), float(y0), float(x1), float(y1))
                out.append(Obstacle("", str(ko.name), sides, (Piece(box, None),), box))
        return out

    def posed(self, ref: str, part, rot_deg: float) -> tuple:
        """``ref``'s areas about its footprint origin at ``rot_deg``, on the
        side ``part`` is on: ``((name, sides, pieces, box), …)``."""
        back = is_back(part)
        key = (part.footprint, float(rot_deg) % 360.0, back)
        if getattr(part, "keepout_diameter_mm", None):      # its area has the part's own name
            key = (ref, *key)
        hit = self._posed.get(key)
        if hit is None:
            rows = []
            for area in self.local.get(ref, ()):
                pts = [local_to_board(p, (0.0, 0.0), rot_deg, back=back)
                       for p in area.outline]
                pieces = _pieces(pts)
                if not pieces:
                    continue
                sides = (frozenset("FB".replace(s, "") for s in area.sides)
                         if back else area.sides)
                rows.append((area.name, sides, pieces, _box(pts)))
            hit = self._posed[key] = tuple(rows)
        return hit

    def owned(self, ref: str, part, pos, rot_deg: float) -> list[Obstacle]:
        """``ref``'s own areas with its footprint origin at ``pos``."""
        dx, dy = pos
        return [Obstacle(ref, name, sides, tuple(_shift(p, dx, dy) for p in pieces),
                         (box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy))
                for name, sides, pieces, box in self.posed(ref, part, rot_deg)]

    def obstacles(self, by_ref: dict, positions: dict, rotations: dict) -> list[Obstacle]:
        """Every area where it is now: the board's, then each owner's (in ref
        order) at its pose and side."""
        out = list(self.fixed)
        for ref in sorted(self.local):
            part = by_ref.get(ref)
            if part is None or ref not in positions:
                continue
            out.extend(self.owned(ref, part, positions[ref],
                                  rotations.get(ref, part.rotation_deg)))
        return out

    def intrusions(self, by_ref: dict, positions: dict, rotations: dict, *,
                   back_refs=None, shapes=None, drawn=None) -> list[dict]:
        """Parts inside an area that bars their side: ``[{ref, keepout,
        keepout_of, side, depth_mm}]``, by ref. ``back_refs`` names parts on the
        back that ``by_ref`` still holds as front-side parts; ``shapes`` as in
        :func:`.board_score.score_board`. ``drawn(ref, obstacle)``: how deep a part is
        in a rule area as it is drawn, which then says whether it is in it."""
        if not self:
            return []
        obstacles = self.obstacles(by_ref, positions, rotations)
        rows: list[dict] = []
        for ref in sorted(positions):
            part = by_ref.get(ref)
            if part is None:
                continue
            side = "B" if back_refs and ref in back_refs else side_of(part)
            rect = near = None
            for ob in obstacles:
                if ob.owner == ref or side not in ob.sides:
                    continue
                if rect is None and shapes is None:
                    rect = geom.courtyard_rect_world(
                        part, at=positions[ref],
                        rot_deg=rotations.get(ref, part.rotation_deg))
                depth = depth_in(rect, ob) if shapes is None else shapes.depth_in(ref, ob)
                ruled = drawn is not None and ob.ruled
                if ruled:
                    near = near or _wherever_drawn(
                        part, positions[ref], rotations.get(ref, part.rotation_deg))
                    deep = drawn(ref, ob) if depth_in(near, ob) > 0.0 else 0.0
                    depth = deep and (depth or deep)
                if depth > 0.0 and (ob.kind != HOLE or ruled or shapes is not None or _on_hole(
                        part, positions[ref], rotations.get(ref, part.rotation_deg), ob.box)):
                    rows.append({"ref": ref, "keepout": ob.name,
                                 "keepout_of": ob.owner or None, "side": side,
                                 "depth_mm": round(depth, 3),
                                 **({} if ob.kind == AREA else {"kind": ob.kind})})
        return rows


def _wherever_drawn(part, at, rot_deg: float) -> Rect:
    """A box round all a turned part draws: round its box at 0 degrees, turned. The box
    of a turned part is round its turned pads, and its courtyard may be out of that."""
    a, b, c, d = geom.courtyard_offset_rect(part, rot_deg=0.0)
    corners = [local_to_board(p, at, rot_deg) for p in ((a, b), (c, b), (c, d), (a, d))]
    return grown(_box(corners), _CURVE_MM)


def _on_hole(part, at, rot_deg: float, box: Rect) -> bool:
    """Is the drawn courtyard or a pad of ``part`` on the hole whose obstacle has the
    bounding ``box``? The empty corner of a part's own box may be (#633)."""
    centre = ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)
    return distance_to_part(centre, part, at, rot_deg) < (box[2] - box[0]) / 2.0 - TOL_MM


def _board_walls(board) -> list[Obstacle]:
    """The board's mounting holes, its cutouts and the outside of its outline polygon
    (#633). A part over a cutout is off the board like one past the edge."""
    out: list[Obstacle] = []

    def add(name, kind, polygons, ruled=False):
        pieces = tuple(p for poly in polygons for p in _pieces(poly))
        if pieces:
            box = _box([c for p in pieces for c in (p.box[:2], p.box[2:])])
            out.append(Obstacle("", name, frozenset("FB"), pieces, box, kind, ruled=ruled))

    for i, hole in enumerate(getattr(board, "mounting_holes", None) or ()):
        add(hole_name(i, hole), HOLE, [hole_outline(hole)], hole.has_keepout)
    polygon = getattr(board, "outline_polygon", None)
    if polygon:
        size, (ox, oy) = board.size_mm, board.origin_mm
        add(OUTLINE_NAME, OUTLINE, off_board(
            polygon, None if size is None else (ox, oy, ox + size[0], oy + size[1])))
    for cutout in getattr(board, "cutouts", None) or ():
        add(cutout.name, OUTLINE, [cutout.polygon])
    return out


def describe(row: dict) -> str:
    """``R3 in U1 'no_parts' (2.0 mm)`` — one intrusion row, for a note."""
    if row.get("kind") == HOLE:
        return f"{row['ref']} on mounting hole {row['keepout']} ({row['depth_mm']:g} mm)"
    if row.get("kind") == OUTLINE and row["keepout"] != OUTLINE_NAME:
        return f"{row['ref']} over the board cutout {row['keepout']} ({row['depth_mm']:g} mm)"
    if row.get("kind") == OUTLINE:
        return f"{row['ref']} past the board outline ({row['depth_mm']:g} mm)"
    where = (f"{row['keepout_of']} '{row['keepout']}'" if row["keepout_of"]
             else f"board area '{row['keepout']}'")
    return f"{row['ref']} in {where} ({row['depth_mm']:g} mm)"
