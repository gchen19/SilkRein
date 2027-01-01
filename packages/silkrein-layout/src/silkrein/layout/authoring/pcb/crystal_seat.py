"""SR-2848 — seat a crystal at the IC pin pair it oscillates.

SR-2829 anchored a crystal's load caps to the crystal, but the crystal itself
still landed wherever the cascade packed it: on the stripped SR-2549 fixtures
``bga100_stm32f103``'s Y1 sat 17-18 mm from the OSC_IN / OSC_OUT balls, and its
caps followed it. A ``Y*`` part whose two signal pads each share a net with a
pin of ONE IC is now seated between that pin pair — before the load caps are
seated, since they anchor to the crystal.

The seat follows SR-2829's rule: it is taken only where it is legal as the board
stands (the crystal's bare courtyard clear of every other part's inflated box
and inside its keep-in region), and no other part moves for it. Candidate
origins lie on the placer grid (so the later grid snap leaves them alone)
within :data:`_SEARCH_RADIUS_MM` of the pin pair's midpoint, in all four
rotations; the legal one with the shortest longer pad-to-pin leg wins, and only
if it beats the crystal's legalized pose. A seat may not reach past the other
parts' bounding box either — it would grow the board outline. A spec with any relative (recipe)
anchor is skipped wholesale, as ``infer_decouples`` is.

#376: a leg whose net carries no IC pin is followed through one two-pin series
part (the damping resistor on XOUT: ``rp2040_min``'s Y1 -> R1 -> U1.21) to the
pin behind it, and the crystal is seated at that pin pair by the same rules. The
series part itself is anchored next to the IC pin through SR-2829's soft
relative anchor (``companion_infer``, kind ``"series"``) and seated after the
crystal, as its load caps are.
"""
from __future__ import annotations

import contextlib
import math
import re

from .decap_infer import _natural
from .placer_anchor_geom import _is_ground_net

_SEARCH_RADIUS_MM = 8.0
# #42: what :func:`legalize_with_preseat` may add to HPWL to get a crystal closer
# to its pins (the owner's bound).
_MAX_HPWL_COST = 0.02
# #376: a series part a crystal leg may be followed through to its IC pin.
_SERIES_RE = re.compile(r"(R|FB|L)\d")


def infer_crystal_anchors(parts, nets, constraints) -> dict[str, tuple]:
    """``{Y_ref: (ic_ref, ((y_pad, ic_pad), (y_pad, ic_pad)))}`` — a crystal
    whose two non-ground pads each reach a pin of the same IC: on the pad's own
    net, or (#376) through one two-pin series part when that net carries no IC
    pin at all (:func:`infer_crystal_series` names the part)."""
    return {y: (u, pairs) for y, (u, pairs, _via) in _crystal_legs(parts, nets,
                                                                  constraints).items()}


def infer_crystal_series(parts, nets, constraints) -> dict[str, tuple[str, str, str]]:
    """#376: ``{series_ref: (Y_ref, ic_ref, ic_pad)}`` — the damping resistor
    (or bead / inductor) a seated crystal reaches its IC pin through."""
    out: dict[str, tuple[str, str, str]] = {}
    for y, (u, pairs, via) in _crystal_legs(parts, nets, constraints).items():
        for (_yp, upad), r in zip(pairs, via, strict=True):
            if r is not None:
                out[r] = (y, u, upad)
    return out


