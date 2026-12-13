"""SR-1917 — arrange the board around its main IC's pin order.

After SR-1899 the connectors of a board that outgrew its one-column strip sit on
the right EDGES, but the interior was still a shelf pack: the main IC wherever
the pack put it, at its authored rotation, the headers in spec order and
unflipped, the passives on shelves. On rp2040_min at 64 x 36 mm that is 577
cross-net ratsnest crossings where six agent placements on the same outline
have 50-70, and it routes to 26 open nets where theirs route to 1-6.

Every one of those agents made the same three moves, and this module makes
them, route-free:

(a) **rotate the hub** so each pin side faces what it connects to;
(b) **order / flip each connector** so its pin order matches the hub's on the
    facing side — and move it to another edge when that is much better;
(c) **seat every other interior part by the pins it attaches to**: decouplers
    at their pin, then the larger parts, then the passives, each at the free
    slot nearest the pads it connects to.

(a) and (b) are one small exhaustive search over discrete alternatives — hub
rotation x the edge assignments SR-1899 already ranks as equally fitting x the
order along each strip x the 180 degree flip of each symmetric connector — and
the objective is the number of crossings among the *skeleton*: the straight
lines from each connector pad to the hub pad it reaches, directly or through
one series part (a USB data line's 27 ohm resistor). Ties go to the shorter
skeleton.

Crossings are used ONLY to choose among those coarse alternatives. SR-1883
measured that the count separates gross placement quality (3-10x) and does not
rank two reasonable placements, so (c) is driven by attachment length, with a
crossing count deciding only a part's rotation among near-equal poses, and a
different edge assignment replaces SR-1899's geometric choice only when it removes
at least :data:`ASSIGN_MARGIN` of the crossings.

**Trigger.** Only on a board whose connectors already left the column
(``edge_plan is not None`` — no board in the repo's spec corpus does), against
a REQUESTED outline (``BoardPlacerConfig.pin_order == "requested"``, the
default), with at least two connectors, and an interior part of at least
:data:`MIN_HUB_PADS` pads that reaches the connectors over at least
:data:`MIN_HUB_LINKS` skeleton lines. Everything else is untouched, byte for
byte.

**Measured** (rp2040_min, SR-1915 harness, Freerouting, one route each):
64 x 36 requested — crossings 577 → 83, ratsnest 1627 → 984 mm, routed 26
open + 5 DRC errors → 10 + 0 (agents: 50-70 crossings, 1-6 open). On its own
outline (``pin_order="always"``) the board shrinks 64.7 x 65.9 → 57.7 x 67.9 mm
and crossings fall 416 → 135, but it routes 2 open → 9: with room to spare the
spread-out shelf pack is easier on the router than parts ringed tightly round
the hub. That is why the free outline is opt-in.

**SR-2072 — the escape ring.** That 9 was 6 after SR-2070, and the rest was the
ring: opened by hand to 3.15 mm of clear copper round the hub's pad rows, with
the hub, the connectors and the outline unmoved, the same board routes 0 open.
(c) therefore keeps every other part's copper out of a band outside the hub's
pad rows (:func:`escape_gap_mm`) when the outline is the board's own; with it
``pin_order="always"`` routes 2 open, level with the shelf pack. Against a
requested outline the band is off unless ``pin_order_escape_mm`` asks for it:
at 64 x 36, seven gaps from 0 to 4.5 mm routed 4, 4, 4, 7, 3, 4, 3 open — no
trend — and a requested outline has no room to give away.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import pairwise, permutations, product

from silkroute.parts.authoring.pcb.pad_offsets import copper_pads

from . import connector_edges as ce
from . import footprint_geom as geom
from .placer_anchor_geom import _is_ground_net
from .placer_constraints import _part_center_half
from .placer_types import PIN_ORDER_MODES

#: A hub is a part with at least this many pads …
MIN_HUB_PADS = 16
#: … that reaches the edge connectors over at least this many skeleton lines.
MIN_HUB_LINKS = 6
#: A net with more nodes than this is a rail, not a signal: it draws no
#: skeleton line and pulls a part only weakly.
MAX_SIGNAL_FANOUT = 6
#: Pull of a rail pad relative to a signal pad when seating a part.
RAIL_WEIGHT = 0.3
#: Another edge assignment replaces SR-1899's choice only when it removes at
#: least this fraction of the skeleton crossings (and at least
#: :data:`ASSIGN_MIN_SAVED` of them).
ASSIGN_MARGIN = 0.25
ASSIGN_MIN_SAVED = 3
#: Without a requested outline an alternative assignment may make the board at
#: most this much longer / larger than the smallest one.
FREE_LONG_SLACK = 1.10
FREE_AREA_SLACK = 1.20

_MAX_ALT_ASSIGNMENTS = 24
_MAX_STRIP_PERMUTED = 3
_MAX_FLIPPED = 5
_ROTS = (0.0, 90.0, 180.0, 270.0)
#: A rotation whose best pose is within this of the shortest one competes on
#: crossings; a longer one does not.
_ROT_LEN_SLACK = (1.25, 1.0)          # x shortest, + mm
#: A rail pad is pulled by this many of the rail's placed pads nearest it.
_RAIL_TARGETS = 6
_EPS = 1e-9


# --- nets and pads ----------------------------------------------------------

@dataclass
class _Nets:
    """The signal view of the netlist: poured (ground) nets dropped."""
    pad_net: dict                 # (ref, pad) → net name
    members: dict                 # net → [(ref, pad)]
    fanout: dict                  # net → node count

    @classmethod
    def of(cls, nets) -> _Nets:
        pad_net, members, fanout = {}, {}, {}
        for n in nets:
            if _is_ground_net(n.name):
                continue
            nodes = [(str(r), str(pd)) for (r, pd) in n.nodes]
            members[n.name] = nodes
            fanout[n.name] = len(nodes)
            for node in nodes:
                pad_net[node] = n.name
        return cls(pad_net, members, fanout)

    def signal(self, net) -> bool:
        return self.fanout.get(net, 0) <= MAX_SIGNAL_FANOUT


def _local_pads(part, rot: float) -> list[tuple[str, float, float]]:
    """Every pad of ``part`` (duplicated numbers included) as its offset from
    the footprint origin at ``rot``."""
    out = []
    for (num, (px, py), _size) in geom.catalog_entry(part)["pads"]:
        rx, ry = geom._rotate2(px, py, rot)
        out.append((str(num), rx, ry))
    return out


def _pad_box(part, rot: float) -> tuple[float, float, float, float]:
    """The box round all of ``part``'s copper at ``rot``, as offsets from the
    footprint origin (SR-3561: the copper, where a drill offset puts it)."""
    rects = []
    for (_num, (px, py), (pw, ph)) in copper_pads(geom.catalog_entry(part)):
        rx, ry = geom._rotate2(px, py, rot)
        rects.append(geom._rect_aabb(rx, ry, pw, ph, rot))
    return (min(r[0] for r in rects), min(r[1] for r in rects),
            max(r[2] for r in rects), max(r[3] for r in rects))


def _cross(a, b, c, d) -> bool:
    """Proper intersection of segments ``ab`` and ``cd`` (shared endpoints and
    touching do not count) — the SR-1883 report's test."""
    def o(p, q, r):
        v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return (v > _EPS) - (v < -_EPS)
    return o(a, b, c) * o(a, b, d) < 0 and o(c, d, a) * o(c, d, b) < 0


