"""SR-1899 — is everything that was placed actually ON the board that was asked for?

``board.size_mm`` / ``board.outline_polygon`` is a request: Edge.Cuts is emitted
at exactly that shape whatever the footprints do. Nothing compared the two. On
the rp2040_min spec at 64 x 36 mm the placer stacked four connectors in one
column, 36 pads landed outside the outline (one header at y = 87.5 on a 36 mm
board), Edge.Cuts was drawn at the requested size, and the build said
``ok: true`` with no warning. KiCad cannot catch it either: DRC has no
"footprint outside the board" check, so one ``copper_edge_clearance`` (the pad
that happened to straddle the edge) was the whole signal.

This is that comparison, on the poses the emitter is about to write — not the
placer's own bookkeeping — so it holds for a hand-positioned board too.

Three findings, in falling severity:

* ``pad_off_board`` — a pad whose CENTRE is outside the outline. Copper with no
  board under it: the build is not usable as emitted (``ok: False``).
* ``pad_over_edge`` — a pad that crosses the outline with its centre inside.
  Deliberate on a castellated module or a card-edge finger, a defect anywhere
  else; reported, never fatal.
* ``courtyard_over_edge`` — the courtyard leaves the outline but every pad is
  inside. Normal for a connector that overhangs the edge it mates through.

A fourth verdict is not geometry of the outline at all, but belongs to it
(SR-1914): when the BUILD placed the board (``place_board``, or the SR-1794
auto-placement) inside a requested outline and the parts do not fit, the
legalizer keeps every movable part on the board and they come back STACKED —
courtyard overlaps instead of off-board copper. That is the same failure and is
the same ``ok: False`` (:func:`apply_placement_verdict`). A board the caller
positioned is never judged this way: no placer ran, so there is no placer
verdict, and a hand layout's overlaps are KiCad DRC's to call.

Only a REQUESTED outline is checked. The derived outline (pad bbox + margin)
contains every pad by construction, and reporting on it would change the result
shape of every build that never asked for a size.

Geometry is the emitter's: :func:`emit_geom._effective_pose` for the pose,
the catalog pad rects rotated by :func:`emit_geom._rotate2`, and
:func:`footprint_geom.courtyard_rect_world` for the courtyard.
"""
from __future__ import annotations

import numpy as np
from silkrein.core.authoring.outline_shape import distance_to_polygon, point_in_polygon
from silkrein.core.drc_track_shorts import seg_seg_distance
from silkrein.parts.authoring.pcb.footprint_registry import catalog_entry
from silkrein.parts.authoring.pcb.pad_offsets import copper_pads

from . import footprint_geom as geom
from . import pad_clash
from .drawn_courtyards import courtyards_overlap
from .emit_geom import _effective_pose, _rotate2

# Below this a coordinate is ON the edge (the emitter prints 4 decimals, and a
# courtyard placed flush carries float dust).
_TOL_MM = 1e-3

_MAX_REFS_IN_WARNING = 12
_SIDES = ("left", "top", "right", "bottom")


def _point_in_polygon(x: float, y: float, poly) -> bool:
    """Even-odd ray cast; a point on an edge counts as inside (to the tolerance)."""
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        # on-segment ⇒ inside
        cross = (x - x1) * (y2 - y1) - (y - y1) * (x2 - x1)
        if (abs(cross) <= _TOL_MM * max(1.0, abs(x2 - x1) + abs(y2 - y1))
                and min(x1, x2) - _TOL_MM <= x <= max(x1, x2) + _TOL_MM
                and min(y1, y2) - _TOL_MM <= y <= max(y1, y2) + _TOL_MM):
            return True
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _boundary_enters(poly, rect) -> bool:
    """True when any edge of ``poly`` passes through the INTERIOR of the
    axis-aligned ``rect`` (shrunk by the tolerance, so an outline edge lying
    along a rect side — a part placed flush — does not count).

    Liang-Barsky clip of each edge against the shrunk rect: a non-empty clipped
    span is boundary inside the rect. Exact for the rects this module checks
    (a pad's or a courtyard's world AABB)."""
    x0, y0, x1, y1 = (rect[0] + _TOL_MM, rect[1] + _TOL_MM,
                      rect[2] - _TOL_MM, rect[3] - _TOL_MM)
    if x0 >= x1 or y0 >= y1:
        return False
    n = len(poly)
    for i in range(n):
        (ax, ay), (bx, by) = poly[i], poly[(i + 1) % n]
        dx, dy = bx - ax, by - ay
        t0, t1 = 0.0, 1.0
        for p, q in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0), (dy, y1 - ay)):
            if p == 0.0:
                if q <= 0.0:          # parallel to this side and not inside it
                    t0, t1 = 1.0, 0.0
                    break
                continue
            t = q / p
            if p < 0.0:
                t0 = max(t0, t)
            else:
                t1 = min(t1, t)
            if t0 >= t1:
                break
        if t0 < t1:
            return True
    return False


def rect_in_polygon(rect, poly) -> bool:
    """Is all of the upright ``rect`` in ``poly``? One that lies along a side of it is."""
    x0, y0, x1, y1 = rect
    return (all(_point_in_polygon(x, y, poly) for x, y in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)))
            and not _boundary_enters(poly, rect))


def room_in_polygon(points, room_mm: float, poly) -> bool:
    """Is the convex shape ``points`` in ``poly`` with ``room_mm`` (more than 0) to spare all
    round? So is a disc asked for, by its centre and radius (#1120)."""
    mine, edge = (np.stack([p, np.roll(p, -1, axis=0)], axis=1)
                  for p in (np.asarray(points, float), np.asarray(poly, float)))
    a, b = np.repeat(mine, len(edge), axis=0), np.tile(edge, (len(mine), 1, 1))
    near = seg_seg_distance(a[:, 0], a[:, 1], b[:, 0], b[:, 1]).min()
    return bool(near >= room_mm - _TOL_MM) and _point_in_polygon(*points[0], poly)


def _overhang(rect, outline) -> dict[str, float]:
    """How far ``rect`` pokes past each side of the ``outline`` rect (mm, > tol only)."""
    x0, y0, x1, y1 = rect
    ox0, oy0, ox1, oy1 = outline
    raw = {"left": ox0 - x0, "top": oy0 - y0, "right": x1 - ox1, "bottom": y1 - oy1}
    return {s: round(raw[s], 4) for s in _SIDES if raw[s] > _TOL_MM}


def _pad_rect_world(pad, at, rot, copper=None):
    """``(world AABB, world centre)`` of one catalog pad. With ``copper`` — the
    pad's row of :func:`copper_pads` — the AABB is round the pad's copper
    (SR-3561: a drill ``(offset …)`` moves it off the position); the centre stays
    the pad's POSITION, the hole a net lands on. A custom pad's ``copper`` row
    is the box of its anchor and primitives (#192), so its size is read from
    there too."""
    _num, (px, py), (pw, ph) = pad
    sx, sy = (px, py) if copper is None else copper[1]
    if copper is not None:
        pw, ph = copper[2]
    xs, ys = [], []
    for cx, cy in ((sx - pw / 2, sy - ph / 2), (sx + pw / 2, sy - ph / 2),
                   (sx - pw / 2, sy + ph / 2), (sx + pw / 2, sy + ph / 2)):
        rx, ry = _rotate2(cx, cy, rot)
        xs.append(at[0] + rx)
        ys.append(at[1] + ry)
    cx, cy = _rotate2(px, py, rot)
    return (min(xs), min(ys), max(xs), max(ys)), (at[0] + cx, at[1] + cy)


