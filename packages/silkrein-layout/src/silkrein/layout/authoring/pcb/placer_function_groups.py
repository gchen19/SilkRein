"""Opt-in cascade passes: cluster by FUNCTION, and re-seat a far decoupler (#162).

The cascade clusters the interior by ``subsystem``, then ``role``
(:func:`.placer_cluster._group_clusters`). A spec that tags roles and not
subsystems therefore packs all its resistors in one block and all its
decouplers in another: on the 17-part ``sensor_node`` spec the LED's series
resistor lands 17 mm from the LED and the I2C pull-ups 15 mm from the sensor.
A spec with no tags at all is one ``misc`` block.

Two opt-in keys of ``placement_prefs``, both off by default, so a spec that
names neither is placed exactly as before:

``group_by: "function"``
    The interior is clustered by what a part belongs to:

    1. the part's ``subsystem``, else its ``sheet``, when the spec gives one;
    2. else connectivity. A part with five or more connected pads is a *hub*
       and names its own group. A *minor hub* (three or four: a transistor, a
       TVS array, a small regulator) joins the group its non-rail nets reach,
       and names its own only when they reach none: one group per SOT-23
       measured as a board twice the size. A part with one or two (a
       *follower*) goes with the group its non-rail nets reach, by vote
       (followers chained through a non-rail net vote together); a cap with
       only rail nets goes with the part its ``decouples`` names (declared or
       inferred);
    3. what is left is a chain with no hub (its own ``fn_<ref>`` group) or a
       rail-only part with no target (``misc``).

    The groups are then ordered along the board by the derived power flow
    (:mod:`.power_flow`, input rail first) when the circuit has one, else by
    the cascade's own signal-flow order. Inside its group a follower is seated
    beside the hub pin its non-rail net reaches (``function_groups.serves``),
    as a decoupler is beside its power pin; the legalizer then separates them.

``reseat_decouplers: true``
    After every other pass, a ``decouples`` cap whose pad is past
    ``decoupler_far_mm`` from its pin is moved to the nearest pose inside the
    bound that is legal: its courtyard inside the outline and clear of every
    other courtyard on its side, its pads clear of every other net's pads,
    off the mounting holes and out of everything else the last guard keeps parts out
    of (#1251, :mod:`.keepout_field`), outside the escape ring the pin-order seating
    kept round its hub (SR-2072, #221) and out of the lane in front of every other
    pin that has somewhere to go (:func:`escape_lanes`: 1.5 mm outward from a
    perimeter pad of a part with three or more pads; the pin the cap decouples is
    reached through the cap and is not asked). A cap with no such pose stays where it
    is, or goes to the nearest one past the bound where only a hole or an area is in
    the way, and the report names what is. Nothing else is moved to make room.

    The lanes are why a cap can stay far with free board beside its pin. The
    nearest legal pose used to be taken whatever it stood in front of: on
    ``daq_node`` a cap lay along a 0.4 mm QFN's pad row, 0.4 mm in front of
    seven pins, and the routed board had more pads with no track out (10 -> 14
    on current main; 10 -> 4 with the lanes).

    A cap of a radio module whose T-shaped courtyard leaves room beside its pads
    (:mod:`.stepped_shape`) is re-seated also when the spec does not ask: the
    rest of the cascade keeps it off the module's whole box, up to 20 mm away.

Neither is a default. Measured on ``sensor_node`` and the four layout-ruler
guard boards (issue #162): every board stayed legal, followers and decouplers
landed nearer and HPWL fell, and a spec with no ``sheet`` / ``subsystem`` got a
LARGER board (one rectangle per inferred group, ``inter_cluster_gap_mm`` apart).
The cascade arm only: ``placement="global"`` has no clusters to regroup, and
its poses are a relaxation's, which the re-seat leaves alone (#221).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

from silkrein.analysis.analysis.rail_names import classify_net

from . import footprint_geom as geom
from . import stepped_shape
from .decap_distance import decoupler_distance_rows
from .keepout_field import AREA, HOLE, depth_in, side_of
from .placer_cluster import _cluster_of, _cluster_order, _snap_decouplers
from .power_flow import classify_rail_role, power_flow

#: The values ``placement_prefs.group_by`` takes; ``"role"`` is the default.
GROUP_BY = ("role", "function")

#: A part with at least this many connected pads is a hub: followers are
#: seated at its pins.
HUB_MIN_PADS = 3
#: A hub with at least this many names its own group; a smaller one joins the
#: group its non-rail nets reach, when they reach one.
MAJOR_HUB_MIN_PADS = 5
#: The lattice a re-seated cap's pad is tried on, around its pin.
_RESEAT_STEP_MM = 0.25
#: A re-seated cap must land this far inside the bound (the report rounds).
_RESEAT_MARGIN_MM = 0.05
#: Pads of different nets are kept at least this far apart by a re-seat.
_PAD_CLEARANCE_MM = 0.2
#: How deep the lane in front of a pad is that a re-seated cap keeps another
#: net's copper out of (:func:`escape_lanes`). It is the gap the decoupler snap
#: itself leaves between a cap and its pin (``decoupler_proximity_mm``): room
#: for a track to leave the pad and drop a via.
_ESCAPE_DEPTH_MM = 1.5
#: A pad this much longer than wide leaves along its long axis only.
_PAD_LONG_RATIO = 1.25
#: A pad whose edge is within this of the part's pad box is on its perimeter.
_PERIMETER_TOL_MM = 0.25


def _prefs(circuit):
    return getattr(circuit, "placement_prefs", None)


def group_by_function(circuit) -> bool:
    return getattr(_prefs(circuit), "group_by", None) == "function"


def reseat_wanted(circuit) -> bool:
    return bool(getattr(_prefs(circuit), "reseat_decouplers", False))


def is_rail(name: str) -> bool:
    """A supply or return net: it says nothing about which part serves which."""
    return (classify_net(name or "") in ("power", "ground")
            or classify_rail_role(name or "") != "other")


@dataclass
class FunctionGrouping:
    """What :func:`function_grouping` decided."""
    clusters: dict[str, list[str]]
    order: list[str]
    report: dict = field(default_factory=dict)
    #: ``{follower ref: "HUB.pin"}`` — the pin each follower is seated at.
    serves: dict[str, str] = field(default_factory=dict)


def _vote(refs, signal_nets, group_of) -> str | None:
    """The group most of ``refs``' non-rail nets reach; ties go to the group
    that was formed first. ``None`` when they reach none. (No set is iterated:
    the answer must not move with the hash seed.)"""
    votes: dict[str, int] = {}
    for members in signal_nets:
        if not members & refs:
            continue
        for g in dict.fromkeys(group_of[r] for r in sorted(members) if r in group_of):
            votes[g] = votes.get(g, 0) + 1
    if not votes:
        return None
    formed = {g: i for i, g in enumerate(dict.fromkeys(group_of.values()))}
    return min(votes, key=lambda g: (-votes[g], formed[g]))


def _components(followers, signal_nets) -> list[list[str]]:
    """Followers joined through a non-rail net, each list in spec order."""
    parent = {r: r for r in followers}

    def find(r):
        while parent[r] != r:
            parent[r] = parent[parent[r]]
            r = parent[r]
        return r

    for members in signal_nets:
        inside = [r for r in followers if r in members]
        for r in inside[1:]:
            parent[find(r)] = find(inside[0])
    comps: dict[str, list[str]] = {}
    for r in followers:
        comps.setdefault(find(r), []).append(r)
    return list(comps.values())


def assign_groups(interior, nets) -> tuple[dict[str, str], dict[str, str]]:
    """``({ref: group}, {ref: how})`` for the interior parts, in spec order.

    ``how`` is ``declared`` (``subsystem`` / ``sheet``), ``hub``, ``minor_hub``
    (joined a larger group), ``net`` (voted by its non-rail nets),
    ``decouples``, ``chain`` or ``unattached``.
    """
    refs = [p.ref for p in interior]
    inside = set(refs)
    pads: dict[str, int] = {}
    signal_nets: list[set[str]] = []
    for net in nets or ():
        members = {r for r, _pad in net.nodes}
        for r, _pad in net.nodes:
            pads[r] = pads.get(r, 0) + 1
        if not is_rail(getattr(net, "name", "")):
            signal_nets.append(members)

    group_of: dict[str, str] = {}
    how: dict[str, str] = {}
    for p in interior:
        sheet = None if getattr(p, "sheet_generated", False) else getattr(p, "sheet", None)
        label = getattr(p, "subsystem", None) or sheet
        if label:
            group_of[p.ref], how[p.ref] = str(label), "declared"
        elif pads.get(p.ref, 0) >= MAJOR_HUB_MIN_PADS:
            group_of[p.ref], how[p.ref] = p.ref, "hub"
    minor = [r for r in refs if r not in group_of and pads.get(r, 0) >= HUB_MIN_PADS]
    joined = {r: _vote({r}, signal_nets, group_of) for r in minor}
    for r in minor:
        group_of[r], how[r] = (joined[r], "minor_hub") if joined[r] else (r, "hub")

    followers = [r for r in refs if r not in group_of]
    left: list[list[str]] = []
    for comp in _components(followers, signal_nets):
        g = _vote(set(comp), signal_nets, group_of)
        if g is None:
            left.append(comp)
            continue
        for r in comp:
            group_of[r], how[r] = g, "net"
    by_ref = {p.ref: p for p in interior}
    for comp in left:
        targets = [str(by_ref[r].decouples).partition(".")[0] for r in comp
                   if getattr(by_ref[r], "decouples", None)]
        target = next((t for t in targets if t in group_of and t in inside), None)
        if target is not None:
            g, why = group_of[target], "decouples"
        elif len(comp) > 1:
            g, why = f"fn_{comp[0]}", "chain"
        else:
            g, why = "misc", "unattached"
        for r in comp:
            group_of[r], how[r] = g, why
    return group_of, how


def served_pins(interior, nets, group_of) -> dict[str, str]:
    """``{follower: "HUB.pin"}``: for each part with one or two connected pads
    and no ``decouples`` of its own, the pin of a hub IN ITS GROUP that its
    first non-rail net reaches. One follower per pin, the first in the net's
    node order: a second one snapped to the same pad only gets pushed off it
    (the reset switch beside the reset pull-up landed farther than the pack
    had put it). A follower whose nets reach no such pin (the resistor of an
    LED chain, a part serving only a connector) is left out too."""
    pads: dict[str, int] = {}
    for net in nets or ():
        for r, _pad in net.nodes:
            pads[r] = pads.get(r, 0) + 1
    by_ref = {p.ref: p for p in interior}
    out: dict[str, str] = {}
    taken: set[str] = set()
    for net in nets or ():
        if is_rail(getattr(net, "name", "")):
            continue
        hubs = [(r, pad) for r, pad in net.nodes
                if r in by_ref and pads.get(r, 0) >= HUB_MIN_PADS]
        for r, _pad in net.nodes:
            if (r in out or r not in by_ref or pads.get(r, 0) >= HUB_MIN_PADS
                    or getattr(by_ref[r], "decouples", None)):
                continue
            hit = next((f"{h}.{pad}" for h, pad in hubs
                        if group_of[h] == group_of[r] and f"{h}.{pad}" not in taken), None)
            if hit is not None:
                out[r] = hit
                taken.add(hit)
    return out


def snap_followers(grouping: FunctionGrouping, by_ref, positions, rotations, half,
                   cfg, **kw) -> list[str]:
    """Seat each follower beside the hub pin it serves, with the decoupler
    snap's own arithmetic (the legalizer then separates what collides)."""
    as_caps = [replace(by_ref[r], decouples=pin)
               for r, pin in grouping.serves.items() if r in by_ref]
    return _snap_decouplers(as_caps, by_ref, positions, rotations, half, cfg, **kw)