def _count_crossings(segs) -> int:
    total = 0
    for i, (a, b, na) in enumerate(segs):
        for c, d, nb in segs[i + 1:]:
            if na != nb and _cross(a, b, c, d):
                total += 1
    return total


def _mst(points) -> list[tuple]:
    pts = sorted(set(points))
    if len(pts) < 2:
        return []
    dist = {p: math.dist(pts[0], p) for p in pts[1:]}
    near = dict.fromkeys(pts[1:], pts[0])
    edges = []
    while dist:
        v = min(dist, key=lambda p: (dist[p], p))
        edges.append((near[v], v))
        del dist[v]
        for p in dist:
            d = math.dist(v, p)
            if d < dist[p]:
                dist[p], near[p] = d, v
    return edges


def ratsnest(parts, positions, rotations, nets) -> dict:
    """Cross-net ratsnest crossings and length of a placement, in memory.

    Each non-ground net is reduced to a Euclidean MST over its pad centres;
    two MST edges of different nets that properly cross are one crossing. The
    same count ``experiments/placement_oracle_1883/placement_report.py`` and
    ``routability_oracle.score_placement_crossings`` make from a saved board.
    """
    table = _Nets.of(nets)
    pts: dict[str, list] = {}
    for p in parts:
        if p.ref not in positions:
            continue
        x, y = positions[p.ref]
        for num, dx, dy in _local_pads(p, rotations.get(p.ref, p.rotation_deg)):
            net = table.pad_net.get((p.ref, num))
            if net is not None:
                pts.setdefault(net, []).append((x + dx, y + dy))
    segs = [(u, v, n) for n in sorted(pts) for u, v in _mst(pts[n])]
    return {"crossings": _count_crossings(segs),
            "length_mm": round(sum(math.dist(u, v) for u, v, _n in segs), 1)}


# --- the hub and its skeleton -----------------------------------------------

def _links(hub_ref: str, conn_refs: set, table: _Nets, by_ref) -> list[tuple]:
    """Skeleton lines ``(connector ref, connector pad, hub pad, tag)``: a
    connector pad and a hub pad on one signal net, or joined by one series
    part between two signal nets. ``tag`` is the hub pad's net, so two lines
    of one net never count as crossing."""
    hub_pads: dict[str, list[str]] = {}
    conn_pads: dict[str, list[tuple[str, str]]] = {}
    for net, nodes in table.members.items():
        if not table.signal(net):
            continue
        for ref, pad in nodes:
            if ref == hub_ref:
                hub_pads.setdefault(net, []).append(pad)
            elif ref in conn_refs:
                conn_pads.setdefault(net, []).append((ref, pad))
    out = [(cr, cp, hp, net) for net in sorted(conn_pads) if net in hub_pads
           for cr, cp in conn_pads[net] for hp in hub_pads[net]]
    # one series part: its nets are exactly {a connector's net, a hub's net}
    part_nets: dict[str, set] = {}
    for (ref, _pad), net in table.pad_net.items():
        if ref != hub_ref and ref not in conn_refs and ref in by_ref:
            part_nets.setdefault(ref, set()).add(net)
    for ref in sorted(part_nets):
        mine = part_nets[ref]
        if len(mine) != 2:
            continue
        a, b = sorted(mine)
        for cn, hn in ((a, b), (b, a)):
            if cn in conn_pads and hn in hub_pads and cn not in hub_pads:
                out.extend((cr, cp, hp, hn) for cr, cp in conn_pads[cn]
                           for hp in hub_pads[hn])
    return out