def _crystal_legs(parts, nets, constraints) -> dict[str, tuple]:
    """``{Y_ref: (ic_ref, pairs, via)}``; ``via`` names each leg's series part
    (``None`` for a leg wired straight to the pin)."""
    fixed = getattr(constraints, "fixed", None) or {}
    if any(getattr(c, "relative_to", None) for c in fixed.values()):
        return {}
    pins_of: dict[str, list[tuple[str, str]]] = {}
    nodes_of: dict[str, list[tuple[str, str]]] = {}
    for n in nets:
        for r, pd in n.nodes:
            nodes_of.setdefault(str(r), []).append((str(pd), n.name))
            if not _is_ground_net(n.name):
                pins_of.setdefault(str(r), []).append((str(pd), n.name))
    by_net = {n.name: n for n in nets}
    by_ref = {p.ref: p for p in parts}
    out: dict[str, tuple] = {}
    for ref in sorted(by_ref, key=_natural):
        if not ref.startswith("Y") or ref in fixed:
            continue
        sig = pins_of.get(ref, [])
        if len(sig) != 2 or sig[0][1] == sig[1][1]:
            continue
        own = {net for _pad, net in sig}
        legs = [_leg_pins(ref, net, own, by_net, by_ref, nodes_of, fixed) for _pad, net in sig]
        hit = _shared_ic(sig, legs)
        if hit is not None:
            out[ref] = hit
    return out


def _ic_pins(net, by_ref) -> dict[str, str]:
    pins: dict[str, str] = {}
    for node, pd in net.nodes:
        r = str(node)
        if r.startswith("U") and r in by_ref:
            pins.setdefault(r, str(pd))
    return pins


def _leg_pins(y_ref, net_name, own, by_net, by_ref, nodes_of, fixed):
    """``({ic_ref: ic_pad}, via)`` for one crystal leg: the IC pins on the net,
    else those one two-pin series part (R / FB / L, unpinned, its other pad on a
    non-ground net that is not the crystal's other leg — a feedback resistor
    across the crystal is no series part) away. A leg wired to a pin is never
    followed further, so a directly wired crystal is inferred as before #376."""
    pins = _ic_pins(by_net[net_name], by_ref)
    if pins:
        return pins, None
    for node in sorted({str(r) for r, _pd in by_net[net_name].nodes}, key=_natural):
        if (node == y_ref or node in fixed or node not in by_ref
                or not _SERIES_RE.match(node)):
            continue
        mine = nodes_of.get(node, [])
        far = [nm for _pd, nm in mine if nm != net_name]
        if (len(mine) != 2 or len(far) != 1 or _is_ground_net(far[0])
                or far[0] in own):
            continue
        pins = _ic_pins(by_net[far[0]], by_ref)
        if pins:
            return pins, node
    return {}, None


def _shared_ic(sig, legs):
    """The first IC (natural order) with a pin on both legs."""
    (pa, va), (pb, vb) = legs
    common = sorted(set(pa) & set(pb), key=_natural)
    if not common:
        return None
    u = common[0]
    return u, ((sig[0][0], pa[u]), (sig[1][0], pb[u])), (va, vb)


def seat_oscillators(parts, nets, constraints, by_ref, positions, rotations, half,
                     cfg, *, channel_mm: float = 0.0, skip=frozenset(), boxes):
    """Seat SR-2829's reset / enable caps, then the crystals, then their load
    caps; returns ``(companions kept, crystals seated)``. Mutates ``positions``
    / ``rotations`` / ``half`` and the
    ``boxes = (box_half, offsets, regions)`` dicts.

    A crystal's own load caps do not block its seat — they are re-seated next
    to it straight after. Should one of them then find no legal seat and be left
    under the crystal, the whole pass is undone and re-run with the caps as
    obstacles, so the result is never worse than a declined seat."""
    from .companion_infer import infer_companion_anchors, place_inferred_companions
    inferred = infer_companion_anchors(parts, nets, constraints)
    loads = {c: v[1] for c, v in inferred.items() if v[0] == "crystal" and c not in skip}
    # #376: a crystal's series resistor is seated after it, as its load caps are.
    loads.update({c: v[0] for c, v in infer_crystal_series(parts, nets, constraints).items()
                  if c in inferred and inferred[c][0] == "series" and c not in skip})
    others = frozenset(inferred) - frozenset(loads)
    state = (positions, rotations, half, *boxes)
    saved = [dict(d) for d in state]

    def companions(also_skip):
        return place_inferred_companions(parts, nets, constraints, by_ref, positions,
                                         rotations, half, cfg, channel_mm=channel_mm,
                                         skip=frozenset(skip) | also_skip, boxes=boxes)

    def run(ignore):
        # reset / enable caps first: the crystal must not take the spot by
        # the reset ball SR-2829 seats them in; then the crystal; then its caps.
        kept = companions(frozenset(loads))
        ys = seat_crystals(parts, nets, constraints, by_ref, positions, rotations,
                           cfg, skip=skip, boxes=(*boxes, half), channel_mm=channel_mm,
                           ignore=ignore)
        kept.update(companions(others))
        return kept, ys

    kept, ys = run(frozenset(loads))
    if any(y in ys and c not in kept and _under(c, y, by_ref, positions, rotations, boxes)
           for c, y in loads.items()):
        for d, old in zip(state, saved, strict=True):
            d.clear()
            d.update(old)
        kept, ys = run(frozenset())
    return kept, ys


