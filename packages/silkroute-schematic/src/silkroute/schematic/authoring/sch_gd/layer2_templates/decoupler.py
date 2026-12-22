"""Decoupling-cap motif (migration Step 5b).

Places each bypass cap tight against the SPECIFIC power pin it decouples, on
that pin's outward side, GND-pin-down — matching the hand-authored references
(caps in a row at the regulator/MCU power pins) instead of the generic placer's
scatter. The cap connects through the power net (rail + GND power symbols), so
this primitive emits only POSITIONS (no wires, no handled nets).

Wraps the proven production logic: ``decoupler_snap.snap_decouplers_to_consumers``
(pin-aware K11 — each cap at its Vcc pin, siblings fanned) + ``decoupler_orientations``
(perpendicular-to-wire, GND down). Runs post-placement so it binds to the chip's
final pin positions.
"""

from __future__ import annotations

import dataclasses
import math
from dataclasses import replace

from silkroute.core.authoring.pcb.spec_model import layout_group_of

from ...sch.geometry import body_world_bbox, pin_outward_unit, pin_world_position
from .._util import _lib_id, _snap_grid
from ..ir import Axis as _Axis
from ..ir import LocalLayout, PinRef
from .primitive import Match, Primitive, TemplateContext, register

_GRID_MM = 1.27


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