def function_grouping(circuit, interior) -> FunctionGrouping | None:
    """The interior clustered by function and ordered along the power flow, or
    ``None`` when the spec did not ask (``placement_prefs.group_by``)."""
    if not group_by_function(circuit):
        return None
    group_of, how = assign_groups(interior, circuit.nets)
    clusters: dict[str, list[str]] = {}
    for p in interior:
        clusters.setdefault(group_of[p.ref], []).append(p.ref)
    order = _cluster_order(clusters, circuit.nets, _cluster_of(clusters))
    flow = power_flow(circuit)
    ordered_by = "signal_flow"
    if flow.ok:
        rank = {name: sum(flow.rank.get(r, 0.5) for r in refs) / len(refs)
                for name, refs in clusters.items()}
        if len(set(rank.values())) > 1:
            order = sorted(order, key=lambda n: (round(rank[n], 6), order.index(n)))
            ordered_by = "power_flow"
    counts: dict[str, int] = {}
    for why in how.values():
        counts[why] = counts.get(why, 0) + 1
    serves = served_pins(interior, circuit.nets, group_of)
    return FunctionGrouping(clusters, order, {
        "group_by": "function", "groups": len(clusters), "ordered_by": ordered_by,
        "how": dict(sorted(counts.items())),
        "unattached": sorted(r for r, why in how.items() if why == "unattached"),
        "serves": dict(sorted(serves.items())),
    }, serves)


