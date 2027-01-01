"""Pass F: legalize, pad-short resolution, routing channel, outline.

Split out of :mod:`board_placer` (SR-604); re-exported there.
"""
from __future__ import annotations

import math

from ..pcb_writer import CircuitSpec, PartSpec
from . import footprint_geom as geom
from . import pad_clash
from .placer_constraints import _part_center_half, _part_rect
from .placer_types import _DEFAULT_ROUTING_CHANNEL_MM, BoardPlacerConfig
from .two_sides import side_map

# --- F: legalize -----------------------------------------------------------

def _clamp_to_region(
    pos: tuple[float, float],
    rect: tuple[float, float, float, float],
    hw: float, hh: float,
    off: tuple[float, float] = (0.0, 0.0),
) -> tuple[float, float]:
    """Clamp a part so its ``(hw, hh)`` courtyard stays inside ``rect``.
    If the region is smaller than the part on an axis (infeasible), centre on
    that axis — the scorer then flags a ``region_violation``.

    ``pos`` is the footprint origin and ``off`` the courtyard centre's offset
    from it (SR-1804) — zero for an origin-centred part, where the two coincide.
    The courtyard centre is what gets clamped; the origin is returned."""
    x0, y0, x1, y1 = rect
    px, py = pos[0] + off[0], pos[1] + off[1]
    lo_x, hi_x = x0 + hw, x1 - hw
    lo_y, hi_y = y0 + hh, y1 - hh
    cx = (x0 + x1) / 2.0 if lo_x > hi_x else min(max(px, lo_x), hi_x)
    cy = (y0 + y1) / 2.0 if lo_y > hi_y else min(max(py, lo_y), hi_y)
    return (cx - off[0], cy - off[1])


def _push_apart(a: str, b: str, positions: dict, half: dict, fixed: frozenset,
                escapes, eps: float) -> bool:
    """Separate ``a``/``b`` along their smaller-overlap axis. A ``fixed`` part
    never moves; a keep-in part whose half-push would leave its region
    (``escapes(ref, pos)``) hands the whole separation to its free partner
    (SR-1050 — otherwise the clamp undoes the push every sweep and the pair
    never resolves). Returns True when something moved."""
    ax, ay = positions[a]
    bx, by = positions[b]
    ahw, ahh = half[a]
    bhw, bhh = half[b]
    ox = (ahw + bhw) - abs(ax - bx)
    oy = (ahh + bhh) - abs(ay - by)
    if ox <= 0.0 or oy <= 0.0:
        return False
    a_fix, b_fix = a in fixed, b in fixed
    if a_fix and b_fix:
        return False

    def along(axis_x: bool):
        if axis_x:
            s = 1.0 if ax <= bx else -1.0
            need = ox + eps
            return ((ax - s * need, ay), (bx + s * need, by),
                    (ax - s * need / 2, ay), (bx + s * need / 2, by))
        s = 1.0 if ay <= by else -1.0
        need = oy + eps
        return ((ax, ay - s * need), (bx, by + s * need),
                (ax, ay - s * need / 2), (bx, by + s * need / 2))

    axis_x = ox <= oy
    full_a, full_b, half_a, half_b = along(axis_x)
    # SR-2083: against a FIXED partner the movable part takes the whole push, and
    # when that push would carry it out of its keep-in region the clamp puts it
    # straight back — every sweep, until the budget runs out, the pair still
    # overlapping. A top-edge connector 14 mm wide with an IC seeded at its end
    # is the case: the smaller overlap is along the edge, toward the board's
    # side, while the push that frees it (down, into the board) is 0.2 mm
    # longer. Take the other axis when it stays inside and this one does not.
    mover, pushed = (b, full_b) if a_fix else (a, full_a) if b_fix else (None, None)
    if mover is not None and escapes(mover, pushed):
        alt = along(not axis_x)
        if not escapes(mover, alt[1] if a_fix else alt[0]):
            full_a, full_b, half_a, half_b = alt
    if a_fix:
        positions[b] = full_b
    elif b_fix:
        positions[a] = full_a
    elif escapes(a, half_a):
        positions[b] = full_b
    elif escapes(b, half_b):
        positions[a] = full_a
    else:
        positions[a] = half_a
        positions[b] = half_b
    return True


