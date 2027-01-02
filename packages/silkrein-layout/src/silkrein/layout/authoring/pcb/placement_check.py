"""SR-1892 item 2 — ``check_placement``: is this placement LEGAL, and where is it not?

The one section of the SR-1883 prototype report every agent used was legality:
each first build had 7–12 courtyard overlaps or shorts and all were fixed from
that list. This is that list and nothing else — no score, no ranking:

* ``courtyard_overlaps`` — pairs, on the board's own ``*.CrtYd`` graphics
  (what KiCad's ``courtyards_overlap`` grades), same side only. Tested on the
  drawn outline, so a part in a QFN courtyard's corner notch is clear (SR-2779);
  each row's ``method`` is ``"polygon"``, or ``"bbox"`` when a part's graphics
  close no outline and its bounding box stood in;
* ``pad_conflicts`` — pads of different nets that overlap (``short``) or sit
  closer than the board's minimum clearance (``clearance``);
* ``outside_outline`` — pads / courtyards past Edge.Cuts. KiCad has no
  footprint-outside-the-board check (SR-1899); this CALLS
  :func:`outline_fit.check_outline_fit` (SR-1907) for every footprint the catalog
  knows, so the box is the placer's (courtyard + 0.25 mm) and the verdict is
  the build's own. The prototype missed a courtyard 0.03 mm past the edge;
  five of the six SR-1883 agent boards carry one 0.06–0.20 mm past it;
* ``pth_in_courtyard`` — a drilled pad inside another part's courtyard;
* ``footprints_in_keepout`` — a part whose courtyard reaches into a rule area
  that bars footprints on its side: the board's own, or one ANOTHER part's
  footprint carries (SR-3528 — a module's keep-out, a connector's no-part
  area). KiCad reports it as ``items_not_allowed`` from 10.0.4; 10.0.0's DRC
  does not check keep-out flags at all;
* ``drc`` — ``kicad-cli pcb drc`` errors of the kinds a placement owns (every
  item a pad, a footprint or the board edge), with the measured value. One whose
  items ALL belong to one footprint (a USB-C receptacle's pads against its own
  mounting holes) goes to ``drc.footprint_internal`` as a warning, not an error
  (#378): moving the part cannot change it.

``ok`` answers "could the board be read and checked", ``legal`` answers "is it
clean". An unreadable board is ``ok: False`` with a ``reason`` — never an
empty success (SR-1885 scored such boards as perfect).

``ratsnest`` is a gross-quality WARNING, not a ranking signal: see
:func:`_ratsnest`.
"""
from __future__ import annotations

import math
import re
import tempfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from silkrein.core import sexpr
from silkrein.core.analysis.pdn_parse import _num, _parse_at
from silkrein.core.authoring.outline_shape import point_in_polygon
from silkrein.core.unrun_check import check_error_warnings, mark

from .courtyard_outline import polygon_pieces
from .footprint_geom import COURTYARD_CLEARANCE_MM, _rotate2
from .outline_fit import _point_in_polygon, rect_in_polygon, room_in_polygon
from .placement_board import (
    BoardPad,
    BoardPart,
    BoardUnreadable,
    PlacedBoard,
    _corners,
    read_placed_board,
)

_TOL_MM = 1e-3
_MAX_ROWS = 40
# Crossings per part above which a placement is "far above the norm" (SR-1883 §2,
# rp2040_min, 40 parts: capable agents 54–120 = 1.4–3.0 per part; an agent
# driving place_board 306 = 7.7; place_board alone 445–577 = 11–14).
RATSNEST_CROSSINGS_PER_PART = 5.0
_RATSNEST_MIN_PARTS = 8
# SR-2081 — the same warning, normalised by what actually crosses: ratsnest EDGES
# (pad-to-pad MST links of the nets that are not poured). Calibrated on the 48
# recorded placements with a routed outcome, four circuits, 63–174 edges
# (experiments/placement_oracle_1883/RESULTS_CROSSINGS_2081.md): 38 agent
# placements sit at 0.27–1.66 crossings per edge (median 0.79), 9 of the 10
# ``place_board`` placements at 3.13–10.11. 2.3 is the geometric mean of 1.66
# and 3.13. Per part, the highest agent value differs 2.6x between circuits;
# per edge, 1.5x.
RATSNEST_CROSSINGS_PER_EDGE = 2.3
_ADVISORY_MIN_EDGES = 20
_ADVISORY_EDGES_CALIBRATED = (63, 174)
_ADVISORY_NOTE = (
    "Advisory only. Above warn_above the ratsnest is as tangled as an automatic placement "
    "nobody has reviewed: look at the floorplan before routing. It does NOT rank reasonable "
    "placements — below warn_above a lower value is not a better placement (twelve agent boards "
    "of one circuit at 0.65 to 0.86 routed to 0 to 6 open + DRC, rank correlation +0.46) — and "
    "it is not a route prediction: 5 of the 12 recorded boards that routed badly sit below it, "
    "and 2 of the 9 above it routed, on a larger outline. Do not optimise it.")