def check_outline_fit(parts, outline_rect, outline_polygon=None, cutouts=(),
                      shapes=None) -> dict:
    """Compare every part's pads and courtyard with a requested board outline.

    ``outline_rect`` is ``(x0, y0, x1, y1)`` — the ``size_mm`` box, or a
    polygon's bbox. With ``outline_polygon`` each pad and courtyard rect must
    also be inside the polygon itself — exactly (SR-1914): its corners inside and
    no outline edge through its interior, so a notch narrower than a pad is
    found. The rect is the WORLD AABB, so a pad at a non-right-angle rotation is
    tested by its bounding box (conservative: it can only over-report). A pad
    counts as ``pad_off_board`` by its CENTRE — its position, the hole of a pad
    with a drill offset — and the rect is its copper (SR-3561); a pad a slot cuts
    into with its centre on the board is ``pad_over_edge``. The bbox overhang is what the
    ``*_mm`` numbers report, so a polygon-only finding has empty ``sides``.
    ``cutouts`` are the polygons of the holes milled through the board (#705): a pad
    or courtyard over one is off the board in the same way. ``shapes`` as in
    :func:`.board_score.score_board`.

    Returns::

        {"checked": True, "ok": bool, "severity": None | "warning" | "error",
         "outline_mm": [x0, y0, x1, y1],
         "pads_off_board": int, "pads_over_edge": int,
         "refs_pads_off_board": [...], "refs_pads_over_edge": [...],
         "refs_courtyard_over_edge": [...],
         "parts": [{"ref", "at_mm", "rotation_deg", "finding",
                    "pads_off_board": [names], "pads_over_edge": [names],
                    "pad_overhang_mm", "courtyard_overhang_mm",
                    "sides": {side: mm}}]}

    ``ok`` is True only when nothing at all leaves the outline. ``parts`` lists
    only the parts with a finding, worst first then by ref.
    """
    ox0, oy0, ox1, oy1 = outline_rect
    outline = (min(ox0, ox1), min(oy0, oy1), max(ox0, ox1), max(oy0, oy1))
    poly = [(float(x), float(y)) for x, y in outline_polygon] if outline_polygon else None
    edges = [p for p in (poly, *cutouts) if p]
    x0, y0, x1, y1 = outline
    walls = edges if poly else [*edges, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]]

    def _inside(x: float, y: float) -> bool:
        if not (outline[0] - _TOL_MM <= x <= outline[2] + _TOL_MM
                and outline[1] - _TOL_MM <= y <= outline[3] + _TOL_MM):
            return False
        # a point ON a cutout's side is on the board's edge, which is on the board
        if any(point_in_polygon((x, y), c) and distance_to_polygon((x, y), c) > _TOL_MM
               for c in cutouts):
            return False
        return True if poly is None else _point_in_polygon(x, y, poly)

    def _rect_inside(rect) -> bool:
        x0, y0, x1, y1 = rect
        if not all(_inside(x, y) for x, y in ((x0, y0), (x1, y0), (x0, y1), (x1, y1))):
            return False
        # SR-1914: four corners inside a CONCAVE polygon do not put the rect
        # inside it — a slot narrower than a pad passes between the corners.
        # With the corners inside, the rect is inside exactly when no outline
        # edge enters its interior.
        return not any(_boundary_enters(p, rect) for p in edges)

    rows: list[dict] = []
    seen: set[str] = set()
    for part in parts:
        if part.ref in seen:      # a multi-unit part is one footprint
            continue
        seen.add(part.ref)
        bx, by, rot = _effective_pose(part)
        off: list[str] = []
        over: list[str] = []
        sides: dict[str, float] = {}
        pad_reach = 0.0
        entry = catalog_entry(part)
        for pad, copper in zip(entry["pads"], copper_pads(entry), strict=True):
            rect, centre = _pad_rect_world(pad, (bx, by), rot, copper)
            if _rect_inside(rect):
                continue
            (off if not _inside(*centre) else over).append(str(pad[0]))
            for s, v in _overhang(rect, outline).items():
                sides[s] = max(sides.get(s, 0.0), v)
                pad_reach = max(pad_reach, v)
        if shapes is not None:
            off, over = map(list.__add__, (off, over), shapes.art_over(part.ref, _inside, walls))
        crt = (geom.courtyard_rect_world(part, at=(bx, by), rot_deg=rot) if shapes is None
               else shapes.box(part.ref))
        crt_over = _overhang(crt, outline)
        crt_out = bool(crt_over) or not (
            _rect_inside(crt) if shapes is None else shapes.on_board(part.ref, _inside, walls))
        if not (off or over or crt_out):
            continue
        for s, v in crt_over.items():
            sides.setdefault(s, v)
        rows.append({
            "ref": part.ref,
            "at_mm": [round(bx, 4), round(by, 4)],
            "rotation_deg": rot,
            "finding": ("pad_off_board" if off else
                        "pad_over_edge" if over else "courtyard_over_edge"),
            "pads_off_board": off,
            "pads_over_edge": over,
            "pad_overhang_mm": round(pad_reach, 4),
            "courtyard_overhang_mm": round(max(crt_over.values(), default=0.0), 4),
            "sides": {s: sides[s] for s in _SIDES if s in sides},
        })

    rank = {"pad_off_board": 0, "pad_over_edge": 1, "courtyard_over_edge": 2}
    rows.sort(key=lambda r: (rank[r["finding"]], r["ref"]))
    n_off = sum(len(r["pads_off_board"]) for r in rows)
    n_over = sum(len(r["pads_over_edge"]) for r in rows)
    return {
        "checked": True,
        "ok": not rows,
        "severity": "error" if n_off else ("warning" if rows else None),
        "outline_mm": [round(v, 4) for v in outline],
        "pads_off_board": n_off,
        "pads_over_edge": n_over,
        "refs_pads_off_board": [r["ref"] for r in rows if r["pads_off_board"]],
        "refs_pads_over_edge": [r["ref"] for r in rows
                                if r["pads_over_edge"] and not r["pads_off_board"]],
        "refs_courtyard_over_edge": [r["ref"] for r in rows
                                     if r["finding"] == "courtyard_over_edge"],
        "parts": rows,
    }


def _listed(rows: list[dict], describe) -> str:
    shown = [describe(r) for r in rows[:_MAX_REFS_IN_WARNING]]
    more = len(rows) - len(shown)
    return "; ".join(shown) + (f"; … (+{more} more)" if more > 0 else "")


def _where(r: dict) -> str:
    if not r["sides"]:        # inside the bbox, outside the polygon (SR-1914)
        return "over a cut-in of the outline polygon or a cutout"
    return ", ".join(f"{v:.2f} mm past the {s} edge" for s, v in r["sides"].items())


