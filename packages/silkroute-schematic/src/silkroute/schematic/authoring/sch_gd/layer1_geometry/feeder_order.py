"""Feeder order — two-terminal parts that feed pins of one host stand in pin order (SR-2793).

The force-directed solve places a row of series resistors next to the connector
(or IC) they feed, but nothing in it knows WHICH pin each one feeds: the springs
pull every resistor toward the host's centre alike. On solar_charger_full the four
22 R resistors into J8 pins 5..8 came out in the order 6, 5, 8, 7, so the rightmost
resistor fed a row below two rows that start further left, and its drop had to
cross both (two ``inter_net_wire_crossing`` LETHALs). No router can uncross that;
the order of the parts is the cause.

This pass runs right after the solve writes its positions. It finds each group of
interchangeable feeders of one host and, when the solver's order makes their
connections cross, hands the SAME slots out again in the order that crosses least.
Only the assignment of refs to slots changes: the set of occupied positions is the
solver's own, so spacing, non-overlap and block extents are untouched.

A feeder is a SERIES part: exactly two pins, one of them on a net of exactly two
nodes whose other node is a pin of a host with three or more connected pins, the
other on a signal net. A part whose other pin is on a supply rail (a bypass or
compensation cap to ground, a pull-up) is not one: it hangs off its pin rather
than standing in a row between the host and somewhere else, and re-seating those
moved three corpus sheets for no gain (measured, see the PR). Feeders of
one host form a group when they are interchangeable (same symbol, rotation, mirror
and keepout half-extents) and their host pins leave the host on the same side.

The order is judged on the connection each feeder would be drawn with: out of the
feeder's pin along that pin's axis, then into the host pin along the host pin's
axis (one corner). Where the two axes do not meet in front of both pins the straight
pin-to-pin segment stands in. Two connections that touch cannot both be wired, so
the router would cross them or fall back to a label. A group is re-ordered only when
that strictly lowers its host-side conflict count, so a row the solver already
ordered is left exactly as it is.

Only connections the sheet would WIRE are worth ordering. The wire-vs-label
classifier labels a net that leaves its subsystem or spans more than
``max_wire_span_mm``; a group with such a member, in any slot, is left alone.
"""
from __future__ import annotations

from dataclasses import replace
from itertools import permutations

from silkroute.core.authoring.pcb.spec_model import layout_group_of
from silkroute.core.authoring.sch.net_roles import is_ground_net, is_power_net

from ...sch.geometry import pin_outward_unit, pin_world_position
from .._util import _emitted_pads, _lib_id
from .wire_label import WireLabelThresholds

#: Master switch. Off, the pass returns before reading anything.
FEEDER_PIN_ORDER = True

#: Hosts are parts with at least this many connected pins.
_HOST_MIN_PINS = 3
#: A group larger than this is left alone (n! assignments are scored).
_MAX_GROUP = 7
_EPS = 1e-6


def _touch(a, b, c, d) -> bool:
    """True when segment a-b and segment c-d share any point."""
    def side(p, q, r):
        v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return 0 if abs(v) < _EPS else (1 if v > 0 else -1)

    def within(p, q, r):
        return (min(p[0], q[0]) - _EPS <= r[0] <= max(p[0], q[0]) + _EPS
                and min(p[1], q[1]) - _EPS <= r[1] <= max(p[1], q[1]) + _EPS)
    s1, s2, s3, s4 = side(a, b, c), side(a, b, d), side(c, d, a), side(c, d, b)
    if s1 != s2 and s3 != s4:
        return True
    return ((s1 == 0 and within(a, b, c)) or (s2 == 0 and within(a, b, d))
            or (s3 == 0 and within(c, d, a)) or (s4 == 0 and within(c, d, b)))


def _path(pin, out, host_xy, host_out) -> list:
    """The connection as it would be drawn: pin -> corner -> host pin, or the
    straight segment when the two pin axes do not meet in front of both pins."""
    if abs(out[0] * host_out[0] + out[1] * host_out[1]) < 0.5:
        corner = (pin[0], host_xy[1]) if abs(out[1]) > 0.5 else (host_xy[0], pin[1])
        ahead = ((corner[0] - pin[0]) * out[0] + (corner[1] - pin[1]) * out[1] > _EPS
                 and (corner[0] - host_xy[0]) * host_out[0]
                 + (corner[1] - host_xy[1]) * host_out[1] > _EPS)
        if ahead:
            return [(pin, corner), (corner, host_xy)]
    return [(pin, host_xy)]


def _conflicts(paths) -> int:
    """Pairs of connections that touch."""
    return sum(1 for i in range(len(paths)) for j in range(i + 1, len(paths))
               if any(_touch(*p, *q) for p in paths[i] for q in paths[j]))


