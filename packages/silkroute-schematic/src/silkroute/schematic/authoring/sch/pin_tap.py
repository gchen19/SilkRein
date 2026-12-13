"""SR-1793 — a pin tip on a wire WITH A JUNCTION DOT is a connection; what can be wrong is
the merge it makes.

``wire_through_foreign_pin`` read "a wire's interior passes over a pin tip, and nothing
proves the pin is on that wire's net". Proof was hard to come by — a label exactly on the
tip, the caller's spec naming the wire's net, or the tip being a wire endpoint of the same
endpoint-only component — so a rail whose name arrives through a stub joined to it
mid-span had no name, and every capacitor tapped onto it with a dot looked foreign. That
is the standard way to draw a rail.

MEASURED, kicad-cli 10 (``mcu_quad_decoupling/initial``: a VDD wire drawn across C1's GND
pin tip): with no junction item the pin stays on GND — NOT connected, the same rule as a
dotless wire T (SR-1531). Add ``(junction (at …))`` on the tip, or end the wire there, and
the two nets fuse. So there are two different things under this one kind:

* **no dot** — nothing is connected. The old verdict stands: it is a "looks connected,
  is not" drawing, and sch_gd (which never emits a dot on a wire interior) is steered
  away from it exactly as before.
* **a dot on the tip** — the pin IS on the wire. With ``pin_on_wire_connects`` that is
  judged as what it is. The wire's nets ``W`` are the names on its component — shared
  endpoints plus junction dots, EXCEPT the dots on pin tips, which are the joins under
  test; names come from labels and power glyphs on the component's vertices and, when the
  caller has a spec, the spec net of every pin a wire of the component ends on. The pin's
  nets ``P`` are its spec net when there is one; otherwise the label or glyph on the tip
  and the names of any other component with a wire ending there. LETHAL iff both are
  known and share nothing; unknown on either side is a connection nobody has contradicted.

A component that already carries two names is :func:`_detect_lethal_net_merge`'s finding:
a pin whose net is among them is not flagged again here.
"""
from __future__ import annotations

from .obstacle_pool import Kind, ObstaclePool


def wire_connectivity_with_t_junctions(pool: ObstaclePool):
    """:func:`_build_wire_connectivity` plus the T-JUNCTION pass (SR-1197).

    The shared builder unions ONLY the two endpoints of each wire, so two
    wires that meet in a T — one's endpoint landing on the other's interior —
    fall in different components. KiCad connects exactly that: *"a wire
    ENDPOINT/vertex landing anywhere on another wire is a T-junction and
    bonds; a bare perpendicular CROSSING does not"*, confirmed against
    kicad-cli 10 in SR-811 and already relied on by ``legacy_emit``'s own
    ``_route_bonds_foreign_wire``.

    MEASURED (SR-1197): the legacy engine shorts ``+3V0`` to ``GND`` on
    ``solar_charger_pd`` — a power symbol's leg routed past a two-pin cap's
    other pin, whose label stub ENDS on that leg — and ``_scan_net_merge``
    reported **total=0** on it. The gate was not quiet because the board was
    clean; it was quiet because it could not see a T.

    ⚠ This is deliberately NOT the interior coincidence that
    :func:`_infer_wire_nets` documents as tried-and-reverted. That one is a
    *label or power-symbol anchor* sitting on a wire's interior, which is
    genuinely ambiguous — a glyph merely collinear with a passing wire reads
    as a bond that ERC does not have (the opamp_inverter GND/V+ false flag).
    A *wire endpoint* on a wire interior has no such ambiguity: KiCad joins
    it, full stop. Only the unambiguous half is added here, and only for the
    net-merge detector — the shared builder every score consumes is left
    untouched, so no score moves.

    Axis-bucketed rather than O(W²): the emitter snaps to grid, so a
    T-junction always shares the exact rounded coordinate of the segment's
    fixed axis.
    """
    from .boundary_score import _build_wire_connectivity
    parent, find, wires_with_keys = _build_wire_connectivity(pool)

    def _union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    verticals: dict[float, list] = {}
    horizontals: dict[float, list] = {}
    for _wire, ka, kb in wires_with_keys:
        if ka[0] == kb[0]:
            verticals.setdefault(ka[0], []).append(
                (min(ka[1], kb[1]), max(ka[1], kb[1]), ka, kb))
        elif ka[1] == kb[1]:
            horizontals.setdefault(ka[1], []).append(
                (min(ka[0], kb[0]), max(ka[0], kb[0]), ka, kb))
        # Diagonal wires are not emitted by this writer; skipping them keeps
        # the pass exact rather than approximate.

    for _wire, ka, kb in wires_with_keys:
        for pt in (ka, kb):
            for lo, hi, oa, ob in verticals.get(pt[0], ()):
                if pt in (oa, ob):
                    continue          # shared endpoint — already unioned
                if lo <= pt[1] <= hi:
                    _union(pt, oa)
            for lo, hi, oa, ob in horizontals.get(pt[1], ()):
                if pt in (oa, ob):
                    continue
                if lo <= pt[0] <= hi:
                    _union(pt, oa)
    return parent, find, wires_with_keys