class DecouplerPrimitive:
    """Bypass/decoupling cap placed local to its power pin (GND down)."""

    name = "decoupler"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

        from ...sch.geometry import body_world_bbox
        from ...sch.placement.decoupler_snap import (
            _looks_like_decoupler,
            align_decoupler_signal_pins,
            decoupler_orientations,
            snap_decouplers_to_consumers,
        )

        parts = ctx.part_at
        nets = list(getattr(ctx.circuit, "nets", []) or [])
        refs = list(parts)
        if not refs:
            return []

        # Scratch positions (the snap mutates these) seeded from the final placement.
        positions = {r: [parts[r].at_mm[0], parts[r].at_mm[1]] for r in refs}
        he: dict[str, tuple[float, float]] = {}
        for r in refs:
            p = parts[r]
            lib = p.symbol or default_symbol_for(p.ref, p.footprint)
            try:
                bx0, by0, bx1, by1 = body_world_bbox(p, lib, ctx.catalog)
                he[r] = ((bx1 - bx0) / 2.0, (by1 - by0) / 2.0)
            except Exception:
                he[r] = (2.5, 2.5)

        # Pin-aware K11 snap (in place), then GND-down orientation on the result.
        # stable_order=True → deterministic consumer choice (reproducible output).
        snap_decouplers_to_consumers(
            positions, refs, parts, nets, {}, half_extents=he, catalog=ctx.catalog,
            stable_order=True, fan_out=getattr(ctx, "fan_out_decaps", False),
        )
        placed = {
            r: dataclasses.replace(parts[r], at_mm=(positions[r][0], positions[r][1]))
            for r in refs
        }
        rots = decoupler_orientations(placed, nets, ctx.catalog)

        # Oscillator load caps are owned by the oscillator template (tight motif
        # parallel to the crystal legs) — exclude them from signal-pin alignment.
        osc_caps: set[str] = set()
        try:
            from ...sch.oscillator_template import detect_oscillator_motifs
            for m in detect_oscillator_motifs(ctx.circuit, ctx.catalog):
                osc_caps |= {m.cap_in_ref, m.cap_out_ref}
        except Exception:
            pass
        # Subsystem-title strips — a cap shifted onto one would put its power
        # glyph on the title (HARD). Match the serializer's geometry: the title
        # sits ABOVE the body bbox at (y0 - MARGIN - TITLE_HEIGHT .. y0 - MARGIN),
        # NOT inside the body top — guarding the body-top strip misses the real
        # title entirely (the mcu/four_sided HARD). See emit._faithful_title.
        title_boxes: list[tuple] = []
        try:
            from ...sch.emit import (
                SUBSYSTEM_BOX_MARGIN,
                SUBSYSTEM_TITLE_HEIGHT,
                compute_subsystem_bboxes,
            )
            mgn, th = SUBSYSTEM_BOX_MARGIN, SUBSYSTEM_TITLE_HEIGHT
            for _name, (x0, y0, x1, _y1) in compute_subsystem_bboxes(
                    parts, ctx.catalog).items():
                title_boxes.append((x0 - mgn, y0 - mgn - th, x1 + mgn, y0 - mgn))
        except Exception:
            pass
        # Slide each cap so its SIGNAL pin lines up with the bypassed pin (straight
        # stub, no up-and-over rake) — gold-faithful (C5.1 dy≈0), guarded so it
        # can't slide a glyph onto a title and gated by the snap's outward-fan
        # de-collision downstream (which only moves caps along outward, preserving
        # this transverse alignment).
        aligned: dict = {}
        if getattr(ctx, "align_decap_pins", False):
            aligned = align_decoupler_signal_pins(
                placed, nets, ctx.catalog, rots,
                skip_refs=frozenset(osc_caps), title_boxes=tuple(title_boxes))

        exclude = getattr(ctx, "exclude_decaps", frozenset())
        # An un-roled GND cap on a filter node is not a bypass cap: decline it.
        from ..signal_cap import signal_path_caps
        guessed = [r for r in refs
                   if parts[r].role is None and _looks_like_decoupler(r, nets)]
        signal_caps = signal_path_caps(ctx.circuit, ctx.catalog, guessed)
        out: list[Match] = []
        for r in refs:
            if r in exclude:        # Scope E placed this cap against the mirrored pin
                continue
            p = parts[r]
            is_dec = (p.role == "decoupling"
                      or (p.role is None and r in guessed and r not in signal_caps))
            if not is_dec:
                continue
            pos = aligned.get(r, (positions[r][0], positions[r][1]))
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(r, ""),
                member_refs=(r,),
                meta={"pos": pos,
                      "rot": rots.get(r, p.rotation_deg)},
            ))
        return self._respect_align_groups(out, ctx, parts)

    @staticmethod
    def _respect_align_groups(out: list[Match], ctx: TemplateContext, parts) -> list[Match]:
        """SR-864: the snap is the measured destroyer of solver-level rows.

        The pin-aware K11 snap re-places each cap at ITS OWN power pin, which on
        a quad-decoupled MCU throws the five members of one rail bank onto four
        different sides of the chip — the row ``solve_layout`` had projected is
        gone before any metric sees it. Hand the proposal to ``align_groups``:
        a bank whose members the snap owns end-to-end translates as ONE row (the
        caps still fan along it), and a bank the snap owns only part of is
        declined outright with a ``diag`` entry naming it.

        No ``align_constraints`` (the default) ⇒ the proposal is returned
        unchanged, so the corpus emit is byte-identical.
        """
        cons = getattr(ctx, "align_constraints", ()) or ()
        if not cons:
            return out
        from ..align_groups import formed_groups, reconcile_group_moves
        pre = {r: (parts[r].at_mm[0], parts[r].at_mm[1]) for r in parts}
        groups = formed_groups(cons, pre)
        if not groups:
            return out
        proposed = {m.member_refs[0]: tuple(m.meta["pos"]) for m in out}
        fixed = reconcile_group_moves(
            pre, proposed, groups, owned=set(proposed),
            diag=getattr(ctx, "diag", None), component="decoupler",
            rule="align_group_snap")
        return [m if fixed[m.member_refs[0]] == tuple(m.meta["pos"])
                else dataclasses.replace(
                    m, meta={**m.meta, "pos": fixed[m.member_refs[0]]})
                for m in out]

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        ref = match.member_refs[0]
        px, py = match.meta["pos"]
        rot = float(match.meta["rot"])
        return LocalLayout(placed_parts={ref: ((_snap(px), _snap(py)), rot)})


_decoupler: Primitive = register(DecouplerPrimitive())


# --- Phase 2: decap de-collision (moved verbatim from glue.py) ----------------
# The cap-bank de-collision the de-collide stage runs after templates: spread
# same-pin sibling decaps along the bypassed pin's outward axis + evict any decap
# whose body intrudes into the consumer chip's pin field. Used by glue._run_once.