_SIDES = ("left", "top", "right", "bottom")
_CRTYD_HALF_STROKE_MM = 0.025
# DRC kinds that are never a placement's to fix, whatever their items are.
_NOT_PLACEMENT_PREFIXES = ("lib_footprint", "silk", "text_", "footprint_type", "unresolved",
                           "extra_footprint", "missing_footprint", "duplicate_footprints",
                           "net_conflict", "unconnected", "solder_mask", "zone", "starved",
                           "track", "via_", "annular", "drill_out", "isolated_copper")
_ROUTED_ITEM = re.compile(r"^(Track|Via|Zone|Arc|Segment)\b", re.IGNORECASE)
_PAD_ITEM = re.compile(r"pad (\S+) (?:\[[^\]]*\] )?of (\S+)", re.IGNORECASE)
_FP_ITEM = re.compile(r"^Footprint (\S+)")
# A pad with no number in KiCad's item text ("NPTH pad of J1", a mounting hole).
_BARE_PAD_ITEM = re.compile(r"\bpad (?:\[[^\]]*\] )?of (\S+)", re.IGNORECASE)
_INTERNAL_NOTE = (
    "Inside one footprint: every item is that footprint's own, so no placement changes it. "
    "Fix the footprint or waive the rule; it does not count in errors or make legal false. "
    "One warning per footprint.")
#: Sides of the polygon that stands for a round hole.
_ROUND_SIDES = 64
_MEASURE = re.compile(r"(\d+\.\d+) mm; actual (-?\d+\.\d+) mm")


def _r(v: float) -> float:
    return round(float(v), 3)


# --- geometry -------------------------------------------------------------

def _sat_depth(a, b) -> float:
    """Penetration depth (mm) of two convex polygons, 0.0 when they do not
    overlap — the smallest move that separates them (separating-axis test)."""
    depth = math.inf
    for poly in (a, b):
        n = len(poly)
        for i in range(n):
            ex, ey = poly[(i + 1) % n][0] - poly[i][0], poly[(i + 1) % n][1] - poly[i][1]
            norm = math.hypot(ex, ey)
            if norm < 1e-12:
                continue
            nx, ny = -ey / norm, ex / norm
            pa = [x * nx + y * ny for x, y in a]
            pb = [x * nx + y * ny for x, y in b]
            overlap = min(max(pa), max(pb)) - max(min(pa), min(pb))
            if overlap <= _TOL_MM:
                return 0.0
            depth = min(depth, overlap)
    return depth if depth < math.inf else 0.0


def _rect_gap(a, b) -> float:
    """Edge-to-edge gap of two AABBs; negative = overlap depth."""
    dx = max(a[0] - b[2], b[0] - a[2])
    dy = max(a[1] - b[3], b[1] - a[3])
    if dx > 0 and dy > 0:
        return math.hypot(dx, dy)
    return max(dx, dy)


def _mid(a, b) -> list[float]:
    """Centre of the overlap (or of the gap) between two AABBs."""
    xs = sorted((a[0], a[2], b[0], b[2]))
    ys = sorted((a[1], a[3], b[1], b[3]))
    return [_r((xs[1] + xs[2]) / 2), _r((ys[1] + ys[2]) / 2)]


def _rect_poly(r):
    return [(r[0], r[1]), (r[2], r[1]), (r[2], r[3]), (r[0], r[3])]


def _round_poly(a, b, radius: float) -> list[tuple[float, float]]:
    """A circle round ``a``, or a slot from ``a`` to ``b``, as a convex polygon that holds all of it
    and 0.2 % more at most."""
    mid, half = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), ((b[0] - a[0]) / 2, (b[1] - a[1]) / 2)
    out, grown = [], radius / math.cos(math.pi / _ROUND_SIDES)
    turn, reach = math.atan2(half[1], half[0]), math.hypot(*half)
    for k in range(_ROUND_SIDES):
        theta = turn + 2 * math.pi * k / _ROUND_SIDES
        dx, dy = math.cos(theta), math.sin(theta)
        touch = dx * half[0] + dy * half[1]
        if abs(touch) <= 1e-12 * reach and reach:
            # A direction square to the slot touches its whole side: keep both
            # ends, in the order the directions sweep, so the long edge lies on
            # the slot's side and not just one corner (#1320).
            ends = (1, -1) if dx * half[1] - dy * half[0] < 0 else (-1, 1)
        else:
            ends = (1 if touch > 0 else -1,)
        out.extend((mid[0] + end * half[0] + grown * dx,
                    mid[1] + end * half[1] + grown * dy) for end in ends)
    return out