def _legalize(
    parts: list[PartSpec],
    positions: dict[str, tuple[float, float]],
    half: dict[str, tuple[float, float]],
    cfg: BoardPlacerConfig,
    *,
    fixed: frozenset[str] = frozenset(),
    clamp_regions: dict[str, tuple[tuple, tuple]] | None = None,
    offsets: dict[str, tuple[float, float]] | None = None,
    keepouts=None,
) -> bool:
    """Iterative push-apart until courtyard AABBs no longer overlap (or budget
    runs out). Pushes along the smaller-overlap axis; a ``fixed`` part never
    moves (its partner absorbs the full separation). Mutates ``positions``.
    Returns True when the budget ran out and ``_escape_wedged`` had to break a
    limit cycle (SR-1050: the caller re-snaps decouplers to an IC that was
    thrown clear of its cluster).

    ``offsets`` (SR-1804) maps a ref whose courtyard is NOT centred on its
    footprint origin to the courtyard centre's offset from that origin;
    ``half[ref]`` is then the box's true half-size. The sweep runs on courtyard
    centres — ``positions`` (footprint origins) are shifted in for the
    duration and shifted back on every exit path. No ``offsets`` ⇒ the two
    spaces coincide and nothing is shifted.

    ``clamp_regions`` (Phase 16 A2) maps a ref → ``(rect, (hw, hh))`` keep-in
    box; before the first sweep and after every sweep the part is clamped back
    inside its region so the push-apart can't carry it out. ``fixed`` parts are
    never clamped (a hard anchor outside its region is reported, not moved).

    ``keepouts`` (SR-3528, a :class:`placer_keepouts.LegalizeKeepouts`) are the
    rule areas that bar footprints: each sweep also pushes a part whose
    courtyard is in one apart from it, by the same pair rule. ``None`` ⇒ the
    sweep is the courtyard one alone."""
    origin: dict[str, tuple] = {}
    for r, (ox, oy) in (offsets or {}).items():
        if r in positions:
            centre = (positions[r][0] + ox, positions[r][1] + oy)
            origin[r] = (positions[r], centre)
            positions[r] = centre
    try:
        return _legalize_centres(parts, positions, half, cfg, fixed=fixed,
                                 clamp_regions=clamp_regions, keepouts=keepouts)
    finally:
        # Apply the centre's displacement to the origin, per axis, rather than
        # subtracting the offset back out: an axis that did not move (always
        # true of a pinned part) keeps its coordinate exactly — no float round
        # trip to tip a later grid snap.
        for r, (was, centre) in origin.items():
            now = positions[r]
            positions[r] = (
                was[0] if now[0] == centre[0] else was[0] + (now[0] - centre[0]),
                was[1] if now[1] == centre[1] else was[1] + (now[1] - centre[1]))


def _legalize_centres(
    parts: list[PartSpec],
    positions: dict[str, tuple[float, float]],
    half: dict[str, tuple[float, float]],
    cfg: BoardPlacerConfig,
    *,
    fixed: frozenset[str] = frozenset(),
    clamp_regions: dict[str, tuple[tuple, tuple]] | None = None,
    keepouts=None,
) -> bool:
    """:func:`_legalize`'s sweep, on courtyard centres (see there)."""
    refs = [p.ref for p in parts]
    eps = 0.02
    regions = clamp_regions or {}
    sides = side_map(parts)         # #634: None unless parts are on both sides

    def _apply_clamps() -> None:
        for ref, (rect, (hw, hh)) in regions.items():
            if ref in fixed or ref not in positions:
                continue
            positions[ref] = _clamp_to_region(positions[ref], rect, hw, hh)

    def _escapes(ref: str, pos: tuple[float, float]) -> bool:
        """Would ``pos`` put the keep-in part ``ref`` outside its region?"""
        reg = regions.get(ref)
        if reg is None:
            return False
        rect, (hw, hh) = reg
        return _clamp_to_region(pos, rect, hw, hh) != pos

    _apply_clamps()
    for _ in range(cfg.legalize_iters):
        moved = False
        for i in range(len(refs)):
            a = refs[i]
            for j in range(i + 1, len(refs)):
                if sides is not None and sides.apart(a, refs[j]):
                    continue
                moved |= _push_apart(a, refs[j], positions, half, fixed, _escapes, eps)
        if keepouts is not None:
            moved |= keepouts.sweep(positions, fixed, _escapes, eps)
        _apply_clamps()
        if not moved:
            break
    else:
        # Budget exhausted with the sweeps still moving parts: the push-apart is
        # in a LIMIT CYCLE, not merely slow. See ``_escape_wedged``.
        _escape_wedged(refs, positions, half, cfg, fixed=fixed, regions=regions,
                       keepouts=keepouts, sides=sides)
        _apply_clamps()
        return True
    return False


# A pair is "clear" below this much courtyard interpenetration and "overlapping"
# above it. The legalizer stops at contact, so a legal pair sits at 0 +- float
# noise; the smallest overlap a 0.5 mm grid snap creates is the distance to the
# next grid line, tenths of a millimetre.
_SNAP_OVERLAP_EPS_MM = 1e-3


# SR-2136: a shallow two-pad snap pair steps apart on a lattice this much finer
# than the grid (0.05 mm on the 0.5 mm grid), so its coordinates stay
# reproducible without a whole grid step.
_FINE_STEPS_PER_GRID = 10


def _penetration(a, b) -> float:
    """How far two ``(x0, y0, x1, y1)`` rects interpenetrate: the smaller of the
    two axis overlaps, or 0.0 when they are apart on either axis."""
    return max(0.0, min(min(a[2], b[2]) - max(a[0], b[0]),
                        min(a[3], b[3]) - max(a[1], b[1])))