# --- re-seating a far decoupler ----------------------------------------------

def _rect(part, pos, rot):
    return geom.courtyard_rect_world(part, at=pos, rot_deg=rot)


def _hits(a, b, eps: float = 1e-6) -> bool:
    return (min(a[2], b[2]) - max(a[0], b[0]) > eps
            and min(a[3], b[3]) - max(a[1], b[1]) > eps)


def _pad_rects(part, pos, rot) -> dict[str, tuple]:
    out = {}
    for num, xy in geom.pad_world_positions(part, at=pos, rot_deg=rot).items():
        r = geom.pad_rect_world(part, num, xy, rot)
        if r is not None:
            out[str(num)] = r
    return out


def _lattice(radius: float, step: float) -> list[tuple[float, float]]:
    n = int(radius / step)
    pts = [(math.hypot(i, j) * step, i * step, j * step)
           for i in range(-n, n + 1) for j in range(-n, n + 1)]
    return [(dx, dy) for d, dx, dy in sorted(pts) if d <= radius + 1e-9]


def escape_lanes(rects: dict[str, tuple],
                 depth: float = _ESCAPE_DEPTH_MM) -> dict[str, list[tuple]]:
    """``{pad: [box, ...]}``: the strips a part's perimeter pads escape through.

    ``rects`` is the part's ``{pad: (x0, y0, x1, y1)}`` in world coordinates. A
    pad whose edge reaches the box of all the pads is on the perimeter, and its
    lane is the pad swept ``depth`` outward from that edge. A long pad (a gull
    wing, a QFN land) leaves along its long axis only; a square or round one on
    a corner has a lane on each of its two sides. A pad inside the box (an
    exposed pad, the inner balls of an array) has none, and neither has any pad
    of a part with fewer than :data:`HUB_MIN_PADS` pads: a two-pad part is
    reached from either end.
    """
    if len(rects) < HUB_MIN_PADS:
        return {}
    x0, y0 = min(r[0] for r in rects.values()), min(r[1] for r in rects.values())
    x1, y1 = max(r[2] for r in rects.values()), max(r[3] for r in rects.values())
    tol = _PERIMETER_TOL_MM
    out: dict[str, list[tuple]] = {}
    for pad, r in rects.items():
        w, h = r[2] - r[0], r[3] - r[1]
        sides = {"W": r[0] - x0 <= tol, "E": x1 - r[2] <= tol,
                 "N": r[1] - y0 <= tol, "S": y1 - r[3] <= tol}
        on = [s for s, hit in sides.items() if hit]
        along = "WE" if w > h * _PAD_LONG_RATIO else "NS" if h > w * _PAD_LONG_RATIO else "WENS"
        on = [s for s in on if s in along] or on
        boxes = {"W": (r[0] - depth, r[1], r[0], r[3]), "E": (r[2], r[1], r[2] + depth, r[3]),
                 "N": (r[0], r[1] - depth, r[2], r[1]), "S": (r[0], r[3], r[2], r[3] + depth)}
        if on:
            out[pad] = [boxes[s] for s in on]
    return out


