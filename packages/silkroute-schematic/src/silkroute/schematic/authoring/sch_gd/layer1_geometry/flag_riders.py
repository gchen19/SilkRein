"""SR-2815 — a PWR_FLAG that bonds at ANOTHER glyph's anchor rides that glyph.

The pierce passes hand a pierced coincident flag to a same-net carrier
(``serialize_glyphs`` "FLAG REASSIGNMENT"): ``flag_at = <carrier anchor>`` with a
single-point ``flag_stub``. No wire is drawn; the flag pin connects only because it
shares the carrier's connection point. A later move of the CARRIER that leaves
the flag behind therefore leaves it on nothing — the net loses its ``power_out``
pin and kicad-cli reports ``pin_not_connected`` + ``power_pin_not_driven``, while
no scorer kind and no netlist gate sees it (tps61235 under
``{label_outward_justify, power_glyph_avoid_pierce}``).

A mover that relocates a glyph asks :func:`flag_riders` for the flags bonded at
its anchor before it moves, and :func:`carry` s them to wherever it puts the glyph
(trial and commit alike, so its score gate prices the flag where it will be drawn).

SR-3076 — the same for a glyph's OWN de-stacked flag, the one drawn on a ``flag_stub``
that starts on the glyph's lead. lmr33630's GND glyph was turned from the top of its
lead to the bottom and its flag stayed on the old top: a 5 mm wire from the flag to
bare paper, the same two ERC errors. The serializer's pierce pass did it too
(``_GlyphPass.relocate_one``: led_single_source under no lever at all). A pass that
gives a glyph a new lead does it with :func:`move_glyph`; one that scores a build whose
glyphs the serializer may move puts them back with :func:`restore_glyphs`.

SR-3638 / SR-3104: ``_relocate_crossing_stubs`` repairs the flags of the glyphs it moved
(:func:`own_flag`, and the riders :func:`flag_riders` found at the old anchor) in the
SHIP frame only (``turn_stacked_flags``). It runs in every frame the selector scores,
and repaired there it moved indicator_not_anchored's recorded pick, as SR-3104 measured.
Not covered: ``_joint_relocate_boxed_ics`` (no survey sheet hits it).
"""
from __future__ import annotations

from itertools import pairwise

from .._util import _segs_cross, _segs_overlap_collinear
from .foreign_wire import _on_seg_interior_or_corner

_TOL = 0.05


def _anchor(ps):
    return ps.sym_at if ps.sym_at is not None else ps.at


def flag_riders(power_symbols, carrier) -> list:
    """``[(symbol, flag_at, flag_stub)]`` for each symbol whose stubless PWR_FLAG sits on
    ``carrier``'s anchor — the snapshot :func:`carry` restores when handed ``None``."""
    cx, cy = _anchor(carrier)
    out = []
    for q in power_symbols:
        fa = q.flag_at
        if (q is carrier or fa is None or q.net != carrier.net or len(q.flag_stub) > 1
                or abs(fa[0] - cx) > _TOL or abs(fa[1] - cy) > _TOL):
            continue
        out.append((q, fa, list(q.flag_stub)))
    return out


def carry(riders, sym) -> None:
    """Put each rider's flag on ``sym`` (the carrier's new anchor); ``None`` puts
    them back where :func:`flag_riders` found them."""
    for q, fa, fs in riders:
        q.flag_at, q.flag_stub = (fa, list(fs)) if sym is None else (sym, [sym])


