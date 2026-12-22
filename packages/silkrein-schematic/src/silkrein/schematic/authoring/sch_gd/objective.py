"""SR-1634 — a wire-quality term for the selection objective.

The selector ranks candidate lever combos on an overlap census (lethal, HARD,
the visual-short family, honest area). Nothing in that tuple prices a wire
that loops 15 mm around the circuit, so no lever is ever declined for adding
one and none is ever selected for removing one. This module gives the selector
one number per build — routed wire length plus a bend penalty, in mm — and the
guard a rule: a candidate may not lengthen the wiring past a tolerance.

Bends are counted at points where exactly two same-net segments meet at a
right angle (a T or a 4-way node is a junction, not a bend). Power-symbol stubs
are not wires and are not counted; the census stays what the router owns.
"""
from __future__ import annotations

from collections import defaultdict

BEND_PENALTY_MM = 2.54      # one bend "costs" a grid step of extra wire
WIRE_TOL = 0.10             # a candidate may lengthen wiring by 10 % ...
WIRE_SLACK_MM = 10.0        # ... plus 10 mm before the guard declines it


def _key(p) -> tuple[float, float]:
    return (round(p[0], 2), round(p[1], 2))


def wire_quality(geometry) -> dict:
    """``{"length_mm", "bends", "segments", "cost"}`` over ``geometry.wires``.

    SR-3431: a wire on a net a recognised motif drew (``Geometry.motif_nets``) is
    left out — the motif's standard form is not a detour, however long it runs
    (``motif_cost``; ``sch.cross_cluster.MOTIF_AWARE`` switches it off)."""
    from .motif_cost import exempt_nets
    skip = exempt_nets(geometry)
    length = 0.0
    at_point: dict[tuple[str, tuple[float, float]], list[tuple[float, float]]] = defaultdict(list)
    n = 0
    for w in getattr(geometry, "wires", ()):
        if w.net in skip:
            continue
        a, b = w.a, w.b
        dx, dy = b[0] - a[0], b[1] - a[1]
        axis = abs(dx) < 1e-9 or abs(dy) < 1e-9
        seg_len = abs(dx) + abs(dy) if axis else (dx * dx + dy * dy) ** 0.5
        if seg_len < 1e-9:
            continue
        n += 1
        length += seg_len
        d = (dx / seg_len, dy / seg_len)
        at_point[(w.net, _key(a))].append(d)
        at_point[(w.net, _key(b))].append((-d[0], -d[1]))
    bends = 0
    for dirs in at_point.values():
        if len(dirs) == 2:
            (x0, y0), (x1, y1) = dirs
            if abs(x0 * x1 + y0 * y1) < 1e-6:      # perpendicular meet = a corner
                bends += 1
    return {"length_mm": round(length, 2), "bends": bends, "segments": n,
            "cost": round(length + BEND_PENALTY_MM * bends, 2)}


def wire_cost(geometry) -> float:
    return wire_quality(geometry)["cost"]


def wire_holds(cand_cost: float, chosen_cost: float, *, tol: float = WIRE_TOL,
               slack_mm: float = WIRE_SLACK_MM) -> bool:
    """The guard: True when ``cand_cost`` is not past ``chosen_cost`` by more
    than ``tol`` (relative) plus ``slack_mm`` (absolute)."""
    return cand_cost <= chosen_cost * (1.0 + tol) + slack_mm


# ---------------------------------------------------------------------------
# SR-1634 arm 2 — wire-preference re-rank after the fold (registry.WIRE_PREFER).
#
# After the fold, among every candidate this selection BUILT that sits inside
# the chosen's floor (lethal, HARD, SOFT, overlay, crossing all <=), prefer the
# one with the lowest routed-wire cost when it saves at least ``min_gain`` of
# the chosen's — cosmetics and honest area are NOT in the floor, which is the
# whole point: today they veto a candidate that halves the wiring
# (regulator_with_fb_and_indicator 208 -> 104 mm at equal L/H and FEWER soft;
# lt3045 174 -> 121 mm at equal L/H/S and fewer cosmetics).
# ---------------------------------------------------------------------------

_FINAL_WIRE_CACHE: dict = {}


def final_frame_wire(spec, combo, spec_key) -> float | None:
    """Routed wire cost of ``combo``'s SHIP emit (the full default-actor run
    ``emit_fixed`` serialises), memoised. The candidate frame is built with the
    cosmetic last-actors OFF and its wire cost measurably diverges from what
    ships — lm2662: candidate frame 150 mm, shipped 279 mm (measured, arm 2
    first cut) — so the preference is judged here, on the frame the user gets."""
    from .verification.emit_cache import cached_run_once
    k = (spec_key(spec), tuple(sorted(combo.items())))
    if k not in _FINAL_WIRE_CACHE:
        try:
            _FINAL_WIRE_CACHE[k] = wire_cost(cached_run_once(spec, combo).geometry)
        except Exception:
            _FINAL_WIRE_CACHE[k] = None
    return _FINAL_WIRE_CACHE[k]


def wire_prefer_rerank(key, chosen, spec, build_cache, spec_key, min_gain):
    """Return the in-floor build with the cheapest SHIP-frame wiring, or
    ``chosen`` when none saves ``min_gain`` of it (or either side is unmeasurable)."""
    if len(chosen) <= 7:
        return chosen
    floor = (chosen[3][0], chosen[3][1], chosen[3][2], chosen[5], chosen[6])
    cands = []
    for (k, _combo), b in list(build_cache.items()):
        if k != key or b is None or len(b) <= 7 or b is chosen:
            continue
        if (b[3][0] > floor[0] or b[3][1] > floor[1] or b[3][2] > floor[2]
                or b[5] > floor[3] or b[6] > floor[4]):
            continue
        if b[7] < chosen[7] * (1.0 - min_gain):
            cands.append(b)
    if not cands or spec is None:
        return chosen
    # Judge the survivors on the SHIP frame; the candidate-frame number only
    # nominates. Unmeasurable keeps the incumbent.
    c_ship = final_frame_wire(spec, chosen[0], spec_key)
    if c_ship is None:
        return chosen
    best, best_ship = chosen, c_ship
    for b in sorted(cands, key=lambda t: t[7]):
        s = final_frame_wire(spec, b[0], spec_key)
        if s is not None and s < best_ship and s <= c_ship * (1.0 - min_gain):
            best, best_ship = b, s
    return best