def _under(cap, crystal, by_ref, positions, rotations, boxes) -> bool:
    """True when ``cap`` (as it stands) overlaps ``crystal``'s bare courtyard."""
    from . import footprint_geom as geom
    from .companion_infer import _rect, _seat_is_legal
    from .placer_constraints import _part_center_half
    box_half, offsets, _regions = boxes
    part = by_ref[crystal]
    off, (hw, hh) = _part_center_half(part, rotations.get(crystal, part.rotation_deg),
                                      geom.COURTYARD_CLEARANCE_MM)
    return not _seat_is_legal(crystal, _rect(positions[crystal], off, hw, hh),
                              {cap: positions[cap]}, box_half, offsets, {})


def seat_crystals(parts, nets, constraints, by_ref, positions, rotations, cfg, *,
                  skip=frozenset(), boxes, channel_mm: float = 0.0,
                  ignore=frozenset()) -> dict[str, dict]:
    """Seat every inferred crystal at its IC pin pair where legal (mutates
    ``positions`` / ``rotations`` and, on a quarter turn, the crystal's
    ``box_half`` / ``offsets`` / ``half`` entries; ``boxes`` is
    ``(box_half, offsets, regions, half)``). Parts in ``ignore`` do not block a
    seat. Returns ``{Y_ref: report row}`` for the crystals that moved."""
    seated: dict[str, dict] = {}
    for ref, (ic, pairs) in infer_crystal_anchors(parts, nets, constraints).items():
        if ref in skip or ref not in positions or ic not in positions:
            continue
        obstacles = {r: p for r, p in positions.items() if r not in ignore}
        row = _seat_one(ref, ic, pairs, by_ref, positions, rotations, cfg, boxes,
                        channel_mm, obstacles)
        if row is not None:
            seated[ref] = row
    return seated


def _legs(pads, pairs, ic_pads):
    return [math.dist(pads[y], ic_pads[u]) for y, u in pairs]