def outline_fit_warnings(fit: dict) -> list[str]:
    """The human-readable half of :func:`check_outline_fit` — one warning per
    severity that fired, each naming the refs and how far outside they are."""
    out: list[str] = []
    x0, y0, x1, y1 = fit["outline_mm"]
    size = f"{x1 - x0:g} x {y1 - y0:g} mm"
    rows = fit["parts"]
    off = [r for r in rows if r["pads_off_board"]]
    over = [r for r in rows if r["pads_over_edge"] and not r["pads_off_board"]]
    crt = [r for r in rows if r["finding"] == "courtyard_over_edge"]
    if off:
        out.append(
            f"PLACEMENT DOES NOT FIT THE REQUESTED OUTLINE ({size}): "
            f"{fit['pads_off_board']} pad(s) of {len(off)} part(s) are OFF THE BOARD — "
            + _listed(off, lambda r: (
                f"{r['ref']} at ({r['at_mm'][0]:g}, {r['at_mm'][1]:g}): "
                f"{len(r['pads_off_board'])} pad(s), {_where(r)}"))
            + ". Edge.Cuts was emitted at the requested size, so that copper has no "
            "board under it and this board is not usable as emitted. KiCad DRC has no "
            "footprint-outside-the-board check and will NOT report it. Enlarge "
            "board.size_mm, drop it to let the outline follow the parts, or position "
            "the named parts yourself (pcb_at_mm / a .constraints.json edge anchor).")
    if over:
        out.append(
            f"{fit['pads_over_edge']} pad(s) cross the requested outline ({size}) with "
            "their centre still on the board: "
            + _listed(over, lambda r: (
                f"{r['ref']} ({len(r['pads_over_edge'])} pad(s), {_where(r)})"))
            + ". Intended for a castellated or card-edge pad; otherwise a "
            "copper-to-edge violation.")
    if crt:
        out.append(
            f"{len(crt)} part(s) have a courtyard past the requested outline ({size}), "
            "pads inside: "
            + _listed(crt, lambda r: f"{r['ref']} ({_where(r)})")
            + ". Expected for a connector that overhangs its edge; otherwise the "
            "part body hangs off the board.")
    return out


def outline_fit_reason(fit: dict) -> str:
    """One line for ``result["reason"]`` when the fit is an error: pads off the
    board, the build's own placement overlapping inside the outline, or both."""
    x0, y0, x1, y1 = fit["outline_mm"]
    bits = []
    refs = fit["refs_pads_off_board"]
    if refs:
        shown = ", ".join(refs[:_MAX_REFS_IN_WARNING])
        if len(refs) > _MAX_REFS_IN_WARNING:
            shown += f", … (+{len(refs) - _MAX_REFS_IN_WARNING} more)"
        bits.append(f"{fit['pads_off_board']} pad(s) off the board ({shown})")
    hits = fit.get("placement_collisions") or []
    if hits:
        what = _collisions_by_kind(hits)
        bits.append(f"{fit['placement_courtyard_overlaps']} courtyard overlap(s) between "
                    f"placed parts ({'; '.join(what)})")
    on = fit.get("parts_on_mounting_holes") or []
    if on:
        bits.append(f"{len(on)} part(s) on a mounting hole "
                    f"({_named([[r['ref'], r['hole']] for r in on])})")
    # #1207: a plan, or a part held on a hole, is not at fault for the size of the board
    where = ("is not legal on" if not refs and ((on and not hits) or fit.get("as_planned"))
             else "does not fit")
    return (f"placement {where} the requested {x1 - x0:g} x {y1 - y0:g} mm outline: "
            + "; ".join(bits) + " — the files were written; see outline_fit and warnings")


# KiCad's own courtyard-overlap test works on the drawn outlines, and reports
# two of them only when they interpenetrate by 0.01 mm or more on BOTH axes
# (SR-2032, measured with ``kicad-cli pcb drc`` on two locked library 0603s and
# 1206s, along x, along y and corner to corner: 0.0099 mm is clean, 0.0100 mm is
# ``courtyards_overlap``). Courtyards are drawn at 0.01 mm resolution or finer
# and parts sit at 4 decimals, so the threshold sits halfway between the two.
# It was 0.001 mm, which called 0.005 mm overlaps KiCad passes (PR SR-1999).
_COURTYARD_EPS_MM = 0.00995


def _side(part) -> str:
    return "B" if str(getattr(part, "layer", "F.Cu")).startswith("B") else "F"


def placement_collisions(parts, nets, pairs, clearance=None, drawn=True) -> list[dict]:
    """Which of the placer's overlapping ``pairs`` are collisions KiCad would
    report on the emitted board — not just two spacing envelopes touching.

    The placer's courtyard is a SPACING model: the pad union (∪ drawn body)
    grown by 0.25 mm for a catalog footprint — since SR-2085 the emitter writes
    exactly that rectangle as its ``*.CrtYd`` — plus silkscreen and the
    Reference text for a through-hole library part. Two library envelopes can
    overlap on a board KiCad DRC passes (measured before SR-2085, SR-1914: 157 of
    1 010 overlapping corpus builds had neither ``courtyards_overlap`` nor
    ``shorting_items``). A pair is a collision when (first that applies)

    * ``pads_short`` — a pad of one interpenetrates a pad of the other and the
      two are on two different nets (KiCad: ``shorting_items``). SR-2009: or the
      two TOUCH — zero gap, two flat edges butted (0603 pads are 1.0 mm tall:
      two 0603s at 1.0 mm pitch). KiCad reports that as
      ``shorting_items`` too (measured), and no rule setting passes it.
      SR-2032: both are tested on the pad as emitted (:mod:`pad_clash`), not
      on bounding rectangles — which called a short where a round land's
      square met a chip pad its copper does not reach — and before the
      courtyards: a round land 0.0009 mm into a diode's roundrect (under the
      0.001 mm a shared edge is allowed) is a KiCad short, and was labelled
      ``courtyards_overlap`` when only interpenetration came first; or
    * ``courtyards_overlap`` — both footprints carry a courtyard on the board
      (every catalog-emitted footprint, SR-2085; a library pass-through that
      draws one) and those outlines overlap by KiCad's 0.01 mm or more — the
      outlines, not their bounding boxes (KiCad: ``courtyards_overlap``).
      #1179: a round or slanted one is compared too, by
      :func:`drawn_courtyards.courtyards_overlap`; one that function cannot
      compare is not judged here (:func:`unjudged_courtyard_pairs`). Not with
      ``drawn=False``, for a caller whose ``shapes`` judge them afterwards; or
    * ``pads_clearance`` (SR-2009) — a pad with NO net touches or is on a pad
      of the other part, netted or not. Not a short to KiCad and an error all
      the same, under any rule setting (KiCad: ``clearance``, with
      ``solder_mask_bridge`` where they overlap). SR-2448: "no net" is read
      from ``nets``; a ``build_project`` board passes them through
      :func:`with_no_connect_nets`, where a no-connect pad has a net of its
      own and the same touch is a ``pads_short``. SR-2031: or, given
      ``clearance``, two pads of two nets (or one in none) are APART but
      closer than the rule KiCad holds them to — the larger of their two net
      classes' clearance, and at least the board's ``min_clearance``
      (KiCad: ``clearance``). Those hits carry ``gap_mm`` / ``clearance_mm``
      for the worst pad pair; same-net pads are never held to it; or
    * ``pads_overlap`` (SR-2009) — pads of the two parts interpenetrate on ONE
      net and at least one of the footprints draws no courtyard (a library
      pass-through without one). **KiCad DRC reports nothing for this one**:
      same-net copper is not a violation and there is no courtyard to
      compare. Two parts still cannot be
      soldered onto the same lands — the same pair with library footprints is
      a ``courtyards_overlap`` — so it is a collision here.

    The SR-2009 / SR-2031 / SR-2032 tests use the pad as emitted (:mod:`pad_clash`:
    a roundrect's rounded corners, a round or oval land — not its bounding
    rectangle). ``clearance`` is a
    :class:`~.clearance_rules.ClearanceRules` — the rules ``kicad-cli pcb drc``
    will use (:func:`clearance_rules.for_board`). Without it (``None``) pads
    that do not touch are not judged and ``spacing_only`` means only "no
    contact" (SR-2009's verdict); with it, ``spacing_only`` means no pad pair of
    two nets is inside the net-class clearance either. Custom ``.kicad_dru``
    rules are not modelled, and only the placer's overlapping ``pairs`` are
    looked at — two courtyard-less parts are among them while their pads are under
    0.5 mm apart (the two 0.25 mm margins), so a class clearance wider than
    that is not seen between parts whose envelopes are apart.

    Parts on opposite sides collide only through through-hole pads. Returns
    ``[{"refs": [a, b], "kind": ..., "pads": [[pad_a, pad_b], ...]}]`` in the
    order of ``pairs``; ``pads`` for every kind but ``courtyards_overlap``.
    """
    by_ref: dict[str, object] = {}
    for p in parts:
        by_ref.setdefault(p.ref, p)
    net_of = {(ref, str(pad)): n.name for n in (nets or []) for ref, pad in n.nodes}
    shape_cache: dict[str, list] = {}

    def pads(ref):
        got = shape_cache.get(ref)
        if got is None:
            got = shape_cache[ref] = pad_clash.pad_shapes_world(by_ref[ref])
        return got

    def crtyd(ref):
        part = by_ref[ref]
        x, y, rot = _effective_pose(part)
        rects = geom.library_courtyard_rects(part, rot)
        return rects and [(x + r[0], y + r[1], x + r[2], y + r[3]) for r in rects]

    out: list[dict] = []
    for a, b in pairs:
        if a not in by_ref or b not in by_ref:
            continue
        pa, pb = by_ref[a], by_ref[b]
        same_side = _side(pa) == _side(pb)
        tht = (geom._is_through_hole(catalog_entry(pa))
               and geom._is_through_hole(catalog_entry(pb)))
        shorts = []
        if same_side or tht:
            for na, *sa in pads(a):
                for nb, *sb in pads(b):
                    neta, netb = net_of.get((a, na)), net_of.get((b, nb))
                    if (neta is not None and netb is not None and neta != netb
                            and pad_clash.pad_contact(sa, sb) != pad_clash.APART):
                        shorts.append([na, nb])
        if shorts:
            out.append({"refs": [a, b], "kind": "pads_short", "pads": shorts})
            continue
        if same_side and _courtyards_meet(pa, pb, crtyd(a), crtyd(b), drawn):
            out.append({"refs": [a, b], "kind": "courtyards_overlap"})
            continue
        if not (same_side or tht):
            continue
        two_nets, no_net, same_net, near = _touching_pads(
            a, b, by_ref, net_of, shape_cache, clearance)
        if two_nets:
            out.append({"refs": [a, b], "kind": "pads_short", "pads": two_nets})
        elif no_net:
            out.append({"refs": [a, b], "kind": "pads_clearance", "pads": no_net})
        elif near:
            _wa, _wb, gap, need = min(near, key=lambda t: t[2] - t[3])   # worst shortfall
            out.append({"refs": [a, b], "kind": "pads_clearance",
                        "pads": [[na, nb] for na, nb, _g, _n in near],
                        "gap_mm": round(gap, 4), "clearance_mm": round(need, 4)})
        elif same_net and not (_draws_courtyard(pa) and _draws_courtyard(pb)):
            out.append({"refs": [a, b], "kind": "pads_overlap", "pads": same_net})
    return out