def _decoupler_outward_axes(
    parts: dict, cap_refs: list[str], circuit, catalog,
) -> dict[str, tuple[float, float, str, str]]:
    """``{cap_ref: (ox, oy, consumer, pad)}`` — the axis-quantized OUTWARD
    direction of the consumer power pin each decoupler bypasses (pointing
    chip → cap), tagged with WHICH consumer pin it is.

    Used by the de-collision to spread SAME-PIN sibling caps ALONG this axis
    (away from the chip edge) instead of down the pin column: two caps bypassing
    the SAME pin (bq25622 VBUS C1/C2) fan to the right, each staying in the pin's
    Y band, rather than one sliding down past SCL/SDA/STAT — which stranded C2
    far from VBUS and made its collector wire rake the pin stubs. Scoped to
    same-pin siblings ONLY (the (consumer, pad) tag): caps on DIFFERENT pins keep
    the original least-penetration de-collision, so the change can't perturb the
    routing of cross-pin cap pairs elsewhere (opamp Cvp/Cvn on V+/V-). Re-resolves
    the consumer the same way the snap does.
    """
    from ...sch.placement.decoupler_snap import (
        _pin_count_per_ref,
        _resolve_consumer,
        _shared_power_net,
        declared_consumer,
    )
    pin_counts = _pin_count_per_ref(circuit.nets)
    pbr = {p.ref: p for p in circuit.parts}
    out: dict[str, tuple[float, float, str, str]] = {}
    for r in cap_refs:
        part = parts.get(r)
        if part is None:
            continue
        try:
            consumer = _resolve_consumer(
                r, layout_group_of(part), circuit.nets,
                pin_counts, pbr, stable_order=True, catalog=catalog)
        except KeyError:
            continue
        if consumer is None or consumer not in parts:
            continue
        net = _shared_power_net(r, consumer, circuit.nets)
        if net is None:
            continue
        cx, cy = part.at_mm
        cpart = parts[consumer]
        # SR-2705: a cap that names its pin is tagged with THAT pin, not the nearest.
        dec = declared_consumer(r, circuit.nets, pbr)
        want_pad = dec[1] if dec is not None and dec[0] == consumer else None
        best = None
        for (rr, pad) in net.nodes:
            if rr != consumer or (want_pad is not None and str(pad) != want_pad):
                continue
            try:
                pw = pin_world_position(cpart, pad, catalog)
                ax, ay = pin_outward_unit(cpart, pad, catalog)
            except Exception:
                continue
            d = math.hypot(pw[0] - cx, pw[1] - cy)
            if best is None or d < best[0]:
                best = (d, ax, ay, str(pad))
        if best is None:
            continue
        _d, ax, ay, pad = best
        oxy = ((1.0 if ax >= 0 else -1.0, 0.0) if abs(ax) >= abs(ay)
               else (0.0, 1.0 if ay >= 0 else -1.0))
        out[r] = (oxy[0], oxy[1], consumer, pad)
    return out


def _align_locks(parts: dict, align_constraints) -> dict:
    """SR-864: ``{ref: {axis, …}}`` for the alignment groups currently HOLDING in
    ``parts``. Empty constraints ⇒ empty dict ⇒ every caller's pre-SR-864 path."""
    if not align_constraints:
        return {}
    from ..align_groups import formed_groups, locked_axes
    return locked_axes(formed_groups(
        align_constraints,
        {r: (p.at_mm[0], p.at_mm[1]) for r, p in parts.items()}))


def _push_pair_along(parts: dict, ra: str, rb: str, axis: str,
                     ox: float, oy: float) -> None:
    """SR-864: split an overlapping cap pair symmetrically along ONE axis — the
    free axis of whichever of them holds an alignment row. Same halves-and-grid
    arithmetic as the least-penetration branches, with the axis chosen for it."""
    ax, ay = parts[ra].at_mm
    bx, by = parts[rb].at_mm
    if axis == "x":
        d = max(_GRID_MM, _snap_grid(ox / 2.0))
        sgn = 1.0 if bx >= ax else -1.0
        parts[ra] = replace(parts[ra], at_mm=(_snap_grid(ax - sgn * d), ay))
        parts[rb] = replace(parts[rb], at_mm=(_snap_grid(bx + sgn * d), by))
    else:
        d = max(_GRID_MM, _snap_grid(oy / 2.0))
        sgn = 1.0 if by >= ay else -1.0
        parts[ra] = replace(parts[ra], at_mm=(ax, _snap_grid(ay - sgn * d)))
        parts[rb] = replace(parts[rb], at_mm=(bx, _snap_grid(by + sgn * d)))


