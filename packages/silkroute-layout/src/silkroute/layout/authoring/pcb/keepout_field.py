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
courtyard is smaller than its box.

It has no placer imports: the score reads it too.
"""
from __future__ import annotations

from typing import NamedTuple

from silkroute.core import sexpr
from silkroute.parts.authoring.pcb.back_side import is_back
from silkroute.parts.authoring.pcb.board_frame import local_to_board

from ..pcb_writer import FOOTPRINT_CATALOG
from . import footprint_geom as geom
from .board_features import _board_keepout_layers
from .courtyard_outline import polygon_pieces
from .placement_board import _keepout_of
from .placement_check import _sat_depth

Rect = tuple[float, float, float, float]

#: Box overlaps up to this deep (mm) are contact, not intrusion. KiCad and
#: ``check_placement`` allow a shared edge (the latter to 1 um).
TOL_MM = 1e-6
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
    (``""`` = the board's own), ``sides`` the sides it bars ("F" / "B")."""
    owner: str
    name: str
    sides: frozenset
    pieces: tuple
    box: Rect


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


def depth_in(rect: Rect, obstacle: Obstacle) -> float:
    """How deep ``rect`` is in ``obstacle`` (its deepest piece); 0.0 when clear."""
    if box_depth(rect, obstacle.box) <= 0.0:
        return 0.0
    return max((piece_depth(rect, p) for p in obstacle.pieces), default=0.0)


class KeepoutField:
    """The footprint-barring rule areas of one circuit: each part's own, and the
    board's (``board.keepouts`` with ``footprints: "not_allowed"``).

    Falsy when there is none — every caller skips its work then, which is what
    keeps a board with no such area byte-identical."""

    def __init__(self, parts, board=None):
        self.local = {p.ref: areas for p in parts
                      if (areas := library_areas(p.footprint))}
        self.fixed = tuple(self._board_obstacles(board))
        self._posed: dict[tuple, tuple] = {}

    def __bool__(self) -> bool:
        return bool(self.local or self.fixed)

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
                   back_refs=None) -> list[dict]:
        """Parts inside an area that bars their side: ``[{ref, keepout,
        keepout_of, side, depth_mm}]``, by ref. ``back_refs`` names parts on the
        back that ``by_ref`` still holds as front-side parts."""
        if not self:
            return []
        obstacles = self.obstacles(by_ref, positions, rotations)
        rows: list[dict] = []
        for ref in sorted(positions):
            part = by_ref.get(ref)
            if part is None:
                continue
            side = "B" if back_refs and ref in back_refs else side_of(part)
            rect = None
            for ob in obstacles:
                if ob.owner == ref or side not in ob.sides:
                    continue
                if rect is None:
                    rect = geom.courtyard_rect_world(
                        part, at=positions[ref],
                        rot_deg=rotations.get(ref, part.rotation_deg))
                depth = depth_in(rect, ob)
                if depth > 0.0:
                    rows.append({"ref": ref, "keepout": ob.name,
                                 "keepout_of": ob.owner or None, "side": side,
                                 "depth_mm": round(depth, 3)})
        return rows


def describe(row: dict) -> str:
    """``R3 in U1 'no_parts' (2.0 mm)`` — one intrusion row, for a note."""
    where = (f"{row['keepout_of']} '{row['keepout']}'" if row["keepout_of"]
             else f"board area '{row['keepout']}'")
    return f"{row['ref']} in {where} ({row['depth_mm']:g} mm)"