def _held(part: BoardPart) -> list[list[tuple[float, float]]]:
    """What a part holds against others: its courtyard, or, when it is one round hole and has none,
    the circle the box of its pad stands for (#1319)."""
    if part.courtyard_source == "pads" and len(part.pads) == 1:
        pad, (x0, y0, x1, y1) = part.pads[0], part.courtyard_local
        drilled = pad.hole is not None and pad.hole.a == pad.hole.b
        circle = pad.radius > 0 and pad.core[:2] == pad.core[2:]
        if drilled and circle and abs((x1 - x0) - (y1 - y0)) < _TOL_MM:
            centre = part.to_world((x0 + x1) / 2, (y0 + y1) / 2)
            return [_round_poly(centre, centre, (x1 - x0) / 2)]
    return part.framed_courtyard_pieces


# --- the checks -----------------------------------------------------------

def _pieces_depth(pa: list, pb: list) -> tuple[float, list[float] | None]:
    """Deepest separating-axis overlap between any two convex pieces, and the
    centre of that pair's box overlap (SR-2779)."""
    best, at = 0.0, None
    for a in pa:
        ra = _bbox_of(a)
        for b in pb:
            rb = _bbox_of(b)
            if _rect_gap(ra, rb) >= 0:
                continue
            d = _sat_depth(a, b)
            if d > best:
                best, at = d, _mid(ra, rb)
    return best, at


def _bbox_of(poly) -> tuple[float, float, float, float]:
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    return (min(xs), min(ys), max(xs), max(ys))


def _courtyard_overlaps(board: PlacedBoard) -> list[dict]:
    """Same-side courtyard pairs that intersect, tested on the DRAWN outline
    (convex pieces, SR-2779) — the box only for a part whose CrtYd graphics close
    no outline. ``method`` on each row says which: ``"polygon"`` when both
    parts were tested on their outline, ``"bbox"`` when either was not."""
    parts = sorted(board.parts.values(), key=lambda p: p.courtyard_rect[0])
    pieces = {p.ref: _held(p) for p in parts}
    rects = {p.ref: p.courtyard_rect for p in parts}
    out: list[dict] = []
    for i, a in enumerate(parts):
        for b in parts[i + 1:]:
            if rects[b.ref][0] > rects[a.ref][2]:
                break
            if a.side != b.side or _rect_gap(rects[a.ref], rects[b.ref]) >= 0:
                continue
            depth, at = _pieces_depth(pieces[a.ref], pieces[b.ref])
            if depth > 0:
                method = ("polygon" if a.courtyard_method == b.courtyard_method == "polygon"
                          else "bbox")
                out.append({"refs": sorted((a.ref, b.ref)), "depth_mm": _r(depth),
                            "at": at, "method": method})
    out.sort(key=lambda r: (-r["depth_mm"], r["refs"]))
    return out


def _pad_conflicts(board: PlacedBoard) -> list[dict]:
    pads = sorted((p for p in board.pads if p.layers), key=lambda p: p.rect[0])
    clr = board.min_clearance_mm
    out: list[dict] = []
    for i, a in enumerate(pads):
        for b in pads[i + 1:]:
            if b.rect[0] > a.rect[2] + clr:
                break
            if a.ref == b.ref or a.net == b.net or not a.shares_layer(b):
                continue
            gap = a.gap_to(b)
            if gap >= clr - _TOL_MM:
                continue
            out.append({"kind": "short" if gap <= 0 else "clearance",
                        "pads": [a.name, b.name], "nets": [a.net, b.net],
                        "gap_mm": _r(gap), "at": _mid(a.rect, b.rect)})
    out.sort(key=lambda r: (r["gap_mm"], r["pads"]))
    return out


def _pth_in_courtyard(board: PlacedBoard) -> list[dict]:
    """A drilled pad inside another part's courtyard — its drawn outline when
    it has one (SR-2779), else its box; ``method`` says which."""
    out: list[dict] = []
    for part in board.parts.values():
        pieces, rect = part.framed_courtyard_pieces, part.courtyard_rect
        for other in board.parts.values():
            if other.ref == part.ref:
                continue
            for pad in other.pads:
                if not pad.through:
                    continue
                (ax, ay), (bx, by), r = pad.hole.a, pad.hole.b, pad.hole.r
                box = (min(ax, bx) - r, min(ay, by) - r, max(ax, bx) + r, max(ay, by) + r)
                if _rect_gap(box, rect) >= 0:
                    continue
                if _pieces_depth([_round_poly(pad.hole.a, pad.hole.b, r)], pieces)[0] > 0:
                    out.append({"pad": pad.name, "in_courtyard_of": part.ref,
                                "at": [_r(pad.at[0]), _r(pad.at[1])],
                                "method": part.courtyard_method})
    out.sort(key=lambda r: (r["in_courtyard_of"], r["pad"]))
    return out


