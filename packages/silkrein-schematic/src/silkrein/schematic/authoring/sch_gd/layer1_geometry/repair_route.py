"""Route choice for the stray-pin connectivity repair (SR-2101).

``routing._repair_floating_pins`` joins a net member left in its own wire
component back to the net. It used to leave the bodies of the net's own
multi-pin members out of the obstacle set, on the theory that their pins sit at
the body edge and a body box would block the approach. But ``ref_bboxes`` is
body-only — a pin tip sits a stub length OUTSIDE it, so an approach along the
pin's own axis is an edge graze, not an interior entry — and all the exclusion
bought was a licence to cut through the part: an NE555's OUT pull-up was joined
to VCC by a wire in through the side of the body and up into pin 8, and SR-2075's
+5V ran through the 2x3 header it was repairing toward. Both are
``wire_through_body``; when the wire ends on that body's own pin the production
scorer exempts it, so the lex alone does not see every case.

This module owns which route the repair ships for one stray ``m``:

1. a TIDY route (crosses / overlaps no existing wire) that also clears the
   net's own multi-pin member bodies, grown by the pin-keepout margin — first
   keeping out of every foreign pin's drawn stub, then without;
2. otherwise the pre-SR-2101 pick, unchanged, whenever it enters no member body.
   An untidy repair (crossing a same-net wire, say) is common on the corpus and
   was never the defect, so it is not traded away;
3. when the pre-SR-2101 pick WOULD cut a member body, a body-clear route that
   crosses no different-net wire;
4. otherwise ``None``: the caller connects the stray BY NAME (its existing
   label fallback — ERC-clean and netlist-exact). A wire through the part's own
   body is the defect, and a different-net crossing is a LETHAL of its own, so
   neither is shipped in exchange for the other.

Steps 3 and 4 are recorded as ``repair_member_body_fallback``.

#191: the same rule holds when the step-2 pick RAKES a foreign pin stub — runs
across the stub between the body edge and the tip (``wire_over_pin_stub``, a
LETHAL ``strict_wire_on_pin`` refuses the build on). A single op-amp's V+ pin
stands on top of its body: the MFB band-pass's C4 was joined to OUT straight
across U2's V+ stub. Such a pick is replaced by a stub-clear, body-clear route
that crosses no different-net wire, else the stray is labelled. Recorded as
``repair_pin_stub_fallback``. A pick that rakes nothing is shipped as before.
Like the SR-2124 member-body repair, only the SHIPPED build applies this rule;
every other build counts the raking picks (see :func:`choose_repair_route`).
"""
from __future__ import annotations

from itertools import pairwise

from ...sch.cross_cluster import segment_enters_bbox_interior
from .._util import _segs_cross, _segs_overlap_collinear, _snap_grid

_XY = tuple[float, float]
_BBox = tuple[float, float, float, float]


def _grow(bb: _BBox, d: float) -> _BBox:
    return (bb[0] - d, bb[1] - d, bb[2] + d, bb[3] + d)


def _segments(points: list[_XY]):
    return [(points[i], points[i + 1]) for i in range(len(points) - 1)]


def member_bodies(member_refs, ref_bboxes: dict, small_2pin) -> list[tuple[str, _BBox]]:
    """The net's own multi-pin member bodies as ``(ref, grown_bbox)``. Grown by
    the pin-keepout margin: on the bare box the cheapest detour rides the body
    OUTLINE (an edge graze is "clear"), drawing the wire on the symbol's border.
    A pin tip still lies a stub length outside the grown box. Small 2-pin parts
    are excluded — the caller already has them as obstacles."""
    from .routing import _PIN_KEEPOUT_MM
    return [(r, _grow(ref_bboxes[r], _PIN_KEEPOUT_MM)) for r in sorted(member_refs)
            if r in ref_bboxes and r not in small_2pin]


def drawn_stub_len(tip: _XY, outward, body: _BBox | None) -> float:
    """A pin's drawn stub length — tip to its owner's body edge along
    ``outward`` — so a stub keepout spans the whole stub. ``pin_stub_keepout``'s
    2.54 mm default is short for a 3.81 mm-stub symbol (``Conn_02x03``): a trunk
    on the keepout edge then still rakes the inner 1.27 mm of every stub. Falls
    back to the default when the body is unknown or the tip is not outside it."""
    from .routing import _PIN_STUB_LEN_MM
    if body is None:
        return _PIN_STUB_LEN_MM
    ox, oy = outward
    if ox > 0:
        d = tip[0] - body[2]
    elif ox < 0:
        d = body[0] - tip[0]
    elif oy > 0:
        d = tip[1] - body[3]
    else:
        d = body[1] - tip[1]
    return d if 0.0 < d <= 4 * _PIN_STUB_LEN_MM else _PIN_STUB_LEN_MM


