"""SR-2829 — anchors for the caps SR-2709 stopped inferring as decouplers.

``decap_infer`` no longer treats a crystal's load caps or a reset / enable cap
as a supply decoupler (they are not one), which left them with no anchor at
all: the cascade packed them into the generic passive grid, 16-36 mm from the
pin they serve. This module gives them the anchor they do need, through the
same relative-to-pin machinery a recipe companion uses
(:func:`placer_rel_anchor._apply_relative_anchors`):

* a **crystal load cap** — a two-terminal cap with one pad on ground and the
  other on a net carrying a crystal pin (``Y*``) — goes next to that crystal
  pad, its own pad on the net facing it;
* a **reset / enable cap** — the same shape on a reset / enable / shutdown net
  (:func:`decap_infer.is_control_name`, by the net's name or the IC pin's
  name) — goes next to that IC pin;
* a crystal's **series part** (#376) — the damping resistor (or bead) a crystal
  leg reaches its IC pin through (:func:`crystal_seat.infer_crystal_series`) —
  goes next to that IC pin, its own pad on the pin's net facing it.

The anchors are SOFT (the legalizer may nudge the cap; a hard anchor would also
freeze the anchor part, i.e. the MCU), carry no ``max_dist_mm`` (they are not
scored as a constraint) and are never ``decouples``, so they stay out of
``decoupler_distances`` / ``decouplers_far``. A spec with any relative (recipe)
anchor is skipped wholesale, the rule ``infer_decouples`` follows: the recipe
owns its companions.
"""
from __future__ import annotations

import math

from .decap_infer import _is_bypass_shape, _natural, _pin_info, is_control_name
from .placer_anchor_geom import _RelAnchor
from .two_sides import in_the_way


def _crystal_anchor(net):
    """``(Y_ref, pad)`` of the crystal pad on ``net``, else ``None``."""
    ys = sorted(((str(r), str(pd)) for r, pd in net.nodes if str(r).startswith("Y")),
                key=lambda rp: (_natural(rp[0]), rp[1]))
    return ys[0] if ys else None


def _control_anchor(net, by_ref):
    """``(U_ref, pad)`` of the reset / enable IC pin on ``net``, else ``None``.
    A pin NAMED as a control pin wins; an unnamed one counts only when the net
    itself carries a control name."""
    pins = sorted(((str(r), str(pd)) for r, pd in net.nodes
                   if str(r).startswith("U") and str(r) in by_ref),
                  key=lambda rp: (_natural(rp[0]), rp[1]))
    named = [rp for rp in pins
             if is_control_name(_pin_info(str(getattr(by_ref[rp[0]], "symbol", "") or ""),
                                          rp[1])[1])]
    if named:
        return named[0]
    return pins[0] if pins and is_control_name(net.name) else None


def infer_companion_anchors(parts, nets, constraints) -> dict[str, tuple[str, str, str]]:
    """``{cap_ref: (kind, anchor_ref, anchor_pad)}`` — ``kind`` is ``"crystal"``,
    ``"control"`` or ``"series"`` (module docstring)."""
    from .crystal_seat import infer_crystal_series
    fixed = getattr(constraints, "fixed", None) or {}
    if any(getattr(c, "relative_to", None) for c in fixed.values()):
        return {}
    by_ref = {p.ref: p for p in parts}
    cap_nets: dict[str, list[str]] = {}
    net_by_name = {}
    for n in nets:
        net_by_name.setdefault(n.name, n)
        for r, _pd in n.nodes:
            cap_nets.setdefault(str(r), []).append(n.name)
    out: dict[str, tuple[str, str, str]] = {}
    for p in parts:
        nm = _is_bypass_shape(p, cap_nets, fixed)
        if nm is None:
            continue
        net = net_by_name[nm]
        hit = _crystal_anchor(net)
        if hit is not None:
            out[p.ref] = ("crystal", *hit)
            continue
        hit = _control_anchor(net, by_ref)
        if hit is not None:
            out[p.ref] = ("control", *hit)
    for ref, (_y, ic, pad) in infer_crystal_series(parts, nets, constraints).items():
        out.setdefault(ref, ("series", ic, pad))
    return out