def _courtyards_meet(pa, pb, ca, cb, drawn) -> bool:
    """Do the drawn courtyards of two parts on one side overlap? ``ca`` / ``cb`` are their
    rectangles on the board, ``None`` for an outline that is not made of any (#1179)."""
    if ca and cb:
        return any(min(ra[2], rb[2]) - max(ra[0], rb[0]) > _COURTYARD_EPS_MM
                   and min(ra[3], rb[3]) - max(ra[1], rb[1]) > _COURTYARD_EPS_MM
                   for ra in ca for rb in cb)
    return bool(drawn and _draws_courtyard(pa) and _draws_courtyard(pb)
                and courtyards_overlap(pa, pb, _COURTYARD_EPS_MM))


def _touching_pads(a, b, by_ref, net_of, shape_cache,
                   clearance=None) -> tuple[list, list, list, list]:
    """SR-2009: ``(two_nets, no_net, same_net, near)`` — the pad pairs ``[pad_a,
    pad_b]`` of parts ``a`` / ``b`` in contact (:func:`pad_clash.pad_contact`):
    on two different nets, touching or interpenetrating; with at least one pad
    on no net, likewise; and on ONE net, interpenetrating only — same-net pads
    butted edge to edge are one copper island and nothing to report.

    SR-2031: ``near`` — pads APART but closer than ``clearance``
    (:class:`clearance_rules.ClearanceRules`) requires for their two nets (or
    for a pad in none): ``(pad_a, pad_b, gap_mm, required_mm)``. Same-net pads
    are never in it. Empty when ``clearance`` is ``None``."""
    for ref in (a, b):
        if ref not in shape_cache:
            shape_cache[ref] = pad_clash.pad_shapes_world(by_ref[ref])
    two_nets, no_net, same_net, near = [], [], [], []
    for na, *sa in shape_cache[a]:
        for nb, *sb in shape_cache[b]:
            how = pad_clash.pad_contact(sa, sb)
            neta, netb = net_of.get((a, na)), net_of.get((b, nb))
            if how == pad_clash.APART:
                foreign = neta is None or netb is None or neta != netb
                if clearance is not None and foreign:
                    need = clearance.between(neta, netb)
                    gap = pad_clash.pad_gap(sa, sb)
                    if gap < need - pad_clash.EPS_MM:
                        near.append((na, nb, gap, need))
                continue
            if neta is None or netb is None:
                no_net.append([na, nb])
            elif neta != netb:
                two_nets.append([na, nb])
            elif how == pad_clash.INTERPENETRATING:
                same_net.append([na, nb])
    return two_nets, no_net, same_net, near


def _draws_courtyard(part) -> bool:
    """Does the footprint carry a ``*.CrtYd`` outline — something KiCad's
    ``courtyards_overlap`` can compare? Every catalog-emitted one does (SR-2085)."""
    return geom.emits_courtyard(part)


# What each :func:`placement_collisions` kind is called in a sentence, and the
# kinds KiCad DRC itself reports (``pads_overlap`` it does not — SR-2009).
_COLLISION_LABEL = (("pads_short", "shorted pads"),
                    ("courtyards_overlap", "courtyards overlapping"),
                    ("pads_clearance", ("an unconnected pad on the other part's copper "
                                        "or pads of two nets inside the clearance rule")),
                    ("pads_overlap", "pads of both parts on the same lands, one net"))
_KICAD_SILENT = ("pads_overlap",)
# Why :func:`unjudged_courtyard_pairs` names a pair, in a sentence.
_NOT_COMPARED = ("(an outline that does not close, a generated footprint at an odd angle, or a "
                 "curve too near to tell)")
# The kinds that fail a BUILD (``ok: False``) when the placer stacks movable
# parts inside a requested outline (SR-1914). ``pads_clearance`` / ``pads_overlap``
# (SR-2009) are not among them: they change ``legal`` and the labels only.
# SR-2448: on a ``build_project`` board a no-connect pad is on a net of its own
# (:func:`with_no_connect_nets`), so its touch is a ``pads_short`` there — and
# fails the build like any other short.
_BUILD_FATAL = ("pads_short", "courtyards_overlap")


class _NoConnectNet:
    """One pad's ``unconnected-(…)`` net — the ``name`` / ``nodes`` a verdict reads."""
    __slots__ = ("name", "nodes")

    def __init__(self, name: str, node: tuple[str, str]):
        self.name, self.nodes = name, [node]


