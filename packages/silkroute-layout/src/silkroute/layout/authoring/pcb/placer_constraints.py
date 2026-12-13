"""A2 user placement constraints (edge / region) and SR-337 edge connectors.

Split out of :mod:`board_placer` (SR-604); re-exported there.
"""
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Optional

from ..pcb_writer import CircuitSpec, PartSpec
from . import footprint_geom as geom

if TYPE_CHECKING:
    from silkroute.core.constraints import Constraint


# --- A2: user placement constraints (edge / region) ------------------------

def _explicit_outline_rect(board) -> Optional[tuple[float, float, float, float]]:
    """The board's explicit outline as an ``(x0, y0, x1, y1)`` rect — the
    ``size_mm`` box, else the bbox of an ``outline_polygon``. ``None`` when the
    board has no explicit outline (an edge constraint then can't be resolved)."""
    if board is None:
        return None
    if board.size_mm is not None:
        ox, oy = board.origin_mm
        bw, bh = board.size_mm
        return (ox, oy, ox + bw, oy + bh)
    poly = getattr(board, "outline_polygon", None)
    if poly:
        xs = [pt[0] for pt in poly]
        ys = [pt[1] for pt in poly]
        return (min(xs), min(ys), max(xs), max(ys))
    return None


def _part_half_extents(part: PartSpec, rot_deg: float) -> tuple[float, float]:
    """Bare-courtyard half-extents at ``rot_deg`` of the box **centred on the
    footprint origin**. Exact for an origin-centred footprint (it then matches
    the scorer's courtyard rect); a conservative bound for a pin-1-origin one
    (SR-1804) — up to 2x too big on the offset axis. Nothing that places,
    legalizes, clamps or measures a part should size it with this: use
    :func:`_part_center_half` / :func:`_part_reach` / :func:`_part_rect`
    (SR-1901). Kept for callers outside the placer."""
    return geom._half_extents_at(part, rot_deg)


def _part_center_half(
    part: PartSpec, rot_deg: float,
    clearance_mm: float = geom.COURTYARD_CLEARANCE_MM,
) -> tuple[tuple[float, float], tuple[float, float]]:
    """``((ox, oy), (hw, hh))`` — the REAL courtyard box at ``rot_deg`` as its
    centre's offset from the footprint origin plus its true half-size (SR-1804).

    ``(ox, oy)`` is exactly ``(0.0, 0.0)`` for an origin-centred footprint, so
    "courtyard-centre space" and footprint-origin space coincide for it and
    every such part is placed byte-identically to the pre-SR-1804 code."""
    x0, y0, x1, y1 = geom.courtyard_offset_rect(
        part, rot_deg=rot_deg, clearance_mm=clearance_mm)
    return ((x0 + x1) / 2.0, (y0 + y1) / 2.0), ((x1 - x0) / 2.0, (y1 - y0) / 2.0)


def _part_reach(part: PartSpec, rot_deg: float, ux: float, uy: float) -> float:
    """SR-1901 — how far the part's bare courtyard reaches from its footprint
    ORIGIN along the direction ``(ux, uy)`` (the box's support function).

    For an origin-centred footprint this is the familiar
    ``|ux|·hw + |uy|·hh``, bit for bit (the offset term is ``±0.0``). For a
    pin-1-origin footprint it is direction-dependent: a 1x20 header at 0°
    reaches ~50 mm toward +y and ~1.8 mm toward -y, where the origin-centred
    box said ~50 mm both ways. The reach TOWARD something is
    ``_part_reach(part, rot, -ux, -uy)``."""
    (ox, oy), (hw, hh) = _part_center_half(part, rot_deg)
    return (abs(ux) * hw + abs(uy) * hh) + (ox * ux + oy * uy)


def _part_rect(part: PartSpec, pos, rot_deg: float) -> tuple[float, float, float, float]:
    """SR-1901 — the part's real bare courtyard ``(x0, y0, x1, y1)`` with its
    footprint ORIGIN at ``pos`` (what the scorer and KiCad see). Identical to
    ``pos ∓ _part_half_extents`` for an origin-centred footprint."""
    return geom.courtyard_rect_world(part, at=pos, rot_deg=rot_deg)


def _rects_overlap(a, b, eps: float = 1e-6) -> bool:
    """True when two ``(x0, y0, x1, y1)`` rects interpenetrate by more than
    ``eps`` on both axes."""
    return (min(a[2], b[2]) - max(a[0], b[0]) > eps
            and min(a[3], b[3]) - max(a[1], b[1]) > eps)