def _foreign_stubs(pin_tips: dict, own: set, pin_outward, ref_bboxes: dict):
    """``(tip, outward, drawn stub length)`` for every pin not in ``own`` whose
    outward direction is known."""
    for key, xy in pin_tips.items():
        if key in own:
            continue
        try:
            ow = pin_outward(*key)
        except Exception:
            continue
        yield xy, ow, drawn_stub_len(xy, ow, ref_bboxes.get(key[0]))


def foreign_stub_keepouts(pin_tips: dict, own: set, pin_outward, ref_bboxes: dict) -> list[_BBox]:
    """Every foreign pin's drawn stub as a keepout. With the member bodies
    blocked, the cheapest way round a body is to hug it — through the band
    between body edge and pin tips, raking the stubs of its other pins (the
    caller's TIP boxes leave that band open)."""
    from .routing import pin_stub_keepout
    return [pin_stub_keepout(xy, ow, stub_len=n)
            for xy, ow, n in _foreign_stubs(pin_tips, own, pin_outward, ref_bboxes)]


def foreign_stub_segments(pin_tips: dict, own: set, pin_outward,
                          ref_bboxes: dict) -> list[tuple[_XY, _XY]]:
    """Every foreign pin's drawn stub as a segment, body edge → tip. A route
    that properly crosses one rakes that pin (``_segs_cross`` is strict, so
    touching the body-edge end alone does not count)."""
    return [((xy[0] - ow[0] * n, xy[1] - ow[1] * n), (xy[0], xy[1]))
            for xy, ow, n in _foreign_stubs(pin_tips, own, pin_outward, ref_bboxes)]


def member_obstacles_for(bodies, a: _XY, b: _XY) -> list[_BBox]:
    """``bodies`` as obstacles for a route ``a``→``b``, minus any body that
    holds an endpoint strictly inside it (a pin whose tip is drawn within its
    body box — no route could reach it with that body blocked). A tip on or
    outside the edge gets no exemption: the clear test already lets a segment
    graze an edge, so the pin's own outward stub approaches it."""
    def _inside(p, bb):
        return bb[0] < p[0] < bb[2] and bb[1] < p[1] < bb[3]
    return [bb for _r, bb in bodies if not (_inside(a, bb) or _inside(b, bb))]


def _enters_any(points: list[_XY], boxes: list[_BBox]) -> bool:
    return any(segment_enters_bbox_interior(p, q, bb)
               for p, q in _segments(points) for bb in boxes)


def _crosses_any(points: list[_XY], segs: list) -> bool:
    return any(_segs_cross(p, q, a, b) for p, q in _segments(points) for a, b in segs)


def best_route(m: _XY, anchor_pts, obstacles, *, foreign_segs, existing, net_name,
               diag=None):
    """The pre-SR-2101 per-stray search, unchanged: over the anchor points
    nearest-first, the first TIDY clear touch-free route, else the first
    admissible one. Returns ``(pts, tgt, tidy)`` or ``None``.

    Bend-min CLEAR candidate that does not touch a different-net segment, with
    grid-pitch channel nudges — the router's single best route would give up
    where an adjacent free track exists. keep_endpoints: the endpoints ARE the
    pin / anchor coordinates (an off-grid pin would come back ERC-floating), and
    the endpoint-adjacent vertices stay axis-aligned to them — splicing raw
    endpoints onto a snapped polyline emitted DIAGONAL segments when the pin sat
    off-grid (opamp_inverter NINV). ``obstacles`` is a list, or a callable
    ``tgt -> list`` when the set depends on the target."""
    from .routing import route_off_foreign_tracks
    best = None
    for tgt in sorted(anchor_pts, key=lambda t: abs(t[0] - m[0]) + abs(t[1] - m[1])):
        obs = obstacles(tgt) if callable(obstacles) else obstacles
        pts = route_off_foreign_tracks(
            m, tgt, obs, foreign_segs, net_name,
            snap=_snap_grid, diag=diag, subject=f"repair:{net_name}",
            keep_endpoints=True)
        if pts is None:
            continue
        tidy = not any(_segs_cross(a, b, wa, wb) or _segs_overlap_collinear(a, b, wa, wb)
                       for a, b in _segments(pts) for wa, wb in existing)
        if best is None:
            best = (pts, tgt, False)
        if tidy:
            return (pts, tgt, True)
    return best