def _align_forced_axis(lock: dict, ra: str, rb: str, diag, noted: set):
    """SR-864: which axis (if any) an alignment group forces a de-collision onto.

    ``"x"``/``"y"`` — one of the pair holds a group's shared coordinate on the
    OTHER axis, so the push must run along the row. ``"decline"`` — the two are
    locked on different axes and there is no free axis left. ``None`` — nothing
    is locked, and the caller keeps its original outward/least-penetration
    choice. Records the decision once per pair.
    """
    both = lock.get(ra, frozenset()) | lock.get(rb, frozenset())
    if not both:
        return None
    first = (diag is not None and (ra, rb) not in noted)
    if first:
        noted.add((ra, rb))
    if len(both) > 1:
        if first:
            diag.record(
                component="decoupler_decollide", subject=f"{ra}/{rb}",
                decision="declined", rule="align_group_spread",
                rationale=(f"{ra} and {rb} are locked on different "
                           f"alignment axes ({sorted(a.value for a in both)}); "
                           f"no free axis to de-collide on, so the overlap is "
                           f"left to a later pass"))
        return "decline"
    axis = next(iter(both))
    if first:
        diag.record(
            component="decoupler_decollide", subject=f"{ra}/{rb}",
            decision="constrained", rule="align_group_spread",
            rationale=(f"de-collided along "
                       f"{'x' if axis is _Axis.Y else 'y'} only — one of them "
                       f"holds an alignment group's shared {axis.value}"))
    return "x" if axis is _Axis.Y else "y"