def _face_pad(ref, net_name, nets) -> str | None:
    for n in nets:
        if n.name == net_name:
            for r, pd in n.nodes:
                if str(r) == ref:
                    return str(pd)
    return None


def companion_rel_anchors(inferred, nets) -> list[_RelAnchor]:
    """The soft :class:`_RelAnchor` records for :func:`infer_companion_anchors`."""
    net_of = {(str(r), str(pd)): n.name for n in nets for r, pd in n.nodes}
    out = []
    for ref, (_kind, anchor, pad) in sorted(inferred.items()):
        face = _face_pad(ref, net_of.get((anchor, pad)), nets)
        out.append(_RelAnchor(ref=ref, ic_ref=anchor, pin=pad, offset=None,
                              max_dist_mm=None, side="near", lock=False,
                              orient=True, face_pad=face))
    return out


def place_inferred_companions(parts, nets, constraints, by_ref, positions,
                              rotations, half, cfg, *, channel_mm: float = 0.0,
                              skip=frozenset(), boxes=None) -> dict[str, tuple[str, str, str]]:
    """Seat every inferred companion next to its anchor pad (mutates
    ``positions`` / ``rotations``); returns what was inferred and seated.
    ``skip`` holds refs another pass already owns. ``boxes`` —
    ``(box_half, offsets, regions)`` of the legalized board — declines a seat
    whose courtyard (with the routing channel) would overlap another part's or
    leave its keep-in region: the companion keeps its legalized pose and no
    other part is moved for it."""
    from .placer_rel_anchor import _apply_relative_anchors
    inferred = {r: v for r, v in infer_companion_anchors(parts, nets, constraints).items()
                if r not in skip and r in positions and v[1] in positions}
    if not inferred:
        return {}
    before = {r: (positions[r], rotations.get(r)) for r in inferred}
    rel = companion_rel_anchors(inferred, nets)
    _apply_relative_anchors(rel, by_ref, positions, rotations, half, cfg,
                            channel_mm=channel_mm, nets=nets)
    if boxes is None:
        return inferred
    faces = {a.ref: a.face_pad for a in rel}
    return _keep_legal_seats(inferred, before, by_ref, positions, rotations,
                             channel_mm, (*boxes, faces))


def _rect(centre, off, hw, hh):
    cx, cy = centre[0] + off[0], centre[1] + off[1]
    return (cx - hw, cy - hh, cx + hw, cy + hh)


def _keep_legal_seats(inferred, before, by_ref, positions, rotations, channel_mm, boxes):
    """Revert every seat that is not legal as it stands (``place_inferred_companions``)."""
    from . import footprint_geom as geom
    from .placer_constraints import _part_center_half
    box_half, offsets, regions, _faces = boxes
    seats = {r: (positions[r], rotations.get(r)) for r in inferred}
    for r in inferred:                       # undecided companions sit where they were
        positions[r] = before[r][0]
        rotations[r] = before[r][1]
    clear = geom.COURTYARD_CLEARANCE_MM          # the cap bare; its neighbours keep the channel
    kept: dict[str, tuple[str, str, str]] = {}
    for ref in sorted(inferred):
        pos, rot = seats[ref]
        off, (hw, hh) = _part_center_half(by_ref[ref], rot, clear)
        if not _seat_is_legal(ref, _rect(pos, off, hw, hh),
                              in_the_way(positions, {ref}, by_ref), box_half,
                              offsets, regions):
            pose = _nearest_legal_seat(ref, inferred[ref], rot, by_ref, positions,
                                       rotations, clear, boxes)
            if pose is None:
                continue
            pos, rot = pose
        positions[ref], rotations[ref] = pos, rot
        kept[ref] = inferred[ref]
    return kept


