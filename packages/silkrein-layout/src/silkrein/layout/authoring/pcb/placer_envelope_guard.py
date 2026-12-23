"""Final envelope guard: no two placement envelopes may overlap (SR-2115/SR-2120/SR-2141).

Every placer pass sizes a part by its *envelope* — pads ∪ drawn body, grown by
``COURTYARD_CLEARANCE_MM`` (``footprint_geom.courtyard_rect_world``) — and that
envelope is exactly the courtyard the catalog emitter draws once SR-2085 lands.
Several passes that pack a hot loop on purpose space their parts to **pad
clearance** instead: the ams1117 lateral tuck seats C1 under the SOT-223 body
(SR-2120), and the tps59124 commutation cluster, FB/trip divider and pad-short
guard leave eight pairs 0.14–0.30 mm deep (SR-2141). Those parts are frozen, so the
legalizer never separates them, and KiCad reports each as ``courtyards_overlap``.

This pass runs after every other guard, on the settled geometry. For every pair
whose envelopes overlap, it slides a *movable* member — the one with fewer
pads first (a passive before a FET), the other when that one is boxed in; never
an anchor IC, connector, user lock, region-clamped or backside part — to the
nearest pose (smallest
displacement, 2-D) where its envelope clears every other part's envelope and
stays inside the outline. The test is global, so a move never trades one
overlap for another.

Strictly a no-op unless two envelopes overlap, so every board that already
places clean is byte-identical. Returns notes for the placer report.
"""
from __future__ import annotations

import math

from . import footprint_geom as geom
from .two_sides import side_map

_TOL = 1e-6


def _depth(a, b) -> float:
    """Shorter-axis overlap depth of two AABBs; ``0.0`` when clear or touching."""
    dx = min(a[2], b[2]) - max(a[0], b[0])
    dy = min(a[3], b[3]) - max(a[1], b[1])
    return min(dx, dy) if dx > _TOL and dy > _TOL else 0.0


def _offsets(cap_mm: float, step: float):
    """Candidate ``(dx, dy)`` on a ``step`` lattice within ``cap_mm``, nearest
    first; ties broken axis-before-diagonal, then a fixed order (deterministic)."""
    n = round(cap_mm / step)
    cands = []
    for i in range(-n, n + 1):
        for j in range(-n, n + 1):
            if i == 0 and j == 0:
                continue
            d = math.hypot(i, j) * step
            if d <= cap_mm + 1e-9:
                cands.append((round(d, 6), int(i != 0 and j != 0), -i, -j, i * step, j * step))
    cands.sort()
    return [(c[4], c[5]) for c in cands]


class _EnvelopeGuard:
    """State for one :func:`resolve_envelope_overlaps` run."""

    def __init__(self, parts, by_ref, positions, rotations, pinned, outline, offsets):
        self.refs = [p.ref for p in parts if p.ref in positions]
        self.by_ref, self.positions, self.rotations = by_ref, positions, rotations
        self.pinned, self.outline, self.offsets = pinned, outline, offsets
        self.moved: dict[str, tuple[float, float]] = {}
        self.sides = side_map(parts)

    def apart(self, a, b) -> bool:
        return self.sides is not None and self.sides.apart(a, b)      # #634

    def env(self, ref):
        part = self.by_ref[ref]
        return geom.courtyard_rect_world(
            part, at=self.positions[ref],
            rot_deg=self.rotations.get(ref, part.rotation_deg))

    def overlapping(self):
        """``[((a, b), depth)]`` for every overlapping envelope pair (sweep-line)."""
        boxes = {r: self.env(r) for r in self.refs}
        order = sorted(self.refs, key=lambda r: boxes[r][0])
        out = []
        for i, a in enumerate(order):
            for b in order[i + 1:]:
                if boxes[b][0] >= boxes[a][2] - _TOL:
                    break
                d = _depth(boxes[a], boxes[b])
                if d > 0 and not self.apart(a, b):
                    out.append((tuple(sorted((a, b))), d))
        return out

    def rank(self, r):
        """Move order: fewer pads first (a passive before a FET), then smaller."""
        part = self.by_ref[r]
        x0, y0, x1, y1 = self.env(r)
        return (len(geom.pad_world_positions(part, at=(0.0, 0.0), rot_deg=0.0)),
                (x1 - x0) * (y1 - y0), r)

    def _inside(self, e) -> bool:
        o = self.outline
        return o is None or (e[0] >= o[0] - _TOL and e[1] >= o[1] - _TOL
                             and e[2] <= o[2] + _TOL and e[3] <= o[3] + _TOL)

    def slide(self, m, push: bool = False) -> bool:
        """Move ``m`` to the nearest pose whose envelope clears every other one.
        With ``push``, the pose may land on parts that rank BELOW ``m`` (fewer
        pads / smaller, unpinned) — they take their own slide on the next sweep,
        so a FET widening its commutation cluster can shoulder a cap aside."""
        x, y = self.positions[m]
        others = [(r, self.env(r)) for r in self.refs
                  if r != m and not self.apart(m, r)]
        e0 = self.env(m)
        rm = self.rank(m)
        for dx, dy in self.offsets:
            e = (e0[0] + dx, e0[1] + dy, e0[2] + dx, e0[3] + dy)
            if not self._inside(e):
                continue
            hit = [r for r, o in others if _depth(e, o) > 0]
            if hit and not (push and all(r not in self.pinned and self.rank(r) < rm
                                         for r in hit)):
                continue
            self.positions[m] = (x + dx, y + dy)
            ox, oy = self.moved.get(m, (0.0, 0.0))
            self.moved[m] = (ox + dx, oy + dy)
            return True
        return False

    def separate(self, a, b) -> bool:
        """Clear one pair. The smaller member first; when it is boxed in (an
        inductor seated between its two FETs, SR-2141) the other member takes the
        move, and only then may a member push a lower-ranked neighbour aside."""
        movers = sorted((r for r in (a, b) if r not in self.pinned), key=self.rank)
        return any(self.slide(m, push) for push in (False, True) for m in movers)

    def run(self, sweeps: int) -> None:
        for _ in range(sweeps):
            pairs = self.overlapping()
            if not pairs:
                return
            progressed = False
            for (a, b), _d in pairs:
                if _depth(self.env(a), self.env(b)) <= 0:
                    continue            # an earlier slide this sweep already cleared it
                progressed = self.separate(a, b) or progressed
            if not progressed:
                return


def resolve_envelope_overlaps(parts, by_ref, positions, rotations, *, pinned,
                              outline=None, cap_mm: float = 1.5,
                              step: float = 0.05) -> list[str]:
    """Slide apart every pair of overlapping placement envelopes (see module doc).

    Mutates ``positions``; returns ``[]`` when no envelope overlaps (byte-identical).
    """
    g = _EnvelopeGuard(parts, by_ref, positions, rotations, pinned, outline, [])
    before = dict(g.overlapping())
    if not before:
        return []
    g.offsets = _offsets(cap_mm, step)
    g.run(sweeps=12)
    notes = []
    if g.moved:
        notes.append("envelope guard slid: " + ", ".join(
            f"{r} ({dx:+.2f},{dy:+.2f})" for r, (dx, dy) in sorted(g.moved.items())))
    left = g.overlapping()
    if left:
        notes.append("UNRESOLVED envelope overlaps: " + ", ".join(
            f"{a}/{b} {d:.2f}" for (a, b), d in left))
    else:
        notes.append("envelope overlaps cleared: " + ", ".join(
            f"{a}/{b} {d:.2f}" for (a, b), d in sorted(before.items())))
    return notes