def _spread_decoupler_caps(
    parts: dict, cap_refs: list[str], halves: dict, *, pad: float = 0.0,
    iters: int = 60,
    outward: dict[str, tuple[float, float, str, str]] | None = None,
    align_constraints=(), diag=None,
) -> int:
    """Push decoupler caps apart so their ANNOTATION-aware bboxes don't overlap.

    The pin-aware snap fans same-pin siblings by a fixed 5 mm and does NO
    cross-net de-collision, so caps stack tighter than their Reference/Value
    text envelopes (``label_aware`` half ≈ 6.8 mm in Y vs ≈0.8 mm body half) —
    their annotations then collide with neighbor cap bodies and each other, and
    different-net caps can even land identically (dual_ldo C2/C3). That is the
    bulk of the dual_ldo (23) / bq25622 (12) HARD gap: ``body_overlap``,
    ``annotation_over_foreign_body``, ``label_inside_body``, and neighbor
    ``label_over_annotation``.

    Separation axis: when ``outward`` marks both caps of a pair as bypassing the
    SAME consumer pin (the (ox, oy, consumer, pad) tag matches), spread them ALONG
    that pin's outward axis so they fan AWAY from the chip — each keeps the pin's
    transverse band instead of sliding down the shared pin column (the bq25622 C2
    strand). The cap already farther out moves farther; neither is pushed back
    toward the chip. SCOPED to same-pin siblings: caps on DIFFERENT pins (or no
    outward known) keep the original least-penetration axis, so cross-pin pairs
    (opamp Cvp/Cvn) are unaffected. Grid-snapped, deterministic. Returns caps moved.

    SR-864 ``align_constraints``: a cap that belongs to a FORMED alignment group
    (the solver's projected rail row) may only be pushed ALONG that row — the
    free axis. That is not a weakening: it is exactly how ``solve_layout``'s own
    non-overlap projection resolves inside a row, and a de-collision that is free
    to push across the row would undo the very thing the row expresses. A pair
    whose two caps are locked on DIFFERENT axes (a row member vs a column member)
    has no shared free axis at all, so the pair is DECLINED and named in ``diag``.
    Empty ``align_constraints`` (the default) ⇒ identical control flow, so the
    corpus emit is byte-identical.
    """
    outward = outward or {}
    refs = sorted(cap_refs)
    moved: set[str] = set()
    lock = _align_locks(parts, align_constraints)
    _noted: set = set()
    for _ in range(iters):
        any_move = False
        for i in range(len(refs)):
            for j in range(i + 1, len(refs)):
                ra, rb = refs[i], refs[j]
                ax, ay = parts[ra].at_mm
                bx, by = parts[rb].at_mm
                hax, hay = halves.get(ra, (2.5, 2.5))
                hbx, hby = halves.get(rb, (2.5, 2.5))
                ox = (hax + hbx + pad) - abs(ax - bx)
                oy = (hay + hby + pad) - abs(ay - by)
                if ox <= 0 or oy <= 0:
                    continue
                oa, ob = outward.get(ra), outward.get(rb)
                # Same consumer pin (and a defined axis) → fan along outward.
                shared = (oa is not None and ob is not None
                          and oa[2:] == ob[2:]
                          and (oa[0] != 0.0 or oa[1] != 0.0))
                # SR-864: an alignment-group member is frozen ACROSS its row and
                # free along it, so a locked pair separates on the free axis
                # whatever the outward fan would have preferred. ``forced`` is
                # None whenever nothing is locked → the pre-SR-864 chain, verbatim.
                forced = _align_forced_axis(lock, ra, rb, diag, _noted) if lock else None
                if forced == "decline":
                    continue
                if forced is not None:
                    _push_pair_along(parts, ra, rb, forced, ox, oy)
                elif shared and oa[0] != 0.0:
                    # Same left/right-edge pin → fan outward in X,
                    # pushing the farther-out cap farther (never toward chip).
                    d = max(_GRID_MM, _snap_grid(ox))
                    if (ax - bx) * oa[0] >= 0:         # ra is farther out (or tie)
                        parts[ra] = replace(parts[ra], at_mm=(_snap_grid(ax + oa[0] * d), ay))
                    else:
                        parts[rb] = replace(parts[rb], at_mm=(_snap_grid(bx + ob[0] * d), by))
                elif shared and oa[1] != 0.0:
                    # Same top/bottom-edge pin → fan outward in Y.
                    d = max(_GRID_MM, _snap_grid(oy))
                    if (ay - by) * oa[1] >= 0:
                        parts[ra] = replace(parts[ra], at_mm=(ax, _snap_grid(ay + oa[1] * d)))
                    else:
                        parts[rb] = replace(parts[rb], at_mm=(bx, _snap_grid(by + ob[1] * d)))
                elif oy <= ox:                         # least push = vertical
                    d = max(_GRID_MM, _snap_grid(oy / 2.0))
                    s = 1.0 if by >= ay else -1.0
                    parts[ra] = replace(parts[ra], at_mm=(ax, _snap_grid(ay - s * d)))
                    parts[rb] = replace(parts[rb], at_mm=(bx, _snap_grid(by + s * d)))
                else:                                  # least push = horizontal
                    d = max(_GRID_MM, _snap_grid(ox / 2.0))
                    s = 1.0 if bx >= ax else -1.0
                    parts[ra] = replace(parts[ra], at_mm=(_snap_grid(ax - s * d), ay))
                    parts[rb] = replace(parts[rb], at_mm=(_snap_grid(bx + s * d), by))
                moved.update((ra, rb))
                any_move = True
        if not any_move:
            break
    return len(moved)


def _spread_caps_off_held(parts: dict, cap_refs: list[str], held, halves: dict, *,
                          align_constraints=(), iters: int = 60) -> int:
    """SR-1976: move every FREE cap clear of the caps in ``held``, which never
    move (a cap a ``draw`` entry is measured from is an obstacle, not a mover).

    Same annotation-aware boxes as ``_spread_decoupler_caps``; the free cap takes
    the WHOLE overlap, rounded up to the grid, on the least-penetration axis,
    away from the held one. A free cap that belongs to a formed alignment group
    is left alone — its row is not this pass's to break; the overlap, if it is a
    real one, is reported by the caller. Returns the caps moved."""
    lock = _align_locks(parts, align_constraints)
    pairs = [(f, h) for f in sorted(cap_refs) for h in sorted(held)
             if f not in lock and f != h and h in parts]
    moved: set[str] = set()
    for _ in range(iters):
        stirred = False
        for free, h in pairs:
            (fx, fy), (hx, hy) = parts[free].at_mm, parts[h].at_mm
            (hax, hay), (hbx, hby) = halves.get(free, (2.5, 2.5)), halves.get(h, (2.5, 2.5))
            ox, oy = (hax + hbx) - abs(fx - hx), (hay + hby) - abs(fy - hy)
            if ox <= 0 or oy <= 0:
                continue
            d = max(_GRID_MM, math.ceil(min(ox, oy) / _GRID_MM - 1e-9) * _GRID_MM)
            parts[free] = replace(parts[free], at_mm=(
                (fx, _snap_grid(fy + (d if fy >= hy else -d))) if oy <= ox
                else (_snap_grid(fx + (d if fx >= hx else -d)), fy)))
            moved.add(free)
            stirred = True
        if not stirred:
            break
    return len(moved)