def with_no_connect_nets(nets, no_connect_nets: dict | None) -> list:
    """SR-2448 — ``nets`` plus one single-pad net per entry of ``no_connect_nets``
    (``{(ref, pad): "unconnected-(…)"}``, the ``single_pin_nets`` of
    :func:`..spec_schematic_identity.identity_from_spec`) whose pad no net of
    ``nets`` names.

    ``pads_clearance`` is KiCad's ``clearance`` only for a pad left on net 0. A
    ``build_project`` board names each no-connect pad ``unconnected-(REF-PIN-PadN)``
    in the SR-1797 / SR-1969 parity sync, AFTER the placement verdict is taken, and
    KiCad treats that name as a net: the same touch is ``shorting_items``
    (measured in PR SR-2113: all 5 ``pads_clearance`` pairs of the x0.5 pad-only
    census). Judging the placement against the nets the board WILL carry makes
    the label KiCad's. ``None`` / empty (a ``build_pcb`` or ``place_board``
    board: no sync runs) returns ``nets`` as given; a pad the sync leaves on net
    0 (no symbol pin, a symbol that would not load) is simply absent from the
    map and stays ``pads_clearance``."""
    if not no_connect_nets:
        return list(nets or [])
    on_net = {(ref, str(pad)) for n in (nets or []) for ref, pad in n.nodes}
    extra = [_NoConnectNet(name, (str(ref), str(pad)))
             for (ref, pad), name in sorted(no_connect_nets.items())
             if (str(ref), str(pad)) not in on_net]
    return [*(nets or []), *extra]


def _collisions_by_kind(hits) -> list[str]:
    """``["2 with shorted pads: C1/C2, C3/C4", ...]`` — one entry per kind present."""
    what = []
    for kind, label in _COLLISION_LABEL:
        rows = [h["refs"] for h in hits if h["kind"] == kind]
        if rows:
            what.append(f"{len(rows)} with {label}: {_named(rows)}")
    return what


def unjudged_courtyard_pairs(parts, pairs) -> list[list[str]]:
    """Which of ``pairs`` :func:`placement_collisions` could NOT judge on
    courtyards: both footprints draw a ``*.CrtYd`` outline on the same side,
    and :func:`drawn_courtyards.courtyards_overlap` has no answer — an outline
    that does not close, a catalog footprint at 45°, a curve too near to tell
    (#1179). "No collision listed" is not "KiCad accepts it" there (SR-1968)."""
    by_ref: dict[str, object] = {}
    for p in parts:
        by_ref.setdefault(p.ref, p)

    def state(ref):
        part = by_ref[ref]
        if not _draws_courtyard(part):
            return "none"                   # nothing drawn: KiCad has nothing to compare
        rot = _effective_pose(part)[2]
        return "exact" if geom.library_courtyard_rects(part, rot) else "inexact"

    out = []
    for a, b in pairs:
        if a not in by_ref or b not in by_ref or _side(by_ref[a]) != _side(by_ref[b]):
            continue
        sa, sb = state(a), state(b)
        if ("none" not in (sa, sb) and "inexact" in (sa, sb)
                and courtyards_overlap(by_ref[a], by_ref[b], _COURTYARD_EPS_MM) is None):
            out.append([a, b])
    return out


def apply_placement_verdict(fit: dict, board_score: dict | None, parts, nets,
                            shapes=None) -> None:
    """SR-1914 — fold the placer's verdict into a requested outline's ``fit``.

    Call ONLY for a board this build placed: ``board_score`` is that
    placement's ``BoardScore.to_dict()`` (``None`` ⇒ the placer did not run or
    did not finish; nothing is changed), ``parts`` / ``nets`` the PLACED
    circuit. Mutates ``fit``.

    * any physical illegality (overlap or off-board courtyard) ⇒ ``ok`` False,
      severity at least ``"warning"``; ``placement_courtyard_overlaps`` = count
      and ``placement_overlap_refs`` the pairs, worst first;
    * **an overlap that is a real collision ⇒ severity ``"error"``** — the build
      is not ``ok`` — with ``placement_collisions`` naming each one
      (:func:`placement_collisions`: shorted pads, or drawn courtyards
      overlapping — not ``pads_clearance`` / ``pads_overlap`` (SR-2009), which
      count against ``placement.legal`` only). Parts that do not fit a requested outline are clamped
      inside it and stacked; that is a board of shorts, not a usable result.

    An overlap of the placer's spacing envelopes that KiCad accepts stays a
    warning, as does an off-board COURTYARD alone (a connector overhanging the
    edge it mates through); off-board PADS are already an error from
    :func:`check_outline_fit`. Overlaps here are between parts the placer was
    free to move — two user-locked parts that overlap are a constraint
    violation, reported in ``placement.board_score`` and judged by
    :func:`placement_legality` (SR-1968), not this: the outline is not why they
    collide.
    """
    if not board_score:
        return
    viol = board_score["violations"]
    overlaps = sorted(viol["courtyard_overlaps"], key=lambda v: (-v["value"], v["refs"]))
    if not (overlaps or viol["off_board_parts"]):
        return
    fit["ok"] = False
    fit["severity"] = fit["severity"] or "warning"
    pairs = [list(v["refs"]) for v in overlaps]
    # #1207: the ``place_board`` tool's emit has named some already, with parts held in each other
    now = {frozenset(p) for p in pairs}
    had = [p for p in fit.get("placement_overlap_refs") or () if frozenset(p) not in now]
    fit["placement_courtyard_overlaps"] = len(pairs) + len(had)
    if not overlaps:
        return
    fit["placement_overlap_refs"] = pairs + had
    hits = placement_collisions(parts, nets, pairs, drawn=shapes is None)
    if shapes is not None:
        hits = shapes.collisions(pairs, hits)
    hits = [h for h in hits if h["kind"] in _BUILD_FATAL]
    hits += [h for h in fit.get("placement_collisions") or () if frozenset(h["refs"]) not in now]
    fit["placement_collisions"] = hits
    if hits:
        fit["severity"] = "error"


def _locked_overlap_verdict(score, parts, nets, clearance=None, shapes=None) -> dict:
    """SR-1968 — KiCad's verdict on the ``locked_overlap`` pairs.

    ``score_board`` hoists an overlap between two user-locked parts out of
    ``courtyard_overlaps`` into the constraint tier, and compares the placer's
    SPACING envelopes (pads + drawn courtyard, grown 0.25 mm per side), so that
    tier mixes "the two drawn courtyards overlap" with "the two 0.25 mm margins
    touch" (measured on rp2040_min: 25 notes, 1 of them a KiCad
    ``courtyards_overlap``). Returns ``{"total", "collisions": [...],
    "unjudged": [[a, b], ...], "kicad": {frozenset(pair): label}}`` — every
    drawn courtyard lies inside its envelope, so a pair KiCad flags is always
    among the envelope overlaps judged here."""
    return _overlap_verdict(
        [list(v.refs) for v in score.constraint_violations if v.kind == "locked_overlap"],
        parts, nets, clearance, shapes)


def _movable_overlap_verdict(score, parts, nets, clearance=None, shapes=None) -> dict:
    """SR-1995 — the same reading of ``courtyard_overlaps``: the pairs with at
    least one part the placer was free to move. They are judged on the same
    spacing envelope, so the same mix; unlike a locked pair, every one of them
    counts against ``legal`` whatever KiCad makes of it — the label says which
    it is, it does not change the verdict."""
    return _overlap_verdict([list(v.refs) for v in score.courtyard_overlaps], parts, nets,
                            clearance, shapes)