def _key(xy) -> tuple[float, float]:
    return (round(xy[0], 3), round(xy[1], 3))


def _named_anchors(pool: ObstaclePool) -> dict[tuple[float, float], set[str]]:
    """``{coord: names}`` of labels and power glyphs. PWR_FLAG adopts the net it sits on,
    so its name is not an identity (same rule as the net-merge detector)."""
    from .boundary_score import _LABEL_KINDS
    out: dict[tuple[float, float], set[str]] = {}
    for ob in pool.iter_obstacles():
        if ob.kind not in (Kind.POWER_SYMBOL, *_LABEL_KINDS) or not ob.name:
            continue
        if getattr(ob, "lib_id", "") == "power:PWR_FLAG":
            continue
        out.setdefault(_key(ob.anchor), set()).add(ob.name)
    return out


def _connectivity_through_dots(pool: ObstaclePool, wires, parent, find, skip):
    """Extend the endpoint union-find with every junction dot not in ``skip``: a dot joins
    all the wires through its point, ends and interiors alike."""
    from .boundary_score import _seg_passes_through_point, _wire_endpoints
    for dot in pool.junctions:
        if any(abs(dot[0] - s[0]) < 0.02 and abs(dot[1] - s[1]) < 0.02 for s in skip):
            continue
        first = None
        for wire, ka, kb in wires:
            a, b = _wire_endpoints(wire)
            on = _seg_passes_through_point(a, b, dot) or any(
                abs(dot[0] - k[0]) < 0.02 and abs(dot[1] - k[1]) < 0.02 for k in (ka, kb))
            if not on:
                continue
            if first is None:
                first = ka
            elif find(first) != find(ka):
                parent[find(first)] = find(ka)


def detect_pin_tap_merges(pool: ObstaclePool, pin_nets: dict[str, str] | None = None):
    """Yield a LETHAL ``wire_through_foreign_pin`` for every pin tip joined to a wire's
    interior by a junction dot whose net is known, and is not among the wire's known nets."""
    from .boundary_score import (
        Tier,
        Violation,
        ViolationKind,
        _build_wire_connectivity,
        _seg_passes_through_point,
        _wire_endpoints,
    )
    pin_nets = pin_nets or {}
    tips = [t for t in pool.iter_kind(Kind.PIN_TIP) if pool.has_junction_at(t.anchor)]
    if not tips:
        return
    parent, find, wires = _build_wire_connectivity(pool)
    _connectivity_through_dots(pool, wires, parent, find, [t.anchor for t in tips])
    anchors = _named_anchors(pool)

    names: dict[tuple[float, float], set[str]] = {}
    for coord, ns in anchors.items():
        if coord in parent:
            names.setdefault(find(coord), set()).update(ns)
    for wire, ka, _kb in wires:
        if wire.name:
            names.setdefault(find(ka), set()).add(wire.name)
    for tip in pool.iter_kind(Kind.PIN_TIP):
        net, k = pin_nets.get(tip.name), _key(tip.anchor)
        if net and k in parent:
            names.setdefault(find(k), set()).add(net)

    for wire, ka, _kb in wires:
        a, b = _wire_endpoints(wire)
        root = find(ka)
        w_nets = names.get(root, set())
        if not w_nets:
            # A component with no name on any vertex: a label ON a wire's interior is
            # the only signal left (the PWR_FLAG-threaded rail of _infer_wire_nets).
            w_nets = {n for c, ns in anchors.items()
                      if _seg_passes_through_point(a, b, c) for n in ns}
        if not w_nets:
            continue
        for tip in tips:
            if not _seg_passes_through_point(a, b, tip.anchor):
                continue
            k = _key(tip.anchor)
            if tip.name in pin_nets:
                p_nets = {pin_nets[tip.name]}
            else:
                p_nets = set(anchors.get(k, ()))
                if k in parent and find(k) != root:
                    p_nets |= names.get(find(k), set())
            if not p_nets or p_nets & w_nets:
                continue
            yield Violation(
                tier=Tier.LETHAL,
                kind=ViolationKind.WIRE_THROUGH_FOREIGN_PIN,
                items=(wire.uuid, tip.uuid),
                overlap_area_mm2=0.0,
                location=tip.anchor,
                description=(
                    f"wire '{wire.name}' is joined to pin '{tip.name}' by a junction "
                    f"(foreign net: pin on {'/'.join(sorted(p_nets))}, "
                    f"wire on {'/'.join(sorted(w_nets))})"),
            )


def replace_wire_through_pin(score, pool: ObstaclePool, pin_nets: dict[str, str] | None) -> None:
    """Re-judge, in place, the ``wire_through_foreign_pin`` findings that sit on a
    junction dot: drop them and add :func:`detect_pin_tap_merges`'s. A finding with no dot
    is untouched."""
    from .boundary_score import ViolationKind
    score.lethal[:] = [v for v in score.lethal
                       if v.kind is not ViolationKind.WIRE_THROUGH_FOREIGN_PIN
                       or not pool.has_junction_at(v.location)]
    score.lethal.extend(detect_pin_tap_merges(pool, pin_nets))