def find_hub(interior, connectors, table: _Nets, by_ref):
    """``(hub part, links)`` — the interior part of at least
    :data:`MIN_HUB_PADS` pads with the most skeleton lines to the connectors —
    or ``(None, [])`` when no part reaches :data:`MIN_HUB_LINKS`."""
    conn_refs = {c.ref for c in connectors}
    best = None
    for idx, p in enumerate(interior):
        n_pads = len(geom.catalog_entry(p)["pads"])
        if n_pads < MIN_HUB_PADS:
            continue
        links = _links(p.ref, conn_refs, table, by_ref)
        k = (-len(links), -n_pads, idx)
        if len(links) >= MIN_HUB_LINKS and (best is None or k < best[0]):
            best = (k, p, links)
    return (best[1], best[2]) if best else (None, [])


# --- (a) + (b): hub rotation x connector arrangement -------------------------

def _flip_cand(part, edge: str, cand, clearance_mm: float):
    """The 180-degree-turned twin of ``cand`` — the same box on the same edge
    with the pin order reversed — or ``None`` for a part with a mating side
    (a horizontal receptacle must keep its mouth outward)."""
    if abs(ce.pads_outward(part, edge, cand.rot, clearance_mm)) > ce._ASYMMETRY_MM:
        return None
    rot = (cand.rot + 180.0) % 360.0
    off, half = _part_center_half(part, rot, clearance_mm)
    return ce._Cand(rot, cand.along, cand.depth, off, half)


def _strip_orders(refs, assign):
    """Every order of the connectors along their strips: all permutations of a
    strip of up to :data:`_MAX_STRIP_PERMUTED`, spec order past that."""
    per_edge = []
    for e in ce.EDGES:
        mine = [r for r in refs if assign[r] == e]
        per_edge.append(list(permutations(mine))
                        if 2 <= len(mine) <= _MAX_STRIP_PERMUTED else [tuple(mine)])
    for combo in product(*per_edge):
        yield [r for strip in combo for r in strip]


def _assignments(plan, refs, cands, key, free: bool):
    """``[(tier, assign, policy)]``: tier 0 is SR-1899's own choice; tier 1 the
    other assignments that fit as well (requested outline: the same strip
    overflow and interior shortfall; free: within the size slack)."""
    out = [(0, dict(plan.edges), plan.policy)]
    if len(refs) > ce._MAX_EXHAUSTIVE:
        return out
    base = key(plan.edges, plan.policy)
    alts = []
    for combo in product(ce.EDGES, repeat=len(refs)):
        assign = dict(zip(refs, combo, strict=True))
        for policy in ce._POLICIES:
            if assign == plan.edges and policy == plan.policy:
                continue
            k = key(assign, policy)
            ok = ((k[0] <= base[0] * FREE_LONG_SLACK and k[1] <= base[1] * FREE_AREA_SLACK)
                  if free else k[:2] == base[:2])
            if ok:
                alts.append((k, len(alts), assign, policy))
    alts.sort(key=lambda t: t[:2])
    out.extend((1, a, pol) for _k, _i, a, pol in alts[:_MAX_ALT_ASSIGNMENTS])
    return out


def _skeleton(links, conn_at, hub_at, hub_pads, conn_pads):
    """``(crossings, length)`` of the skeleton for one arrangement.
    ``hub_pads`` / ``conn_pads[ref]`` are the parts' pad offsets at the
    rotation being tried."""
    hub_xy = {num: (hub_at[0] + dx, hub_at[1] + dy) for num, dx, dy in hub_pads}
    conn_xy: dict[tuple[str, str], list] = {}
    for ref, at in conn_at.items():
        for num, dx, dy in conn_pads[ref]:
            conn_xy.setdefault((ref, num), []).append((at[0] + dx, at[1] + dy))
    segs = []
    for cr, cp, hp, tag in links:
        h = hub_xy.get(hp)
        if h is None:
            continue
        segs.extend((c, h, tag) for c in conn_xy.get((cr, cp), ()))
    return _count_crossings(segs), sum(math.dist(a, b) for a, b, _t in segs)


def _hub_origin(region, hub, rot, clearance_mm, grid):
    """Footprint origin that centres the hub's courtyard in ``region``."""
    (ox, oy), _half = _part_center_half(hub, rot, clearance_mm)
    cx, cy = (region[0] + region[2]) / 2.0, (region[1] + region[3]) / 2.0
    return (round((cx - ox) / grid) * grid, round((cy - oy) / grid) * grid)