class _SnapRepair:
    """State for :func:`_snap_to_grid_keeping_courtyards` (which documents it)."""

    def __init__(self, parts, before, positions, rotations, grid, snapped,
                 clamp_regions, offsets, two_pad=False, shallow_two_pad=False,
                 blocked=None):
        self.blocked = blocked
        self.two_pad = two_pad
        self.shallow_two_pad = two_pad and shallow_two_pad
        self.by_ref = {p.ref: p for p in parts}
        self.sides = side_map(parts)
        self.before, self.positions, self.grid = before, positions, grid
        self.snapped = snapped
        self.regions, self.offsets = clamp_regions or {}, offsets or {}
        self.refs = sorted(r for r in self.by_ref if r in positions and r in before)
        self.rot = {r: rotations.get(r, self.by_ref[r].rotation_deg) for r in self.refs}
        self.pre = {r: self.rect(r, before[r]) for r in self.refs}
        self.post = {r: self.rect(r, positions[r]) for r in self.refs}
        self.area = {r: (x1 - x0) * (y1 - y0)
                     for r, (x0, y0, x1, y1) in self.pre.items()}
        self.multi_pin = {
            r for r in self.refs
            if len({num for num, _at, _size
                    in geom.catalog_entry(self.by_ref[r])["pads"]}) > 2}
        self.settled: set[str] = set()
        self.moves: dict[str, int] = {}
        self.dead: set[tuple[str, str]] = set()

    def rect(self, r, pos):
        return _part_rect(self.by_ref[r], pos, self.rot[r])

    def pads_meet(self, a, b) -> bool:
        """SR-2115: two parts' pads, as snapped, closer than the clearance each
        envelope reserves around them -- copper on copper, not margin on
        margin."""
        def pads(r):
            part, rot = self.by_ref[r], self.rot[r]
            return [geom.pad_rect_world(part, num, at, rot)
                    for num, at in geom.pad_world_positions(
                        part, at=self.positions[r], rot_deg=rot).items()]
        clear = geom.COURTYARD_CLEARANCE_MM - _SNAP_OVERLAP_EPS_MM
        return any(pa is not None and pb is not None and (
                   _penetration(pa, pb) > 0.0 or geom.rect_gap(pa, pb) < clear)
                   for pa in pads(a) for pb in pads(b))

    def created(self, ra, rb, a, b) -> bool:
        """Clear going into the snap, overlapping as ``ra`` / ``rb`` now."""
        if self.sides is not None and self.sides.apart(a, b):
            return False            # #634: they are on opposite sides
        eps = _SNAP_OVERLAP_EPS_MM
        return _penetration(self.pre[a], self.pre[b]) <= eps < _penetration(ra, rb)

    def in_region(self, r, pos) -> bool:
        if self.blocked is not None and self.blocked(r, pos):
            return False        # SR-3528: a step may not land in a rule area
        if r not in self.regions:
            return True
        region, (hw, hh) = self.regions[r]
        kept = _clamp_to_region(pos, region, hw, hh, self.offsets.get(r, (0.0, 0.0)))
        return abs(kept[0] - pos[0]) <= 1e-9 and abs(kept[1] - pos[1]) <= 1e-9

    def shallow(self, a, b) -> bool:
        """SR-2136: two two-pad parts the snap rounded margin into margin, their
        pads still a courtyard clearance apart, and neither pushed by a repair."""
        return (self.shallow_two_pad and not (self.multi_pin & {a, b})
                and not (self.settled & {a, b}) and not self.pads_meet(a, b))

    def step_off(self, m, o, *, fine=False):
        """``m``'s position one grid step clear of ``o``, or None.

        ``fine`` (SR-2136, a :meth:`shallow` pair): only as far as clears ``o``,
        in tenths of a grid step -- the snap rounded each part up to half a
        step, and handing one of them a whole step on top of that walks it
        into its next neighbour (the bq25622 golden board's C1, a whole step
        toward C3, took C3's second return via)."""
        pre, post = self.pre, self.post
        ox = min(post[m][2], post[o][2]) - max(post[m][0], post[o][0])
        oy = min(post[m][3], post[o][3]) - max(post[m][1], post[o][1])
        x, y = self.positions[m]
        # SR-2115: a part a repair step pushed ``m`` into moved a whole step on
        # top of its own rounding, so up to two steps are this pass's to undo.
        reach = 2 if (self.two_pad and o in self.settled) else 1
        unit = self.grid / _FINE_STEPS_PER_GRID if fine else self.grid
        for axis in ((0, 1) if ox <= oy else (1, 0)):
            steps = max(1, math.ceil(((ox, oy)[axis] - _SNAP_OVERLAP_EPS_MM) / unit))
            if steps * unit > reach * self.grid + 1e-9:
                continue        # more than a snap can eat: not this pass's to undo
            # which side of ``o`` it was on going into the snap
            side = 1.0 if (pre[m][axis] + pre[m][axis + 2]
                           >= pre[o][axis] + pre[o][axis + 2]) else -1.0
            d = side * unit * steps
            cand = (x + d, y) if axis == 0 else (x, y + d)
            if self.in_region(m, cand):
                return cand
        return None

    def collateral(self, m, cand) -> float:
        """Area of the parts a step to ``cand`` would newly push ``m`` into."""
        cr = self.rect(m, cand)
        return sum(self.area[o] for o in self.refs
                   if o != m and self.created(cr, self.post[o], m, o))

    def next_pair(self):
        """The pair to repair next: one with a multi-pin part, or one a repair
        step created; outward from the biggest part."""
        refs, post = self.refs, self.post
        hits = [(a, b) for i, a in enumerate(refs) for b in refs[i + 1:]
                if (a, b) not in self.dead
                and (self.multi_pin & {a, b} or self.settled & {a, b}
                     or (self.two_pad and self.pads_meet(a, b))
                     or self.shallow(a, b))
                and self.created(post[a], post[b], a, b)]
        if not hits:
            return None
        return min(hits, key=lambda h: (-max(self.area[h[0]], self.area[h[1]]), h))

    def repair(self, hit) -> dict:
        rec = {"pair": hit, "moved": None, "from": None, "to": None}
        options = self._options(hit, again=False)
        if not options and self.two_pad:
            # SR-2115: both already stepped (each pushed off a third part, into
            # each other). One of them steps once more rather than leaving the
            # pair overlapping; ``moves`` caps it, so nothing oscillates.
            options = self._options(hit, again=True)
        if not options:
            self.dead.add(hit)
            return rec
        m, cand = min(options)[3:]
        rec.update(moved=m, to=cand)
        rec["from"] = tuple(self.positions[m])
        self.positions[m] = cand
        self.post[m] = self.rect(m, cand)
        self.settled.add(m)
        self.moves[m] = self.moves.get(m, 0) + 1
        return rec

    def _options(self, hit, *, again: bool) -> list:
        """Candidate steps for ``hit``: from parts not yet moved, or (``again``)
        from parts moved exactly once."""
        a, b = hit
        fine = self.shallow(a, b)
        options = []
        for m in hit:
            if m not in self.snapped:
                continue
            if (self.moves.get(m, 0) != 1) if again else (m in self.settled):
                continue
            cand = self.step_off(m, b if m == a else a, fine=fine)
            if cand is not None:
                options.append((m in self.multi_pin, self.collateral(m, cand),
                                self.area[m], m, cand))
        return options


