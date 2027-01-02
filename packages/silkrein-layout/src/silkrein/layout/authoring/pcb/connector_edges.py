"""SR-1899 — put connectors on the board's EDGES (plural), not in one column.

The cascade's connector step was one line of policy: every connector, at its
authored rotation, end to end down the left edge. That is right for the board
it was written for (one or two small headers) and wrong the moment the column
is longer than the board: on rp2040_min a USB-C, a 1x3 and two 1x20-class
headers made a 137 mm column — 36 pads off a requested 64 x 36 mm outline, or a
48 x 137 mm board when the outline was left free. A person puts the two long
headers along the two long edges and the USB on a short one.

This module is that arrangement, and it deliberately only takes over when the
column is the problem — every board the column already serves keeps it, byte
for byte:

* **outline requested** (``board.size_mm`` / ``outline_polygon``): the column
  does not fit the board's height.
* **outline free**: there are two or more connectors and the one-column board's
  long side is at least :data:`COLUMN_STRETCH` x the best edge arrangement's.

The arrangement is a small exhaustive search (4 edges per connector, two corner
policies; greedy past :data:`_MAX_EXHAUSTIVE` connectors). A connector with a
mating side — the side away from its pads, the mouth of a horizontal receptacle —
is turned to face it off the board; any other lies with its long axis ALONG its
edge (:func:`facing_rotation`). With an outline the search wants
every strip inside its edge and the largest interior left over; without one it
wants the shortest long side, then the smallest area.

If nothing fits a requested outline the least-overflowing arrangement is
returned and ``fits`` is False — the emitter's outline check (``outline_fit``)
is what reports the result, this module never claims a fit it did not deliver.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import product

from . import footprint_geom as geom
from .mating_side import along_rotation, is_antenna, mating_rotation, mating_side
from .placer_constraints import _EDGE_OUTWARD, _part_center_half
from .two_sides import in_the_way

EDGES = ("left", "right", "top", "bottom")
_POLICIES = ("rows", "cols")   # which pair of strips owns the corners

#: An outline-free board leaves the one-column arrangement only when that
#: column makes the board's long side at least this many times the best edge
#: arrangement's. Below it the column is a matter of taste, and the corpus
#: (SR-1327: 66 connector-bearing placements, at most two small headers each) was
#: tuned on it.
COLUMN_STRETCH = 1.5

_MAX_EXHAUSTIVE = 6
# A pad centroid closer than this to the courtyard centre is "symmetric": a
# vertical pin header (0.8 mm, all of it ref-text allowance) has no mating side.
_ASYMMETRY_MM = 1.0
# Shelf packing never fills its rectangle; the interior needs this much slack.
_PACK_FILL = 0.75
# Shelf-wrap aspects tried for the interior, as multiples of the region's own.
_ASPECT_SWEEP = (0.5, 0.67, 1.0, 1.5, 2.0, 3.0, 4.5, 7.0)


@dataclass
class _Cand:
    """One connector on one edge: its rotation and its box there."""
    rot: float
    along: float                    # extent along the edge
    depth: float                    # extent into the board
    off: tuple[float, float]        # courtyard centre − footprint origin
    half: tuple[float, float]


@dataclass
class EdgePlan:
    """The chosen arrangement, in board coordinates."""
    edges: dict[str, str]                                  # ref → edge
    rotations: dict[str, float]
    positions: dict[str, tuple[float, float]]              # footprint origins
    boxes: dict[str, tuple[tuple[float, float], tuple[float, float]]]  # ref → (off, half)
    region: tuple[float, float, float, float]              # interior keep-in
    policy: str
    fits: bool
    reason: str
    detail: dict = field(default_factory=dict)
    #: ``(packed, cluster_origins, (x0, y0))`` — the interior as the cascade
    #: should seed it; filled in by :func:`seat_connectors`.
    interior: tuple = ()

    def report(self) -> dict:
        return {"mode": "edges", "reason": self.reason, "fits": self.fits,
                "corner_policy": self.policy, "edges": dict(self.edges),
                "interior_region": [round(v, 3) for v in self.region],
                **self.detail}


def facing_rotation(part, edge: str, clearance_mm: float) -> float:
    """Rotation (0/90/180/270) that puts ``part`` on ``edge`` with its mating
    face off the board.

    A part with a mating side (:func:`.mating_side.mating_side`) is turned to
    point it outward, whichever of its sides is the longer (#1045). Any other
    part lies with its longer side along the edge, and its pads are flipped
    inboard when they sit more than :data:`_ASYMMETRY_MM` off the centre of its
    placement box; a symmetric part keeps the lower rotation. An antenna keeps the
    rotation the spec gave it, as in the column (#1336).
    """
    if is_antenna(part.footprint):
        return part.rotation_deg % 360.0
    outward = _EDGE_OUTWARD[edge]
    rot = mating_rotation(part, outward)
    if rot is not None:
        return rot
    base = along_rotation(part, outward)
    if pads_outward(part, edge, base, clearance_mm) > _ASYMMETRY_MM:
        base += 180.0
    return base % 360.0


def one_way_round(part, edge: str, rot: float, clearance_mm: float) -> bool:
    """Must ``part``, at ``rot`` on ``edge``, stay that way round? True for a part
    with a mating side and for an antenna; a symmetric header may be turned by 180
    degrees."""
    return (is_antenna(part.footprint) or mating_side(part) is not None
            or abs(pads_outward(part, edge, rot, clearance_mm)) > _ASYMMETRY_MM)


def pads_outward(part, edge: str, rot: float, clearance_mm: float) -> float:
    """How far (mm) ``part``'s pad centroid sits off its courtyard centre
    toward the outside of ``edge`` at ``rot`` — > 0 ⇒ the pads face off the
    board. Within ±:data:`_ASYMMETRY_MM` the part has no mating side."""
    nx, ny = _EDGE_OUTWARD[edge]
    pts = geom.pad_world_positions(part, at=(0.0, 0.0), rot_deg=rot)
    if not pts:
        return 0.0
    (ox, oy), _half = _part_center_half(part, rot, clearance_mm)
    cx = sum(p[0] for p in pts.values()) / len(pts) - ox
    cy = sum(p[1] for p in pts.values()) / len(pts) - oy
    return cx * nx + cy * ny


def _candidates(connectors, clearance_mm: float) -> dict[str, dict[str, _Cand]]:
    out: dict[str, dict[str, _Cand]] = {}
    for c in connectors:
        per: dict[str, _Cand] = {}
        for e in EDGES:
            rot = facing_rotation(c, e, clearance_mm)
            off, (hw, hh) = _part_center_half(c, rot, clearance_mm)
            along, depth = (2 * hw, 2 * hh) if e in ("top", "bottom") else (2 * hh, 2 * hw)
            per[e] = _Cand(rot, along, depth, off, (hw, hh))
        out[c.ref] = per
    return out


def _strips(refs, assign, cands, gap):
    """Per edge: ``(refs in spec order, total length, depth)``."""
    out = {}
    for e in EDGES:
        mine = [r for r in refs if assign[r] == e]
        length = sum(cands[r][e].along for r in mine) + gap * max(0, len(mine) - 1)
        depth = max((cands[r][e].depth for r in mine), default=0.0)
        out[e] = (mine, length, depth)
    return out


def _pads(strips, gap, margin_lt, margin_rb):
    """Distance from each frame side to the interior region."""
    def pad(e, margin):
        return strips[e][2] + gap if strips[e][0] else margin
    return {"left": pad("left", margin_lt), "top": pad("top", margin_lt),
            "right": pad("right", margin_rb), "bottom": pad("bottom", margin_rb)}


def _place(refs, strips, cands, frame, pads, policy, gap, grid):
    """Footprint origins for every connector, and the interior region."""
    fx0, fy0, fx1, fy1 = frame
    # The strips that do NOT own the corners run between the ones that do.
    if policy == "rows":
        xs = (fx0, fx1)
        ys = (fy0 + (pads["top"] if strips["top"][0] else 0.0),
              fy1 - (pads["bottom"] if strips["bottom"][0] else 0.0))
    else:
        xs = (fx0 + (pads["left"] if strips["left"][0] else 0.0),
              fx1 - (pads["right"] if strips["right"][0] else 0.0))
        ys = (fy0, fy1)
    pos: dict[str, tuple[float, float]] = {}
    for e in EDGES:
        mine, length, _depth = strips[e]
        lo, hi = xs if e in ("top", "bottom") else ys
        cur = lo + max(0.0, (hi - lo - length) / 2.0)     # centred on its span
        for r in mine:
            c = cands[r][e]
            mid = cur + c.along / 2.0
            hw, hh = c.half
            if e == "left":
                centre = (fx0 + hw, mid)
            elif e == "right":
                centre = (fx1 - hw, mid)
            elif e == "top":
                centre = (mid, fy0 + hh)
            else:
                centre = (mid, fy1 - hh)
            # On the placement grid already, so the cascade's final grid snap
            # cannot move a connector the legalizer treated as fixed.
            pos[r] = (round((centre[0] - c.off[0]) / grid) * grid,
                      round((centre[1] - c.off[1]) / grid) * grid)
            cur += c.along + gap
    region = (fx0 + pads["left"], fy0 + pads["top"],
              fx1 - pads["right"], fy1 - pads["bottom"])
    return pos, region


def _spans(strips, pads, w, h, policy):
    """Room each strip has along its edge."""
    if policy == "rows":
        side = h - (pads["top"] if strips["top"][0] else 0.0) \
                 - (pads["bottom"] if strips["bottom"][0] else 0.0)
        return {"top": w, "bottom": w, "left": side, "right": side}
    side = w - (pads["left"] if strips["left"][0] else 0.0) \
             - (pads["right"] if strips["right"][0] else 0.0)
    return {"left": h, "right": h, "top": side, "bottom": side}


def _assignments(refs, cands, key_fn):
    """Best ``(key, assign, policy)`` — exhaustive when small, else greedy
    (longest connector first, each onto its best edge given the ones before)."""
    best = None
    if len(refs) <= _MAX_EXHAUSTIVE:
        for combo in product(EDGES, repeat=len(refs)):
            assign = dict(zip(refs, combo, strict=True))
            for policy in _POLICIES:
                k = key_fn(assign, policy)
                if best is None or k < best[0]:
                    best = (k, assign, policy)
        return best
    order = sorted(refs, key=lambda r: (-max(c.along for c in cands[r].values()),
                                        refs.index(r)))
    for policy in _POLICIES:
        assign = dict.fromkeys(refs, "left")
        for r in order:
            pick = min(EDGES, key=lambda e: (key_fn({**assign, r: e}, policy),
                                             EDGES.index(e)))
            assign[r] = pick
        k = key_fn(assign, policy)
        if best is None or k < best[0]:
            best = (k, assign, policy)
    return best


def _column(connectors, cfg, clearance_mm: float) -> tuple[float, float]:
    """``(length, width)`` of the historical column, measured the way ``seed``
    lays it out: each at its own rotation, courtyards end to end from
    ``board_margin_mm`` down."""
    length = cfg.board_margin_mm - cfg.cluster_gap_mm
    width = 0.0
    for c in connectors:
        _off, (hw, hh) = _part_center_half(c, c.rotation_deg, clearance_mm)
        length += 2 * hh + cfg.cluster_gap_mm
        width = max(width, 2 * hw)
    return length, width


def _requested_model(refs, cands, cfg, clearance_mm, interior_boxes, expl):
    """``(key, realise)`` inside a requested outline: ``key(assign, policy)``
    ranks an assignment (strip overflow, interior shortfall, −interior area,
    worst strip fill) and ``realise(order, cands, assign, policy)`` →
    ``(positions, region)`` lays it out, ``order`` being the connector refs in
    the order they run along their strips."""
    x0, y0, x1, y1 = expl
    # The boxes carry the routing channel; nothing routes between a connector
    # and the edge it sits on, so it is the BARE courtyard that is inset from
    # the outline, not the inflated one.
    inset = cfg.edge_anchor_inset_mm - (clearance_mm - geom.COURTYARD_CLEARANCE_MM)
    gap = cfg.cluster_gap_mm
    frame = (x0 + inset, y0 + inset, x1 - inset, y1 - inset)
    w, h = frame[2] - frame[0], frame[3] - frame[1]
    margin = max(0.0, cfg.board_margin_mm - inset)
    need_w = max((2 * hw for hw, _hh in interior_boxes), default=0.0)
    need_h = max((2 * hh for _hw, hh in interior_boxes), default=0.0)
    need_area = sum(4 * hw * hh for hw, hh in interior_boxes) / _PACK_FILL

    def key(assign, policy):
        strips = _strips(refs, assign, cands, gap)
        pads = _pads(strips, gap, margin, margin)
        spans = _spans(strips, pads, w, h, policy)
        over = sum(max(0.0, strips[e][1] - spans[e]) for e in EDGES)
        rw, rh = w - pads["left"] - pads["right"], h - pads["top"] - pads["bottom"]
        area = max(rw, 0.0) * max(rh, 0.0)
        short = (max(0.0, need_w - rw) + max(0.0, need_h - rh)
                 + max(0.0, need_area - area) / max(w, 1.0))
        fill = max((strips[e][1] / spans[e] if spans[e] > 0 else 9.0) for e in EDGES)
        return (round(over, 6), round(short, 6), -round(area, 6), round(fill, 6))

    def realise(order, cds, assign, policy):
        strips = _strips(order, assign, cds, gap)
        pads = _pads(strips, gap, margin, margin)
        return _place(order, strips, cds, frame, pads, policy, gap, cfg.grid_mm)

    return key, realise


def _plan_requested(refs, cands, cfg, clearance_mm, interior_boxes, expl, col_len):
    """Arrangement inside a requested outline (the column does not fit it)."""
    key, realise = _requested_model(refs, cands, cfg, clearance_mm, interior_boxes, expl)
    k, assign, policy = _assignments(refs, cands, key)
    pos, region = realise(refs, cands, assign, policy)
    return (assign, policy, pos, region, k[0] == 0.0 and k[1] == 0.0,
            (f"the one-column connector strip is {col_len:.1f} mm long and the "
             f"requested outline is {expl[3] - expl[1]:g} mm tall"),
            {"column_length_mm": round(col_len, 3),
             "strip_overflow_mm": k[0], "interior_shortfall": k[1]})


def _free_model(refs, cands, cfg, interior_dims):
    """``(key, realise)`` with no requested outline — see
    :func:`_requested_model`; ``key`` is ``(long side, area)`` of the board."""
    iw, ih = interior_dims
    gap = cfg.inter_cluster_gap_mm
    strip_gap = cfg.cluster_gap_mm
    m = cfg.board_margin_mm

    def dims(order, cds, assign, policy):
        strips = _strips(order, assign, cds, strip_gap)
        pads = _pads(strips, gap, m, 0.0)
        if policy == "rows":
            mid_h = max(ih, strips["left"][1], strips["right"][1])
            bw = max(pads["left"] + iw + pads["right"],
                     strips["top"][1], strips["bottom"][1])
            bh = pads["top"] + mid_h + pads["bottom"]
        else:
            mid_w = max(iw, strips["top"][1], strips["bottom"][1])
            bw = pads["left"] + mid_w + pads["right"]
            bh = max(pads["top"] + ih + pads["bottom"],
                     strips["left"][1], strips["right"][1])
        return strips, pads, bw, bh

    def key(assign, policy):
        _s, _p, bw, bh = dims(refs, cands, assign, policy)
        return (round(max(bw, bh), 6), round(bw * bh, 6))

    def realise(order, cds, assign, policy):
        strips, pads, bw, bh = dims(order, cds, assign, policy)
        return _place(order, strips, cds, (0.0, 0.0, bw, bh), pads, policy,
                      strip_gap, cfg.grid_mm)

    return key, realise


def _plan_free(refs, cands, cfg, interior_dims, col_len, col_w):
    """Arrangement with no requested outline, or ``None`` to keep the column."""
    iw, ih = interior_dims
    gap = cfg.inter_cluster_gap_mm
    m = cfg.board_margin_mm
    column_long = max(col_len, m + ih, col_w + gap + iw)
    # No arrangement is shorter than the interior or than the longest
    # connector, so most boards are settled here without a search.
    floor = max(m + iw, m + ih,
                *(c.along for per in cands.values() for c in per.values()))
    if column_long < COLUMN_STRETCH * floor:
        return None
    key, realise = _free_model(refs, cands, cfg, interior_dims)
    k, assign, policy = _assignments(refs, cands, key)
    if column_long < COLUMN_STRETCH * k[0]:
        return None                          # the column is not the problem
    pos, region = realise(refs, cands, assign, policy)
    return (assign, policy, pos, region, True,
            (f"one connector column would make the board {column_long:.1f} mm long; "
             f"arranged on the edges it is {k[0]:.1f} mm"),
            {"column_long_side_mm": round(column_long, 3),
             "edges_long_side_mm": round(k[0], 3)})


def plan_connector_edges(
    connectors, *, cfg, clearance_mm: float, interior_dims: tuple[float, float],
    interior_boxes: list[tuple[float, float]], expl,
) -> EdgePlan | None:
    """Decide whether the connectors leave the left-edge column, and where to.

    ``interior_dims`` is the packed interior block ``(w, h)``; ``interior_boxes``
    the interior parts' courtyard half-sizes; ``expl`` the requested outline
    rect or ``None``. Returns ``None`` to keep the historical column.
    """
    if not connectors or (expl is None and len(connectors) < 2):
        return None
    col_len, col_w = _column(connectors, cfg, clearance_mm)
    if expl is not None and col_len <= (expl[3] - expl[1]) + 1e-9:
        return None                          # the column fits: leave it alone
    refs = [c.ref for c in connectors]
    cands = _candidates(connectors, clearance_mm)
    got = (_plan_requested(refs, cands, cfg, clearance_mm, interior_boxes, expl, col_len)
           if expl is not None else
           _plan_free(refs, cands, cfg, interior_dims, col_len, col_w))
    if got is None:
        return None
    assign, policy, pos, region, fits, reason, detail = got
    return EdgePlan(
        edges=assign,
        rotations={r: cands[r][assign[r]].rot for r in refs},
        positions=pos,
        boxes={r: (cands[r][assign[r]].off, cands[r][assign[r]].half) for r in refs},
        region=region, policy=policy, fits=fits, reason=reason, detail=detail)


def apply_edge_plan(plan: EdgePlan, connectors, rotations, box_half, offsets, half):
    """Write the plan's rotations and boxes into the cascade's per-ref tables
    (the legalizer re-derives the boxes from ``rotations`` later).

    SR-1943: ``half`` is the box centred on the footprint ORIGIN at the plan's
    clearance — what ``setup()`` wrote for the same part and what the legalizer
    reads back for an origin-centred one (``_placement_boxes`` keeps its entry
    as-is and recomputes only an offset part's). This wrote the BARE box, so a
    connector whose origin is its centre lost its routing channel the moment it
    was put on an edge while a pin-1-origin one beside it kept it: two
    connectors of one size got legalizer boxes 0.25 mm a side apart, by origin
    convention alone. ``|off| + half`` is that origin-centred box — the plan's
    own box, exactly, when ``off`` is zero."""
    for c in connectors:
        rotations[c.ref] = plan.rotations[c.ref]
        off, box_half[c.ref] = plan.boxes[c.ref]
        hw, hh = box_half[c.ref]
        half[c.ref] = (abs(off[0]) + hw, abs(off[1]) + hh)
        offsets.pop(c.ref, None)
        if off != (0.0, 0.0):
            offsets[c.ref] = off


def seat_connectors(connectors, interior_boxes, *, cfg, expl, clearance_mm: float,
                    pack, interior_dims, tables) -> EdgePlan | None:
    """The cascade's whole connector step when the column is not kept: plan the
    edges, write the rotations / boxes into ``tables`` (``rotations, box_half,
    offsets, half``), and — against a requested outline — re-pack the interior
    for the room that is left. ``None`` ⇒ keep the historical column, nothing
    touched."""
    plan = plan_connector_edges(
        connectors, cfg=cfg, clearance_mm=clearance_mm, interior_dims=interior_dims,
        interior_boxes=interior_boxes, expl=expl)
    if plan is None:
        return None
    apply_edge_plan(plan, connectors, *tables)
    packed, origins, dims = (fit_interior(pack, cfg, plan.region) if expl is not None
                             else pack(cfg))
    plan.interior = (packed, origins, interior_origin(plan.region, dims))
    return plan


def fit_interior(pack, cfg, region):
    """Re-pack the interior so its block suits ``region`` (requested outline).

    ``pack(cfg)`` → ``(packed, origins, (w, h))`` is the cascade's own cluster
    pack + arrange, parameterised by the config (only ``pack_aspect`` varies).
    The configured aspect is kept when its block fits. Otherwise the shelf-wrap
    aspect is swept around the region's own and the first block that fits wins;
    if none does (the placement courtyards carry the routing channel, so a
    tight board's block rarely "fits" on paper) the one that overflows least —
    the legalizer's outline keep-in then closes the gaps, and the emitter's
    outline check and the placer's score report what is left.
    """
    from dataclasses import replace
    rw, rh = max(region[2] - region[0], 1e-6), max(region[3] - region[1], 1e-6)
    base = rw / rh
    seen: set[float] = set()
    best = None
    for raw in (cfg.pack_aspect, *(base * f for f in _ASPECT_SWEEP)):
        a = round(max(raw, 0.05), 4)
        if a in seen:
            continue
        seen.add(a)
        got = pack(replace(cfg, pack_aspect=a))
        w, h = got[2]
        slack = min(rw - w, rh - h)          # < 0 ⇒ overflows by that much
        if slack >= 0.0:
            return got
        if best is None or slack > best[0] + 1e-9:
            best = (slack, got)
    return best[1]


def interior_origin(region, dims):
    """Top-left of the interior block: centred in ``region`` when it fits on an
    axis, else flush to the region's start on that axis."""
    x0, y0, x1, y1 = region
    w, h = dims
    return (x0 + max(0.0, (x1 - x0 - w) / 2.0), y0 + max(0.0, (y1 - y0 - h) / 2.0))


_INWARD = {e: (-n[0], -n[1]) for e, n in _EDGE_OUTWARD.items()}
_SETTLE_STEPS = 4
_OVERLAP_EPS_MM2 = 0.01        # board_score.OVERLAP_EPS_MM2


def settle_against_connectors(parts, positions, rotations, plan: EdgePlan, *,
                              fixed, grid: float, outline) -> list[str]:
    """Clear the slivers the legalizer leaves between an edge connector and
    the part next to it.

    On a board with little room between two connector rows the push-apart
    wedges (a full column between two fixed strips has nowhere to go along its
    own axis) and exits with the outermost part a few hundredths of a
    millimetre into a connector's courtyard. Each such part — never a
    ``fixed`` one — is stepped inward, a grid step at a time up to
    :data:`_SETTLE_STEPS`, to the first pose where its bare courtyard overlaps
    nothing and (with a requested ``outline``) stays inside it. A part with no
    such pose is left where it is, for the score to report. Returns the refs
    moved. Mutates ``positions``.
    """
    by_ref = {p.ref: p for p in parts}

    def rect(ref, at=None):
        return geom.courtyard_rect_world(
            by_ref[ref], at=positions[ref] if at is None else at,
            rot_deg=rotations.get(ref, by_ref[ref].rotation_deg))

    def clear(ref, at) -> bool:
        r = rect(ref, at)
        if outline is not None and (r[0] < outline[0] or r[1] < outline[1]
                                    or r[2] > outline[2] or r[3] > outline[3]):
            return False
        return all(geom.aabb_overlap_area(r, rect(o)) <= _OVERLAP_EPS_MM2
                   for o in in_the_way(positions, {ref}, by_ref) if o != ref and o in by_ref)

    moved: list[str] = []
    for p in parts:
        ref = p.ref
        if ref in fixed or ref in plan.edges or ref not in positions:
            continue
        for conn, edge in plan.edges.items():
            if (geom.aabb_overlap_area(rect(ref), rect(conn)) <= _OVERLAP_EPS_MM2
                    or conn not in in_the_way(positions, {ref}, by_ref)):
                continue
            nx, ny = _INWARD[edge]
            x, y = positions[ref]
            for k in range(1, _SETTLE_STEPS + 1):
                at = (x + nx * k * grid, y + ny * k * grid)
                if clear(ref, at):
                    positions[ref] = at
                    moved.append(ref)
                    break
            break
    return moved