def choose_arrangement(plan, hub, links, connectors, by_ref, *, cfg, clearance_mm,
                       interior_dims, interior_boxes, expl) -> dict:
    """Search hub rotation x edge assignment x strip order x connector flip
    for the fewest skeleton crossings (ties: the shorter skeleton, then the
    earlier alternative — SR-1899's own plan at the authored rotation is first).

    Returns the winning arrangement and what the search saw; never mutates."""
    refs = [c.ref for c in connectors]
    conn = {c.ref: c for c in connectors}
    cands = ce._candidates(connectors, clearance_mm)
    key, realise = (ce._requested_model(refs, cands, cfg, clearance_mm, interior_boxes, expl)
                    if expl is not None else
                    ce._free_model(refs, cands, cfg, interior_dims))
    n_links: dict[str, int] = {}
    for cr, *_rest in links:
        n_links[cr] = n_links.get(cr, 0) + 1
    hub_rots = sorted(_ROTS, key=lambda r: (r != hub.rotation_deg % 360.0, r))

    pad_cache: dict[tuple, list] = {}

    def local(part, rot):
        if (part.ref, rot) not in pad_cache:
            pad_cache[(part.ref, rot)] = _local_pads(part, rot)
        return pad_cache[(part.ref, rot)]

    best: dict[int, tuple] = {}
    first = None
    tried = 0
    for tier, assign, policy in _assignments(plan, refs, cands, key, expl is None):
        flips = {r: _flip_cand(conn[r], assign[r], cands[r][assign[r]], clearance_mm)
                 for r in refs}
        flippable = sorted((r for r in refs if flips[r] is not None and n_links.get(r)),
                           key=lambda r: (-n_links[r], refs.index(r)))[:_MAX_FLIPPED]
        for order in _strip_orders(refs, assign):
            for mask in product((False, True), repeat=len(flippable)):
                flipped = {r for r, on in zip(flippable, mask, strict=True) if on}
                cds = {r: ({**cands[r], assign[r]: flips[r]} if r in flipped else cands[r])
                       for r in refs}
                pos, region = realise(order, cds, assign, policy)
                conn_pads = {r: local(conn[r], cds[r][assign[r]].rot) for r in refs}
                for hub_rot in hub_rots:
                    at = _hub_origin(region, hub, hub_rot, clearance_mm, cfg.grid_mm)
                    x, ln = _skeleton(links, pos, at, local(hub, hub_rot), conn_pads)
                    cand = ((x, round(ln, 3), tried),
                            {"assign": assign, "policy": policy, "order": order,
                             "flipped": sorted(flipped), "cands": cds, "positions": pos,
                             "region": region, "hub_rot": hub_rot, "hub_at": at,
                             "crossings": x, "length_mm": round(ln, 1), "tier": tier})
                    tried += 1
                    if first is None:
                        first = cand[1]
                    if tier not in best or cand[0] < best[tier][0]:
                        best[tier] = cand
    win = best[0][1]
    alt = best.get(1)
    if alt is not None:
        saved = win["crossings"] - alt[1]["crossings"]
        if saved >= ASSIGN_MIN_SAVED and saved >= ASSIGN_MARGIN * win["crossings"]:
            win = alt[1]
    return {**win, "tried": tried, "before": first,
            "same_edges": best[0][1]["crossings"]}


# --- (c): satellites by the pins they attach to -------------------------------

def _overlaps(box, boxes) -> bool:
    x0, y0, x1, y1 = box
    for bx0, by0, bx1, by1 in boxes:
        if x0 < bx1 - _EPS and bx0 < x1 - _EPS and y0 < by1 - _EPS and by0 < y1 - _EPS:
            return True
    return False


def _ring(n: int):
    """Grid offsets at Chebyshev distance ``n`` from the origin."""
    if n == 0:
        yield (0, 0)
        return
    for i in range(-n, n + 1):
        yield (i, -n)
        yield (i, n)
    for j in range(-n + 1, n):
        yield (-n, j)
        yield (n, j)


def _slot(pads, box, aim, g, rect, limit, boxes, halo=None):
    """The cheapest free slot for one part at one rotation, as
    ``(cost, d2, iy, ix)`` in grid steps from ``aim`` — or ``None``.

    ``pads`` — ``(dx, dy, weight, targets, net)`` per attached pad; the cost of
    a slot is the weighted distance from each pad to its nearest target.
    ``box`` — the courtyard ``((ox, oy), (hw, hh))``; it must lie inside
    ``rect`` (when given) and overlap none of ``boxes``. ``halo`` — ``(the
    hub's escape rect, this part's copper box)``: the part's copper must stay
    out of that rect (SR-2072). Rings of growing Chebyshev radius are scanned
    until no further ring can hold a cheaper slot or ``limit`` mm is reached."""
    (ox, oy), (hw, hh) = box
    ax, ay = aim
    # no slot ``r`` from the aim costs less than Σ w·max(0, r − far)
    reach = [(w, max(math.hypot(px - ax, py - ay) for px, py in pts)
              + math.hypot(dx, dy)) for dx, dy, w, pts, _net in pads]
    # origins whose box is inside ``rect`` — nothing else is costed
    lo_x, hi_x, lo_y, hi_y = ((rect[0] + hw - ox - _EPS, rect[2] - hw - ox + _EPS,
                               rect[1] + hh - oy - _EPS, rect[3] - hh - oy + _EPS)
                              if rect else (-math.inf, math.inf) * 2)
    best = None
    n = 0
    while n * g <= limit:
        if best is not None and sum(
                w * max(0.0, n * g - far) for w, far in reach) >= best[0]:
            break
        ring = []
        for ix, iy in _ring(n):
            x, y = ax + ix * g, ay + iy * g
            if not (lo_x <= x <= hi_x and lo_y <= y <= hi_y):
                continue
            cost = round(sum(
                w * min(math.hypot(x + dx - px, y + dy - py) for px, py in pts)
                for dx, dy, w, pts, _net in pads), 6)
            if best is None or cost < best[0]:
                ring.append((cost, ix * ix + iy * iy, iy, ix))
        for k in sorted(ring):                     # cheapest first
            px, py = ax + k[3] * g, ay + k[2] * g
            x, y = px + ox, py + oy
            if _overlaps((x - hw, y - hh, x + hw, y + hh), boxes):
                continue
            if halo is not None and _overlaps(
                    (px + halo[1][0], py + halo[1][1], px + halo[1][2], py + halo[1][3]),
                    (halo[0],)):
                continue
            best = k
            break
        n += 1
    return best