class _BareHalf(tuple):
    """SR-1901 — a ``half`` entry a companion pass wrote at the BARE courtyard
    clearance on purpose (no routing channel): a tight / tucked decap, or the IC
    a recipe marks tight (``bare_ic_courtyards``). An ordinary ``(hw, hh)`` tuple
    in every other respect.

    For an origin-centred part the entry itself is the legalizer's box, so the
    intent always carried. For a pin-1-origin part :func:`_placement_boxes`
    replaces the entry with the real offset box — and used to grow it by the
    full channel clearance again, so an offset IC kept its routing-channel ring
    and its caps could not tuck. The marker is how the intent reaches it."""
    __slots__ = ()


def _placement_boxes(
    parts, rotations: dict, half: dict, clearance_mm: float,
) -> tuple[dict[str, tuple[float, float]], dict[str, tuple[float, float]]]:
    """``(box_half, offsets)`` for the passes that pack / legalize courtyards.

    ``half`` is the origin-centred envelope the cascade has always used. For a
    part whose real box is NOT centred on its origin (SR-1804) ``box_half[ref]``
    is the box's true half-size at the part's *effective* rotation and
    ``offsets[ref]`` the box centre's offset from the footprint origin; every
    other part keeps its ``half`` entry untouched and has no ``offsets`` entry
    (⇒ byte-identical). Those passes work on courtyard CENTRES — a part's
    centre is ``position + offsets.get(ref, (0, 0))``.

    SR-1901: an offset part whose entry is a :class:`_BareHalf` gets its real box
    at the bare clearance instead of ``clearance_mm``."""
    box_half = dict(half)
    offsets: dict[str, tuple[float, float]] = {}
    for p in parts:
        rot = rotations.get(p.ref, p.rotation_deg)
        off, true_half = _part_center_half(p, rot, clearance_mm)
        if off != (0.0, 0.0):
            if isinstance(half.get(p.ref), _BareHalf):
                off, true_half = _part_center_half(p, rot)
            box_half[p.ref] = true_half
            offsets[p.ref] = off
    return box_half, offsets


def _resolve_edge_anchor(edge, edge_pos, rect, hw, hh, margin=0.0):
    """Resolve a named ``edge`` (+ relative ``edge_pos``) to a part-centre on
    that side of ``rect``, with the ``(hw, hh)`` courtyard inset ``margin`` from
    the board edge (so copper keeps its board-edge clearance — "on the edge"
    means flush against a manufacturing margin, not overhanging it). ``edge_pos``
    runs 0→1 along the free axis (top/left end → bottom/right end); default
    centred."""
    x0, y0, x1, y1 = rect
    x0 += margin; y0 += margin; x1 -= margin; y1 -= margin
    t = 0.5 if edge_pos is None else edge_pos

    def lerp(a, b):
        return a + t * (b - a)

    if edge == "left":
        return (x0 + hw, lerp(y0 + hh, y1 - hh))
    if edge == "right":
        return (x1 - hw, lerp(y0 + hh, y1 - hh))
    if edge == "top":
        return (lerp(x0 + hw, x1 - hw), y0 + hh)
    if edge == "bottom":
        return (lerp(x0 + hw, x1 - hw), y1 - hh)
    raise ValueError(f"unknown edge {edge!r}")