def choose_repair_route(m: _XY, anchor_pts, obstacles, *, bodies, stub_keepouts,
                        foreign_segs, foreign_wires, existing, net_name, diag=None,
                        stub_segs=(), stub_rule=True, report=None):
    """The route the repair ships for stray ``m`` as ``(pts, tgt)``, or
    ``None`` to connect it by name — see the module docstring for the order.
    ``obstacles`` is the pre-SR-2101 set (foreign bodies, small same-net 2-pin
    bodies, foreign pin tips); ``bodies`` the grown member bodies;
    ``foreign_wires`` the existing different-net wire segments; ``stub_segs``
    the foreign pins' drawn stubs (:func:`foreign_stub_segments`).

    ``stub_rule=False`` (#191) is every build but the shipped one: the pick is
    the pre-#191 one and a pick that rakes a stub is only COUNTED, in
    ``report["stub_pending"]``, so ``selection.ship_build`` rebuilds the chosen
    combo with the rule on. No lever candidate, rescue or selector frame sees the
    rule, so the combo a design ships under is unchanged."""
    if not stub_rule:
        route = choose_repair_route(
            m, anchor_pts, obstacles, bodies=bodies, stub_keepouts=stub_keepouts,
            foreign_segs=foreign_segs, foreign_wires=foreign_wires, existing=existing,
            net_name=net_name, diag=diag)
        if route is not None and report is not None and _crosses_any(route[0], stub_segs):
            report["stub_pending"] = report.get("stub_pending", 0) + 1
        return route
    kw = {"foreign_segs": foreign_segs, "existing": existing,
          "net_name": net_name, "diag": diag}
    strict = []
    if bodies:
        tiers = ([list(obstacles) + list(stub_keepouts)] if stub_keepouts else []) + [obstacles]
        for base in tiers:
            r = best_route(m, anchor_pts,
                           lambda tgt, base=base: base + member_obstacles_for(bodies, m, tgt),
                           **kw)
            if r is not None:
                strict.append(r)
        for r in strict:
            if r[2] and not _crosses_any(r[0], stub_segs):
                return r[:2]
    old = best_route(m, anchor_pts, obstacles, **kw)
    if old is None:
        return None
    raw = [_grow(bb, -_margin()) for _r, bb in bodies]
    cuts_body = _enters_any(old[0], raw)
    if not cuts_body and not _crosses_any(old[0], stub_segs):
        return old[:2]
    pick = next((r for r in strict if not _crosses_any(r[0], foreign_wires)
                 and not _crosses_any(r[0], stub_segs)), None)
    if diag is not None:
        diag.record(
            component="connectivity", subject=net_name,
            decision="wire" if pick is not None else "label",
            rule="repair_member_body_fallback" if cuts_body else "repair_pin_stub_fallback",
            rationale=("the original repair route cuts a member body"
                       if cuts_body else "the original repair route rakes a foreign pin stub")
                      + " and no tidy body-clear route exists; "
                      + ("body-clear route crossing no other net" if pick is not None
                         else "connected by name instead"))
    return pick[:2] if pick is not None else None


def _margin() -> float:
    from .routing import _PIN_KEEPOUT_MM
    return _PIN_KEEPOUT_MM


def pick_anchor(groups: dict, named_comps: list) -> tuple:
    """``(anchor, stray_components, rescued)`` for one net of the stray-pin repair (#131).

    ``groups`` maps each wire component of the net's un-named members to those
    members' points (``None`` = members on no wire at all); ``named_comps`` are
    the components that carry the net's own name — a same-net power glyph or
    label sits on them — in first-seen order.

    The original rule: the largest wire component is the anchor, or the first
    floating member's own point (``anchor is None``, the caller makes it). It
    stands whenever it already anchors on a named component, or the net has
    none. Otherwise it would join the strays to an island the name never
    reaches — a name joins only what touches it — so the anchor becomes a named
    component and every un-named one is a stray (``rescued``). #131: the SR-319
    fixture's ``ferrite_bead_pi`` put the +3V3 glyph on FB1.1, the decap
    eviction moved C2 off the motif's leg, and U1.5 + C2.1 were wired to each
    other alone: +3V3 split in two on every KiCad.

    Returns ``(None, [], False)`` when nothing needs joining."""
    real = [c for c in groups if c is not None]
    named = set(named_comps)
    unnamed = [c for c in real if c not in named]
    old = max(real, key=lambda c: len(groups[c])) if real else None
    if not named or old in named:
        if None not in groups and len(real) <= 1:
            return None, [], False
        return old, [c for c in real if c != old], False
    if not unnamed and None not in groups:
        return None, [], False
    held = [c for c in real if c in named]
    anchor = max(held, key=lambda c: len(groups[c])) if held else named_comps[0]
    return anchor, unnamed, True


def open_nodes(anchor_pts, wires, power_symbols, pin_tips) -> list:
    """The anchor points a rescued repair (:func:`pick_anchor`) may end on: no
    point where one more branch draws a dot-less tee or cross — a pin or glyph
    with a wire already on it, or three branches. All of ``anchor_pts`` when
    none is open."""
    def key(p):
        return (round(p[0], 3), round(p[1], 3))
    ends: dict = {}
    for w in wires:
        for p in (w.a, w.b):
            ends[key(p)] = ends.get(key(p), 0) + 1
    for ps in power_symbols:
        for a, b in pairwise([ps.at, *ps.stub]):
            for p in (a, b):
                ends[key(p)] = ends.get(key(p), 0) + 1
    pins = {key(p) for p in pin_tips.values()} | {key(ps.at) for ps in power_symbols}
    keep = [p for p in anchor_pts
            if ends.get(key(p), 0) + (key(p) in pins) <= 1
            or (ends.get(key(p), 0) == 2 and key(p) not in pins)]
    return keep or list(anchor_pts)