class _Seater:
    """Greedy seating: each part goes to the free slot nearest the pads it
    attaches to. ``boxes`` are the placement courtyards (routing channel
    included) the cascade's legalizer separates, so what is seated here the
    legalizer leaves alone."""

    def __init__(self, table: _Nets, by_ref, *, grid, clearance_mm, keep, frame):
        self.table, self.by_ref = table, by_ref
        self.grid, self.clearance = grid, clearance_mm
        self.keep, self.frame = keep, frame
        self.boxes: dict[str, tuple] = {}
        self.net_pads: dict[str, list] = {}       # net → placed pad centres
        self.segs: list[tuple] = []               # attachment lines so far
        self.hub_load: dict[tuple, int] = {}      # (net, hub pad) → caps there
        self.halo = None                          # the hub's escape rect (SR-2072)
        self.yielded: list[str] = []              # seated inside it for want of room
        self.spilled: list[str] = []              # found no slot inside ``keep``

    def add(self, ref, at, rot, segs=()):
        part = self.by_ref[ref]
        (ox, oy), (hw, hh) = _part_center_half(part, rot, self.clearance)
        cx, cy = at[0] + ox, at[1] + oy
        self.boxes[ref] = (cx - hw, cy - hh, cx + hw, cy + hh)
        for num, dx, dy in _local_pads(part, rot):
            net = self.table.pad_net.get((ref, num))
            if net is not None:
                self.net_pads.setdefault(net, []).append((at[0] + dx, at[1] + dy))
        self.segs.extend(segs)

    def linked(self, ref) -> int:
        """Signal nets of ``ref`` that already have a placed pad."""
        nets = {n for (r, _p), n in self.table.pad_net.items() if r == ref}
        return sum(1 for n in nets if n in self.net_pads and self.table.signal(n))

    def attached(self, ref) -> bool:
        return any(n in self.net_pads
                   for (r, _p), n in self.table.pad_net.items() if r == ref)

    def _targets(self, ref, pin_of):
        """Per pad number: ``(weight, [target points])``."""
        out = {}
        for (r, pad), net in self.table.pad_net.items():
            if r != ref:
                continue
            if pad in pin_of:
                out[pad] = (1.0, [pin_of[pad]])
            elif net in self.net_pads:
                out[pad] = (1.0 if self.table.signal(net) else RAIL_WEIGHT,
                            self.net_pads[net])
        return out

    @staticmethod
    def _aim(targets, fallback):
        """Where the part is pulled: the weighted mean of, per pad, the target
        nearest the current estimate (a rail pad has many candidates), started
        from the mean of all of them."""
        if not targets:
            return fallback
        sw = sum(w for w, _pts in targets.values())
        tx = sum(w * sum(p[0] for p in pts) / len(pts) for w, pts in targets.values()) / sw
        ty = sum(w * sum(p[1] for p in pts) / len(pts) for w, pts in targets.values()) / sw
        for _ in range(3):
            near = [(w, min(pts, key=lambda p: (math.hypot(p[0] - tx, p[1] - ty), p)))
                    for w, pts in targets.values()]
            tx = sum(w * p[0] for w, p in near) / sw
            ty = sum(w * p[1] for w, p in near) / sw
        return tx, ty

    def seat(self, ref, *, pin_of=None, fallback=None):
        """Place ``ref``; returns ``(at, rot)``. ``pin_of`` pins a pad to one
        target point (a decoupler's hub pin); ``fallback`` is where a part
        with nothing placed to attach to goes."""
        part = self.by_ref[ref]
        targets = self._targets(ref, pin_of or {})
        tx, ty = self._aim(targets, fallback)
        g = self.grid
        gx0, gy0 = round(tx / g), round(ty / g)
        ax, ay = gx0 * g, gy0 * g
        # a rail pad is pulled by the rail's pads nearest the aim, not by all
        targets = {num: (w, pts if len(pts) <= _RAIL_TARGETS else sorted(
            pts, key=lambda p: (math.hypot(p[0] - ax, p[1] - ay), p))[:_RAIL_TARGETS])
            for num, (w, pts) in targets.items()}
        span = max(self.frame[2] - self.frame[0], self.frame[3] - self.frame[1])
        poses = []       # per rotation: (cost, rot, at, segs, in the ring, off ``keep``)
        boxes = list(self.boxes.values())
        for rot in _ROTS:
            pads = [(dx, dy, *targets[num], self.table.pad_net[(ref, num)])
                    for num, dx, dy in _local_pads(part, rot) if num in targets]
            box = _part_center_half(part, rot, self.clearance)
            halo = (self.halo, _pad_box(part, rot)) if self.halo else None
            best = None
            for rect, ring in self._tries(halo):
                best = _slot(pads, box, (ax, ay), g, rect, span * (1.0 if rect else 2.0),
                             boxes, ring)
                if best is not None:
                    break
            if best is None:
                continue
            x, y = ax + best[3] * g, ay + best[2] * g
            segs = []
            for dx, dy, _w, pts, net in pads:
                here = (x + dx, y + dy)
                segs.append((here, min(pts, key=lambda p: (math.dist(here, p), p)), net))
            poses.append((best[0], rot, (x, y), segs, halo is not None and ring is None,
                          rect is None))
        if not poses:                              # nowhere legal at all
            at = (gx0 * g, gy0 * g)
            self.spilled.append(ref)
            self.add(ref, at, part.rotation_deg)
            return at, part.rotation_deg
        shortest = min(p[0] for p in poses)
        limit = shortest * _ROT_LEN_SLACK[0] + _ROT_LEN_SLACK[1]
        authored = part.rotation_deg % 360.0

        def rank(pose):
            cost, rot, _at, segs, _inside, _off = pose
            x = sum(1 for a, b, n in segs for c, d, m in self.segs
                    if n != m and _cross(a, b, c, d))
            x += _count_crossings(segs)
            return (x, cost, rot != authored, rot)

        _cost, rot, at, segs, inside, off = min((p for p in poses if p[0] <= limit), key=rank)
        if inside:
            self.yielded.append(ref)
        if off and self.keep:
            self.spilled.append(ref)
        self.add(ref, at, rot, segs)
        return at, rot

    def _tries(self, halo):
        """``(rect, halo)`` in the order a slot is looked for. A REQUESTED
        outline (``keep``) outranks the hub's escape ring — a part that cannot
        keep clear of the ring inside the outline is seated inside the ring,
        not off the board. With no outline to keep, the board grows instead."""
        inside = self.keep or self.frame
        if halo is None:
            return ((inside, None), (None, None))
        if self.keep:
            return ((inside, halo), (inside, None), (None, halo), (None, None))
        return ((inside, halo), (None, halo), (inside, None), (None, None))