def _barrier(ob) -> str:
    """An obstacle of the keep-out field, as a reason names it."""
    if ob.kind == HOLE:
        return f"mounting hole {ob.name}"
    if ob.kind == AREA:
        return f"{ob.owner or 'the board'}'s keep-out {ob.name}".rstrip()
    return "outline"


class _Reseater:
    """The settled board, as the legality test of one re-seat reads it."""

    def __init__(self, parts, positions, rotations, nets, outline, inset, back, regions,
                 rings=None):
        self.positions, self.rotations, self.regions = positions, rotations, regions or {}
        self.rings = rings or {}
        self.outline, self.inset, self.back = outline, inset, frozenset(back or ())
        self.by_ref = {p.ref: p for p in parts if p.ref in positions}
        self.net_of = {(str(r), str(n)): net.name for net in nets for r, n in net.nodes}
        #: nets with a second pad to reach: only their pads need a way out
        self.routed = frozenset(net.name for net in nets if len(net.nodes) > 1)
        self._lanes: dict[str, list[tuple]] = {}
        self._shapes: dict[str, tuple] = {}
        self._obstacles: list = []

    def side(self, ref) -> str:
        if ref in self.back:
            return "B"
        return "B" if str(getattr(self.by_ref[ref], "layer", "F.Cu")).startswith("B") else "F"

    def lanes(self, ref) -> list[tuple]:
        """``[(pad, net, box)]``: the escape lanes of ``ref``'s pads that carry a
        net with somewhere to go (:func:`escape_lanes`), where ``ref`` sits now."""
        got = self._lanes.get(ref)
        if got is None:
            part = self.by_ref[ref]
            rects = _pad_rects(part, self.positions[ref],
                               self.rotations.get(ref, part.rotation_deg))
            got = self._lanes[ref] = [
                (pad, self.net_of[(ref, pad)], box)
                for pad, boxes in escape_lanes(rects).items()
                if self.net_of.get((ref, pad)) in self.routed for box in boxes]
        return got

    def shape(self, ref) -> tuple:
        """``(courtyard boxes, {pad: rect}, reach)`` of ``ref`` where it sits now.
        ``reach`` is the box outside which a cap pad or courtyard cannot touch
        it: its courtyard, pads and lanes, grown by the pad clearance. One pose
        is tested against every part, and a blocked cap tries hundreds."""
        got = self._shapes.get(ref)
        if got is None:
            part = self.by_ref[ref]
            pos, rot = self.positions[ref], self.rotations.get(ref, part.rotation_deg)
            rects = stepped_shape.pieces_world(part, pos, rot) or [_rect(part, pos, rot)]
            pads = _pad_rects(part, pos, rot)
            boxes = [*rects, *pads.values(), *(box for _pad, _net, box in self.lanes(ref))]
            grow = _PAD_CLEARANCE_MM
            reach = (min(b[0] for b in boxes) - grow, min(b[1] for b in boxes) - grow,
                     max(b[2] for b in boxes) + grow, max(b[3] for b in boxes) + grow)
            got = self._shapes[ref] = (rects, pads, reach)
        return got

    def moved(self, ref) -> None:
        """``ref`` was re-seated: its lanes and shape are where it is now."""
        self._lanes.pop(ref, None)
        self._shapes.pop(ref, None)

    def walled(self, ref, mine: dict, nets: dict, served=None) -> bool:
        """Would the cap, its pads at ``mine`` on nets ``nets``, put another
        net's copper in an escape lane of ``ref``? The pin it decouples
        (``served``) is reached through the cap and is not asked."""
        return any((ref, pad) != served and net != nets.get(a)
                   and geom.rect_gap(ra, box) < _PAD_CLEARANCE_MM
                   for pad, net, box in self.lanes(ref) for a, ra in mine.items())

    def blockers(self, cap, pos, rot, served=None) -> list[str]:
        """What stops ``cap`` sitting at ``pos`` / ``rot``: ``outline``, a mounting hole or
        rule area (:meth:`barred`), the refs whose courtyard or foreign-net pad it would
        touch and, as ``<ref>'s pin escape``, the parts it would wall a pin of in
        (:meth:`walled`; ``served`` is the ``(ref, pad)`` it decouples). Empty = legal."""
        out: list[str] = []
        box = _rect(cap, pos, rot)
        if self.outline is not None:
            x0, y0, x1, y1 = self.outline
            i = self.inset
            if box[0] < x0 + i or box[1] < y0 + i or box[2] > x1 - i or box[3] > y1 - i:
                out.append("outline")
        keep = self.regions.get(cap.ref)
        if keep is not None and (box[0] < keep[0] - 1e-6 or box[1] < keep[1] - 1e-6
                                 or box[2] > keep[2] + 1e-6 or box[3] > keep[3] + 1e-6):
            out.append("its keep-in region")
        out.extend(self.barred(cap, box))
        mine = _pad_rects(cap, pos, rot)
        out.extend(f"{hub}'s escape ring" for hub, band in self.ring_boxes().items()
                   if any(_hits(r, band) for r in mine.values()))
        nets = {a: self.net_of.get((cap.ref, a)) for a in mine}
        spans = [box, *mine.values()]
        x0, y0 = min(b[0] for b in spans), min(b[1] for b in spans)
        x1, y1 = max(b[2] for b in spans), max(b[3] for b in spans)
        side = self.side(cap.ref)
        for ref in self.by_ref:
            if ref == cap.ref or self.side(ref) != side:
                continue
            rects, theirs, reach = self.shape(ref)
            if x1 < reach[0] or x0 > reach[2] or y1 < reach[1] or y0 > reach[3]:
                continue                                  # out of reach: nothing to test
            if self.walled(ref, mine, nets, served):
                out.append(f"{ref}'s pin escape")
            if any(_hits(box, r) for r in rects):
                out.append(ref)
                continue
            if any(self.net_of.get((cap.ref, a)) != self.net_of.get((ref, b))
                   and geom.rect_gap(ra, rb) < _PAD_CLEARANCE_MM
                   for a, ra in mine.items() for b, rb in theirs.items()):
                out.append(ref)
        return out

    def barred(self, cap, box) -> list[str]:
        """The holes, rule areas and outline sides ``box``, the cap's courtyard, is in."""
        side = side_of(cap)
        return [_barrier(ob) for ob in self._obstacles
                if ob.owner != cap.ref and side in ob.sides and depth_in(box, ob) > 0.0]

    def ring_boxes(self) -> dict[str, tuple]:
        """``{hub: box}``: the hub's pad rows grown by its escape gap (SR-2072).
        The pin-order seating kept other parts' copper out of it so the hub's
        pins can fan out; a re-seat may not put a cap's pad back in."""
        boxes = getattr(self, "_ring_boxes", None)
        if boxes is None:
            boxes = self._ring_boxes = {}
            for hub, gap in self.rings.items():
                part = self.by_ref.get(hub)
                rects = part and list(_pad_rects(
                    part, self.positions[hub],
                    self.rotations.get(hub, part.rotation_deg)).values())
                if rects and gap > 0.0:
                    boxes[hub] = (min(r[0] for r in rects) - gap, min(r[1] for r in rects) - gap,
                                  max(r[2] for r in rects) + gap, max(r[3] for r in rects) + gap)
        return boxes

    def seat(self, cap, cap_pad: str, target_xy, bound: float, grid: float, served=None):
        """``(pos, rot, distance)`` of the nearest legal pose with ``cap_pad``
        inside ``bound`` of ``target_xy``, or ``(None, blockers)``. ``served``
        is the ``(ref, pad)`` at ``target_xy``."""
        rot0 = self.rotations.get(cap.ref, cap.rotation_deg)
        local = {r: geom.pad_world_positions(cap, at=(0.0, 0.0), rot_deg=r).get(cap_pad)
                 for r in ((rot0 + k * 90.0) % 360.0 for k in range(4))}
        seen: dict[str, int] = {}
        tried: dict[tuple, list[str]] = {}      # the lattice is finer than the grid
        best = None
        for dx, dy in _lattice(bound - _RESEAT_MARGIN_MM, _RESEAT_STEP_MM):
            for rot, off in local.items():
                if off is None:
                    continue
                pos = (target_xy[0] + dx - off[0], target_xy[1] + dy - off[1])
                if grid > 0:
                    pos = (round(pos[0] / grid) * grid, round(pos[1] / grid) * grid)
                d = math.dist((pos[0] + off[0], pos[1] + off[1]), target_xy)
                if d > bound - _RESEAT_MARGIN_MM or (best is not None and d >= best[2]):
                    continue
                why = tried.get((pos, rot))
                if why is None:
                    why = tried[(pos, rot)] = self.blockers(cap, pos, rot, served)
                if not why:
                    best = (pos, rot, d)
                for w in why:
                    seen[w] = seen.get(w, 0) + 1
            if best is not None and math.hypot(dx, dy) > best[2] + grid:
                break
        if best is not None:
            return best
        return None, sorted(seen, key=lambda w: (-seen[w], w))[:4]

    def seat_clear(self, cap, cap_pad: str, target_xy, bound: float, grid: float, *,
                   keepouts, now: float, served=None):
        """``(pose, blockers)``: :meth:`seat` clear of the ``keepouts`` field; ``blockers``
        is None then. Where a hole or an area took the last seat inside ``bound``, the
        nearest pose further out that is nearer than the ``now`` mm the cap is at, with what
        was in the way; the pose is None when there is none."""
        walls = [] if keepouts is None else keepouts.obstacles(
            self.by_ref, self.positions, self.rotations)

        def nearest(walls, within):
            self._obstacles = walls
            return self.seat(cap, cap_pad, target_xy, within, grid, served)
        got = nearest(walls, bound)
        if got[0] is not None:
            return got, None
        why = got[1]
        if walls and nearest([], bound)[0] is not None:     # there was one, but for them
            got = nearest(walls, now)
        return (None if got[0] is None else got), why