def _contact_verdict(score, parts, nets, clearance=None, shapes=None) -> dict:
    """#377 — KiCad's verdict on the score's ``courtyard_contacts``: same-side
    pairs whose spacing envelopes overlap by a positive area at or under
    ``board_score.OVERLAP_EPS_MM2``, so in neither overlap tier. KiCad's
    ``courtyards_overlap`` fires on 0.01 mm of DEPTH (:data:`_COURTYARD_EPS_MM`),
    and two courtyards 0.01 mm deep along a 0.8 mm edge overlap by 0.008 mm²:
    a DRC error the score never listed. Locked or not, a pair here is judged
    the way KiCad would; one whose envelopes merely touch has no area and is
    not a contact (touching courtyards are legal). ``shapes`` (#162) knows every pair
    KiCad would report: one the score lists nowhere is judged here too."""
    pairs = [list(p) for p in getattr(score, "courtyard_contacts", ())]
    if shapes is not None:
        listed = {frozenset(v.refs) for v in (*score.courtyard_overlaps,
                                              *score.constraint_violations)}
        listed.update(map(frozenset, pairs))
        pairs += [list(p) for p in shapes.met if frozenset(p) not in listed]
    return _overlap_verdict(pairs, parts, nets, clearance, shapes)


def _contact_collision_warning(hits: list[dict], unjudged: list, locked_refs=(),
                               shapes=None) -> str:
    locked = set(locked_refs or ())
    pinned = [h["refs"] for h in hits if all(r in locked for r in h["refs"])]
    out = []
    if hits:
        out.append(
            f"PLACEMENT IS NOT LEGAL — {len(hits)} pair(s) of parts collide "
            + ("as KiCad DRC compares them, at the clearances of this board: "
               if shapes is not None else
               "where their spacing envelopes overlap by under 0.01 mm² — too little for the "
               "placer's score to list, enough for KiCad (courtyards_overlap fires from "
               "0.01 mm deep): ") + "; ".join(_collisions_by_kind(hits))
            + (f". Both parts are LOCKED in {_named(pinned)} — move one anchor"
               if pinned else "") + ".")
    if unjudged:
        out.append(
            f"PLACEMENT LEGALITY NOT ESTABLISHED — {len(unjudged)} pair(s) of parts have "
            f"spacing envelopes in contact and a courtyard this check cannot compare "
            f"{_NOT_COMPARED}: {_named(unjudged)}. Run `kicad-cli pcb drc` (or "
            "check_placement) for KiCad's verdict.")
    return " ".join(out)


def _overlap_verdict(pairs, parts, nets, clearance=None, shapes=None) -> dict:
    hits = (placement_collisions(parts, nets, pairs, clearance, drawn=shapes is None)
            if pairs else [])
    if shapes is not None:      # #162: it knows each courtyard, hole and piece of copper
        hits = shapes.collisions(pairs, hits)
    hit_kind = {frozenset(h["refs"]): h["kind"] for h in hits}
    unjudged = [p for p in (unjudged_courtyard_pairs(parts, pairs)
                            if pairs and shapes is None else [])
                if frozenset(p) not in hit_kind]
    kicad = {frozenset(p): "spacing_only" for p in pairs}
    kicad.update({frozenset(p): "unjudged" for p in unjudged})
    kicad.update(hit_kind)
    return {"total": len(pairs), "collisions": hits, "unjudged": unjudged, "kicad": kicad}


def _split(verdict: dict) -> dict:
    n_hit, n_unj = len(verdict["collisions"]), len(verdict["unjudged"])
    return {"total": verdict["total"], "collisions": n_hit,
            "spacing_only": verdict["total"] - n_hit - n_unj, "unjudged": n_unj}


def _movable_overlap_sentence(verdict: dict) -> str:
    """What KiCad makes of the movable-pair overlaps, for the legality warning."""
    sp = _split(verdict)
    seen = [h for h in verdict["collisions"] if h["kind"] not in _KICAD_SILENT]
    silent = [h["refs"] for h in verdict["collisions"] if h["kind"] in _KICAD_SILENT]
    what = _collisions_by_kind(seen)
    out = (f" Of the {sp['total']} overlap(s), KiCad DRC would report {len(seen)} "
           "(courtyards_overlap / shorting_items / clearance"
           + (" — " + "; ".join(what) if what else "")
           + f") and {sp['spacing_only']} are the placer's 0.25 mm spacing margins only "
           "(neither, to KiCad)")
    if silent:
        out += (f"; {len(silent)} put pads of two parts on the same lands on one net, "
                "which KiCad DRC does NOT report when a footprint draws no courtyard: "
                + _named(silent))
    if sp["unjudged"]:
        out += (f"; {sp['unjudged']} have a courtyard this check cannot compare "
                f"{_NOT_COMPARED}: {_named(verdict['unjudged'])}")
    return out + (". Every one counts against `legal`: for parts the placer may move, "
                  "`legal` is the stricter spacing-envelope verdict; each note in "
                  "placement.board_score carries `kicad`.")


def _locked_off_board_verdict(score, parts, outline, locked_refs=(), shapes=None) -> dict:
    """SR-1994 — the emitter's reading of the ``locked_off_board`` notes.

    ``score_board`` hoists a user-locked part that leaves the outline out of
    ``off_board_parts`` into the constraint tier — same test, same spacing
    envelope, different list — so the legality verdict never saw it. ``outline``
    is the REQUESTED outline ``(rect, polygon | None[, cutouts])`` the score was taken
    against. Each such part is run through :func:`check_outline_fit`, so what
    is said here is what ``outline_fit`` says of the same part: ``finding`` is
    ``pad_off_board`` (a pad centre outside — copper with no board under it),
    ``pad_over_edge`` or ``courtyard_over_edge``. Returns ``{"parts": [rows,
    worst first], "finding": {ref: finding}}``; a part the score flagged on
    float dust and the emitter finds flush is ``on_edge`` and has no row.
    Without ``outline`` the finding is ``unclassified``.

    Which of them is not ``legal`` is :data:`_LOCKED_COPPER_OFF`: the part has
    COPPER past the outline. ``courtyard_over_edge`` — pads inside, only the
    spacing envelope (drawn courtyard, silk, Reference text, + 0.25 mm) past it
    — is how a locked edge connector is meant to sit (measured: 9 of the 26
    committed sidecar boards lock a USB-C receptacle 0.26-1.36 mm over its
    edge), so it is listed and labelled but stays legal, as a ``spacing_only``
    locked overlap does (SR-1968).

    The placer's score notes a part over a cut-in of an ``outline_polygon`` too
    (#633); a score taken without the polygon sees its BOUNDING BOX only. So
    ``locked_refs`` (every user-locked ref) are checked here as well, and a part
    both of them find is listed once."""
    refs = [v.refs[0] for v in score.constraint_violations if v.kind == "locked_off_board"]
    if outline is None:
        return {"parts": [{"ref": r, "finding": "unclassified"} for r in refs],
                "finding": dict.fromkeys(refs, "unclassified")}
    rect, polygon, *cutouts = outline
    asked = set(refs) | set(locked_refs or ())
    fit = check_outline_fit([p for p in parts if p.ref in asked], rect, polygon,
                            *cutouts, shapes=shapes)
    rows = [{k: r[k] for k in ("ref", "at_mm", "finding", "pads_off_board",
                               "pads_over_edge", "sides")} for r in fit["parts"]]
    finding = dict.fromkeys(refs, "on_edge")
    finding.update({r["ref"]: r["finding"] for r in rows})
    return {"parts": rows, "finding": finding}