def cap_rows(parts: dict, cap_refs, halves: dict) -> list[list[str]]:
    """The decap banks drawn as a row (SR-3000): three or more free caps on one line, none
    of whose annotation boxes overlap. Caps still stacked at their consumer's pin are no
    row; they need the spread."""
    lines: dict = {}
    for r in sorted(cap_refs, key=lambda r: (parts[r].at_mm[0], r)):
        lines.setdefault((round(parts[r].at_mm[1], 2), parts[r].rotation_deg), []).append(r)

    def apart(a, b):
        need = halves.get(a, (2.5, 2.5))[0] + halves.get(b, (2.5, 2.5))[0]
        return parts[b].at_mm[0] - parts[a].at_mm[0] >= need - 1e-6
    return [refs for _k, refs in sorted(lines.items())
            if len(refs) >= 3 and all(map(apart, refs, refs[1:]))]


#: A row cap's own ink from its centre, along and across its pins: pins, glyphs, plates.
_ROW_CAP_HALF = (5.1, 2.6)


def _on_solid(part, y, solids) -> bool:
    """Would ``part``, drawn at height ``y``, stand on one of ``solids``?"""
    hx, hy = _ROW_CAP_HALF if int(part.rotation_deg) % 180 else _ROW_CAP_HALF[::-1]
    x = part.at_mm[0]
    return any(x - hx < s[2] and s[0] < x + hx and y - hy < s[3] and s[1] < y + hy
               for s in solids)


def clear_rows(parts: dict, rows, solids) -> set:
    """The caps of the rows that stand clear of every other part (SR-3000). Only those are
    held as drawn: the refine has to be free to walk the others off what they stand on."""
    return {r for refs in rows for r in refs
            if not any(_on_solid(parts[m], parts[m].at_mm[1], solids) for m in refs)}


def spread_caps_off_boxes(parts: dict, cap_refs: list[str], halves: dict, held, boxes, *,
                          solids=(), outward=None, align_constraints=(), diag=None) -> int:
    """SR-3000: the decap spread of a sheet with a drawn group (``boxes``) to keep off.

    A bank of caps reads as a bank because it stands on one line, so a row moves as one:
    up or down by the least grid step that clears every member of it, of the boxes and (when
    a few steps do it) of the lone caps beside it and the other parts (``solids``). The
    other caps then spread as they always
    do, off the boxes and off the rows. Returns the caps moved."""
    from types import SimpleNamespace
    lock, size = _align_locks(parts, align_constraints), dict(halves)
    rows = [refs for refs in cap_rows(parts, cap_refs, halves)
            if not any(r in lock for r in refs)]
    marks = {f"@reserved{i}": SimpleNamespace(at_mm=((b[0] + b[2]) / 2, (b[1] + b[3]) / 2))
             for i, b in enumerate(boxes)}
    size.update({m: ((b[2] - b[0]) / 2, (b[3] - b[1]) / 2)
                 for m, b in zip(marks, boxes, strict=True)})

    def overlap(r, y, others):
        hx, hy = halves.get(r, (2.5, 2.5))
        return any(abs(parts[r].at_mm[0] - x) < hx + size[m][0] - 1e-6
                   and abs(y - oy) < hy + size[m][1] - 1e-6 for m, (x, oy) in others.items())

    box_at = {m: p.at_mm for m, p in marks.items()}
    rowed = {r for refs in rows for r in refs}
    # A lone cap on its consumer's pin stays there: the row steps off it as well. (ft2232hl:
    # pushed off the row it went one step in, its GND glyph onto the chip's escapes.)
    lone = {r: parts[r].at_mm for r in cap_refs
            if r not in rowed and not overlap(r, parts[r].at_mm[1], box_at)}
    moved = 0
    for refs in rows:
        y = parts[refs[0]].at_mm[1]
        for others, solid, reach in (({**box_at, **lone}, solids, 6), (box_at, (), 40)):
            def blocked(dy, others=others, solid=solid, refs=refs, y=y):
                return any(overlap(r, y + dy, others) or _on_solid(parts[r], y + dy, solid)
                           for r in refs)
            if not blocked(0.0):
                break
            dy = next((d * k * _GRID_MM for k in range(1, reach) for d in (-1, 1)
                       if not blocked(d * k * _GRID_MM)), None)
            if dy is not None:
                for r in refs:
                    parts[r] = replace(parts[r], at_mm=(parts[r].at_mm[0], _snap_grid(y + dy)))
                moved += len(refs)
                break
    parts.update(marks)
    try:
        moved += _spread_decoupler_caps_around(
            parts, [r for r in cap_refs if r not in rowed], size,
            set(held) | rowed | set(marks), outward=outward,
            align_constraints=align_constraints, diag=diag)
    finally:
        for m in marks:
            del parts[m]
    return moved