def _footprints_in_keepout(board: PlacedBoard) -> list[dict]:
    """Parts in a rule area that bars footprints (SR-3528), as KiCad 10.0.4's DRC
    grades it (``items_not_allowed``, measured):

    * the part's DRAWN courtyard overlaps the area — touching is clear, and a
      part with no courtyard graphics is never flagged (KiCad reports its
      ``missing_courtyard`` instead);
    * the area is on the outer copper layer of the part's side
      (:meth:`BoardKeepout.bars_footprints_on`);
    * a footprint is never in its own rule area.
    """
    out: list[dict] = []
    areas = [(ko, polygon_pieces(ko.outline), _bbox_of(ko.outline))
             for ko in board.keepouts if "footprints" in ko.bars]
    for part in board.parts.values():
        if part.courtyard_source == "pads":
            continue
        rect = part.courtyard_rect
        for ko, pieces, box in areas:
            if (ko.owner == part.ref or not ko.bars_footprints_on(part.side)
                    or _rect_gap(rect, box) >= 0):
                continue
            depth, at = _pieces_depth(part.courtyard_pieces, pieces)
            if depth > 0:
                out.append({"ref": part.ref, "keepout": ko.name,
                            "keepout_of": ko.owner or None, "side": part.side,
                            "depth_mm": _r(depth), "at": at,
                            "method": part.courtyard_method})
    out.sort(key=lambda r: (r["ref"], r["keepout_of"] or "", r["keepout"]))
    return out


def _pad_in(pad: BoardPad, polygon) -> bool:
    """Is the copper of the pad in ``polygon``? At any angle: ``pad.core`` is a box round a
    pad that is not at a multiple of 90 degrees."""
    x0, y0, x1, y1 = pad.rect
    w, h, turn = x1 - x0, y1 - y0, 0.0
    shape = str(sexpr._sym(pad.node[3]) or pad.node[3])
    if shape in ("circle", "oval", "rect", "roundrect"):
        size = sexpr.first(pad.node, "size")
        w, h, turn = _num(size[1]), _num(size[2]), _parse_at(pad.node)[2]
    small = min(w, h)
    radius = (small / 2 if shape in ("circle", "oval") else
              _num(sexpr.value_of(pad.node, "roundrect_rratio", 0.0) or 0.0) * small
              if shape == "roundrect" else 0.0)
    # a sharp corner is rounded by a hair, so that a pad along the edge is not one across it
    radius = max(radius, min(2 * _TOL_MM, small / 2))
    hx, hy = w / 2 - radius, h / 2 - radius
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    corners = [_rotate2(x, y, turn) for x, y in _corners((-hx, -hy, hx, hy))]
    return room_in_polygon([(cx + x, cy + y) for x, y in corners], radius, polygon)


def _courtyard_in(part: BoardPart, grow: float, polygon) -> bool:
    if not grow:
        return rect_in_polygon(part.courtyard_rect, polygon)
    return all(room_in_polygon(piece, grow, polygon) for piece in part.courtyard_pieces)


def _native_outline_row(part: BoardPart, outline, polygon=None, cutouts=()) -> dict | None:
    """The outline finding for a footprint the catalog does not know, on the
    board's own pads and courtyard. Same row shape as ``check_outline_fit``. A pad
    whose centre is over one of ``cutouts`` is off the board. With ``polygon``, the outline
    of a board that is no rectangle, pads and courtyard are tested on that, as they are
    drawn; what is off the board but not past its box has no ``sides`` (#1120)."""
    def over(rect) -> dict[str, float]:
        raw = {"left": outline[0] - rect[0], "top": outline[1] - rect[1],
               "right": rect[2] - outline[2], "bottom": rect[3] - outline[3]}
        return {s: _r(raw[s]) for s in _SIDES if raw[s] > _TOL_MM}

    off, crossing, sides = [], [], {}
    for pad in part.pads:
        reach = over(pad.rect)
        if any(point_in_polygon(pad.at, c) for c in cutouts):
            off.append(pad.num)
            continue
        if _pad_in(pad, polygon) if polygon else not reach:
            continue
        inside = (outline[0] <= pad.at[0] <= outline[2] and outline[1] <= pad.at[1] <= outline[3]
                  and (not polygon or _point_in_polygon(*pad.at, polygon)))
        (crossing if inside else off).append(pad.num)
        for s, v in reach.items():
            sides[s] = max(sides.get(s, 0.0), v)
    # The catalog box is the courtyard's outer stroke edge grown by the placer's
    # clearance; grow the file's centreline the same way so both paths agree.
    # SR-2085: an emitted "envelope" courtyard already IS that box — no grow.
    grow = (_CRTYD_HALF_STROKE_MM + COURTYARD_CLEARANCE_MM
            if part.courtyard_source == "file" else 0.0)
    c = part.courtyard_rect
    crt = over((c[0] - grow, c[1] - grow, c[2] + grow, c[3] + grow))
    crt_out = not _courtyard_in(part, grow, polygon) if polygon else bool(crt)
    if not (off or crossing or crt_out):
        return None
    for s, v in crt.items():
        sides.setdefault(s, v)
    return {"ref": part.ref,
            "finding": "pad_off_board" if off else "pad_over_edge" if crossing
            else "courtyard_over_edge",
            "pads_off_board": off, "pads_over_edge": crossing,
            "sides": {s: sides[s] for s in _SIDES if s in sides}}