def _snap_to_grid_keeping_courtyards(
    parts, before: dict, positions: dict, rotations: dict, grid: float,
    snapped, clamp_regions: dict | None = None, offsets: dict | None = None,
    two_pad: bool = False, shallow_two_pad: bool = False, blocked=None,
) -> list[dict]:
    """SR-2062 — a part the final grid snap rounded into an IC steps back out.

    The snap rounds every part to the nearest grid point on its own. Two parts
    the legalizer left in contact can each be rounded TOWARD the other, up to
    half a grid step apiece, so a legal pair comes out interpenetrating by up
    to a whole step. Parts that carry the routing-channel ring absorb that
    (the ring is what gets eaten). A bare-packed pair has no ring: on the
    2-layer TPS61235 board the CC cap went from 2.275 mm below its IC (legal
    by 5 um) to 2.0 mm, its pads 0.23 mm under the pin row with GND beneath
    the FB pin, and neither net could leave the row.

    ``before`` is every part's position going into the snap and ``positions``
    the snapped result (mutated). A pair is repaired when its BARE courtyards
    were clear before the snap and overlap after it, and one of the two has
    more than two pads -- a pin row a neighbour can sit under. One part steps
    away from the other by whole grid steps, along the axis they overlap least
    on, in the direction it already lay before the snap. A two-pad part moves
    before a multi-pin one (the IC's other companions were seated against it),
    then the one whose step runs into the least other courtyard, then the
    smaller. A part that has moved once stays put, and whatever its step
    pushes it into (by the same before/after test) steps on in turn, so a
    column packed in contact shifts outward from its IC and cannot oscillate.
    A step is at most one grid step -- all a snap can eat -- and one that would
    leave the part's keep-in region is tried on the other axis, then left to
    the other part, then given up.

    NOT repaired by default: two two-pad parts rounded into each other with no
    multi-pin part involved. That happens on main today (bq25622's input caps,
    the ``routing_channel_mm=0`` fixture in test_board_autoroute) and placement
    floors are calibrated on it; moving those is a re-baseline of its own.

    SR-2115: ``two_pad=True`` (what ``place_board`` passes) repairs such a pair
    when the snap brought its PADS within one courtyard clearance of each
    other -- on the bq25622 recipe board two 0402 input caps came out pad on
    pad. A shallower pair (margins overlapping, pads 0.3-0.4 mm apart) is still
    left: moving those a whole grid step costs a neighbour its return via on
    the bq25622 golden board, which is SR-2115's open remainder. It also lets a part
    a repair step pushed into take two steps, not one: the step that hit it is
    a whole grid on top of the snap's own half-step rounding (tps61235: C5 off
    the IC, C1 off C5, and C1 then 0.82 mm into R1).

    SR-2136: ``shallow_two_pad=True`` (also what ``place_board`` passes; needs
    ``two_pad``) repairs that shallower pair too, but steps only as far as
    clears it, in tenths of a grid step: bq25622 golden C1/C2 and C4/C5 move
    0.1 mm, not 0.5, and C3 keeps both return vias. Nothing then reaches the
    refine to trade, which is how the stage-3 refine came to put C1 0.15 mm
    into U1 (its overlap tier is a count: six snap overlaps for one of its own).

    SR-3528: ``blocked(ref, pos)`` (``placer_keepouts.snap_blocker``) refuses a
    step that would land the part in a rule area that bars footprints.

    Returns one record per step: ``{"pair", "moved", "from", "to"}``, ``moved``
    None for a pair that could not be separated.
    """
    if grid <= 0:
        return []
    state = _SnapRepair(parts, before, positions, rotations, grid, snapped,
                        clamp_regions, offsets, two_pad=two_pad,
                        shallow_two_pad=shallow_two_pad, blocked=blocked)
    report: list[dict] = []
    for _ in range(4 * len(state.refs) + 1):
        hit = state.next_pair()
        if hit is None:
            break
        report.append(state.repair(hit))
    return report