def _spread_decoupler_caps_around(parts: dict, cap_refs: list[str], halves: dict, held, *,
                                  rounds: int = 4, **kw) -> int:
    """``_spread_decoupler_caps`` over the free caps, then off the ``held`` ones
    (SR-1976), repeated while the second step still moves somebody — a cap pushed
    off a held one can land on a free neighbour. ``held`` empty ⇒ exactly one
    ``_spread_decoupler_caps`` call ⇒ byte-identical."""
    n = _spread_decoupler_caps(parts, cap_refs, halves, **kw) if len(cap_refs) > 1 else 0
    for _ in range(rounds if held else 0):
        off = _spread_caps_off_held(parts, cap_refs, held, halves,
                                    align_constraints=kw.get("align_constraints", ()))
        if not off:
            break
        n = max(n, off)
        if len(cap_refs) > 1:
            n = max(n, _spread_decoupler_caps(parts, cap_refs, halves, **kw))
    return n


def _revert_collapsed_evictions(parts: dict, pre: dict, diag=None) -> int:
    """SR-2563: undo every eviction that landed a cap on the same point as another
    cap; returns how many were undone.

    The eviction pushes each cap to its consumer's pin-tip boundary on its own,
    so caps sharing a consumer and an outward axis all land on ONE boundary
    coordinate. Caps already in a row along that axis collapse onto one point:
    bga100_stm32f103's eight +3V3 caps, a row beside the ferrite bead they
    resolved to, were all pushed to the same x — eight symbols on one point,
    ERC-clean because they are electrically parallel. A stack is never the
    intended drawing, so a collapsing group keeps its pre-eviction positions."""
    at: dict = {}
    for r in pre:
        x, y = parts[r].at_mm
        at.setdefault((round(x, 2), round(y, 2)), []).append(r)
    undone = 0
    for refs in at.values():
        movers = [r for r in refs if parts[r].at_mm != pre[r]]
        if len(refs) < 2 or not movers:
            continue
        for r in movers:
            parts[r] = replace(parts[r], at_mm=pre[r])
            undone += 1
        if diag is not None:
            diag.record(component="decoupler_decollide", subject="/".join(sorted(refs)),
                        decision="declined", rule="pin_field_keepout_collapse",
                        rationale=(f"evicting {sorted(movers)} would land "
                                   f"{len(refs)} caps on one point; kept where they were"))
    return undone


