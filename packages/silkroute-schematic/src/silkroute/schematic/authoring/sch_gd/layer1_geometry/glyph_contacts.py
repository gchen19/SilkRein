"""SR-2034 — what a moved power glyph touches that is not its own net.

KiCad joins two things when a point of one lands on the other: a wire end or
corner on a wire, a pin tip on a wire, a label anchor on a wire, a power
symbol's pin on a wire. A glyph move changes four things only — the glyph's
anchor (``sym_at``), its stub polyline, and its PWR_FLAG's anchor and stub — so
a move can add a connection only through those points and segments touching
another net's wire, pin tip, label anchor or power symbol. ``contacts`` lists
every such touch; a move is short-free when it adds none the glyph did not
already have.

Why a geometric test and not a score: the obstacle pool the refine gates score
carries no wire connectivity (``_GlyphPass._score`` says the same), so
``net_merge`` and the other net-dependent LETHALs are invisible to it. Measured
on tps546c23 + ``label_outward_justify``: the glyph-off-label gate re-stubbed a
GND glyph through a ``BP3`` label's anchor, and kicad-cli's netlist bonded BP3
to GND. The in-process union-find netlist (``emitted_netlist_inprocess``) also
read that sheet as exact, so it cannot be the check either.

The wire predicate is ``serialize_glyphs._seg_foreign_contact`` — the one the
crossing-stub relocate uses for the same job (a vertex on a foreign wire's
interior or corner, a foreign wire end on the stub, or a collinear overlap). A
perpendicular crossing with no shared point is not a connection and is left to
the scorer.
"""
from __future__ import annotations

from itertools import pairwise

from .foreign_wire import _on_seg_interior_or_corner

_TOL = 0.05


def _q(p) -> tuple:
    return (round(p[0], 3), round(p[1], 3))


def pin_tips_by_net(parts, catalog, spec) -> list:
    """``(xy, net)`` for every pin tip on the sheet; ``net`` is ``None`` for a pin
    the spec does not name (it counts as foreign to everything)."""
    from ...sch.boundary_score import _pin_nets_from_spec
    from ...sch.geometry import pin_world_position
    from .._util import _lib_id
    nets = _pin_nets_from_spec(spec)
    out = []
    for ref, part in parts.items():
        try:
            pads = catalog.pin_numbers(_lib_id(part))
        except Exception:
            continue
        for pad in pads:
            try:
                xy = pin_world_position(part, str(pad), catalog)
            except Exception:
                continue
            out.append((xy, nets.get(f"{ref}.{pad}")))
    return out


def contacts(ps, geometry, pin_tips) -> frozenset:
    """Every foreign item ``ps`` (glyph, stub, flag, flag stub) touches as it
    stands, as hashable keys. Same-net items are not contacts."""
    from ..serialize_glyphs import _seg_foreign_contact
    sym = ps.sym_at if ps.sym_at is not None else ps.at
    segs = list(pairwise(ps.stub)) + list(pairwise(ps.flag_stub))
    points = {_q(sym), *(_q(p) for p in ps.stub), *(_q(p) for p in ps.flag_stub)}
    if ps.flag_at is not None:
        points.add(_q(ps.flag_at))

    def on_move(p) -> bool:
        return (any(abs(p[0] - x) <= _TOL and abs(p[1] - y) <= _TOL for x, y in points)
                or any(_on_seg_interior_or_corner(p, a, b, _TOL) for a, b in segs))

    hit = set()
    for w in geometry.wires:
        if w.net != ps.net and (
                any(_seg_foreign_contact(s, (w.a, w.b)) for s in segs)
                or any(_on_seg_interior_or_corner(p, w.a, w.b, _TOL) for p in points)):
            hit.add(("wire", _q(w.a), _q(w.b)))
    for lab in geometry.labels:
        if lab.net != ps.net and on_move(lab.at):
            hit.add(("label", lab.net, _q(lab.at)))
    for xy, net in pin_tips:
        if net != ps.net and not (abs(xy[0] - ps.at[0]) <= _TOL
                                  and abs(xy[1] - ps.at[1]) <= _TOL) and on_move(xy):
            hit.add(("pin", _q(xy)))
    for q in geometry.power_symbols:
        if q is ps or q.net == ps.net:
            continue
        qsym = q.sym_at if q.sym_at is not None else q.at
        qsegs = list(pairwise(q.stub)) + list(pairwise(q.flag_stub))
        qpts = [qsym, *([q.flag_at] if q.flag_at is not None else [])]
        if (any(on_move(p) for p in qpts)
                or any(_seg_foreign_contact(s, t) for s in segs for t in qsegs)
                or any(_on_seg_interior_or_corner(p, a, b, _TOL)
                       for p in points for a, b in qsegs)):
            hit.add(("power", q.net, _q(q.at)))
    return frozenset(hit)