def _escape_wedged(
    refs: list[str],
    positions: dict[str, tuple[float, float]],
    half: dict[str, tuple[float, float]],
    cfg: BoardPlacerConfig,
    *,
    fixed: frozenset[str],
    regions: dict,
    keepouts=None,
    sides=None,
) -> None:
    """Free a part WEDGED between two ``fixed`` parts (SR-850).

    ``_legalize``'s push-apart is pairwise, memoryless, and only ever slides along
    the *smaller*-overlap axis. A movable part parked in a channel narrower than
    its own courtyard between two fixed parts is therefore pushed off one and
    straight back into the other, within a single sweep, forever — measured on
    ``bq25622_charger`` with one relative anchor (``C3``→``U1.17``, which freezes
    the pair): ``U1/C1`` slides C1 y 2.84→1.16, then ``C1/C3`` slides it back to
    2.84. 400/400 sweeps, net displacement 0.00 mm, and the pair is still
    overlapping when the budget runs out. The pairwise rule can never walk C1
    *laterally* out of the pocket, because lateral is the larger-overlap axis.

    So: relocate each still-overlapping movable part to the NEAREST axis-aligned
    pose that clears every other part's courtyard, searching outward in
    ``grid_mm`` steps (+x, −x, +y, −y at each radius ⇒ deterministic). Region-
    clamped candidates that would leave the keep-in box are skipped; a part with
    no clear pose inside the search cap is left where it is (reported by the
    scorer, as before).

    ⚠ Runs ONLY on the non-converged exit, which is what keeps it free: measured
    over all 103 hand-authored reference specs, **every** unconstrained
    ``place_board`` converges (0 budget exhaustions), so the emitted corpus is
    byte-identical. Do not hoist this into the sweep loop.
    """
    if not refs:
        return
    step = cfg.grid_mm if cfg.grid_mm > 0 else 0.5
    xs = [positions[r][0] for r in refs if r in positions]
    ys = [positions[r][1] for r in refs if r in positions]
    if not xs:
        return
    # A part can always escape by clearing the current cluster bbox, so that span
    # (plus the widest courtyard) bounds the search — no arbitrary constant.
    widest = max(max(h) for h in half.values()) if half else 0.0
    cap = max(max(xs) - min(xs), max(ys) - min(ys)) + 2.0 * widest

    def _hits(ref: str, at: tuple[float, float]) -> bool:
        ahw, ahh = half[ref]
        for o in refs:
            if o == ref or o not in positions or (
                    sides is not None and sides.apart(ref, o)):
                continue
            ox = (ahw + half[o][0]) - abs(at[0] - positions[o][0])
            oy = (ahh + half[o][1]) - abs(at[1] - positions[o][1])
            if ox > 0.0 and oy > 0.0:
                return True
        # SR-3528: a pose in a rule area that bars the part is not clear either
        return keepouts is not None and keepouts.blocked(ref, at, positions)

    for ref in sorted(r for r in refs if r not in fixed and r in positions):
        if not _hits(ref, positions[ref]):
            continue
        x0, y0 = positions[ref]
        found = None
        k = 1
        while k * step <= cap + 1e-9 and found is None:
            d = k * step
            for ux, uy in ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0)):
                cand = (x0 + ux * d, y0 + uy * d)
                if ref in regions:
                    rect, (hw, hh) = regions[ref]
                    if _clamp_to_region(cand, rect, hw, hh) != cand:
                        continue    # would leave its keep-in box
                if not _hits(ref, cand):
                    found = cand
                    break
            k += 1
        if found is not None:
            positions[ref] = found