# The fallback search: candidate spots for the cap's facing pad on a
# ``_SEARCH_STEP_MM`` grid within ``_SEARCH_RADIUS_MM`` of the anchor pad.
_SEARCH_STEP_MM = 0.25
_SEARCH_RADIUS_MM = 5.0


def _nearest_legal_seat(ref, hit, rot, by_ref, positions, rotations, clear, boxes):
    """``(origin, rot)`` that puts the cap's pad on the anchor's net nearest
    the anchor pad with the courtyard legal as the board stands, else ``None``."""
    from . import footprint_geom as geom
    from .placer_constraints import _part_center_half
    _kind, anchor, apad = hit
    box_half, offsets, regions, faces = boxes
    a = by_ref[anchor]
    try:
        target = geom.pad_world_positions(a, at=positions[anchor],
                                          rot_deg=rotations.get(anchor, a.rotation_deg))[apad]
    except Exception:
        return None
    cap = by_ref[ref]
    n = int(_SEARCH_RADIUS_MM / _SEARCH_STEP_MM)
    grid = sorted(((i * _SEARCH_STEP_MM, j * _SEARCH_STEP_MM)
                   for i in range(-n, n + 1) for j in range(-n, n + 1)
                   if math.hypot(i, j) <= n), key=lambda d: (math.hypot(*d), d))
    tries = []
    for r in (rot, ((rot or 0.0) + 90.0) % 360.0):
        try:
            local = geom.pad_world_positions(cap, at=(0.0, 0.0), rot_deg=r)
        except Exception:
            return None
        if not local:
            return None
        face = local.get(faces.get(ref)) or next(iter(local.values()))
        off, (hw, hh) = _part_center_half(cap, r, clear)
        tries.append((r, face, off, hw, hh))
    others = in_the_way(positions, {ref}, by_ref)      # #634
    for dx, dy in grid:
        for r, face, off, hw, hh in tries:
            org = (target[0] + dx - face[0], target[1] + dy - face[1])
            if _seat_is_legal(ref, _rect(org, off, hw, hh), others, box_half,
                              offsets, regions):
                return org, r
    return None


def _seat_is_legal(ref, mine, positions, box_half, offsets, regions) -> bool:
    if ref in regions:
        x0, y0, x1, y1 = regions[ref][0]
        if mine[0] < x0 or mine[1] < y0 or mine[2] > x1 or mine[3] > y1:
            return False
    for other, pos in positions.items():
        if other == ref or other not in box_half:
            continue
        hw, hh = box_half[other]
        o = _rect(pos, offsets.get(other, (0.0, 0.0)), hw, hh)
        if mine[0] < o[2] and o[0] < mine[2] and mine[1] < o[3] and o[1] < mine[3]:
            return False
    return True


def companion_report(inferred, parts, positions, rotations, nets) -> dict[str, dict]:
    """``{cap_ref: {kind, to, distance_mm}}`` measured on the final poses: the
    cap's pad on the anchor pad's net to the anchor pad (planar)."""
    from . import footprint_geom as geom
    by_ref = {p.ref: p for p in parts}
    net_of = {(str(r), str(pd)): n.name for n in nets for r, pd in n.nodes}
    rows: dict[str, dict] = {}
    for ref, (kind, anchor, pad) in sorted(inferred.items()):
        row = {"kind": kind, "to": f"{anchor}.{pad}"}
        try:
            a = geom.pad_world_positions(by_ref[anchor], at=positions[anchor],
                                         rot_deg=rotations.get(anchor, 0.0))
            c = geom.pad_world_positions(by_ref[ref], at=positions[ref],
                                         rot_deg=rotations.get(ref, 0.0))
            face = _face_pad(ref, net_of.get((anchor, pad)), nets)
            cp = c.get(face) if face in c else min(c.values(),
                                                   key=lambda xy: math.dist(xy, a[pad]))
            row["distance_mm"] = round(math.dist(cp, a[pad]), 3)
        except Exception:
            row["distance_mm"] = None
        rows[ref] = row
    return rows
