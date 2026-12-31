"""SR-2156 — a drawn wire whose end touches nothing: KiCad ERC ``unconnected_wire_endpoint``.

Until SR-2156 the scorer priced this at no tier. A lever or refine move that carries a
part away from its already-drawn wires leaves a stub hanging in space and loses
nothing on the lex — it can even WIN on cosmetic count, the part's crossings and
grazes having left with it — so selection could ship a sheet ERC flags.

The test is ERC's, run in-process over the obstacle pool. A wire END is connected
when, at that point (coincidence by
:func:`~kicad_mcp.authoring.sch.connection_points.quantize_point`, the in-process
netlist's own quantizer), there is:

* a pin tip — a part's, or a power glyph's own pin (the parser registers both as
  ``PIN_TIP``). Two pins whose tips coincide (SR-2130) are still a pin there;
* another wire's END (a corner, a run continuing, a fan-out node); or another
  wire's INTERIOR — KiCad joins a wire end landing mid-span (the T);
* a label anchor (local / global / hierarchical) or a power symbol's anchor;
* a pin of a ``(sheet …)`` box (#1164): the wires of a top page end there;
* the wire end of a ``(bus_entry …)`` whose other end lies on a ``(bus …)`` line
  (SR-3146, ``bus_ink.entry_anchors``);
* a ``(junction …)`` dot or a ``(no_connect …)`` flag. ERC accepts either on an
  otherwise free end — measured with kicad-cli 10.0.0 on a probe sheet (SR-2156; the
  ERC test in ``test_unconnected_wire_endpoint_2156.py`` pins it). ERC reports ONE
  violation per wire, located at the wire's start point whichever end is free, so
  probe a single end at a time when re-checking this.

Diagonal and sub-0.2 mm wires have no recoverable ends in the pool
(:func:`~kicad_mcp.authoring.sch.boundary_score_model._wire_endpoints` returns None);
they are never reported, and another wire's end inside one's box counts as touching
it (a zero-length wire on a wire end is a connection to KiCad). Coincidence is the
in-process netlist's ``COINCIDENCE_TOL_MM`` (0.05 mm).

One HARD ``unconnected_wire_endpoint`` per free END, located at it. It is a real
defect, not a style nit — ERC flags it and the drawn wire implies a connection that
does not exist — so it sits with the other HARDs; it is not LETHAL because the
netlist is unchanged (a stub adds no connection and removes none).
"""
from __future__ import annotations

from .boundary_score_model import (
    _LABEL_KINDS,
    Tier,
    Violation,
    ViolationKind,
    _wire_endpoints,
)
from .connection_points import COINCIDENCE_TOL_MM, quantize_point
from .obstacle_pool import Kind, ObstaclePool


def _end_boxes(wire) -> tuple[tuple, tuple]:
    """The two END regions of a wire whose pool bbox is thin in one axis: the bbox's
    short edge at each end of the long axis. For a Manhattan wire that is its true
    end padded ±0.05 mm; for a near-axis wire (bus_with_third_consumer's hand
    ``initial`` sheet draws a 4.9 mm run with a 0.17 mm rise) it spans the rise, so
    the true end is inside it whichever diagonal the wire takes — the pool keeps the
    box, not the two points."""
    x0, y0, x1, y1 = wire.bbox
    if (x1 - x0) < (y1 - y0):            # vertical-ish: ends at the top / bottom edge
        return (x0, y0, x1, y0), (x0, y1, x1, y1)
    return (x0, y0, x0, y1), (x1, y0, x1, y1)


def _grow(r, d: float = COINCIDENCE_TOL_MM):
    return (r[0] - d, r[1] - d, r[2] + d, r[3] + d)


def _hits(r, s) -> bool:
    """Closed rectangles ``r`` and ``s`` share a point."""
    return r[0] <= s[2] and s[0] <= r[2] and r[1] <= s[3] and s[1] <= r[3]


def detect_unconnected_wire_endpoints(pool: ObstaclePool) -> list[Violation]:
    """HARD ``unconnected_wire_endpoint`` per wire end that touches nothing (see the
    module docstring for what counts). Pure function of ``pool``; deterministic
    order (pool insertion order of the wires, then end ``a`` before ``b``)."""
    wires = []
    # Wires the pool cannot recover exact ends for (point, sub-0.2 mm or diagonal):
    # an end inside one's box counts as touching it. KiCad joins a wire end to a
    # zero-length wire sitting on it (ltm4644's hand reference has one), and a
    # near-axis wire's bbox mid-line can be off its true end by a few µm.
    blobs = []
    for w in pool.iter_kind(Kind.WIRE_SEGMENT):
        ep = _wire_endpoints(w)
        if ep is not None:
            wires.append((w, ep))
        else:
            blobs.append(w.bbox)
    if not wires:
        return []

    end_count: dict[tuple, int] = {}
    for _w, (a, b) in wires:
        for p in (a, b):
            k = quantize_point(p)
            end_count[k] = end_count.get(k, 0) + 1

    anchor_kinds = (Kind.PIN_TIP, Kind.POWER_SYMBOL, Kind.NO_CONNECT, *_LABEL_KINDS)
    anchor_pts: list[tuple[float, float]] = [
        ob.anchor for ob in pool.iter_obstacles() if ob.kind in anchor_kinds]
    anchor_pts.extend(getattr(pool, "junctions", ()))
    anchor_pts.extend(getattr(pool, "sheet_pins", ()))
    if getattr(pool, "bus_entries", None):       # SR-3146: an end on a bus entry is connected
        from .bus_ink import entry_anchors
        anchor_pts.extend(entry_anchors(pool))
    anchors = {quantize_point(a) for a in anchor_pts}

    boxes = {id(w): _end_boxes(w) for w, _ep in wires}
    out: list[Violation] = []
    for w, (a, b) in wires:
        for p, box in zip((a, b), boxes[id(w)], strict=True):
            k = quantize_point(p)
            if k in anchors or end_count.get(k, 0) >= 2:
                continue
            # Slow path, free-end candidates only: the END REGION (``_end_boxes``)
            # grown by the in-process netlist's tolerance, so float noise and
            # near-axis wires still coincide. Pin / label / glyph / junction /
            # no-connect anchor, another wire's end or span, or an end-less wire.
            g = _grow(box)
            if any(g[0] <= q[0] <= g[2] and g[1] <= q[1] <= g[3] for q in anchor_pts):
                continue
            if any(_hits(g, w2.bbox) for w2, _ep in wires if w2 is not w):
                continue
            if any(_hits(g, bb) for bb in blobs):
                continue
            out.append(Violation(
                tier=Tier.HARD,
                kind=ViolationKind.UNCONNECTED_WIRE_ENDPOINT,
                items=(w.uuid,),
                overlap_area_mm2=0.0,
                location=(p[0], p[1]),
                description=(
                    f"wire end at ({p[0]:.2f}, {p[1]:.2f}) touches no pin, wire, "
                    "label, power symbol, sheet pin, junction or no-connect "
                    "(ERC unconnected_wire_endpoint)"),
            ))
    return out