def _outline(board: PlacedBoard, spec: dict | None) -> dict:
    """Pads and courtyards against Edge.Cuts — through ``check_outline_fit`` for
    every footprint the catalog resolves (always, with ``spec``), on the
    board's own graphics for the rest."""
    if board.outline is None:
        return {"checked": False, "reason": "no Edge.Cuts outline on the board", "rows": []}
    from ..pcb_writer import FOOTPRINT_CATALOG
    from .outline_fit import check_outline_fit
    spec_parts: dict[str, object] = {}
    note, defect = None, {}
    if spec is not None:
        try:
            from ..pcb_writer import parse_spec
            spec_parts = {p.ref: p for p in parse_spec(spec).parts}
        except Exception as exc:
            note = f"spec not used ({type(exc).__name__}: {exc})"
            mark(defect, exc, expected=(ValueError,), what="check_placement spec")
    posed, native = [], []
    for ref, part in board.parts.items():
        if ref in spec_parts and spec_parts[ref].footprint in FOOTPRINT_CATALOG:
            posed.append(replace(spec_parts[ref], pcb_at_mm=part.at, pcb_rotation_deg=part.rot))
        elif part.footprint in FOOTPRINT_CATALOG:
            posed.append(SimpleNamespace(
                ref=ref, footprint=part.footprint, at_mm=part.at, rotation_deg=part.rot,
                pcb_at_mm=part.at, pcb_rotation_deg=part.rot))
        else:
            native.append(part)
    rows: list[dict] = []
    if posed:
        fit = check_outline_fit(posed, board.outline, board.outline_polygon, board.cutouts)
        rows.extend({k: r[k] for k in ("ref", "finding", "pads_off_board",
                                       "pads_over_edge", "sides")} for r in fit["parts"])
    for part in native:
        row = _native_outline_row(part, board.outline, board.outline_polygon, board.cutouts)
        if row is not None:
            rows.append(row)
    rank = {"pad_off_board": 0, "pad_over_edge": 1, "courtyard_over_edge": 2}
    rows.sort(key=lambda r: (rank[r["finding"]], r["ref"]))
    for row in rows:
        row["at"] = [_r(v) for v in board.parts[row["ref"]].at]
        for key in ("pads_off_board", "pads_over_edge"):
            if not row[key]:
                del row[key]
    out = {"checked": True, "rows": rows, **defect,
           "box": "catalog" if not native else "board" if not posed else "mixed"}
    if note:
        out["note"] = note
    if spec_parts:
        missing = sorted(set(spec_parts) - set(board.parts))
        if missing:
            out["spec_refs_not_on_board"] = missing
    return out


def _drc_item(desc: str) -> str:
    m = _PAD_ITEM.search(desc)
    if m:
        return f"{m.group(2)}.{m.group(1)}"
    m = _FP_ITEM.match(desc)
    if m:
        return m.group(1)
    return "edge" if "Edge.Cuts" in desc else desc[:40]


def _drc_owner(desc: str) -> str | None:
    """The ref a DRC item belongs to — a pad (``Pad A1 [GND] of J1``, ``NPTH pad of
    J1``) or a footprint (``Footprint J1``) — or ``None`` when the text names no
    footprint (the board edge, a rule area, anything not recognised)."""
    m = _PAD_ITEM.search(desc) or _BARE_PAD_ITEM.search(desc) or _FP_ITEM.match(desc)
    return m.group(m.lastindex) if m else None


def _internal_ref(items: list[dict], parts) -> str | None:
    """#378: the one footprint that owns EVERY item of a KiCad violation, else ``None``.

    Needs two DISTINCT items or more — a lone item's other party is implicit (a
    keep-out, the edge), and an item reported against itself (one uuid twice, as
    KiCad does on a pile of stacked parts) hides the real collider — and an owner
    on the board for each; an item with no readable owner is not internal."""
    keys = {i.get("uuid") or (i.get("description"), str(i.get("pos"))) for i in items}
    owners = {_drc_owner(str(i.get("description", ""))) for i in items}
    if len(items) < 2 or len(keys) != len(items) or len(owners) != 1:
        return None
    ref = owners.pop()
    return ref if ref is not None and ref in parts else None


