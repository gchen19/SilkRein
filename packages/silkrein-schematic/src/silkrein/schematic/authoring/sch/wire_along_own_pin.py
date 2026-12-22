"""SR-2755 — a wire drawn back along a part's pin line, from the tip to the body.

On ``opamp_difference``'s ``{align_decaps}`` sheet R3's pin-2 net is drawn as a
1.27 mm wire from the pin TIP back over the pin line to R3's body edge, and the
net then drops from there. Electrically it is fine — the wire's far end is the
pin tip, so KiCad's netlist agrees with the spec — but to the eye the net leaves
the resistor's BODY, and the pin tip it really connects at carries nothing past
it. The blind judge (both orders) named exactly this: "the R3 wire seems to leave
from inside the resistor body, which misleads about connectivity".

No other kind prices it: ``wire_over_pin_stub`` is a wire CROSSING a ≥3-pin
part's stub (perpendicular, LETHAL); the wire-vs-body kinds stop at the body box,
which ends where the pin starts; ``unconnected_wire_endpoint`` is satisfied (the
wire's inner end meets the next wire's end there); and a 2-pin passive's pins
are not obstacles at all.

The rule, per part pin LINE the pool can recover (``label_struck_by_own_wire.
_pin_lines``: a ``PIN_STUB`` of a ≥3-pin symbol, or the line inferred from the
owning body's edge for a 2-pin passive): a Manhattan wire COLLINEAR with the
line (within ``COINCIDENCE_TOL_MM`` of its axis) covering at least
``ALONG_MIN_FRACTION`` of it, and at least ``ALONG_MIN_MM``. The connecting wire
that leaves the tip outward shares only the tip with the line and covers none
of it.

One HARD ``wire_along_own_pin`` per pin line, located at its root (where the
drawn wire appears to leave the part). HARD, the ``power_glyph_into_own_pin``
rung — the glyph analogue of the same "drawn back along its own pin" defect;
not LETHAL because the netlist is what the drawing says.

REPORTER-ONLY, the ``glyph_into_own_pin`` shape:
``score_schematic(detect_wire_along_own_pin=True)`` runs it, which the eyeball
lens does (``schematic_inspect.EYEBALL_SCORE_KWARGS`` and
``corpus_render.diagnose``'s default ink frame). It is OFF in
``score_schematic``'s own default and in every ``diagnose(...,
ink_overlaps=False)`` frame. The SR-126 guard's ink clause (SR-2481) reads the ink
lens, so a fallback that buys a ruled HARD with this sheet is refused there.
"""
from __future__ import annotations

from .boundary_score_model import Tier, Violation, ViolationKind, _wire_endpoints
from .connection_points import COINCIDENCE_TOL_MM
from .obstacle_pool import Kind, ObstaclePool

#: Fraction of the pin line a collinear wire must cover. A wire merely ENDING a
#: hair inside the tip (a rounding artefact) covers ~0 of it; the reported R3
#: wire covers all 1.27 mm.
ALONG_MIN_FRACTION = 0.5

#: …and at least this much, absolutely, so a sub-millimetre pin is not tripped by
#: a rounding overlap.
ALONG_MIN_MM = 0.5


def _axis(tip, root) -> int | None:
    """0 for a horizontal pin line, 1 for a vertical one, None for neither."""
    tol = COINCIDENCE_TOL_MM
    if abs(tip[1] - root[1]) <= tol:
        return 0
    if abs(tip[0] - root[0]) <= tol:
        return 1
    return None