# The ``locked_off_board`` findings that are not legal: copper past the outline
# (or a part nothing could be said about — unknown is not legal).
_LOCKED_COPPER_OFF = ("pad_off_board", "pad_over_edge", "unclassified")


def _locked_off_board_warning(rows: list[dict], n_courtyard_only: int) -> str:
    def describe(r: dict) -> str:
        if r["finding"] == "unclassified":
            return r["ref"]
        what = (f"{len(r['pads_off_board'])} pad(s) off the board" if r["pads_off_board"]
                else f"{len(r['pads_over_edge'])} pad(s) across the edge")
        return f"{r['ref']} at ({r['at_mm'][0]:g}, {r['at_mm'][1]:g}): {what}, {_where(r)}"
    also = (f" {n_courtyard_only} more locked part(s) overhang the outline by their "
            "courtyard only (pads inside) and are not counted — see outline_fit."
            if n_courtyard_only else "")
    return (
        f"PLACEMENT IS NOT LEGAL — {len(rows)} LOCKED part(s) have copper off the "
        "requested outline: " + _listed(rows, describe) + ". Each is pinned by the "
        "constraints, so the placer cannot move it back onto the board — move the "
        "anchor, or enlarge board.size_mm. The same parts are in outline_fit; KiCad "
        "DRC has no footprint-outside-the-board check (a pad at the edge shows only "
        "as copper_edge_clearance, a part wholly outside as nothing at all)." + also)


def _locked_collision_warning(hits: list[dict], total: int) -> str:
    silent = [h["refs"] for h in hits if h["kind"] in _KICAD_SILENT]
    n_seen = len(hits) - len(silent)
    kicad = []
    if n_seen:
        kicad.append(f"KiCad DRC reports {n_seen} of them (courtyards_overlap / "
                     "shorting_items / clearance)")
    if silent:
        kicad.append(
            f"KiCad DRC does NOT report {len(silent)} ({_named(silent)}): the pads share "
            "a net and a footprint without a courtyard gives it nothing to compare, so a "
            "clean DRC does not clear them")
    return (
        "PLACEMENT IS NOT LEGAL — " + str(len(hits)) + " pair(s) of LOCKED parts "
        "collide (" + "; ".join(_collisions_by_kind(hits)) + "). Both parts of each pair "
        "are pinned by the constraints, so the placer cannot separate them — move one. "
        + "; ".join(kicad) + f". The other {total - len(hits)} locked_overlap note(s) in "
        "placement.board_score are the placer's 0.25 mm spacing margins touching.")


def _named(pairs) -> str:
    shown = ", ".join("/".join(p) for p in pairs[:_MAX_REFS_IN_WARNING])
    more = len(pairs) - _MAX_REFS_IN_WARNING
    return shown + (f", … (+{more} more)" if more > 0 else "")


def placement_legality(score, *, outline_requested: bool,
                       parts=None, nets=None, outline=None,
                       locked_refs=(), clearance=None, shapes=None) -> tuple[dict, list[str]]:
    """The placer's own physical verdict, for the result and for ``warnings``.

    ``score`` is the placement's :class:`~.board_score.BoardScore`. Only the
    physical tiers count here — courtyard overlaps and off-board parts; a
    recipe anchor past its ``max_dist`` is graded under ``layout_recipes`` and
    the keep-out tier is advisory. Returns ``({"legal", "courtyard_overlaps",
    "off_board_parts"[, "locked_overlaps", "locked_collisions",
    "movable_overlaps", "locked_off_board", "locked_off_board_parts"]},
    warnings)``.

    SR-1968: ``parts`` / ``nets`` are the PLACED circuit. With them, the
    ``locked_overlap`` pairs the score hoisted into its constraint tier are
    judged the way KiCad would (:func:`_locked_overlap_verdict`): a pair whose
    drawn courtyards overlap or whose pads short is a collision — it counts in
    ``courtyard_overlaps``, is listed in ``locked_collisions`` and makes
    ``legal`` False; a pair this module cannot compare makes ``legal`` False
    too (unknown is not legal). SR-2009: a short includes pads of two nets
    butted edge to edge, and a pair is a collision too with an unconnected pad
    touching or on the other part's copper (``pads_clearance``, a KiCad
    ``clearance`` error under any rule setting) or with pads of both parts on
    the same lands on one net where a footprint draws no courtyard
    (``pads_overlap`` — the one collision KiCad DRC does NOT report, so it is
    stricter than KiCad there, on purpose). SR-2031: given ``clearance`` (the
    board's :class:`~.clearance_rules.ClearanceRules`), pads of two nets apart
    but inside the clearance rule are ``pads_clearance`` too (KiCad
    ``clearance``); without it they are not judged. ``locked_overlaps`` gives the split
    ``{total, collisions, spacing_only, unjudged}``. Without ``parts`` those
    pairs are not judged and the keys are absent.

    SR-1995: an overlap with a part the placer was free to MOVE is judged on the
    spacing envelope alone — stricter than KiCad, on purpose: every such pair
    counts in ``courtyard_overlaps`` and makes ``legal`` False, margins
    included. ``movable_overlaps`` gives the same split for them, and the
    warning says how many of them KiCad DRC would report; neither changes the
    verdict.

    #377: the pairs the score lists in neither tier because their envelopes
    overlap by a positive area under its 0.01 mm² floor (``courtyard_contacts``
    — locked or movable) are judged the same way (:func:`_contact_verdict`):
    one KiCad would report (a 0.01 mm deep edge contact of two drawn courtyards
    is a ``courtyards_overlap``) counts in ``courtyard_overlaps``, is listed in
    ``contact_collisions`` and makes ``legal`` False; one this module cannot
    compare is listed in ``contact_unjudged`` and is not legal either. Envelopes
    that only touch are not a contact. Needs ``parts``.

    SR-1994: a LOCKED part that leaves the outline (the score's
    ``locked_off_board``, constraint tier again) is listed in
    ``locked_off_board_parts`` with what :func:`check_outline_fit` finds for
    it. One with COPPER past the outline (``pad_off_board`` /
    ``pad_over_edge``) counts in ``off_board_parts`` and makes ``legal`` False;
    one that overhangs by its courtyard only — a locked edge connector — is
    listed and stays legal. ``locked_off_board`` gives the split ``{total,
    pads_off_board, pads_over_edge, courtyard_only}`` (parts, by finding).
    ``outline`` is the requested ``(rect, polygon | None)`` the placer scored
    against; only a requested outline can be left (a derived one is fitted
    round the parts, so the score never raises the note). ``locked_refs`` are
    the user-locked refs (the placement report's ``locked_anchors``), tested
    against the polygon here whether or not the score was given it (#633).
    Needs ``parts`` too.

    With a requested outline the legalizer clamps every movable part inside it,
    so a board the parts do not fit on comes back with everything "on the
    board" and STACKED — which is why overlaps are part of the outline verdict.
    """
    overlaps = list(score.courtyard_overlaps)
    off = list(score.off_board_parts)
    info = {"legal": not (overlaps or off),
            "courtyard_overlaps": len(overlaps), "off_board_parts": len(off)}
    warnings: list[str] = []
    if parts is not None:
        locked = _locked_overlap_verdict(score, parts, nets, clearance, shapes)
        hits, unjudged = locked["collisions"], locked["unjudged"]
        info["courtyard_overlaps"] += len(hits)
        info["legal"] = info["legal"] and not (hits or unjudged)
        info["locked_overlaps"] = _split(locked)
        # SR-1995: reported, not judged — ``legal`` / ``courtyard_overlaps`` keep
        # the envelope verdict for these.
        movable = _movable_overlap_verdict(score, parts, nets, clearance, shapes)
        info["movable_overlaps"] = _split(movable)
        info["locked_collisions"] = hits
        if unjudged:
            info["locked_unjudged"] = unjudged
        if hits:
            warnings.append(_locked_collision_warning(hits, locked["total"]))
        if unjudged:
            warnings.append(
                f"PLACEMENT LEGALITY NOT ESTABLISHED — {len(unjudged)} pair(s) of LOCKED "
                f"parts have overlapping spacing envelopes and a courtyard this check "
                f"cannot compare {_NOT_COMPARED}: {_named(unjudged)}. Run "
                "`kicad-cli pcb drc` (or check_placement) for KiCad's verdict.")
        contact = _contact_verdict(score, parts, nets, clearance, shapes)            # #377
        c_hits, c_unj = contact["collisions"], contact["unjudged"]
        if c_hits or c_unj:
            info["courtyard_overlaps"] += len(c_hits)
            info["legal"] = False
            info["contact_collisions"] = c_hits
            if c_unj:
                info["contact_unjudged"] = c_unj
            warnings.append(_contact_collision_warning(c_hits, c_unj, locked_refs, shapes))
        off_locked = _locked_off_board_verdict(
            score, parts, outline, locked_refs, shapes)["parts"]
        copper = [r for r in off_locked if r["finding"] in _LOCKED_COPPER_OFF]
        n_of = {f: sum(r["finding"] == f for r in off_locked)
                for f in ("pad_off_board", "pad_over_edge", "courtyard_over_edge")}
        info["locked_off_board"] = {
            "total": len(off_locked), "pads_off_board": n_of["pad_off_board"],
            "pads_over_edge": n_of["pad_over_edge"],
            "courtyard_only": n_of["courtyard_over_edge"]}
        info["locked_off_board_parts"] = off_locked
        if copper:
            info["off_board_parts"] += len(copper)
            info["legal"] = False
            warnings.append(_locked_off_board_warning(copper, len(off_locked) - len(copper)))
    if not (overlaps or off):
        return info, warnings
    bits = []
    if overlaps:
        worst = sorted(overlaps, key=lambda v: (-v.value, v.refs))
        shown = ", ".join(f"{'/'.join(v.refs)} ({v.value:.2f} mm²)"
                          for v in worst[:_MAX_REFS_IN_WARNING])
        more = len(worst) - _MAX_REFS_IN_WARNING
        bits.append(f"{len(overlaps)} courtyard overlap(s): {shown}"
                    + (f", … (+{more} more)" if more > 0 else ""))
    if off:
        refs = sorted(r for v in off for r in v.refs)
        bits.append(f"{len(off)} part courtyard(s) outside the outline: "
                    + ", ".join(refs[:_MAX_REFS_IN_WARNING]))
    why = ("the parts do not fit the requested outline without overlapping — "
           "enlarge board.size_mm or drop it"
           if outline_requested else
           "see placement.board_score.violations")
    return info, ["PLACEMENT IS NOT LEGAL — the board placer finished with "
                  + "; ".join(bits) + f" ({why}). Courtyards here are the placer's "
                  "own (pads + library envelope + clearance); run `kicad-cli pcb drc` "
                  "for KiCad's verdict."
                  + (_movable_overlap_sentence(movable) if parts is not None and overlaps
                     else ""), *warnings]