def _drc_unchecked(drc: dict) -> list[str]:
    """The ``unchecked`` rows of a DRC that did not run (SR-3328: a defect says so)."""
    if drc["ran"]:
        return []
    return [f"drc: {drc['reason']}", *check_error_warnings(drc, "drc")]


def _drc(board: PlacedBoard, listed: set, in_keepout: frozenset = frozenset()) -> dict:
    """``kicad-cli pcb drc`` errors a placement owns. ``ran: False`` with the
    reason when kicad-cli is missing or produced no report.

    ``listed`` holds the item sets the geometric sections already report; a
    DRC violation on the same items is counted in ``by_kind`` and
    ``listed_above`` but not repeated in ``items``. ``in_keepout`` holds the
    refs ``footprints_in_keepout`` lists: their ``items_not_allowed`` rows
    (a CLI that checks keep-outs, SR-3528) are the same finding."""
    from silkrein.core.drc import DRC_COULD_NOT_RUN, DesignRulesError, run_drc
    from silkrein.core.unrun_check import unrun
    rules = "project"
    try:
        with tempfile.TemporaryDirectory(prefix="check_placement_") as tmp:
            kw = {"report_path": Path(tmp) / "drc.json", "severity": "error",
                  "schematic_parity": False}
            res = run_drc(board.path, **kw)
            report = getattr(res, "report", None)
    except DesignRulesError as exc:
        # SR-2410: this used to re-run under KiCad's built-in rules. A placement
        # verdict against rules the board never declared is the SR-1202 defect.
        return {"ran": False, "error": exc.code, "reason": str(exc)}
    except Exception as exc:
        return unrun(exc, expected=DRC_COULD_NOT_RUN, what="check_placement DRC",
                     key="ran", limit=None)
    if not isinstance(report, dict) or "violations" not in report:
        return {"ran": False, "reason": "kicad-cli produced no DRC report"}
    by_kind: dict[str, int] = {}
    items: list[dict] = []
    internal: list[dict] = []
    dup = 0
    for v in report["violations"]:
        kind = str(v.get("type", ""))
        descs = [str(i.get("description", "")) for i in v.get("items", [])]
        if kind.startswith(_NOT_PLACEMENT_PREFIXES) or any(_ROUTED_ITEM.match(d) for d in descs):
            continue
        row = {"kind": kind, "items": [_drc_item(d) for d in descs]}
        ref = _internal_ref(v.get("items", []), board.parts)
        if ref is not None:
            internal.append({"kind": kind, "ref": ref, **_drc_where(v), "items": row["items"]})
            continue
        by_kind[kind] = by_kind.get(kind, 0) + 1
        if frozenset(row["items"]) in listed or (
                kind == "items_not_allowed" and len(row["items"]) == 1
                and row["items"][0] in in_keepout
                and all(_FP_ITEM.match(d) for d in descs)):
            dup += 1
            continue
        items.append({**row, **_drc_where(v)})
    items.sort(key=lambda r: (r["kind"], r["items"]))
    internal.sort(key=lambda r: (r["ref"], r["kind"], r["items"]))
    out = {"ran": True, "rules": rules, "errors": sum(by_kind.values()),
           "by_kind": dict(sorted(by_kind.items())), "listed_above": dup, "items": items}
    if internal:
        out.update(footprint_internal=internal, footprint_internal_count=len(internal),
                   footprint_internal_refs=sorted({r["ref"] for r in internal}),
                   footprint_internal_note=_INTERNAL_NOTE)
    return out


def _drc_where(v: dict) -> dict:
    """``at`` (the first item off the board edge) and ``need_mm`` / ``actual_mm`` of a
    KiCad DRC violation, the keys it has."""
    row: dict = {}
    pos = next((i.get("pos") for i in v.get("items", [])
                if "Edge.Cuts" not in str(i.get("description", "")) and i.get("pos")), None)
    if pos:
        row["at"] = [_r(pos["x"]), _r(pos["y"])]
    m = _MEASURE.search(str(v.get("description", "")))
    if m:
        row["need_mm"], row["actual_mm"] = _r(m.group(1)), _r(m.group(2))
    return row


def _mst_edges(points) -> list[tuple]:
    pts = sorted(set(points))
    if len(pts) < 2:
        return []
    inside, rest, edges = {pts[0]}, set(pts[1:]), []
    while rest:
        u, v = min(((u, v) for u in inside for v in rest),
                   key=lambda uv: (uv[0][0] - uv[1][0]) ** 2 + (uv[0][1] - uv[1][1]) ** 2)
        edges.append((u, v))
        inside.add(v)
        rest.discard(v)
    return edges