def _is_bypass(ref, hub_ref, table: _Nets, by_ref, nets_by_ref) -> str | None:
    """The net a two-terminal part bypasses at the hub: one pad on a poured
    (ground) net, the other on a net with hub pads. ``None`` otherwise."""
    pads = geom.catalog_entry(by_ref[ref])["pads"]
    mine = nets_by_ref.get(ref, set())
    if len(pads) != 2 or len(mine) != 1:
        return None                                # both pads signal, or neither
    (net,) = mine
    return net if any(r == hub_ref for r, _p in table.members[net]) else None


def seat_satellites(hub, hub_at, hub_rot, parts, table: _Nets, by_ref, *, obstacles,
                    grid, clearance_mm, keep, frame, links, escape_mm=0.0,
                    yielded=None, spilled=None) -> dict:
    """Seat ``parts`` (interior, hub excluded) around the hub.

    ``escape_mm`` — the copper gap kept clear outside the hub's pad rows
    (:func:`escape_gap_mm`; 0 = none). Refs seated inside it for want of room
    are appended to ``yielded``; refs that found no slot inside ``keep`` at
    all, to ``spilled``.

    ``obstacles`` — ``{ref: (at, rot)}`` already placed (connectors, user
    anchors). Order: hub bypass caps (spread over the hub's pins of their rail,
    least-loaded pin first), then parts attached to something placed — largest
    courtyard first — and last whatever attaches to nothing.
    Returns ``{ref: (at, rot)}``."""
    seater = _Seater(table, by_ref, grid=grid, clearance_mm=clearance_mm,
                     keep=keep, frame=frame)
    for ref, (at, rot) in obstacles.items():
        seater.add(ref, at, rot)
    hub_xy = {num: (hub_at[0] + dx, hub_at[1] + dy)
              for num, dx, dy in _local_pads(hub, hub_rot)}
    conn_xy = {}
    for ref, (at, rot) in obstacles.items():
        for num, dx, dy in _local_pads(by_ref[ref], rot):
            conn_xy.setdefault((ref, num), (at[0] + dx, at[1] + dy))
    direct = [(conn_xy[(cr, cp)], hub_xy[hp], tag) for cr, cp, hp, tag in links
              if (cr, cp) in conn_xy and hp in hub_xy
              and table.pad_net.get((cr, cp)) == tag]
    seater.add(hub.ref, hub_at, hub_rot, direct)
    if escape_mm > 0.0:
        x0, y0, x1, y1 = _pad_box(hub, hub_rot)
        seater.halo = (hub_at[0] + x0 - escape_mm, hub_at[1] + y0 - escape_mm,
                       hub_at[0] + x1 + escape_mm, hub_at[1] + y1 + escape_mm)

    nets_by_ref: dict[str, set] = {}
    for (ref, _pad), net in table.pad_net.items():
        nets_by_ref.setdefault(ref, set()).add(net)
    index = {p.ref: i for i, p in enumerate(parts)}
    area = {}
    for p in parts:
        _off, (hw, hh) = _part_center_half(p, p.rotation_deg, clearance_mm)
        area[p.ref] = round(4 * hw * hh, 3)
    out: dict[str, tuple] = {}

    for p in parts:                                # 1. hub bypass caps
        net = _is_bypass(p.ref, hub.ref, table, by_ref, nets_by_ref)
        if net is None:
            continue
        pins = [pad for r, pad in table.members[net] if r == hub.ref and pad in hub_xy]
        pin = min(pins, key=lambda pd: (seater.hub_load.get((net, pd), 0), pins.index(pd)))
        seater.hub_load[(net, pin)] = seater.hub_load.get((net, pin), 0) + 1
        pad = next(pd for (r, pd), n in table.pad_net.items() if r == p.ref and n == net)
        out[p.ref] = seater.seat(p.ref, pin_of={pad: hub_xy[pin]})

    left = [p.ref for p in parts if p.ref not in out]
    while left:                                    # 2. by attachment, 3. the rest
        ref = min(left, key=lambda r: (not seater.linked(r), not seater.attached(r),
                                       -area[r], -seater.linked(r), index[r]))
        left.remove(ref)
        out[ref] = seater.seat(ref, fallback=hub_at)
    if yielded is not None:
        yielded.extend(seater.yielded)
    if spilled is not None:
        spilled.extend(seater.spilled)
    return out