def _feeders(parts, circuit, catalog):
    """``{ref: {"near": (host, host_xy, pad), "far": (host_xy, pad) | None}}``."""
    pin_count: dict = {}
    nets_of: dict = {}
    for net in circuit.nets:
        for r, _p in net.nodes:
            pin_count[r] = pin_count.get(r, 0) + 1
            nets_of.setdefault(r, []).append(net)
    out: dict = {}
    for ref in sorted(parts):
        part = parts[ref]
        if pin_count.get(ref) != 2:
            continue
        try:
            if len(_emitted_pads(part, catalog)) != 2:
                continue
        except Exception:
            continue
        if any(is_power_net(net.name) or is_ground_net(net.name)
               for net in nets_of.get(ref, [])):
            continue    # hangs off a supply rail: not a series part
        links = []      # (distance², host, host pad, host_xy, own pad)
        for net in nets_of.get(ref, []):
            if len(net.nodes) != 2:
                continue
            (ra, pa), (rb, pb) = net.nodes
            host, hpad, pad = (rb, pb, pa) if ra == ref else (ra, pa, pb)
            if host == ref or host not in parts or pin_count.get(host, 0) < _HOST_MIN_PINS:
                continue
            try:
                hxy = pin_world_position(parts[host], str(hpad), catalog)
                mxy = pin_world_position(part, str(pad), catalog)
            except Exception:
                continue
            d2 = (hxy[0] - mxy[0]) ** 2 + (hxy[1] - mxy[1]) ** 2
            links.append((d2, host, str(hpad), hxy, str(pad)))
        if not links or (len(links) == 2 and links[0][1] == links[1][1]):
            continue    # no host, or the part bridges two pins of one host
        links.sort(key=lambda t: (t[0], t[1], t[2]))
        near = links[0]
        far = links[1] if len(links) == 2 else None
        out[ref] = {"host": near[1], "host_pad": near[2], "host_xy": near[3],
                    "pad": near[4],
                    "far": (far[3], far[4]) if far is not None else None}
    return out


def _groups(parts, feeders, catalog, halves, locked):
    groups: dict = {}
    for ref, f in feeders.items():
        if ref in locked or f["host"] in locked:
            continue
        part = parts[ref]
        subs = {layout_group_of(part), layout_group_of(parts[f["host"]])} - {None}
        if len(subs) > 1:
            continue    # leaves its subsystem: the classifier labels it
        try:
            side = pin_outward_unit(parts[f["host"]], f["host_pad"], catalog)
        except Exception:
            continue
        half = halves.get(ref, (0.0, 0.0))
        key = (f["host"], (round(side[0]), round(side[1])), _lib_id(part),
               round(float(part.rotation_deg or 0.0), 3),
               getattr(part, "mirror", None),
               (round(half[0], 3), round(half[1], 3)))
        f["host_out"] = key[1]
        groups.setdefault(key, []).append(ref)
    return [sorted(g) for _k, g in sorted(groups.items(), key=lambda kv: repr(kv[0]))
            if 2 <= len(g) <= _MAX_GROUP]


def _best_order(refs, parts, feeders, catalog):
    """``(perm, before, after)`` — ref ``refs[i]`` takes the slot of ``refs[perm[i]]``
    — for the assignment with the fewest host-side conflicts, or ``None`` when the
    current one is as good or the group would not be wired."""
    slots = [tuple(parts[r].at_mm) for r in refs]
    offs = []           # per ref: (near pad offset, near pad outward, far pad offset | None)
    for r in refs:
        f = feeders[r]
        x, y = parts[r].at_mm
        nx, ny = pin_world_position(parts[r], f["pad"], catalog)
        out = pin_outward_unit(parts[r], f["pad"], catalog)
        fo = None
        if f["far"] is not None:
            fx, fy = pin_world_position(parts[r], f["far"][1], catalog)
            fo = (fx - x, fy - y)
        offs.append(((nx - x, ny - y), (round(out[0]), round(out[1])), fo))
    reach = WireLabelThresholds().max_wire_span_mm
    for i, r in enumerate(refs):
        hx, hy = feeders[r]["host_xy"]
        (ox, oy) = offs[i][0]
        if any(abs(sx + ox - hx) + abs(sy + oy - hy) > reach for sx, sy in slots):
            return None

    def cost(perm):
        near, far, length = [], [], 0.0
        for i, r in enumerate(refs):
            sx, sy = slots[perm[i]]
            (ox, oy), out, fo = offs[i]
            p, h = (sx + ox, sy + oy), feeders[r]["host_xy"]
            near.append(_path(p, out, h, feeders[r]["host_out"]))
            length += abs(p[0] - h[0]) + abs(p[1] - h[1])
            if fo is not None:
                far.append([((sx + fo[0], sy + fo[1]), feeders[r]["far"][0])])
        return (_conflicts(near), _conflicts(far), round(length, 4), perm)

    identity = tuple(range(len(refs)))
    here = cost(identity)
    if here[0] == 0:
        return None
    best = min(cost(p) for p in permutations(identity))
    if best[0] >= here[0]:
        return None
    return best[3], here[0], best[0]


def order_feeders_by_pin(parts, circuit, catalog, halves, *, locked=frozenset(),
                         diag=None) -> dict:
    """Re-assign the solver's slots among each group of interchangeable feeders so
    their connections to the host cross least. Mutates ``parts`` in place and
    returns ``{ref: (old_xy, new_xy)}`` for every part that moved."""
    if not FEEDER_PIN_ORDER:
        return {}
    feeders = _feeders(parts, circuit, catalog)
    moved: dict = {}
    for refs in _groups(parts, feeders, catalog, halves, locked):
        found = _best_order(refs, parts, feeders, catalog)
        if found is None:
            continue
        perm, before, after = found
        slots = [tuple(parts[r].at_mm) for r in refs]
        for i, r in enumerate(refs):
            if perm[i] != i:
                moved[r] = (slots[i], slots[perm[i]])
                parts[r] = replace(parts[r], at_mm=slots[perm[i]])
        if diag is not None:
            diag.record(
                component="placement", subject=feeders[refs[0]]["host"],
                decision="reordered", rule="feeder_pin_order",
                rationale=(f"feeders {refs} took each other's slots so they "
                           f"stand in the order of the pins they feed; host-side "
                           f"conflicts {before} -> {after}"))
    return moved