def _meets(origin, via, path):
    """The point of ``path`` nearest ``origin`` on the ray from ``origin`` through
    ``via`` (axis-aligned), or ``None``; ``origin`` itself does not count."""
    i = 0 if abs(origin[1] - via[1]) <= _TOL else 1        # the axis the ray runs along
    j, sign = 1 - i, 1.0 if via[i] > origin[i] else -1.0
    best = None
    for a, b in pairwise(path):
        lo, hi = sorted((a[j], b[j]))
        if not lo - _TOL <= origin[j] <= hi + _TOL:
            continue
        if abs(a[j] - b[j]) <= _TOL:                       # along the ray: its near end
            at = min(a, b, key=lambda p: abs(p[i] - origin[i]))[i]
            if (a[i] - origin[i]) * (b[i] - origin[i]) < 0:
                return None                                # the lead covers the flag
        elif abs(a[i] - b[i]) <= _TOL:
            at = a[i]
        else:
            continue                                       # off-axis leg
        reach = (at - origin[i]) * sign
        if reach > _TOL and (best is None or reach < best[0]):
            best = (reach, (at, origin[1]) if i == 0 else (origin[0], at))
    return best and best[1]


def _near(p, q) -> bool:
    return abs(p[0] - q[0]) <= _TOL and abs(p[1] - q[1]) <= _TOL


def _run_is_clear(ps, geometry, pin_tips, a, b) -> bool:
    """Nothing else drawn crosses, runs along or ends on the flag-lead run ``a``-``b``:
    no wire or other glyph's stub, no pin tip, no label / glyph anchor. Geometric, as
    :mod:`.glyph_contacts` is: the pool the refine gates score has no wire nets."""
    others = [q for q in geometry.power_symbols if q is not ps]
    segs = [(w.a, w.b) for w in geometry.wires] + [
        s for q in others for s in (*pairwise(q.stub), *pairwise(q.flag_stub))]
    points = [p for s in segs for p in s] + [lab.at for lab in geometry.labels] + [
        p for q in others for p in (_anchor(q), q.flag_at) if p is not None] + [
        p for p in pin_tips if not _near(p, ps.at)]
    return not (
        any(_segs_cross(a, b, c, d) or _segs_overlap_collinear(a, b, c, d) for c, d in segs)
        or any(_near(p, a) or _near(p, b) or _on_seg_interior_or_corner(p, a, b, _TOL)
               for p in points))


def own_flag(ps, path, geometry, pin_tips):
    """``(flag_at, flag_stub)`` for ``ps`` with its glyph lead redrawn as ``path``.

    As it is when ``ps`` has no flag of its own on a stub, or that stub still starts on
    ``path``. Otherwise the flag stays where it is and its first leg is lengthened (or
    cut back) to where it meets ``path``, if the added run is clear; failing that the
    flag is coincident with the glyph again, which is where the pierce passes leave the
    flag of a glyph they move."""
    stub = ps.flag_stub
    if ps.flag_at is None or len(stub) < 2 or not path:
        return ps.flag_at, stub
    start = stub[0]
    if any(_near(p, start) for p in path) or any(
            _on_seg_interior_or_corner(start, a, b, _TOL) for a, b in pairwise(path)):
        return ps.flag_at, stub
    if min(abs(start[0] - stub[1][0]), abs(start[1] - stub[1][1])) <= _TOL:
        at = _meets(stub[1], start, path)
        if at is not None and (_on_seg_interior_or_corner(at, start, stub[1], _TOL)
                               or _run_is_clear(ps, geometry, pin_tips, start, at)):
            return ps.flag_at, [at, *stub[1:]]
    return None, []


def move_glyph(ps, sym, path, geometry, pin_tips) -> None:
    """Put ``ps``'s glyph at ``sym`` on the lead ``path``, its own flag with it."""
    ps.flag_at, ps.flag_stub = own_flag(ps, path, geometry, pin_tips)
    ps.sym_at, ps.stub = sym, list(path)


def snap_glyphs(geometry) -> list:
    """Every power glyph's position, lead and flag: the state the serializer and the
    pool builder move in place. :func:`restore_glyphs` puts it back after a score."""
    return [(p, p.sym_at, list(p.stub), p.flag_at, list(p.flag_stub))
            for p in geometry.power_symbols]


def restore_glyphs(snap) -> None:
    for p, sym_at, stub, flag_at, flag_stub in snap:
        p.sym_at, p.stub, p.flag_at, p.flag_stub = sym_at, stub, flag_at, flag_stub