def _seat_one(ref, ic, pairs, by_ref, positions, rotations, cfg, boxes, channel_mm,
              obstacles, *, envelope: bool = True, must_beat: bool = True):
    from . import footprint_geom as geom
    from .companion_infer import _rect, _seat_is_legal
    from .placer_constraints import _part_center_half
    from .two_sides import in_the_way
    box_half, offsets, regions, half = boxes
    obstacles = in_the_way(obstacles, {ref}, by_ref)
    part, chip = by_ref[ref], by_ref[ic]
    try:
        ic_pads = geom.pad_world_positions(chip, at=positions[ic],
                                           rot_deg=rotations.get(ic, chip.rotation_deg))
        rot0 = rotations.get(ref, part.rotation_deg) or 0.0
        now = _legs(geom.pad_world_positions(part, at=positions[ref], rot_deg=rot0),
                    pairs, ic_pads)
        target = [ic_pads[u] for _y, u in pairs]
    except (KeyError, ValueError):
        return None
    clear = geom.COURTYARD_CLEARANCE_MM
    cands = []
    for k in range(4):
        rot = (rot0 + 90.0 * k) % 360.0
        local = geom.pad_world_positions(part, at=(0.0, 0.0), rot_deg=rot)
        if any(y not in local for y, _u in pairs):
            return None
        cands.extend(_ranked_origins(local, pairs, target, rot, cfg.grid_mm))
    cands.sort(key=lambda c: c[0])
    env = _envelope(ref, positions, box_half, offsets) if envelope else None
    for worst, org, rot in cands:
        if must_beat and worst >= max(now) - 1e-9:
            return None
        off, (hw, hh) = _part_center_half(part, rot, clear)
        mine = _rect(org, off, hw, hh)
        if (_inside(mine, env)
                and _seat_is_legal(ref, mine, obstacles, box_half, offsets, regions)):
            positions[ref], rotations[ref] = org, rot
            _refresh_box(part, rot0, rot, box_half, offsets, half, clear + channel_mm)
            after = _legs(geom.pad_world_positions(part, at=org, rot_deg=rot),
                          pairs, ic_pads)
            return {"ic": ic, "pins": [f"{ic}.{u}" for _y, u in pairs],
                    "before_mm": [round(d, 3) for d in now],
                    "after_mm": [round(d, 3) for d in after]}
    return None


def _envelope(ref, positions, box_half, offsets):
    """The bbox of every other part's box: the seat may not grow the board."""
    from .companion_infer import _rect
    rects = [_rect(p, offsets.get(r, (0.0, 0.0)), *box_half[r])
             for r, p in positions.items() if r != ref and r in box_half]
    if not rects:
        return None
    return (min(r[0] for r in rects), min(r[1] for r in rects),
            max(r[2] for r in rects), max(r[3] for r in rects))


def _inside(mine, env) -> bool:
    return env is None or (mine[0] >= env[0] and mine[1] >= env[1]
                           and mine[2] <= env[2] and mine[3] <= env[3])


def _ranked_origins(local, pairs, target, rot, grid):
    """``[(longer leg, origin, rot)]`` for grid origins near the pin pair."""
    (ya, _ua), (yb, _ub) = pairs
    # the origin that puts the pads' midpoint on the pins' midpoint
    mx = (target[0][0] + target[1][0] - local[ya][0] - local[yb][0]) / 2.0
    my = (target[0][1] + target[1][1] - local[ya][1] - local[yb][1]) / 2.0
    n = int(_SEARCH_RADIUS_MM / grid)
    gx, gy = round(mx / grid), round(my / grid)
    out = []
    for i in range(gx - n, gx + n + 1):
        for j in range(gy - n, gy + n + 1):
            org = (i * grid, j * grid)
            if math.hypot(org[0] - mx, org[1] - my) > _SEARCH_RADIUS_MM:
                continue
            worst = max(math.dist((org[0] + local[y][0], org[1] + local[y][1]), t)
                        for (y, _u), t in zip(pairs, target, strict=True))
            out.append((worst, org, rot))
    return out


def _refresh_box(part, rot0, rot, box_half, offsets, half, clearance_mm):
    """Keep the crystal's legalizer box true to its new rotation, so the load
    caps seated next are tested against where it really is. An origin-centred
    box (no ``offsets`` entry, :func:`_placement_boxes`) swaps its half-sizes
    on a quarter turn; an offset one is re-derived."""
    from .placer_constraints import _part_center_half
    ref = part.ref
    if ref in offsets:
        offsets[ref], box_half[ref] = _part_center_half(part, rot, clearance_mm)
    if round((rot - rot0) / 90.0) % 2:
        for d in (half, box_half if ref not in offsets else {}):
            if ref in d:
                hw, hh = d[ref]
                d[ref] = type(d[ref])((hh, hw))