def _ratsnest(board: PlacedBoard) -> dict:
    """Cross-net ratsnest crossings and length, poured nets excluded — a
    gross-quality WARNING only.

    Each net is its Euclidean MST over pad centres; two edges of different
    nets that cross cost a layer change. On the SR-1792/SR-1883 boards the count
    separates automatic and weak-model placements (300–580 at 40 parts) from
    capable ones (50–120) by 3–10x, so ``warning`` fires above
    :data:`RATSNEST_CROSSINGS_PER_PART` crossings per part. It is NOT a
    ranking signal: among six capable placements of one board it did not
    predict the routed outcome (52 crossings left 11 nets open, 60 left 2),
    and it moved < 5 % under every edit the agents made. Do not optimise it.

    ``advisory`` (SR-2081) is the same reading normalised per ratsnest edge and
    calibrated across four circuits: ``{name, value, norm, warn_above,
    far_above_norm, advisory: True, calibrated_on, extrapolated, note}``.
    ``warning`` keeps the SR-1924 per-part rule; the two agree on every one of
    the 48 recorded placements. ``far_above_norm`` is never true under
    :data:`_ADVISORY_MIN_EDGES` edges (a handful of links is not a floorplan),
    and ``extrapolated`` says the board is outside the edge counts measured.
    """
    from .routability_oracle import _segments_cross
    excluded = board.poured_nets()
    nets: dict[str, list] = {}
    for pad in board.pads:
        if pad.net and pad.net not in excluded and pad.layers:
            nets.setdefault(pad.net, []).append((round(pad.at[0], 4), round(pad.at[1], 4)))
    edges = [(u, v, n) for n, pts in sorted(nets.items()) for u, v in _mst_edges(pts)]
    length = sum(math.dist(u, v) for u, v, _n in edges)
    crossings = 0
    for i, (a, b, na) in enumerate(edges):
        for c, d, nb in edges[i + 1:]:
            if na != nb and _segments_cross(a, b, c, d):
                crossings += 1
    n_parts = len(board.parts)
    norm = RATSNEST_CROSSINGS_PER_PART * n_parts
    n_edges = len(edges)
    per_edge = crossings / n_edges if n_edges else None
    lo, hi = _ADVISORY_EDGES_CALIBRATED
    advisory = {
        "name": "ratsnest_crossings_per_edge",
        "value": None if per_edge is None else round(per_edge, 2),
        "norm": {"capable_typical": 0.8, "capable_highest": 1.7, "automatic_lowest": 3.1},
        "warn_above": RATSNEST_CROSSINGS_PER_EDGE,
        "far_above_norm": bool(n_edges >= _ADVISORY_MIN_EDGES
                               and per_edge > RATSNEST_CROSSINGS_PER_EDGE),
        "advisory": True,
        "calibrated_on": {"placements": 48, "circuits": 4, "edges": [lo, hi]},
        "extrapolated": not lo <= n_edges <= hi,
        "note": _ADVISORY_NOTE,
    }
    return {"crossings": crossings, "length_mm": round(length, 1),
            "excluded_nets": sorted(excluded), "parts": n_parts, "edges": n_edges,
            "warn_above_crossings": int(norm),
            "warning": bool(n_parts >= _RATSNEST_MIN_PARTS and crossings > norm),
            "ranking_signal": False, "advisory": advisory}


def _capped(rows: list, out: dict, key: str) -> None:
    out[key] = rows[:_MAX_ROWS]
    if len(rows) > _MAX_ROWS:
        out.setdefault("truncated", {})[key] = len(rows)


def _outline_rows(outline: dict, out: dict) -> None:
    """The outline section of the result: its rows, the box, and its notes."""
    _capped(outline["rows"], out, "outside_outline")
    out["outline_box"] = outline.get("box")
    for key in ("note", "check_error", "spec_refs_not_on_board"):
        if key in outline:
            out[key if key.startswith("spec") else f"outline_{key}"] = outline[key]


def _bga_escape(board: PlacedBoard, spec: dict | None) -> dict | None:
    """SR-2550: per area array, which escape fits the board's rules. ``None``
    when the board has no area array (or the spec names an unknown profile)."""
    from .bga_escape import report_bga_escape, summarize
    res = report_bga_escape(board.path, spec=spec, board=board)
    if not res.get("ok") or not res["parts"]:
        return None
    return summarize(res)


def _drc_rows(drc: dict, out: dict) -> None:
    """The ``drc`` section of the result, its row lists capped at ``_MAX_ROWS``."""
    for key in ("items", "footprint_internal"):
        rows = drc.get(key) or []
        if len(rows) > _MAX_ROWS:
            out.setdefault("truncated", {})[f"drc.{key}"] = len(rows)
            drc[key] = rows[:_MAX_ROWS]
    out["drc"] = drc