def _min_clear_slide(m_pads, avoid, clearance, *, cap_mm, step):
    """Smallest axis-aligned ``(dx, dy)`` that makes every pad in ``m_pads`` clear
    every DIFFERENT-net pad in ``avoid`` by ``clearance``. Both are ``[(net, rect)]``
    in world coords (``rect`` = ``(x0, y0, x1, y1)``). Returns ``(0.0, 0.0)`` when
    already clear, ``None`` when no clear pose exists within ``cap_mm``. Same-net
    pads (e.g. both GND) may abut. Searches +x/−x/+y/−y, smallest |offset| first."""
    def clears(dx: float, dy: float) -> bool:
        for nm, r in m_pads:
            pr = (r[0] + dx, r[1] + dy, r[2] + dx, r[3] + dy)
            for no, ar in avoid:
                if nm is not None and nm == no:
                    continue
                if geom.rect_gap(pr, ar) < clearance - 1e-9:
                    return False
        return True

    if clears(0.0, 0.0):
        return (0.0, 0.0)
    best = None
    for ux, uy in ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0)):
        k = 1
        while k * step <= cap_mm + 1e-9:
            d = k * step
            if clears(ux * d, uy * d):
                if best is None or d < best[0]:
                    best = (d, ux * d, uy * d)
                break
            k += 1
    return (best[1], best[2]) if best else None


def _resolve_pad_shorts(
    parts: list[PartSpec],
    by_ref: dict,
    positions: dict[str, tuple[float, float]],
    rotations: dict[str, float],
    nets,
    *,
    pinned: frozenset[str],
    clearance: float = geom.COURTYARD_CLEARANCE_MM,
    cap_mm: float = 5.0,
    step: float = 0.05,
) -> list[str]:
    """Final manufacturability guard: slide apart any DIFFERENT-net pad OVERLAP.

    The multi-rail recipes fan a whole channel's parts onto one IC edge; when that
    row overflows (the ``side_hint row ... overflows the courtyard corners`` warning)
    the packer relaxes the overflow and a companion's pad can land ON an adjacent
    different-net IC pad — or on another overflowed companion. That is a hard DRC
    short the courtyard legalizer misses: a frozen output-cap row can't be pushed,
    and the 0.5 mm grid snap re-collides a part the legalizer had just cleared. This
    pass runs LAST, on the fully-settled geometry: for every pair of parts whose
    pads overlap on different nets, slide the *movable* part (the one not in
    ``pinned`` — anchor ICs and frozen rows stay put) to the nearest axis-aligned
    pose that clears EVERY other part's different-net pads by ``clearance`` (global,
    so a move never trades one short for another).

    Strictly a no-op unless different-net pads are in CONTACT — sharing copper
    or butted with no board between them (:func:`pad_clash.pad_contact` on the
    pads as emitted: a roundrect's rounded corners, a round land, a turned
    pad; SR-2032 — this compared pad bounding rectangles, and so warned
    ``pinned pad-overlaps (review): J1/C1`` for a round header land whose
    square met a chip pad its copper was 0.37 mm from) — so every board that
    already places short-free is byte-identical. KiCad reports a cross-net
    touch as ``shorting_items`` (measured, SR-2009), the same as an overlap. The
    slide itself still clears by pad rectangles, which is at least the shape.
    Returns a list of human-readable notes (resolved / unresolvable) for the
    placer report.
    """
    net_of: dict[tuple, str] = {}
    nets_of_ref: dict[str, set] = {}
    for n in (nets or ()):
        for (r, pd) in n.nodes:
            net_of[(r, str(pd))] = n.name
            nets_of_ref.setdefault(r, set()).add(n.name)

    def pad_rects(ref: str):
        """[(pad, net, rect)] for ``ref`` at its current pose (skips unknown sizes)."""
        part = by_ref.get(ref)
        if part is None or ref not in positions:
            return []
        rot = rotations.get(ref, part.rotation_deg)
        out = []
        for pad, pc in geom.pad_world_positions(
                part, at=positions[ref], rot_deg=rot).items():
            r = geom.pad_rect_world(part, pad, pc, rot)
            if r is not None:
                out.append((str(pad), net_of.get((ref, str(pad))), r))
        return out

    def pad_shapes(ref: str):
        """[(net, (core, radius))] — the pads as emitted (SR-2032), at the current pose."""
        part = by_ref.get(ref)
        if part is None or ref not in positions:
            return []
        rot = rotations.get(ref, part.rotation_deg)
        return [(net_of.get((ref, name)), (core, r)) for name, core, r
                in pad_clash.pad_shapes_world(part, at=positions[ref], rot=rot)]

    refs = [p.ref for p in parts if p.ref in positions]
    sides = side_map(parts)

    def diff_net_overlaps() -> list[tuple[str, str]]:
        """Pairs with different-net pads in contact (shared copper or butted)."""
        bad = []
        shapes = {r: pad_shapes(r) for r in refs}
        for i in range(len(refs)):
            ri = refs[i]
            ra = shapes[ri]
            for j in range(i + 1, len(refs)):
                rj = refs[j]
                if sides is not None and sides.apart(ri, rj):
                    continue
                rb = shapes[rj]
                if any(na != nb and pad_clash.pad_contact(sa, sb) != pad_clash.APART
                       for na, sa in ra for nb, sb in rb):
                    bad.append((ri, rj))
        return bad

    pairs = diff_net_overlaps()
    if not pairs:
        return []                       # fast path: short-free ⇒ byte-identical

    def movable_of(a: str, b: str):
        """The part to slide (the other is held). ``None`` if both are pinned."""
        a_pin, b_pin = a in pinned, b in pinned
        if a_pin and b_pin:
            return None
        if a_pin:
            return b
        if b_pin:
            return a
        # neither pinned: move the smaller part (companion before IC), ref-tie.
        def key(r):
            part = by_ref[r]
            _off, (hw, hh) = _part_center_half(     # SR-1901: the real area
                part, rotations.get(r, part.rotation_deg))
            return (hw * hh, r)
        return max((a, b), key=key)

    def slide_clear(m: str) -> bool:
        """Slide ``m`` to the nearest axis-aligned pose that clears EVERY other
        part's different-net pads by ``clearance``. The test is global (not just the
        triggering partner) so a move never trades one short for another or
        oscillates a boxed-in part. Returns False (and leaves ``m`` put) when no
        clear pose exists within ``cap_mm`` — an honestly-reported boxed-in residual."""
        m_pads = [(nt, r) for _, nt, r in pad_rects(m)]
        if not m_pads:
            return True
        avoid = [(nb, r) for ref in refs
                 if ref != m and not (sides is not None and sides.apart(m, ref))
                 for _, nb, r in pad_rects(ref)]
        mv = _min_clear_slide(m_pads, avoid, clearance, cap_mm=cap_mm, step=step)
        if mv is None:
            return False
        positions[m] = (positions[m][0] + mv[0], positions[m][1] + mv[1])
        return True

    resolved: set[tuple[str, str]] = set()
    pinned_pairs: set[tuple[str, str]] = set()
    stuck: set[str] = set()
    for _ in range(8):                  # sweeps absorb cascades onto third parts
        pairs = diff_net_overlaps()
        if not pairs:
            break
        progressed = False
        for a, b in pairs:
            m = movable_of(a, b)
            if m is None:
                pinned_pairs.add(tuple(sorted((a, b))))
                continue
            if m in stuck:
                continue                # already proven boxed-in this run
            if slide_clear(m):
                resolved.add(tuple(sorted((a, b))))
                progressed = True
            else:
                stuck.add(m)
        if not progressed:
            break

    notes: list[str] = []
    if resolved:
        notes.append("resolved pad-shorts: "
                     + ", ".join(f"{a}/{b}" for a, b in sorted(resolved)))
    # Re-derive the truly-unresolved set from final geometry (a pair counted as
    # resolved in an early sweep may have been re-touched; trust the geometry).
    leftover = diff_net_overlaps()
    actionable = [(a, b) for a, b in leftover
                  if tuple(sorted((a, b))) not in pinned_pairs]
    if actionable:
        notes.append("UNRESOLVED pad-shorts (boxed-in, movable but no clear pose): "
                     + ", ".join(f"{a}/{b}" for a, b in actionable))
    pinned_left = [(a, b) for a, b in leftover
                   if tuple(sorted((a, b))) in pinned_pairs]
    if pinned_left:
        # Both parts frozen (anchor IC / hot-loop tight tuck): cross-net copper in
        # contact on the emitted pads (SR-2032: judged on the pad shapes, so no
        # longer a bounding-rectangle graze) — recorded for review, not warned
        # (the recipe froze the pair deliberately).
        notes.append("pinned pad-overlaps (review): "
                     + ", ".join(f"{a}/{b}" for a, b in pinned_left))
    return notes