# --- the hub's escape ring (SR-2072) ---------------------------------------------

#: ``(clearance, via diameter)`` in mm for a spec with no ``board`` block — the
#: generic 2-layer rule ``_DEFAULT_ROUTING_CHANNEL_MM`` is built on.
_DEFAULT_FANOUT = (0.15, 0.6)


def fanout_rules(circuit) -> tuple[float, float]:
    """The board's ``(clearance, via diameter)`` in mm, from its resolved
    design rules; :data:`_DEFAULT_FANOUT` for a spec with no board."""
    board = getattr(circuit, "board", None)
    if board is None:
        return _DEFAULT_FANOUT
    from silkroute.core.authoring.board_spec import resolve_design_rules
    dr = resolve_design_rules(board)
    return (dr.default_clearance_mm or _DEFAULT_FANOUT[0],
            dr.default_via_diameter_mm or _DEFAULT_FANOUT[1])


def _pin_row(part) -> tuple[int, float]:
    """``(pads, pitch)`` of the longest straight pad row of ``part``: pads
    sharing an x or a y, with the smallest gap between two neighbours in it."""
    best = (1, 0.0)
    pts = [c for _num, c, _size in geom.catalog_entry(part)["pads"]]
    for axis in (0, 1):
        rows: dict[float, list[float]] = {}
        for c in pts:
            rows.setdefault(round(c[axis], 3), []).append(c[1 - axis])
        for along in rows.values():
            if len(along) > best[0]:
                along.sort()
                best = (len(along), min(b - a for a, b in pairwise(along)))
    return best


def escape_gap_mm(hub, clearance: float, via: float) -> float:
    """The copper gap to keep clear outside the hub's pad rows: the depth a
    pin row needs to fan out to one via per pin.

    ``n`` pins at pad pitch ``p`` are ``n * p`` wide; one via each, side by
    side, is ``n * (via + clearance)`` wide. Spreading from the one to the
    other at 45 degrees takes half the difference in depth, and the via line
    itself needs ``via`` plus a clearance on each side::

        max(0, n * (via + clearance - p)) / 2 + via + 2 * clearance

    A hub whose pins are already a via pitch apart needs only the via line.

    **Measured, and chosen by the measurement** (rp2040_min — QFN-56, 14 pins
    a side at 0.4 mm, via 0.6, clearance 0.15 → 3.35 mm; own outline,
    ``pin_order="always"``, Freerouting + cooperative finish, ONE route per
    gap; the shelf pack routes 2 open)::

        gap asked    0     2.0   2.5   3.0   3.35  3.5   4.0   4.5
        open nets    6     7     5     0     2     1     2     1

    Every gap from 3.0 mm up ties or beats the shelf pack; none below does.
    The rule first written here — two staggered via rows and a track, 2.0 mm
    — is the ``7`` column. This one was written after that table and sits in
    its good half; it is not a prediction the table confirmed."""
    n, pitch = _pin_row(hub)
    return max(0.0, n * (via + clearance - pitch)) / 2.0 + via + 2.0 * clearance


# --- the cascade's entry point -----------------------------------------------

def pin_order_wanted(cfg, expl) -> bool:
    """Does ``cfg.pin_order`` ask for the lever on this board? ``expl`` is the
    requested outline rect or ``None``."""
    if cfg.pin_order not in PIN_ORDER_MODES:
        msg = f"unknown pin_order {cfg.pin_order!r}; expected one of {PIN_ORDER_MODES}"
        raise ValueError(msg)
    return cfg.pin_order == "always" or (cfg.pin_order == "requested" and expl is not None)