def check_placement(pcb_path: Path | str, *, spec: dict | None = None,
                    run_drc: bool = True) -> dict:
    """Legality of a placed board, with refs and board coordinates (mm).

    ``spec`` (the circuit the board was built from) lets the outline check use
    the build's own footprint geometry for every part; without it, footprints
    the catalog does not know are checked on the board's courtyard graphics.
    ``run_drc=False`` skips kicad-cli (the geometric sections need no KiCad).

    Returns ``{ok, pcb, legal, errors, warnings, counts, parts, pads,
    outline_mm, courtyard_overlaps, pad_conflicts, outside_outline,
    pth_in_courtyard, footprints_in_keepout, drc, ratsnest, unchecked}`` plus
    ``bga_escape`` when the board has an area array (SR-2550). ``errors`` counts
    what a fab or KiCad would reject (overlaps, shorts, clearance, pads past the
    edge, holes in courtyards, parts in a rule area that bars footprints — the
    board's or another part's own (SR-3528), DRC errors not already listed
    above, but not ``drc.footprint_internal``: a DRC error whose items all belong
    to one footprint, which no placement changes, #378); ``warnings`` counts
    courtyards past the edge with every pad inside, the ratsnest warning, one per
    footprint in ``drc.footprint_internal_refs``, and
    one per ``bga_escape`` warning (a ball field no dogbone via fits), and one
    per ``decouplers.far`` cap — a spec ``decouples`` cap whose pad sits more
    than ``decouplers.bound_mm`` from the pin it names (SR-2564; needs ``spec``).
    ``legal`` is ``errors == 0`` AND nothing left ``unchecked``.
    """
    try:
        board = read_placed_board(pcb_path)
    except BoardUnreadable as exc:
        return {"ok": False, "pcb": str(pcb_path), "reason": str(exc)}
    out: dict = {"ok": True, "pcb": str(board.path), "legal": False, "errors": 0, "warnings": 0,
                 "counts": {}, "parts": len(board.parts),
                 "pads": sum(1 for p in board.pads if p.layers),
                 "outline_mm": [_r(v) for v in board.outline] if board.outline else None}
    unchecked: list[str] = []
    overlaps = _courtyard_overlaps(board)
    conflicts = _pad_conflicts(board)
    pth = _pth_in_courtyard(board)
    in_keepout = _footprints_in_keepout(board)
    outline = _outline(board, spec)
    if not outline["checked"]:
        unchecked.append(f"outline: {outline['reason']}")
    edge_errors = [r for r in outline["rows"] if r["finding"] != "courtyard_over_edge"]
    edge_warnings = [r for r in outline["rows"] if r["finding"] == "courtyard_over_edge"]
    # A finding the geometric sections already list is counted once.
    listed = ({frozenset(r["refs"]) for r in overlaps}
              | {frozenset(r["pads"]) for r in conflicts}
              | {frozenset((r["pad"], r["in_courtyard_of"])) for r in pth})
    drc = (_drc(board, listed, frozenset(r["ref"] for r in in_keepout)) if run_drc
           else {"ran": False, "reason": "run_drc=False"})
    unchecked += _drc_unchecked(drc)
    drc_extra = len(drc.get("items") or [])
    ratsnest = _ratsnest(board)
    out["counts"] = {"courtyard_overlaps": len(overlaps), "pad_conflicts": len(conflicts),
                     "outside_outline": len(outline["rows"]), "pth_in_courtyard": len(pth),
                     "footprints_in_keepout": len(in_keepout),
                     "drc_errors": drc.get("errors", 0),
                     "drc_footprint_internal": drc.get("footprint_internal_count", 0)}
    out["errors"] = (len(overlaps) + len(conflicts) + len(pth) + len(in_keepout)
                     + len(edge_errors) + drc_extra)
    # #378: one warning per footprint whose own items break a DRC rule.
    out["warnings"] = (len(edge_warnings) + int(ratsnest["warning"])
                       + len(drc.get("footprint_internal_refs") or ()))
    escape = _bga_escape(board, spec)
    if escape is not None:
        out["bga_escape"] = escape
        out["counts"]["bga_escape_warnings"] = len(escape["warnings"])
        out["warnings"] += len(escape["warnings"])
    from .decap_distance import board_decouplers
    decaps = board_decouplers(board, spec)
    if decaps is not None:
        # SR-2564: a declared decoupler far from its pin is a warning per cap.
        out["decouplers"] = decaps
        out["counts"]["decouplers_far"] = len(decaps["far"])
        out["warnings"] += len(decaps["far"])
    _capped(overlaps, out, "courtyard_overlaps")
    _capped(conflicts, out, "pad_conflicts")
    _outline_rows(outline, out)
    _capped(pth, out, "pth_in_courtyard")
    _capped(in_keepout, out, "footprints_in_keepout")
    _drc_rows(drc, out)
    out["ratsnest"] = ratsnest
    out["unchecked"] = unchecked
    out["legal"] = out["errors"] == 0 and not unchecked
    return out