def _resolve_constraints(constraints, board, by_ref, rotations, *, edge_margin=0.0):
    """Turn a ``Constraints`` sidecar into placer inputs.

    Returns ``(locked, soft, regions)``:

    - ``locked`` ``{ref: (x, y)}`` — hard anchors (absolute coords or an
      ``edge`` with ``lock`` true): pinned exactly, never moved.
    - ``soft`` ``{ref: (x, y)}`` — soft anchor seeds (``lock`` false, or a
      region-only entry's centre): seeded then arranged around.
    - ``regions`` ``{ref: (rect, (hw, hh))}`` — hard keep-in boxes for the
      legalizer + scorer; ``(hw, hh)`` is the courtyard's true half-size, to be
      clamped about the courtyard CENTRE (SR-1804).

    Mutates ``rotations`` with any pinned ``rotation_deg``. Raises ``ValueError``
    when an ``edge`` constraint is given without an explicit board outline."""
    locked: dict[str, tuple[float, float]] = {}
    soft: dict[str, tuple[float, float]] = {}
    regions: dict[str, tuple[tuple, tuple]] = {}
    if constraints is None:
        return locked, soft, regions
    for ref, c in constraints.fixed.items():
        if ref not in by_ref:
            continue
        if c.rotation_deg is not None:
            rotations[ref] = c.rotation_deg
        rot = rotations.get(ref, by_ref[ref].rotation_deg)
        # SR-1804: the real box — true half-size + its centre's offset from the
        # footprint origin (zero for an origin-centred part).
        (ox, oy), (hw, hh) = _part_center_half(by_ref[ref], rot)

        if c.region is not None:
            regions[ref] = (c.region, (hw, hh))

        has_point = (c.x_mm is not None and c.y_mm is not None) or c.edge is not None
        target: Optional[tuple[float, float]] = None
        if c.x_mm is not None and c.y_mm is not None:
            target = (c.x_mm, c.y_mm)
        elif c.edge is not None:
            orect = _explicit_outline_rect(board)
            if orect is None:
                raise ValueError(
                    f"placement constraint for {ref!r}: edge={c.edge!r} needs an "
                    f"explicit board outline (set board.size_mm or "
                    f"board.outline_polygon)")
            # The anchor is where the COURTYARD sits flush; the footprint
            # origin is that minus the box offset (a pin-1-origin header's
            # origin is ~half its length from its courtyard centre — SR-1804).
            tx, ty = _resolve_edge_anchor(c.edge, c.edge_pos, orect, hw, hh,
                                          margin=edge_margin)
            target = (tx - ox, ty - oy)
        elif c.region is not None:
            x0, y0, x1, y1 = c.region
            # region-only: soft centre (of the courtyard, hence the offset)
            target = ((x0 + x1) / 2.0 - ox, (y0 + y1) / 2.0 - oy)

        if target is None:
            continue  # ref-only entry (IPC "don't touch") — placer no-op
        if c.lock and has_point:
            locked[ref] = target
        else:
            soft[ref] = target
    return locked, soft, regions


# --- SR-337 M4: edge connectors --------------------------------------------

# Per-edge outward unit vector in the board frame (y-down). A pad centroid with
# a larger dot against this points *toward* the board edge — "pads-outward".
_EDGE_OUTWARD: dict[str, tuple[float, float]] = {
    "left": (-1.0, 0.0), "right": (1.0, 0.0),
    "top": (0.0, -1.0), "bottom": (0.0, 1.0),
}


# A pad centroid closer than this to the courtyard centre has no body side: a
# vertical pin header (~0.8 mm, all of it ref-text allowance) is symmetric.
# Same threshold as ``connector_edges._ASYMMETRY_MM``.
_BODY_ASYMMETRY_MM = 1.0


def _orient_pads_outward(part: PartSpec, edge: str) -> float:
    """Absolute rotation (deg) that orients ``part`` as an edge connector on
    ``edge``: its pad-array long axis runs *parallel* to the board edge (a row
    of pins along the edge), and its mating side faces off the board.

    Returns one of ``{0, 90, 180, 270}``. Two facing rules, in order:

    * the historical one (SR-337): the pad centroid, measured from the footprint
      ORIGIN, faces outward; a centroid at the origin breaks the tie toward the
      lower rotation. This is what fixes the pin order of a pin-1-origin header
      along its edge, and it is kept for every part the next rule does not
      claim.
    * SR-1914: a footprint with a BODY side — its pad centroid more than
      :data:`_BODY_ASYMMETRY_MM` from its courtyard centre along the edge
      normal — is turned so the pads are inboard and the body faces out. A
      horizontal USB receptacle's pads are at its back and its mouth at the
      front; "pads outward" put the mouth facing INTO the board (measured:
      USB4105 pads 2.28 mm outward of the courtyard centre on all four edges).
      The same rule the automatic arrangement uses
      (:func:`connector_edges.facing_rotation`).
    """
    horiz_edge = edge in ("top", "bottom")

    # 1) Long-axis-parallel-to-edge: pick 0° or 90° so the wider courtyard span
    #    lies along the edge. left/right (vertical edges) want the taller span;
    #    top/bottom (horizontal edges) want the wider span.
    base = 0.0
    for rot in (0.0, 90.0):
        x0, y0, x1, y1 = geom.courtyard_rect_world(part, at=(0.0, 0.0), rot_deg=rot)
        w, h = x1 - x0, y1 - y0
        if (w >= h) if horiz_edge else (h >= w):
            base = rot
            break

    # 2) Facing: among ``base`` and ``base+180`` choose the one whose pad
    #    centroid sits further outward. No-op for a centroid-symmetric part.
    ox, oy = _EDGE_OUTWARD[edge]

    def _centroid_dot(rot: float) -> float:
        pts = geom.pad_world_positions(part, at=(0.0, 0.0), rot_deg=rot)
        if not pts:
            return 0.0
        cx = sum(p[0] for p in pts.values()) / len(pts)
        cy = sum(p[1] for p in pts.values()) / len(pts)
        return cx * ox + cy * oy

    flipped = base + 180.0
    if _centroid_dot(flipped) > _centroid_dot(base) + 1e-9:
        base = flipped

    # SR-1914: a part with a body side shows it to the edge, pads inboard.
    def _pads_past_courtyard_centre(rot: float) -> float:
        pts = geom.pad_world_positions(part, at=(0.0, 0.0), rot_deg=rot)
        if not pts:
            return 0.0
        x0, y0, x1, y1 = geom.courtyard_rect_world(part, at=(0.0, 0.0), rot_deg=rot)
        cx = sum(p[0] for p in pts.values()) / len(pts) - (x0 + x1) / 2.0
        cy = sum(p[1] for p in pts.values()) / len(pts) - (y0 + y1) / 2.0
        return cx * ox + cy * oy

    if _pads_past_courtyard_centre(base) > _BODY_ASYMMETRY_MM:
        base += 180.0
    return base % 360.0