def label_placement_notes(board_score: dict, score, parts, nets, outline=None,
                          clearance=None, shapes=None) -> dict:
    """SR-1968 — ``board_score`` (a ``BoardScore.to_dict()``) with every
    ``locked_overlap`` note carrying ``kicad``: ``"courtyards_overlap"`` /
    ``"pads_short"`` / ``"pads_clearance"`` (KiCad DRC reports it — as
    ``courtyards_overlap`` / ``shorting_items`` / ``clearance``),
    ``"pads_overlap"`` (SR-2009: pads of both parts on the same lands on one net
    and no courtyard to compare — a collision KiCad DRC does NOT report),
    ``"spacing_only"`` (only the spacing envelopes overlap: no pad of one is
    in contact with a pad of the other on another net or on none, none shares
    lands with one on its own net, and the drawn courtyards, where both exist,
    are apart — KiCad reports no ``courtyards_overlap`` and no short; SR-2031:
    with ``clearance`` given, no pad pair of two nets is inside the net-class
    clearance rule either — without it that is not judged) or ``"unjudged"``.

    SR-1994 — and every ``locked_off_board`` note carrying ``finding``, what
    :func:`check_outline_fit` makes of that part against ``outline``
    (:func:`_locked_off_board_verdict`).

    SR-1995 — and every ``courtyard_overlaps`` note (a pair the placer could have
    moved) carrying the same ``kicad`` label. There it is a label only: the
    note counts against ``legal`` whichever it is.
    Mutates and returns ``board_score``."""
    kicad = _locked_overlap_verdict(score, parts, nets, clearance, shapes)["kicad"]
    finding = _locked_off_board_verdict(score, parts, outline, shapes=shapes)["finding"]
    movable = _movable_overlap_verdict(score, parts, nets, clearance, shapes)["kicad"]
    for row in board_score["violations"]["courtyard_overlaps"]:
        row["kicad"] = movable.get(frozenset(row["refs"]), "spacing_only")
    for row in board_score["violations"]["constraint_violations"]:
        if row["kind"] == "locked_overlap":
            row["kicad"] = kicad.get(frozenset(row["refs"]), "spacing_only")
        elif row["kind"] == "locked_off_board":
            row["finding"] = finding.get(row["refs"][0], "unclassified")
    return board_score


def outline_verdict_for_placement(result: dict, score, parts, nets,
                                  outline_polygon=None, locked_refs=(),
                                  clearance=None, cutouts=(), shapes=None) -> dict:
    """SR-1914 — the same verdict for a caller that placed the board itself and
    then emitted it (the MCP ``place_board`` tool): ``result`` is that emit's
    ``build_pcb`` result, ``score`` the placement's ``BoardScore``, ``parts`` /
    ``nets`` the placed circuit. Adds the
    placer's legality warning and, for a requested outline, folds the overlap
    verdict into ``outline_fit`` / ``outline_ok`` / ``ok`` / ``reason``.

    Returns :func:`placement_legality`'s info dict. SR-1968: the legality warning
    is added with or without a requested outline — two locked parts collide the
    same on a derived outline. SR-1994: ``outline_polygon`` is the board's
    requested polygon, if it has one — the rect comes from ``outline_fit`` —
    and ``locked_refs`` the user-locked refs (:func:`placement_legality`)."""
    fit = result.get("outline_fit")
    info, warn = placement_legality(
        score, outline_requested=fit is not None, parts=parts, nets=nets,
        outline=None if fit is None else (tuple(fit["outline_mm"]), outline_polygon,
                                            cutouts),
        locked_refs=locked_refs, clearance=clearance, shapes=shapes)
    if warn:
        result["warnings"] = [*result.get("warnings", []), *warn]
    if fit is None:
        return info
    apply_placement_verdict(fit, score.to_dict(), parts, nets, shapes)
    result["outline_ok"] = fit["ok"]
    if fit["severity"] == "error":
        result["ok"] = False
        result["reason"] = outline_fit_reason(fit)
    return info