def arrange_around_hub(plan, *, parts, nets, connectors, interior, positions, rotations,
                       tables, cfg, clearance_mm, expl, interior_dims,
                       fanout=None) -> dict | None:
    """The whole lever, called by the cascade's seed once the connectors are on
    their edges and every interior part has its packed position.

    Mutates ``plan`` (edges / rotations / positions / boxes / region), the
    cascade's per-ref ``tables`` (``rotations, box_half, offsets, half``) and
    ``positions``. ``fanout`` — the board's ``(clearance, via diameter)`` in
    mm, from which the hub's escape ring is sized (:func:`escape_gap_mm`).
    Returns the report, or ``None`` when the board has no hub — in which case
    nothing was touched."""
    if len(connectors) < 2:
        return None
    by_ref = {p.ref: p for p in parts}
    table = _Nets.of(nets)
    hub, links = find_hub(interior, connectors, table, by_ref)
    if hub is None:
        return None
    _rot, box_half, offsets, half = tables
    interior_boxes = [box_half[p.ref] for p in interior]
    win = choose_arrangement(
        plan, hub, links, connectors, by_ref, cfg=cfg, clearance_mm=clearance_mm,
        interior_dims=interior_dims, interior_boxes=interior_boxes, expl=expl)

    refs = [c.ref for c in connectors]
    plan.edges, plan.policy = dict(win["assign"]), win["policy"]
    plan.rotations = {r: win["cands"][r][plan.edges[r]].rot for r in refs}
    plan.positions, plan.region = dict(win["positions"]), win["region"]
    plan.boxes = {r: (win["cands"][r][plan.edges[r]].off,
                      win["cands"][r][plan.edges[r]].half) for r in refs}
    ce.apply_edge_plan(plan, connectors, *tables)
    positions.update(plan.positions)

    channel = clearance_mm - geom.COURTYARD_CLEARANCE_MM
    keep = None
    if expl is not None:
        inset = cfg.edge_anchor_inset_mm - channel
        keep = (expl[0] + inset, expl[1] + inset, expl[2] - inset, expl[3] - inset)
    satellites = [p for p in interior if p.ref != hub.ref]
    moving = {p.ref for p in interior}
    obstacles = {r: (positions[r], rotations.get(r, by_ref[r].rotation_deg))
                 for r in positions if r in by_ref and r not in moving}
    xs0, ys0, xs1, ys1 = plan.region
    for r in refs:                                 # the connector ring
        (ox, oy), (hw, hh) = plan.boxes[r]
        cx, cy = positions[r][0] + ox, positions[r][1] + oy
        xs0, ys0 = min(xs0, cx - hw), min(ys0, cy - hh)
        xs1, ys1 = max(xs1, cx + hw), max(ys1, cy + hh)
    # SR-2072: the ring is derived only where the outline is the board's own.
    # Against a requested outline it is off unless asked for — measured there
    # it bought nothing (see ``BoardPlacerConfig.pin_order_escape_mm``).
    if cfg.pin_order_escape_mm is not None:
        escape = max(0.0, cfg.pin_order_escape_mm)
    else:
        escape = escape_gap_mm(hub, *(fanout or _DEFAULT_FANOUT)) if expl is None else 0.0
    wanted = escape
    # A ring that costs a part its place inside a requested outline is given
    # up whole: the seating without it is the SR-1917 one, part for part.
    for escape in dict.fromkeys((wanted, 0.0)):
        yielded: list[str] = []
        spilled: list[str] = []
        seated = seat_satellites(
            hub, win["hub_at"], win["hub_rot"], satellites, table, by_ref,
            obstacles=obstacles, grid=cfg.grid_mm, clearance_mm=clearance_mm,
            keep=keep, frame=(xs0, ys0, xs1, ys1), links=links, escape_mm=escape,
            yielded=yielded, spilled=spilled)
        if not spilled:
            break
    seated[hub.ref] = (win["hub_at"], win["hub_rot"])
    for ref, (at, rot) in seated.items():
        positions[ref] = at
        if rot != rotations.get(ref):
            rotations[ref] = rot
            half[ref] = geom._envelope_half_extents(by_ref[ref], rot, clearance_mm)
        off, true_half = _part_center_half(by_ref[ref], rot, clearance_mm)
        offsets.pop(ref, None)
        box_half[ref] = half[ref]
        if off != (0.0, 0.0):
            box_half[ref], offsets[ref] = true_half, off
    before = win["before"]
    return {
        "hub": hub.ref, "hub_rotation_deg": win["hub_rot"],
        "skeleton_lines": len(links),
        "skeleton_crossings": {"before": before["crossings"], "after": win["crossings"],
                               "best_on_same_edges": win["same_edges"]},
        "skeleton_length_mm": {"before": before["length_mm"], "after": win["length_mm"]},
        "edges_changed": win["tier"] == 1,
        "flipped": win["flipped"], "strip_order": win["order"],
        "arrangements_tried": win["tried"],
        "seated": sorted(seated),
        "escape_mm": round(escape, 3), "escape_wanted_mm": round(wanted, 3),
        "escape_yielded": sorted(yielded),
    }