def _resolve_cluster_clearances(
    parts: list[PartSpec],
    by_ref: dict,
    positions: dict[str, tuple[float, float]],
    rotations: dict[str, float],
    nets,
    *,
    movable: frozenset[str],
    clearance: float,
    cap_mm: float = 1.0,
    step: float = 0.025,
) -> list[str]:
    """Nudge frozen half-bridge cluster members off a sub-clearance graze.

    The commutation-loop seating (``_place_half_bridges``) packs the boot cap at the
    controller boot pin and the inductor on the FET switch node, then grid-snaps them
    — which can land a pad a hair (< design clearance, but not overlapping) from an
    adjacent different-net pad (tps59124 C5[VBST1]/U1[DRVH1], L1/L2[LL] vs the FET
    tab). Those parts are FROZEN, so the legalizer never re-opens the graze; this
    final pass nudges them clear. Only ``movable`` refs (the half-bridge frozen set)
    move — the controller and FETs stay put; the move is the minimum that restores
    ``clearance`` against every other part's different-net pads. No-op when every
    member already clears ⇒ a board with no half-bridge (every gold) is byte-identical.
    Returns notes for the placer report.
    """
    net_of = {(r, str(pd)): n.name for n in (nets or ()) for (r, pd) in n.nodes}

    def pad_rects(ref: str):
        part = by_ref.get(ref)
        if part is None or ref not in positions:
            return []
        rot = rotations.get(ref, part.rotation_deg)
        out = []
        for pad, pc in geom.pad_world_positions(
                part, at=positions[ref], rot_deg=rot).items():
            r = geom.pad_rect_world(part, pad, pc, rot)
            if r is not None:
                out.append((net_of.get((ref, str(pad))), r))
        return out

    refs = [p.ref for p in parts if p.ref in positions]
    sides = side_map(parts)
    nudged: list[str] = []
    for _ in range(4):                  # sweeps absorb a member nudged onto another
        moved_any = False
        for m in sorted(movable):
            m_pads = pad_rects(m)
            if not m_pads:
                continue
            avoid = [(nb, r) for ref in refs
                     if ref != m and not (sides is not None and sides.apart(m, ref))
                     for nb, r in pad_rects(ref)]
            mv = _min_clear_slide(m_pads, avoid, clearance, cap_mm=cap_mm, step=step)
            if mv is None or (abs(mv[0]) < 1e-9 and abs(mv[1]) < 1e-9):
                continue                # already clear, or boxed-in (leave honest)
            positions[m] = (positions[m][0] + mv[0], positions[m][1] + mv[1])
            nudged.append(m)
            moved_any = True
        if not moved_any:
            break
    return (["cluster-clearance nudged: " + ", ".join(sorted(set(nudged)))]
            if nudged else [])