def reseat_far_decouplers(parts, positions, rotations, nets, *, outline, cfg,
                          pinned=frozenset(), back=frozenset(),
                          inferred=frozenset(), regions=None, rings=None,
                          stepped_only=False, keepouts=None) -> dict:
    """Move each far ``decouples`` cap to the nearest legal pose inside
    ``cfg.decoupler_far_mm`` of its pin. Mutates ``positions`` / ``rotations``.
    ``regions`` is ``{ref: (x0, y0, x1, y1)}``, each a keep-in for that part.
    ``rings`` is ``{hub ref: gap mm}``: the copper gap the pin-order seating kept
    clear outside that hub's pad rows (SR-2072); no cap pad is seated inside it.
    ``stepped_only``: only the caps of a part with a stepped courtyard (#1152).
    ``keepouts``: the :class:`~.keepout_field.KeepoutField` a seat has to be clear of
    (#1251). Where a hole takes the last seat inside the bound the cap goes to the nearest
    one outside it.

    Returns ``{"reseated": {ref: {to, from_mm, distance_mm}}, "blocked":
    {ref: {to, distance_mm, reason}}}``; both empty when no cap is far. A cap seated past
    the bound has the ``reason`` too.
    """
    bound = cfg.decoupler_far_mm
    rows = decoupler_distance_rows(parts, positions, rotations, nets, inferred=inferred)
    far = sorted(((row["distance_mm"], ref) for ref, row in rows.items()
                  if row["distance_mm"] > bound), reverse=True)
    if stepped_only:
        by_ref = {p.ref: p for p in parts}
        far = [(d, ref) for d, ref in far
               if stepped_shape.is_stepped(by_ref[rows[ref]["to"].partition(".")[0]])]
    out: dict = {"reseated": {}, "blocked": {}}
    if not far:
        return out
    board = _Reseater(parts, positions, rotations, nets, outline,
                      cfg.edge_anchor_inset_mm, back, regions, rings)
    for dist, ref in far:
        row = rows[ref]
        if ref in pinned or ref in board.back:
            out["blocked"][ref] = {"to": row["to"], "distance_mm": dist,
                                   "reason": "the cap is held (locked, or on the back)"}
            continue
        ic_ref, _, pin = row["to"].partition(".")
        ic = board.by_ref[ic_ref]
        target = geom.pad_world_positions(
            ic, at=positions[ic_ref], rot_deg=rotations.get(ic_ref, ic.rotation_deg))[pin]
        got, in_the_way = board.seat_clear(
            board.by_ref[ref], row["cap_pad"], target, bound, cfg.grid_mm,
            keepouts=keepouts, now=dist, served=(ic_ref, pin))
        why = {} if in_the_way is None else {
            "reason": f"no legal pose within {bound:g} mm of {row['to']}: in the way: "
                      + (", ".join(in_the_way) or "nothing found")}
        if got is None:
            out["blocked"][ref] = {"to": row["to"], "distance_mm": dist, **why}
            continue
        positions[ref], rotations[ref] = got[0], got[1]
        board.moved(ref)
        out["reseated"][ref] = {"to": row["to"], "from_mm": dist,
                                "distance_mm": round(got[2], 3), **why}
    return out