def _apply_keep_together(circuit: CircuitSpec) -> CircuitSpec:
    """Realize ``placement_prefs.keep_together`` (SR-337 M5) by feeding each
    adjacency group into the placer's existing subsystem-cluster affinity: the
    group's members are given a shared ``subsystem`` so ``_group_clusters`` /
    ``_pack_cluster`` pack them into one cluster (reuses the machinery, no new
    pass). Returns a ``replace``-copy of ``circuit`` with the overridden parts,
    or ``circuit`` unchanged when there's no ``keep_together`` (byte-identical).

    To stay least-disruptive, a group that already shares (or partly shares) an
    electrical subsystem adopts that subsystem — pulling the subsystem-less
    members INTO the existing cluster rather than splitting it off. A group with
    no existing subsystem gets a fresh synthetic id. The override touches only
    the named members; other parts of any adopted subsystem are unaffected.
    """
    prefs = getattr(circuit, "placement_prefs", None)
    if prefs is None or not prefs.keep_together:
        return circuit
    by_ref = {p.ref: p for p in circuit.parts}
    overrides: dict[str, str] = {}
    for i, group in enumerate(prefs.keep_together):
        members = [by_ref[r] for r in group if r in by_ref]
        if len(members) < 2:
            continue
        existing = [m.subsystem for m in members if m.subsystem]
        target = existing[0] if existing else f"__kt{i}"
        for r in group:
            if r in by_ref:
                overrides[r] = target
    if not overrides:
        return circuit
    new_parts = [
        replace(p, subsystem=overrides[p.ref]) if p.ref in overrides else p
        for p in circuit.parts
    ]
    return replace(circuit, parts=new_parts)


def _edge_connector_constraints(circuit: CircuitSpec) -> "dict[str, Constraint]":
    """Synthesize hard edge anchors (SR-337 M4) for every edge connector in the
    spec — a part that (a) carries its own ``edge`` field, (b) has
    ``role == "edge_connector"``, or (c) is listed in
    ``placement_prefs.edge_connectors``.

    Each becomes a locked :class:`Constraint` pinned to its edge (explicit
    ``part.edge`` else the ``left`` default) with a pads-outward
    ``rotation_deg``. The board placer resolves these to a courtyard flush to the
    Edge.Cuts boundary before the general placer runs, and never moves them.
    Returns ``{}`` when the spec names no edge connector (byte-identical).
    """
    from silkroute.core.constraints import Constraint

    prefs = getattr(circuit, "placement_prefs", None)
    listed = set(prefs.edge_connectors) if prefs is not None else set()
    out: dict[str, Constraint] = {}
    for p in circuit.parts:
        # SR-1327: an INFERRED connector deliberately does NOT get a hard edge
        # anchor here, and the reason is measured: this path pins to a named
        # edge, and `_resolve_constraints` refuses a named edge without an
        # explicit outline —
        #
        #   ValueError: placement constraint for 'J1': edge='left' needs an
        #   explicit board outline (set board.size_mm or board.outline_polygon)
        #
        # An un-annotated spec is exactly the auto-outline case, so inferring
        # here would raise on the very boards the inference exists to help.
        # The inference feeds the placer's CONNECTOR ARRANGEMENT instead (see
        # `_is_conn` in place_board), which runs before the outline is fixed.
        # Explicit annotation is unchanged and still pins hard.
        is_ec = ((p.edge is not None) or (p.role == "edge_connector")
                 or (p.ref in listed))
        if not is_ec:
            continue
        edge = p.edge if p.edge is not None else "left"
        out[p.ref] = Constraint(
            ref=p.ref, edge=edge, lock=True,
            rotation_deg=_orient_pads_outward(p, edge),
            reason="edge connector (placement_prefs)",
        )
    return out