# SR-337 M3: per-side courtyard inflation reserved for silkscreen labels under
# density='spaced' / silk_room. Sized from the emitter's silk ref-text box —
# ``pcb_writer._REF_TEXT_SIZE_MM`` (1.0 mm glyph) + 2×``_REF_TEXT_THICK_MM``
# (0.15 mm stroke) ≈ 1.3 mm — so a refdes placed just outside a part's
# courtyard clears its neighbour. Defined here (not imported) to avoid a
# board_placer→pcb_writer→board_placer import cycle; kept in sync with those
# constants by this comment.
_SILK_ROOM_MM = 1.0 + 2 * 0.15  # = 1.3 mm


def _silk_room_inflation(circuit: CircuitSpec) -> float:
    """Extra per-side placement-courtyard clearance to reserve for silkscreen.

    Returns :data:`_SILK_ROOM_MM` when the circuit's ``placement_prefs`` ask for
    ``density == "spaced"`` OR ``silk_room`` is set, else ``0.0`` (byte-identical
    with the pre-SR-337 compact placement). ``density == "compact"`` without
    ``silk_room`` returns ``0.0`` — compact deliberately packs tight.
    """
    prefs = getattr(circuit, "placement_prefs", None)
    if prefs is None:
        return 0.0
    if prefs.silk_room or prefs.density == "spaced":
        return _SILK_ROOM_MM
    return 0.0


def _resolve_routing_channel(circuit: CircuitSpec, cfg: BoardPlacerConfig) -> float:
    """Per-side routing-clearance margin to grow onto each placement courtyard.

    An explicit ``cfg.routing_channel_mm`` wins. Otherwise, when the spec carries
    a ``board`` block, derive it from the resolved design rules so the channel
    tracks the actual netclass: ``clearance + track/2`` opens exactly one
    ``(clearance + track + clearance)`` routing channel between two adjacent
    courtyards. With no board (hand specs), fall back to the generic default.
    """
    if cfg.routing_channel_mm is not None:
        return max(0.0, cfg.routing_channel_mm)
    board = getattr(circuit, "board", None)
    if board is not None:
        from silkrein.core.authoring.board_spec import resolve_design_rules
        dr = resolve_design_rules(board)
        clr = dr.default_clearance_mm or 0.15
        trk = dr.default_track_width_mm or 0.2
        return clr + trk / 2.0
    return _DEFAULT_ROUTING_CHANNEL_MM


def _courtyard_bbox(parts, positions, rotations) -> tuple[float, float, float, float]:
    xs0, ys0, xs1, ys1 = [], [], [], []
    for p in parts:
        x0, y0, x1, y1 = geom.courtyard_rect_world(
            p, at=positions[p.ref], rot_deg=rotations.get(p.ref, p.rotation_deg))
        xs0.append(x0); ys0.append(y0); xs1.append(x1); ys1.append(y1)
    return (min(xs0), min(ys0), max(xs1), max(ys1))


def _compute_outline(board, parts, positions, rotations):
    """Board outline for the current placement: an explicit ``board.size_mm``
    box (parts shifted so their courtyard bbox sits at ``origin_mm`` — mutates
    ``positions``), else a tight courtyard bbox. Returns the ``(x0,y0,x1,y1)``
    outline.
    """
    if board is not None and board.size_mm is not None:
        ox, oy = board.origin_mm
        bw, bh = board.size_mm
        bb = _courtyard_bbox(parts, positions, rotations)
        dx, dy = ox - bb[0], oy - bb[1]
        for r in list(positions):
            positions[r] = (positions[r][0] + dx, positions[r][1] + dy)
        return (ox, oy, ox + bw, oy + bh)
    return _courtyard_bbox(parts, positions, rotations)


def outline_as_drawn(p) -> tuple[float, float, float, float]:
    """The outline the cascade's pass ``p`` is judged against. One nobody asked for is drawn
    round the parts where they end, so a part moved past it after it was fitted (the
    capacitors of a converter seated again, #1261) is not off the board."""
    if p.expl is not None:
        return p.outline
    fit, was = _courtyard_bbox(p.parts, p.positions, p.rotations), p.outline
    past = fit[0] < was[0] or fit[1] < was[1] or fit[2] > was[2] or fit[3] > was[3]
    return fit if past else was