def cascade_reseat(p) -> None:
    """The re-seat as a stage of ``place_board`` (``p`` is its ``_CascadePass``):
    a no-op unless the spec asked or a cap belongs to a part with a stepped courtyard
    (#1152: then for that part's caps), and on the global arm (``global_place``),
    whose poses are a relaxation's and not a pack's (#221). A locked cap is never
    moved, a cap with a keep-in region stays inside it and no cap enters the
    escape ring the pin-order seating kept round its hub (#221); the result is
    ``report["decoupler_reseat"]``."""
    if p.cfg.global_place:
        return
    wanted = reseat_wanted(p.circuit)
    order = p.pin_order or {}
    pinned = frozenset(p.locked_refs or ()) | frozenset(c.ref for c in p.connectors or ())
    done = reseat_far_decouplers(
        p.parts, p.positions, p.rotations, p.circuit.nets, outline=p.outline,
        cfg=p.cfg, pinned=pinned, back=p.backside_refs or (),
        inferred=frozenset(p.decouples_inferred or ()) | frozenset(p.decouples_resolved or ()),
        regions={ref: rect for ref, (rect, _half) in (p.regions or {}).items()},
        rings={order["hub"]: order["escape_mm"]} if order.get("escape_mm") else None,
        stepped_only=not wanted, keepouts=p.keepouts)
    if wanted or done["reseated"] or done["blocked"]:
        p.decoupler_reseat = done