def legalize_with_preseat(parts, nets, constraints, by_ref, positions, rotations, cfg, *,
                          run, fixed=frozenset(), skip=frozenset(), boxes,
                          channel_mm: float = 0.0):
    """SR-2879: legalize, and on a board with an inferred crystal also try the
    legalize with the crystal seated at its OSC pin pair FIRST; keep the trial
    only when it is no worse, or costs up to 2 % of HPWL and gets the crystal closer.

    The post-legalize seat (:func:`seat_oscillators`) can only use a gap the
    legalizer left, and the IC's decouplers usually ring the OSC balls by then.
    The trial seats each crystal before the legalize with only its IC and the
    ``fixed`` parts as obstacles, then pins the crystal AND its IC for the
    legalize, which packs everything else around the pair. Pinning the crystal
    alone does not work: the legalizer carries the IC away from it (bga100 Y1
    ended 10.8 mm from its balls).

    ``run(held)`` is the caller's legalize + companion seat with ``held``
    pinned, returning ``(companions kept, crystals seated)``. The trial arm is
    kept only when it keeps every companion seat the plain arm kept (SR-2829: on
    bga100 the re-packed board left the NRST cap no legal seat, 26 mm from its
    ball), its parts' bounding box (width, height) is no worse, and its HPWL is
    no worse, or worth it with the parts on the placement grid (:func:`_worth_it`);
    otherwise the plain arm stands, exactly as it was. ``boxes`` is
    ``(box_half, offsets, regions, half)``. Returns ``(seats, run's result)``;
    ``seats`` (``{Y_ref: report row}``, with ``hpwl_change_pct`` against the plain
    arm) is empty when the plain arm stands."""
    box_half, offsets, _regions, half = boxes
    state = (positions, rotations, box_half, offsets, half)
    saved = [dict(d) for d in state]
    plain_out = run(frozenset(fixed))
    crystals = infer_crystal_anchors(parts, nets, constraints) if cfg.infer_decouples else {}
    if not crystals:
        return {}, plain_out
    plain = [dict(d) for d in state]

    def on_grid():
        """HPWL and legs where the cascade's snap will put the parts: it moves a leg by more
        than a small gain is worth."""
        at = _snapped(positions, cfg.grid_mm, fixed)
        return (_hpwl(parts, nets, at, rotations), _longer_legs(crystals, by_ref, at, rotations))

    plain_key = _arm_key(parts, nets, positions, rotations, box_half, offsets)
    plain_hpwl, plain_legs = on_grid()
    _restore(state, saved)
    seats = _preseat(parts, nets, constraints, by_ref, positions, rotations, cfg,
                     fixed=fixed, skip=skip, boxes=boxes, channel_mm=channel_mm)
    if seats:
        held = _preseat_companions(parts, nets, constraints, by_ref, positions, rotations,
                                   cfg, fixed=fixed, skip=skip, boxes=boxes,
                                   channel_mm=channel_mm, seats=seats)
        out = run(frozenset(fixed) | held)
        key = _arm_key(parts, nets, positions, rotations, box_half, offsets)
        if (set(out[0]) >= set(plain_out[0])
                and all(k <= b + 1e-6 for k, b in zip(key[1:], plain_key[1:], strict=True))):
            hpwl, legs = on_grid()
            if key[0] <= plain_key[0] + 1e-6 or _worth_it(hpwl, plain_hpwl, plain_legs, legs):
                change = round(100.0 * (hpwl / plain_hpwl - 1.0), 2) if plain_hpwl else 0.0
                return {y: {**row, "hpwl_change_pct": change} for y, row in seats.items()}, out
    _restore(state, plain)
    return {}, plain_out