def _run_along(tip, root, axis, a, b):
    """``(covered, inner_end)`` for wire ``a→b`` drawn ON pin line ``tip→root``
    (collinear): the length of the line it covers, and its end nearest the root.
    None when it is not on the line, or when it runs on PAST the root into the
    body — that wire is drawn THROUGH the part (``wire_through_body``'s
    business), not out of its edge."""
    tol = COINCIDENCE_TOL_MM
    off = 1 - axis
    if abs(a[off] - b[off]) > tol or abs(a[off] - tip[off]) > tol:
        return None
    # Position along the pin's OUTWARD direction: tip at 0, root at -length.
    sign = 1.0 if tip[axis] >= root[axis] else -1.0
    length = abs(tip[axis] - root[axis])
    sa, sb = (a[axis] - tip[axis]) * sign, (b[axis] - tip[axis]) * sign
    inner, s_in = (a, sa) if sa <= sb else (b, sb)
    if s_in < -length - tol:                           # on into the body
        return None
    covered = min(0.0, max(sa, sb)) - max(-length, s_in)
    return (covered, inner) if covered > 0.0 else None


def _leaves_at(point, axis, wires) -> bool:
    """Does a wire NOT on the pin's axis touch ``point`` — the net turning away
    there, i.e. leaving from inside the pin line / the body edge? A label or a
    glyph at that point instead is the label-in-a-connector-strip idiom of the
    hand references, priced by the label kinds."""
    tol = COINCIDENCE_TOL_MM
    px, py = point
    for _w, (a, b) in wires:
        if abs(a[1 - axis] - b[1 - axis]) <= tol:      # parallel to the pin
            continue
        if (min(a[0], b[0]) - tol <= px <= max(a[0], b[0]) + tol
                and min(a[1], b[1]) - tol <= py <= max(a[1], b[1]) + tol):
            return True
    return False


def _root_on_own_body(pool: ObstaclePool, pin_uuid: str, root) -> bool:
    """The inferred line of a 2-pin part ends at the CLOSEST body, which is not
    always the pin's own (a pin abutting a neighbour's pin, rc_snubber /
    mosfet_gate_drive): keep the line only when its root is on the body of the
    symbol the pin belongs to."""
    body = pool.get(pin_uuid.split("/", 1)[0])
    if body is None:
        return False
    tol = COINCIDENCE_TOL_MM
    x0, y0, x1, y1 = body.bbox
    return x0 - tol <= root[0] <= x1 + tol and y0 - tol <= root[1] <= y1 + tol


def detect_wires_along_own_pin(pool: ObstaclePool) -> list[Violation]:
    """HARD ``wire_along_own_pin`` per part pin line a wire is drawn back along
    (see the module docstring). Pure function of the pool; deterministic order
    (``_pin_lines`` order, then pool insertion order of the wires)."""
    from .label_struck_by_own_wire import _pin_lines

    wires = [(w, ep) for w in pool.iter_kind(Kind.WIRE_SEGMENT)
             if (ep := _wire_endpoints(w)) is not None]
    if not wires:
        return []
    out: list[Violation] = []
    for tip, root, pin_uuid in _pin_lines(pool):
        axis = _axis(tip, root)
        length = abs(tip[0] - root[0]) + abs(tip[1] - root[1])
        if axis is None or length <= 0.0 or not _root_on_own_body(pool, pin_uuid, root):
            continue
        need = max(ALONG_MIN_MM, ALONG_MIN_FRACTION * length)
        hits = [(w.uuid, r[0]) for w, (a, b) in wires
                if (r := _run_along(tip, root, axis, a, b)) is not None
                and r[0] >= need and _leaves_at(r[1], axis, wires)]
        if not hits:
            continue
        run = max(c for _u, c in hits)
        out.append(Violation(
            tier=Tier.HARD,
            kind=ViolationKind.WIRE_ALONG_OWN_PIN,
            items=(pin_uuid, *(u for u, _c in hits)),
            overlap_area_mm2=0.0,
            location=(root[0], root[1]),
            description=(
                f"wire drawn back along pin line {pin_uuid} from its tip "
                f"({tip[0]:.2f}, {tip[1]:.2f}) to the body edge "
                f"({root[0]:.2f}, {root[1]:.2f}): {run:.2f} of {length:.2f} mm "
                f"covered and the net turns away there, so it reads as leaving "
                f"the part's body"),
        ))
    return out