def _evict_decaps_from_pin_field(
    parts: dict, cap_outward: dict, catalog, *, stub_half_mm: float = 0.75,
    align_constraints=(), diag=None,
) -> int:
    """Push any decap whose BODY intrudes into its consumer chip's PIN FIELD
    outward until it clears — enforces the binary ``body_over_foreign_pin``
    invariant at placement time (a cap must not sit on a chip's pin column;
    bq25622 C2 between PMID/SW, dual_ldo C3 grazing U1.1).

    For each cap with a known bypassed-pin outward ``(ox, oy, consumer, pad)``,
    the boundary is the consumer's extreme pin TIP along that axis; the cap body
    must clear it by ``stub_half_mm`` (matching the scorer's pin-stub box). Moves
    in whole 1.27 mm GRID STEPS so the cap stays on-grid AND actually clears (a
    sub-grid nudge would just snap back — the bug that left dual_ldo on the pin).
    Only fires when the body genuinely overlaps the field, so already-clear caps
    (bq25622 once de-collided) are untouched. Only ever pushes AWAY from the chip.

    SR-864 ``align_constraints``: eviction is a KEEPOUT pass, so a formed alignment
    group takes the ``extreme`` group offset — the largest deficit any member has
    — rather than the mean, which would leave the worst-off member still sitting
    on the pin column. Members that need eviction in OPPOSITE directions along
    the shared axis have no single group offset, so the group is declined and
    named in ``diag``: the overlap is a real defect, but breaking the row to fix
    half of it trades one silent wrong for another. Empty ``align_constraints``
    (the default) ⇒ byte-identical.
    """
    moved = 0
    pre: dict = {}
    for r, ow in cap_outward.items():
        ox, oy, consumer = ow[0], ow[1], ow[2]
        if consumer not in parts or r not in parts:
            continue
        try:
            tips = [pin_world_position(parts[consumer], str(p), catalog)
                    for p in catalog.pin_numbers(_lib_id(parts[consumer]))]
            cb = body_world_bbox(parts[r], _lib_id(parts[r]), catalog)
        except Exception:
            continue
        if not tips:
            continue
        x, y = parts[r].at_mm

        def _steps(deficit: float) -> float:
            return math.ceil(deficit / _GRID_MM) * _GRID_MM

        pre[r] = (x, y)
        if ox > 0 and cb[0] < (lim := max(t[0] for t in tips) + stub_half_mm):
            parts[r] = replace(parts[r], at_mm=(x + _steps(lim - cb[0]), y)); moved += 1
        elif ox < 0 and cb[2] > (lim := min(t[0] for t in tips) - stub_half_mm):
            parts[r] = replace(parts[r], at_mm=(x - _steps(cb[2] - lim), y)); moved += 1
        elif oy > 0 and cb[1] < (lim := max(t[1] for t in tips) + stub_half_mm):
            parts[r] = replace(parts[r], at_mm=(x, y + _steps(lim - cb[1]))); moved += 1
        elif oy < 0 and cb[3] > (lim := min(t[1] for t in tips) - stub_half_mm):
            parts[r] = replace(parts[r], at_mm=(x, y - _steps(cb[3] - lim))); moved += 1
    moved -= _revert_collapsed_evictions(parts, pre, diag)
    if not align_constraints:
        return moved
    # SR-864: the evictions above are this pass's PROPOSAL. Reconcile them against
    # the formed alignment groups and re-apply the reconciled result. Reading the
    # chip pin tips live (above) rather than from a snapshot keeps the untouched
    # path byte-identical.
    from ..align_groups import formed_groups, reconcile_group_moves
    # Groups are formed over EVERY part (not just the evicted caps) so a group
    # with a member this pass cannot move is seen as such and declined.
    pre_all = dict(pre)
    for r, part in parts.items():
        pre_all.setdefault(r, (part.at_mm[0], part.at_mm[1]))
    groups = formed_groups(align_constraints, pre_all)
    if not groups:
        return moved
    proposed = {r: (parts[r].at_mm[0], parts[r].at_mm[1]) for r in pre}
    fixed = reconcile_group_moves(
        pre_all, proposed, groups, owned=set(pre), diag=diag,
        component="decoupler_decollide", rule="align_group_evict",
        aggregate="extreme")
    moved = 0
    for r, xy in fixed.items():
        if r not in pre:
            continue
        if xy != pre[r]:
            moved += 1
        if xy != (parts[r].at_mm[0], parts[r].at_mm[1]):
            parts[r] = replace(parts[r], at_mm=xy)
    return moved