def _worth_it(hpwl, plain_hpwl, plain_legs, legs) -> bool:
    """#42: HPWL up to :data:`_MAX_HPWL_COST` worse than the plain arm's, where a crystal gets
    closer to its pins (by its longer leg) and none gets farther from them."""
    closer = [plain_legs[y] - leg for y, leg in legs.items()]
    return (hpwl <= plain_hpwl * (1.0 + _MAX_HPWL_COST) + 1e-6
            and max(closer, default=0.0) > 1e-6 and min(closer) >= -1e-6)


def _snapped(positions, grid, fixed) -> dict:
    """``positions`` with every part that is not ``fixed`` on the placement grid."""
    if grid <= 0:
        return dict(positions)
    return {r: (x, y) if r in fixed else (round(x / grid) * grid, round(y / grid) * grid)
            for r, (x, y) in positions.items()}


def _longer_legs(crystals, by_ref, positions, rotations) -> dict[str, float]:
    """``{Y_ref: the longer of its two pad-to-pin legs}`` of :func:`infer_crystal_anchors`'s
    crystals, as the parts stand."""
    from . import footprint_geom as geom

    def pads(ref):
        return geom.pad_world_positions(by_ref[ref], at=positions[ref],
                                        rot_deg=rotations.get(ref, by_ref[ref].rotation_deg))
    out = {}
    for y, (ic, pairs) in crystals.items():
        with contextlib.suppress(KeyError, ValueError):     # a net names a pad there is not
            out[y] = max(_legs(pads(y), pairs, pads(ic)))
    return out


def _preseat(parts, nets, constraints, by_ref, positions, rotations, cfg, *, fixed,
             skip, boxes, channel_mm) -> dict[str, dict]:
    """Seat each inferred crystal against its IC + ``fixed`` alone (no grow /
    beat-the-current-pose test: the legalize has not run yet)."""
    seats: dict[str, dict] = {}
    for ref, (ic, pairs) in infer_crystal_anchors(parts, nets, constraints).items():
        if ref in skip or ref in fixed or ref not in positions or ic not in positions:
            continue
        obstacles = {r: positions[r] for r in ({ic} | set(fixed)) if r in positions}
        row = _seat_one(ref, ic, pairs, by_ref, positions, rotations, cfg, boxes,
                        channel_mm, obstacles, envelope=False, must_beat=False)
        if row is not None:
            seats[ref] = row
    return seats


def _preseat_companions(parts, nets, constraints, by_ref, positions, rotations, cfg, *,
                        fixed, skip, boxes, channel_mm, seats) -> frozenset:
    """Seat SR-2829's companions (reset / enable caps, load caps) next to the
    pre-seated crystals and their ICs, against those parts alone, so the trial
    legalize keeps their seats too; returns everything the trial pins."""
    from .companion_infer import infer_companion_anchors, place_inferred_companions
    box_half, offsets, regions, half = boxes
    held = set(seats) | {r["ic"] for r in seats.values()}
    comps = {c for c, v in infer_companion_anchors(parts, nets, constraints).items()
             if v[1] in held and c not in skip and c in positions}
    sub = {r: positions[r] for r in held | set(fixed) | comps if r in positions}
    kept = place_inferred_companions(parts, nets, constraints, by_ref, sub, rotations,
                                     half, cfg, channel_mm=channel_mm, skip=skip,
                                     boxes=(box_half, offsets, regions))
    for c in kept:
        positions[c] = sub[c]
    return frozenset(held | set(kept))


def _restore(state, saved) -> None:
    for d, old in zip(state, saved, strict=True):
        d.clear()
        d.update(old)


def _hpwl(parts, nets, positions, rotations) -> float:
    from .board_score import board_hpwl
    return board_hpwl(parts, positions, rotations, nets)


def _arm_key(parts, nets, positions, rotations, box_half, offsets):
    """``(HPWL, bbox width, bbox height)`` of a legalized, companion-seated arm."""
    env = _envelope(None, positions, box_half, offsets)
    return (_hpwl(parts, nets, positions, rotations),
            env[2] - env[0], env[3] - env[1])
