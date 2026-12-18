"""Power-glyph repair before emission: stub candidates, crossing / pierced relocation, boxed-IC
joint relocation, and the pierced-wire slide.

Split out of :mod:`serialize` (SR-1825); re-exported there.
"""
from __future__ import annotations

from ..sch.power_symbols import power_symbol_for
from . import work_bound
from .finish_occupancy import build_finish_occupancy
from .glyph_reface import faces_into_own_pin
from .serialize_grid import (
    _GRID_MM,
    _on_grid,
    _snap,
)

# --- bounded joint power↔annotation relocation (experiment) -----------------
# Mirror glue._place_power_keepout's search space so a power symbol the SERIALIZER
# moves lands on the SAME tier×lat grid the upstream placer used (anchors stay
# where the placer would have put them in the first place if it had seen the
# annotation). These MUST match glue's constants.
_PWR_STUBS_MM = (2.54, 5.08, 7.62, 10.16)
_PWR_LATS_MM = (0.0, 2.54, -2.54, 5.08, -5.08)


def _pwr_stub_candidates(ps, outward=None):
    """Re-enumerate the (sym_at, stub_path) candidates ``_place_power_keepout``
    would consider for ``ps`` (same tiers × lateral fan). Yields in the placer's
    own preference order (shortest stub first, lat 0 first) so the joint solver
    accepts the closest-to-original relocation that clears.

    ``outward`` overrides ``ps.outward`` — the relocate backstop tries alternate
    exit directions (reverse / perpendicular) when the pin's own outward axis is
    boxed in by a foreign wire (the bq +3V3 stub, whose only clean exit is away
    from the rerouted SDA bus)."""
    ox, oy = outward if outward is not None else ps.outward
    for stub in _PWR_STUBS_MM:
        base = (ps.at[0] + ox * stub, ps.at[1] + oy * stub)
        for lat in _PWR_LATS_MM:
            sym = (round((base[0] - oy * lat) / _GRID_MM) * _GRID_MM,
                   round((base[1] + ox * lat) / _GRID_MM) * _GRID_MM)
            path = [ps.at, sym] if lat == 0.0 else [
                ps.at, (round(base[0] / _GRID_MM) * _GRID_MM,
                        round(base[1] / _GRID_MM) * _GRID_MM), sym]
            yield sym, path


def _seg_pair_interior_cross(s1, s2, tol: float = 0.1) -> bool:
    """One H + one V axis-aligned segment crossing strictly interior to both —
    mirrors ``wire_hygiene._segments_cross_interior`` (the F2 metric's test), kept
    local so serialize stays decoupled from the detector module."""
    (a0, a1), (b0, b1) = s1, s2
    is_h = lambda p, q: abs(p[1] - q[1]) <= 1e-3
    is_v = lambda p, q: abs(p[0] - q[0]) <= 1e-3
    if is_h(a0, a1) and is_h(b0, b1):
        return False
    if is_v(a0, a1) and is_v(b0, b1):
        return False
    if not (is_h(a0, a1) or is_v(a0, a1)):
        return False
    if not (is_h(b0, b1) or is_v(b0, b1)):
        return False
    if is_v(a0, a1):
        a0, a1, b0, b1 = b0, b1, a0, a1
    y_h, x_v = a0[1], b0[0]
    ax_lo, ax_hi = sorted((a0[0], a1[0]))
    by_lo, by_hi = sorted((b0[1], b1[1]))
    return (ax_lo + tol < x_v < ax_hi - tol) and (by_lo + tol < y_h < by_hi - tol)


def _seg_foreign_contact(s1, s2, tol: float = 0.05) -> bool:
    """The foreign-wire CONTACT class the perpendicular-cross test misses (FINDINGS
    bug 2): a stub VERTEX / endpoint landing ON a foreign-net wire — its interior OR
    a shared CORNER/endpoint (where two collinear foreign wires meet = a junction
    node KiCad bonds) — OR a collinear OVERLAP of the two segments.

    Caller has ALREADY excluded same-net wires (``w.net == ps.net``), so ``s2`` is a
    genuine foreign-net wire. Unlike the generic ``foreign_wire`` predicate this does
    NOT exempt endpoint-coincidence: a power stub vertex on a foreign wire's CORNER
    is the bq +3V3-on-SDA short (the vertex is the SDA polyline's bend = wire15-end ==
    wire16-start, a 3-way junction). Evaluated on the FINAL serialized geometry, so a
    stub whose taps don't bond in the final layout (dual_ldo's GND taps — KiCad
    leaves them unconnected) does NOT trip it; only a genuine final-layout contact
    does. ``s1`` is the stub leg ``(a, b)``, ``s2`` the foreign wire ``(c, d)``."""
    from .layer1_geometry.foreign_wire import _on_seg_interior_or_corner, _segs_collinear_overlap
    a, b = s1
    c, d = s2
    for p in (a, b):                          # stub vertex/endpoint on the foreign wire
        if _on_seg_interior_or_corner(p, c, d, tol):
            return True
    for p in (c, d):                          # foreign wire endpoint on the stub leg
        if _on_seg_interior_or_corner(p, a, b, tol):
            return True
    return _segs_collinear_overlap(a, b, c, d, tol)


def _foreign_pin_stub_obstacles(parts, catalog, bodies, pin_tips) -> dict:
    """SR-245: build the PIN_STUB obstacles (tip→body-edge root, ≥3-pin parts only)
    the ``wire_over_pin_stub`` LETHAL detector scores, keyed by the SAME
    ``(ref, pad)`` the caller's ``pin_tips`` uses so the moved symbol's own pin is
    exemptable. Lets a power-stub RELOCATE candidate be tested against the exact
    band the floor consults — the pin-stub rake a foreign IC L-side takes when the
    own-stub-pierce guard (SR-192 blocker 2) pushes the relocate to a raking exit
    (lm2662 / tlv70033: own-pierce HARD traded for 2 wire_over_pin_stub LETHAL).
    Reasoned in the SAME raw pre-``_translate_geometry`` coords as the candidate
    stubs, so the rake relation is translation-invariant with the emitted frame."""
    from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

    from ..sch.obstacle_pool import make_pin_stub_obstacle
    multi = set()
    for ref, p in parts.items():
        lib = p.symbol or default_symbol_for(p.ref, p.footprint)
        try:
            if len(catalog.pin_numbers(lib)) >= 3:
                multi.add(ref)
        except Exception:
            pass
    out: dict = {}
    for key, tip in pin_tips.items():
        ref = key[0]
        if ref not in multi or ref not in bodies:
            continue
        bx0, by0, bx1, by1 = bodies[ref]
        tx, ty = tip
        if tx > bx1:
            root = (bx1, ty)
        elif tx < bx0:
            root = (bx0, ty)
        elif ty > by1:
            root = (tx, by1)
        elif ty < by0:
            root = (tx, by0)
        else:
            continue                              # tip inside body → no drawn stub
        try:
            out[key] = make_pin_stub_obstacle(
                f"{ref}/pinstub/{key[1]}", ref, str(key[1]), tip, root)
        except Exception:
            pass
    return out


def _cand_rakes_foreign_pin(segs, fstubs, own) -> bool:
    """SR-245: True iff any candidate stub segment rakes a FOREIGN pin's stub band
    (the ``wire_over_pin_stub`` LETHAL), reusing the detector's own crossing test
    so the count matches the floor. The moved symbol's own pin is exempt (its stub
    legitimately starts at that tip)."""
    from ..sch.boundary_score import _wire_crosses_pin_stub
    for key, stub in fstubs.items():
        if key == own:
            continue
        for a, b in segs:
            if _wire_crosses_pin_stub(a, b, stub):
                return True
    return False


def _cand_rides_body(segs, bodies) -> bool:
    """SR-2023: True iff any candidate stub segment RIDES a component body — the
    emit scan's ``wire_on_body`` predicate itself (``seg_len_in_bbox`` > 1 mm,
    boundary inclusive), so the refusal agrees with the count the build reports.

    Nothing else in the relocate bar can see it. ``Occupancy.segment_collides``
    and the scorer's ``wire_through_body`` both test the body INTERIOR, and a
    stub drawn exactly on the outline is not in it; ``wire_on_body`` is measured
    only by ``detect_wire_hygiene`` on the emitted file. The stub fan's REVERSE
    exit is what lands there: it retraces the glyph's own pin back to the body
    outline and its lateral leg then runs along that outline (rs485_node U3.VO:
    +5V re-stubbed from a clear L onto the regulator's right edge). The OWNER's
    body is included on purpose — it is the one the reverse exit rides."""
    from .layer1_geometry.wire_hygiene import _ON_BODY_MIN_MM, seg_len_in_bbox
    return any(seg_len_in_bbox(seg, bb) > _ON_BODY_MIN_MM
               for seg in segs for bb in bodies.values())


#: How far a glyph's anchor may sit from its owner pin's tip and still be read as
#: stubbing FROM that tip (the ``_relocate_*`` passes match the owner by nearest tip).
_TIP_TOL_MM = 0.05


def _live_tip_outward(parts, catalog, own, pin_tips, at):
    """SR-2820 — the owner pin's body→tip unit vector read off the LIVE part pose, or
    None when ``at`` is not that pin's tip. ``PowerSym.outward`` is recorded at
    placement and can be stale after a flip, so the retrace test does not use it."""
    from ..sch.geometry import pin_outward_unit
    tip = pin_tips.get(own) if own is not None else None
    if tip is None or abs(tip[0] - at[0]) > _TIP_TOL_MM or abs(tip[1] - at[1]) > _TIP_TOL_MM:
        return None
    try:
        return pin_outward_unit(parts[own[0]], own[1], catalog)
    except Exception:
        return None


def _stub_retraces(path, live_ow) -> int:
    """SR-2820 — 1 when a candidate stub's first leg runs from the pin tip back up its
    own pin (``pin_retrace``'s test) and the stub then TURNS off the pin line — the
    shape ``wire_along_own_pin`` prices HARD: the stub fans' sort key, so such a
    stub is taken only when nothing else clears.

    A straight retrace (glyph parked on its own pin, no turn) is not counted: it
    is not the reporter's kind, and ranking it last moved lmr33630's U1 GND off
    its pin onto an outward stub a foreign wire pierces, which the pierce pass
    then re-stubbed with the glyph's bar lying ON the SW wire (measured)."""
    from .layer1_geometry.pin_retrace import retrace_count
    if live_ow is None:
        return 0
    pts = [q for i, q in enumerate(path) if i == 0 or q != path[i - 1]]
    return retrace_count(pts, esc_a=live_ow) if len(pts) >= 3 else 0


def _relocate_crossing_stubs(parts, catalog, geometry, title_bboxes, *,
                             carry_flags: bool = False) -> int:
    """F2 (Phase B): relocate any power symbol whose stub crosses a DIFFERENT-net
    wire (a junction-free interior crossing — electrically harmless but a legibility
    defect). Re-enumerates the symbol's OWN ``_pwr_stub_candidates`` against a frozen
    occupancy that treats every body, other glyph/stub, title, pin tip, and routed
    wire as an obstacle (the same SEG-HARD bar the upstream placer enforces, which
    already includes foreign-net wires), and accepts the closest candidate that
    clears them all — so the new stub crosses nothing by construction. Mutates the
    chosen ``PowerSym``'s ``sym_at``/``stub`` in place; relocates only the few
    crossing symbols, so it is cascade-free (serializer last actor — upstream power
    placement and the annotation pass are untouched). Returns the count relocated.

    The original crossing arises because power placement (`_place_power_keepout`)
    runs BEFORE the signal wires are routed, so a wire later threads an already-placed
    stub; `_joint_relocate_boxed_ics` only relocates ANNOTATION-blocking symbols, so a
    crossing stub that isn't boxing an IC annotation side was never re-placed."""
    from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

    from ..sch.geometry import body_world_bbox, pin_world_position
    from .layer1_geometry.flag_riders import flag_riders, own_flag
    from .layer1_geometry.power_glyph_refine import _own_stub_pierces as _own_pierce
    from .occupancy import power_symbol_bbox

    _FP_HARD = frozenset({"body", "power", "title"})
    _SEG_HARD = frozenset({"body", "pin", "pwrstub", "wire"})
    own_guard = bool(getattr(geometry, "own_stub_pierce_guard", False))

    syms = list(geometry.power_symbols)
    if not syms:
        return 0

    def lib_of(p):
        return p.symbol or default_symbol_for(p.ref, p.footprint)

    def rot(ps):
        return int(getattr(ps, "rotation", 0) or 0)

    bodies: dict[str, tuple] = {}
    for ref, p in parts.items():
        try:
            bodies[ref] = body_world_bbox(p, lib_of(p), catalog)
        except Exception:
            pass
    pin_tips: dict[tuple, tuple] = {}
    for ref, p in parts.items():
        try:
            for pad in catalog.pin_numbers(lib_of(p)):
                pin_tips[(ref, str(pad))] = pin_world_position(p, str(pad), catalog)
        except Exception:
            pass

    def owner_pin(ps):
        best, bd = None, 1e18
        for key, xy in pin_tips.items():
            d = (xy[0] - ps.at[0]) ** 2 + (xy[1] - ps.at[1]) ** 2
            if d < bd:
                bd, best = d, key
        return best

    def stub_crosses_foreign_wire(ps) -> bool:
        # F2's original trigger: a PERPENDICULAR interior crossing. FINDINGS bug 2
        # adds the contact class that misses — a stub VERTEX / endpoint landing on
        # the interior or a shared CORNER of a foreign-net wire, OR a collinear
        # OVERLAP (the +3V3 L-bend vertex coinciding with the SDA wire's corner; a
        # KiCad-bonding T-junction the perpendicular cross test never sees). Run on
        # the FINAL serialized geometry, so it fires only on a genuine final-layout
        # contact — a clean-final stub (e.g. dual_ldo's GND taps, which KiCad does
        # NOT bond) is left untouched, keeping every other fixture byte-identical.
        for sa, sb in zip(ps.stub, ps.stub[1:]):
            for w in geometry.wires:
                if w.net == ps.net:
                    continue
                if _seg_pair_interior_cross((sa, sb), (w.a, w.b)):
                    return True
                if _seg_foreign_contact((sa, sb), (w.a, w.b)):
                    return True
        return False

    def build_occ(exclude):
        # SR-2230: the shared finish map (every kind loaded; this mover's
        # ``kinds=`` sets below decide what it avoids).
        return build_finish_occupancy(geometry, bodies=bodies, pin_tips=pin_tips,
                                      titles=title_bboxes, exclude=exclude)

    # SR-245: foreign pin-stub bands, so a candidate that rakes one (the LETHAL the
    # own-pierce guard can otherwise push the relocate INTO) is rejectable. Built
    # once (only when the lever-carried guard is active — off ⇒ default byte-exact).
    fstubs = (_foreign_pin_stub_obstacles(parts, catalog, bodies, pin_tips)
              if own_guard else {})

    relocated = 0
    for ps in syms:
        if not ps.stub or not stub_crosses_foreign_wire(ps):
            continue
        own = owner_pin(ps)
        occ = build_occ(exclude=ps)  # current geometry (reflects prior relocations)
        ox, oy = ps.outward
        # Try the pin's own outward axis FIRST (preserves the existing relocation for
        # the perpendicular-cross cases F2 already handled), then the reverse and
        # perpendicular exits — the bq +3V3 stub is boxed on its own axis by the
        # rerouted SDA bus, so a clean stub only exists pointing AWAY from it.
        outward_order = [(ox, oy), (-ox, -oy), (-oy, ox), (oy, -ox)]

        # SR-2820: a stub that leaves the tip back up the pin goes last (stable), read
        # off the live pin — the reverse exit, or the own axis on a stale outward.
        live_ow = _live_tip_outward(parts, catalog, own, pin_tips, ps.at)
        fan = sorted(((sym, path) for outward in outward_order
                      for sym, path in _pwr_stub_candidates(ps, outward=outward)),
                     key=lambda c: _stub_retraces(c[1], live_ow))

        def _find(reject_pierce, reject_rake):
            for sym, path in fan:
                gb = power_symbol_bbox(ps.net, sym, rotation=rot(ps))
                if occ.collides(gb, net=ps.net, exempt_key=own, kinds=_FP_HARD):
                    continue
                segs = list(zip(path, path[1:]))
                if any(occ.segment_collides(a, b, net=ps.net, exempt_key=own,
                                            kinds=_SEG_HARD) for a, b in segs):
                    continue
                # SR-192 S0 (lever-carried): a reverse/perpendicular exit keeps the
                # glyph rotation, so the stub can reach the anchor THROUGH the
                # glyph body — wire_through_own_power_body at birth (dual_ldo's
                # flipped C-bank GND under the justify lever). Skip; a
                # non-piercing candidate / the original placement wins.
                if reject_pierce and _own_pierce(ps.net, sym, rot(ps), segs):
                    continue
                # SR-245 (lever-carried): reject a candidate whose stub RAKES a
                # foreign IC pin stub — the wire_over_pin_stub LETHAL the pierce
                # guard otherwise pushes the relocate into on a dense vendor
                # L-side (lm2662/tlv70033). Same detector band the floor scores.
                if reject_rake and _cand_rakes_foreign_pin(segs, fstubs, own):
                    continue
                # The occupancy "wire" seg test is a thin-rect crossing test and (per
                # FINDINGS) barely registers a point-touch at a shared corner — so also
                # reject a candidate that still makes the foreign-wire CONTACT we
                # relocate FOR (the point/corner/collinear class). Guarantees the new
                # stub is contact-free by construction, not just perpendicular-clear.
                if any(_seg_foreign_contact(s, (w.a, w.b))
                       for s in segs for w in geometry.wires if w.net != ps.net):
                    continue
                return sym, path
            return None

        # SR-245: under the guard, first try a candidate that is NEITHER self-piercing
        # NOR foreign-pin-raking. Only if none exists fall back to the un-guarded
        # choice — so the guard never TRADES its own-body pierce for a strictly worse
        # foreign-pin rake (dual_ldo still finds its clean exit; lm2662, whose only
        # non-raking exit IS the own-pierce, keeps the baseline own-pierce placement).
        chosen = (_find(True, True) or _find(False, False)) if own_guard \
            else _find(False, False)
        if chosen is not None:
            # Stubless flags bonded at the old anchor, for the ship frame to carry.
            ps._crossing_riders = flag_riders(geometry.power_symbols, ps)
            ps.sym_at, ps.stub = chosen
            relocated += 1
    if carry_flags:
        # SR-3104 / SR-3638, SHIP frame only: a glyph this pass moved left its own
        # de-stacked flag on a ``flag_stub`` that starts on the OLD lead, and a
        # stubless flag handed to it bonded at its OLD anchor; left there, either
        # sits on bare paper (pin_not_connected + power_pin_not_driven, which no
        # scorer kind prices). The move itself usually happened in an earlier,
        # scoring frame (this pass mutates the caller's geometry), so the repair
        # reads the flags as they stand rather than at the move. Taken in the
        # selector's frames too (SR-3649), it moved indicator_not_anchored's
        # recorded pick to a worse sheet, as SR-3104 measured.
        tips = list(pin_tips.values())
        for ps in syms:
            for q, fa, _fs in getattr(ps, "_crossing_riders", None) or ():
                if (ps.sym_at is not None and q.flag_at == fa and len(q.flag_stub) <= 1
                        and tuple(ps.sym_at) != tuple(fa)):
                    q.flag_at, q.flag_stub = ps.sym_at, [ps.sym_at]
            ps.flag_at, ps.flag_stub = own_flag(ps, ps.stub, geometry, tips)
    return relocated


def _joint_relocate_boxed_ics(parts, catalog, geometry, title_bboxes) -> int:
    """Bounded JOINT power↔annotation relocation for a fully-boxed-in IC.

    Targets the dominant residual ``label_over_annotation`` HARD: an IC ringed by
    power symbols on ALL FOUR body sides, so its Value/Reference text has no
    power-clear side and the serializer's annotation pass is forced to stack the
    text onto a power glyph (four_sided ``GND overlaps '[Value] QFN16'``).

    Power places FIRST (blind to annotations) and annotations place LAST (power
    frozen), so neither stage alone can fix this. A naive "make power yield to
    annotation defaults" soft nudge was measured NET-NEGATIVE: it perturbs power
    anchors UPSTREAM and the serializer's whole annotation pass then re-computes
    and CASCADES (mcu 0→1 HARD).

    This is the cascade-free shape: it runs in the SERIALIZER (the last actor),
    so upstream power placement is untouched and the annotation pass stays a
    single pass. For each boxed-in IC it tries to relocate the ONE power symbol
    blocking the IC's least-conflicting annotation side — re-enumerating that
    symbol's OWN ``_place_power_keepout`` stub candidates against a FROZEN
    occupancy of every other glyph (other power symbols, all bodies, titles).
    A candidate is accepted only if it clears the IC's chosen annotation side AND
    introduces no new collision (so no dense_anchor / short / body crossing).
    Other parts' power symbols are never moved — the cross-symbol invariants that
    prevent shorts hold by construction. Mutates the chosen ``PowerSym``'s
    ``sym_at``/``stub`` in place; returns the number of symbols relocated.
    """
    from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

    from ..sch.geometry import bbox_overlap, body_world_bbox, part_pin_tips
    from ..sch.text_layout import PROP_CLEARANCE, annotation_text_bbox
    from .layer1_geometry.power_glyph_refine import _own_stub_pierces as _own_pierce
    from .occupancy import power_symbol_bbox

    # The glue power placer's HARD/SOFT kind sets — replicated here so a symbol
    # the SERIALIZER relocates passes EXACTLY the safety bar the upstream placer
    # enforces (the cross-net short guard). See glue._PWR_*_KINDS.
    _FP_HARD = frozenset({"body", "power", "title"})
    _SEG_HARD = frozenset({"body", "pin", "pwrstub", "wire"})
    own_guard = bool(getattr(geometry, "own_stub_pierce_guard", False))

    def lib_of(p):
        return p.symbol or default_symbol_for(p.ref, p.footprint)

    def abox(text, anchor, just):
        return annotation_text_bbox(text, anchor, font_size_mm=1.27, justify=just)

    bodies: dict[str, tuple] = {}
    for ref, p in parts.items():
        try:
            bodies[ref] = body_world_bbox(p, lib_of(p), catalog)
        except Exception:
            pass

    # Map each power symbol back to the (ref, pad) of the pin it stubs from, so
    # the relocation can exempt that pin (its stub legitimately starts there)
    # while avoiding every OTHER pin (the foreign-pin connect-by-coord short).
    pin_tips: dict[tuple[str, str], tuple] = {}
    for ref, p in parts.items():
        for pad, xy in part_pin_tips(p, lib_of(p), catalog):
            pin_tips[(ref, pad)] = xy

    def _owner_pin(ps):
        """The (ref, pad) whose pin tip coincides with this symbol's ``at``."""
        best, bd = None, 0.5 ** 2
        for key, xy in pin_tips.items():
            d = (xy[0] - ps.at[0]) ** 2 + (xy[1] - ps.at[1]) ** 2
            if d < bd:
                bd, best = d, key
        return best

    syms = list(geometry.power_symbols)

    def _rot(ps):
        return int(getattr(ps, "rotation", 0) or 0)

    sym_box = [power_symbol_bbox(ps.net, ps.sym_at if ps.sym_at is not None else ps.at,
                                 rotation=_rot(ps))
               for ps in syms]

    # Multi-pin ICs only — the boxed-in case is a chip ringed by power. A small
    # 2-terminal part has clear sides by construction (it isn't ringed).
    ic_refs = []
    for ref, p in parts.items():
        try:
            npins = len(catalog.pin_numbers(lib_of(p)))
        except Exception:
            npins = 0
        if npins >= 5 and ref in bodies:
            ic_refs.append(ref)

    # SR-245: foreign pin-stub bands for the rake reject (see _relocate_crossing_stubs).
    fstubs = (_foreign_pin_stub_obstacles(parts, catalog, bodies, pin_tips)
              if own_guard else {})

    relocated = 0
    for ref in sorted(ic_refs):
        p = parts[ref]
        bx0, by0, bx1, by1 = bodies[ref]
        cx, cy = (bx0 + bx1) / 2.0, (by0 + by1) / 2.0
        # The annotation the boxed-in case stacks is the Value (Reference shares
        # the geometry); model the longer of the two so a clear side fits both.
        text = max((str(p.value), str(p.ref)), key=len)
        sides = [
            ((bx1 + PROP_CLEARANCE, cy), "left"),    # right
            ((cx, by1 + PROP_CLEARANCE), "left"),    # below
            ((bx0 - PROP_CLEARANCE, cy), "right"),   # left
            ((cx, by0 - PROP_CLEARANCE), "left"),    # above
        ]
        side_hits = []
        for (ax, ay), j in sides:
            vbox = abox(text, (ax, ay), j)
            hits = [i for i, sb in enumerate(sym_box) if bbox_overlap(vbox, sb)]
            side_hits.append((vbox, hits))

        # Already has a power-clear side → the serializer handles it; skip.
        if any(len(h) == 0 for _v, h in side_hits):
            continue
        # Only the single-blocker case is in scope: a side blocked by EXACTLY one
        # power symbol is relocatable by moving that one symbol. >1 blockers would
        # need multiple moves (out of scope — multiple moves can cascade). Try
        # the single-blocker sides in fewest-blocker order and accept the FIRST
        # whose lone blocker has a clearing relocation: the freed channel differs
        # per side (one side's blocker may be boxed in by other stubs while
        # another's has room), so trying only the first side gives up too early.
        single_sides = [k for k in sorted(range(len(sides)),
                                          key=lambda k: len(side_hits[k][1]))
                        if len(side_hits[k][1]) == 1]
        relocation = None
        for si in single_sides:
            vbox, hits = side_hits[si]
            bi = hits[0]
            ps = syms[bi]
            own = _owner_pin(ps)

            # FROZEN field = scorer-faithful Occupancy mirroring the glue placer:
            # every OTHER power glyph + every body + titles (FP-HARD); every pin
            # tip (the moved symbol's own pin exempt via exempt_key) + every OTHER
            # power stub + every routed wire (SEG-HARD). A candidate must clear
            # the IC's chosen side AND pass this same bar → no new short / overlap
            # / body crossing, so the cross-symbol invariants hold by construction.
            # SR-2230: the shared finish map. ``sym_box`` is refreshed on every
            # commit below, so the builder's per-glyph box is the same box.
            occ = build_finish_occupancy(geometry, bodies=bodies, pin_tips=pin_tips,
                                         titles=title_bboxes, exclude=ps)

            def _find(reject_pierce, reject_rake):
                for sym, path in _pwr_stub_candidates(ps):
                    gb = power_symbol_bbox(ps.net, sym, rotation=_rot(ps))
                    if bbox_overlap(gb, vbox):
                        continue                          # must clear the IC side
                    if occ.collides(gb, net=ps.net, exempt_key=own, kinds=_FP_HARD):
                        continue
                    segs = list(zip(path, path[1:]))
                    if any(occ.segment_collides(a, b, net=ps.net, exempt_key=own,
                                                kinds=_SEG_HARD) for a, b in segs):
                        continue
                    # SR-192 S0 (lever-carried): no self-piercing stub (see
                    # _relocate_crossing_stubs).
                    if reject_pierce and _own_pierce(ps.net, sym, _rot(ps), segs):
                        continue
                    # SR-245 (lever-carried): no foreign-pin-stub rake (see
                    # _relocate_crossing_stubs).
                    if reject_rake and _cand_rakes_foreign_pin(segs, fstubs, own):
                        continue
                    return sym, path
                return None

            # SR-245: prefer a non-piercing, non-raking exit; fall back to the
            # un-guarded choice so the pierce guard never trades into a rake.
            found = (_find(True, True) or _find(False, False)) if own_guard \
                else _find(False, False)
            if found is not None:
                relocation = (bi, found[0], found[1])
                break
        if relocation is None:
            continue
        bi, sym, path = relocation
        ps = syms[bi]
        # Commit: mutate the chosen symbol and refresh the field so a SECOND IC in
        # the same sheet sees the new position (prevents two relocations colliding).
        ps.sym_at, ps.stub = sym, path
        sym_box[bi] = power_symbol_bbox(ps.net, sym, rotation=_rot(ps))
        relocated += 1
    return relocated


def _safety_holds(lex1, cur_lex) -> bool:
    """The glyph pass's safety bar: LETHAL / HARD / SOFT of the emit-frame lex do
    not rise, and (SR-2166) neither does the foreign-glyph-on-label count carried in
    slot 4 of ``_GlyphPass._score``'s lex."""
    return (lex1[0] <= cur_lex[0] and lex1[1] <= cur_lex[1] and lex1[2] <= cur_lex[2]
            and lex1[4] <= cur_lex[4])


#: SR-2800, ON since #318. The flag reassignment below hands a pierced coincident
#: PWR_FLAG to the first same-net glyph whose spot is wire-clear, and a pin line is no
#: wire: a carrier sitting on its own pin tip takes the flag drawn straight back up
#: that pin (``power_glyph_into_own_pin``, HARD in the eyeball lens). Refusing such a
#: carrier sends the flag to the next one. It shipped OFF from SR-2800 waiting for a
#: judged re-record (SR-2835 judged tps56a37 blind, both orders: the flag off the pin
#: is preferred), and meanwhile an agent's build shipped the defect: the paid
#: ``usb_hs_si`` runs of #210 parked the GND flag up an FT232H ground pin, which the
#: selector and rescue cannot see because the kind is reporter-only (SR-2059).
FLAG_CARRIER_OFF_OWN_PIN = True


def _carrier_draws_flag_up_its_pin(carrier) -> bool:
    """Would a PWR_FLAG handed to ``carrier``'s anchor (rot 0, no stub) be drawn back
    along the pin ``carrier`` sits on? Always False with the rule switched off."""
    return FLAG_CARRIER_OFF_OWN_PIN and faces_into_own_pin(
        carrier, 0, lib="power:PWR_FLAG")


class _GlyphPass:
    """SR-1844 — the state ``_relocate_pierced_glyphs`` threads through its stages.

    One instance per call that gets past the guards: the inputs, the power symbols,
    the geometry the relocations test against (bodies, pin tips, the coincident-flag
    set, foreign stubs) and the running ``(cur_lex, cur_pierce, relocated)``. The nine
    closures are methods; each binds the attributes it touches to the local names its
    body always used. The function's local imports are repeated in each method that
    uses them (a no-op re-bind of an already-imported module).
    """

    def __init__(self, parts, catalog, geometry, title_bboxes, driven_power_nets,
                 subsys_boxes, syms):
        self.parts, self.catalog, self.geometry = parts, catalog, geometry
        self.title_bboxes, self.driven_power_nets = title_bboxes, driven_power_nets
        self.subsys_boxes, self.syms = subsys_boxes, syms
        self.bodies = None
        self.pin_tips = None
        self.carries_flag = None
        self.flagged = None
        self._pin_on_segment_interior = None
        self.fstubs = None
        self.cur_lex = None
        self.cur_pierce = None
        self.relocated = None
        self._FP_HARD = frozenset({"body", "power", "title"})
        self._SEG_HARD = frozenset({"body", "pin", "pwrstub", "wire"})
        self._DEPTH = 3.4  # mirror boundary_score._PWR_GLYPH_DEPTH_MM

    def lib_of(self, p):
        from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for
        return p.symbol or default_symbol_for(p.ref, p.footprint)

    def rot(self, ps):
        return int(getattr(ps, "rotation", 0) or 0)

    def owner_pin(self, ps):
        pin_tips = self.pin_tips
        best, bd = None, 1e18
        for key, xy in pin_tips.items():
            d = (xy[0] - ps.at[0]) ** 2 + (xy[1] - ps.at[1]) ** 2
            if d < bd:
                bd, best = d, key
        return best

    def _clip(self, bb, ax, ay):
        _DEPTH = self._DEPTH
        return (max(bb[0], ax - _DEPTH), max(bb[1], ay - _DEPTH),
                min(bb[2], ax + _DEPTH), min(bb[3], ay + _DEPTH))

    def _obstacle_pierced(self, lib_id, net, anchor, r, wire_segs) -> bool:
        """Detector-faithful: does any wire run through the ``lib_id`` glyph at
        ``anchor`` (rot ``r``) — the exact ``_power_glyph_box`` clip + run/pen test
        the ``wire_through_own_power_body`` scorer uses. ``anchor`` is the glyph's
        own connection point (its sym_at), which sits on a box edge; a wire
        terminating there grazes (pen≈0) and is not a pierce."""
        from ..sch.boundary_score import _GLYPH_PIERCE_MIN_MM, _glyph_pierce_run_pen
        from ..sch.label_geometry import bboxes_for_power_symbol_rotations
        _clip = self._clip
        table = bboxes_for_power_symbol_rotations(net, anchor, lib_id=lib_id)
        bb = table.get(int(r) % 360, table[0])
        box = _clip(bb, anchor[0], anchor[1])
        for a, b in wire_segs:
            run, pen = _glyph_pierce_run_pen((a, b), box, anchor)
            if run > _GLYPH_PIERCE_MIN_MM and pen > _GLYPH_PIERCE_MIN_MM:
                return True
        return False

    def _pierced_at(self, ps, sym, wire_segs, own_segs=()) -> bool:
        """``own_segs`` is the symbol's OWN stub polyline (current or trial) —
        excluded from ``wire_segs`` but a REAL pierce source: an L-bend stub can
        run straight through the coincident flag's rot-0 body on its way to the
        anchor (mcu_decoupling_congestion under the flip). The run/pen test
        already exempts the terminal graze at the anchor, so including the own
        stub never false-fires on a straight approach."""
        carries_flag, rot = self.carries_flag, self.rot
        _obstacle_pierced = self._obstacle_pierced
        own = list(own_segs)
        gnd_lib = power_symbol_for(ps.net) or "power:GND"
        if _obstacle_pierced(gnd_lib, ps.net, sym, rot(ps), list(wire_segs) + own):
            return True
        if id(ps) in carries_flag:
            # The coincident flag rides ``sym`` — unless the flag-reassignment
            # branch below has pinned it to another carrier via ``flag_at``.
            fpos = ps.flag_at if ps.flag_at is not None else sym
            if _obstacle_pierced("power:PWR_FLAG", ps.net, fpos, 0,
                                 list(wire_segs) + own):
                return True
        return False

    def _wire_segs_excluding(self, skip_ps):
        """Every WIRE_SEGMENT the scorer sees — routed wires + every OTHER symbol's
        power stub + flag stub. The skipped symbol's own stub terminates at the
        candidate anchor (grazes), so excluding it is harmless and lets a candidate
        be judged against the static field."""
        geometry, syms = self.geometry, self.syms
        segs = [(w.a, w.b) for w in geometry.wires]
        for ps2 in syms:
            if ps2 is skip_ps:
                continue
            segs += list(zip(ps2.stub, ps2.stub[1:]))
            segs += list(zip(ps2.flag_stub, ps2.flag_stub[1:]))
        return segs

    def build_occ(self, exclude):
        # SR-2230: the shared finish map (every kind loaded; ``_FP_HARD`` /
        # ``_SEG_HARD`` decide what this mover avoids).
        return build_finish_occupancy(self.geometry, bodies=self.bodies,
                                      pin_tips=self.pin_tips, titles=self.title_bboxes,
                                      exclude=exclude)

    def _score(self):
        """(safety-lex, pierce) of the CURRENT geometry on the honest emit-frame ruler.

        SR-126 item 3: the pool scores the CALLER's ``subsys_boxes`` — the exact
        rect/title lines serialize already emitted — never a recompute from the
        trial geometry. Recomputing let a trial glyph GROW the modelled box so
        the title reflowed out of its way in the model only (the emitted title
        stays put), which is how diff_pair_mirror's rot-180 GND re-face traded
        its pierce for a real ``label_over_annotation`` the gate never saw.

        Uses the in-memory ``build_pool_from_geometry`` → ``score_pool`` (the same
        oracle ``glyph_pierce_refine`` uses). ``build_pool_from_geometry`` MUTATES power
        symbols' sym_at/stub in place (it re-runs ``_joint_relocate_boxed_ics``), so
        snapshot/restore every one around the build; the TRIAL move set on ``ps``
        survives because it is in the snapshot. ``safety`` is the production detector lex
        with ``detect_glyph_pierce`` OFF (so a relocation can't trade a pierce for an
        overlay-short / annotation-stack / rake the base score sees); ``pierce`` is the
        item-① objective.

        NOTE the net-DEPENDENT lethals (``inter_net_wire_crossing`` /
        ``inter_net_wire_overlap`` / ``net_merge``) are NOT reliable here — the pool's
        synthetic wires carry no connectivity, so they are guarded GEOMETRICALLY in the
        candidate pre-filter (the same ``_seg_pair_interior_cross`` / ``_seg_foreign_
        contact`` bar ``_relocate_crossing_stubs`` uses), not via this score."""
        from ..sch.boundary_score import score_pool
        from ..sch.obstacle_pool_from_geometry import build_pool_from_geometry
        parts, catalog, geometry = self.parts, self.catalog, self.geometry
        driven_power_nets, subsys_boxes = self.driven_power_nets, self.subsys_boxes
        syms = self.syms
        snap = [(q, q.sym_at, list(q.stub), q.rotation, q.flag_at, list(q.flag_stub))
                for q in syms]
        try:
            # Faithful flag modeling like every caller (SR-622 re-unification).
            pool = build_pool_from_geometry(geometry, parts, catalog,
                                            driven_power_nets=driven_power_nets,
                                            subsys_boxes_override=subsys_boxes)
            sc_safe = score_pool(pool, detect_net_merge=True,
                                 detect_wire_over_pin_stub=True,
                                 detect_wire_body_lethal=True, detect_overlay_short=True,
                                 detect_annotation_stack=True)
            sc_p = score_pool(pool, detect_net_merge=True, detect_glyph_pierce=True)
            pierce = sum(1 for v in sc_p.all()
                         if v.kind.value == "wire_through_own_power_body")
            # SR-2166: a relocated glyph drawn on a foreign label's text is the
            # LETHAL ``power_glyph_on_label`` ``diagnose`` reads, but it is an INK
            # kind and this ruler runs with the ink frame off (SR-1548), so the pass
            # parked a GND on a label to clear a pierce (dual_ldo_power_tree under
            # SR-2125: C3's GND re-faced onto VDD_3V3, trading it for a colour-blind
            # ``wire_over_power_glyph`` LETHAL — level in the LETHAL slot). Carry
            # the count as a FIFTH element that ``_safety_holds`` never lets rise,
            # not folded into the LETHAL slot, so no trade can buy it.
            from ..sch.pair_classify import count_power_glyph_on_label
            return (*sc_safe.lex_tuple(), count_power_glyph_on_label(pool)), pierce
        finally:
            for q, sa, st, r, fa, fs in snap:
                q.sym_at, q.stub, q.rotation, q.flag_at, q.flag_stub = sa, st, r, fa, fs

    def setup(self):
        """Bodies, pin tips, the coincident-flag set, the SR-1503 test and foreign stubs."""
        from ..sch.geometry import body_world_bbox, pin_world_position
        parts, catalog, driven_power_nets = self.parts, self.catalog, self.driven_power_nets
        syms, bodies, pin_tips = self.syms, self.bodies, self.pin_tips
        carries_flag, flagged = self.carries_flag, self.flagged
        _pin_on_segment_interior, fstubs = self._pin_on_segment_interior, self.fstubs
        lib_of = self.lib_of
        bodies: dict[str, tuple] = {}
        for ref, p in parts.items():
            try:
                bodies[ref] = body_world_bbox(p, lib_of(p), catalog)
            except Exception:
                pass
        pin_tips: dict[tuple, tuple] = {}
        for ref, p in parts.items():
            try:
                for pad in catalog.pin_numbers(lib_of(p)):
                    pin_tips[(ref, str(pad))] = pin_world_position(p, str(pad), catalog)
            except Exception:
                pass

        # Which symbols carry a COINCIDENT PWR_FLAG (the emit loop's rule: the first
        # non-driven symbol of each net whose flag did NOT de-stack). Its flag can be
        # pierced independently of the GND glyph (max38641: the glyph is clear but the
        # coincident flag is raked), so the trigger/accept tests must see the flag too.
        carries_flag: set[int] = set()
        flagged: set[str] = set(driven_power_nets)
        for ps in syms:
            if getattr(ps, "lib", None) == "power:PWR_FLAG":
                flagged.add(ps.net)
                continue
            if ps.net in flagged:
                continue
            flagged.add(ps.net)
            if ps.flag_at is None:
                carries_flag.add(id(ps))

        # SR-1503: the detector's pin-on-wire-interior test (shared with the placer).
        from .layer1_geometry import wire_hygiene as _wh
        _pin_on_segment_interior = _wh.pin_on_segment_interior

        fstubs = _foreign_pin_stub_obstacles(parts, catalog, bodies, pin_tips)
        self.bodies, self.pin_tips, self.carries_flag = bodies, pin_tips, carries_flag
        self.flagged, self._pin_on_segment_interior = flagged, _pin_on_segment_interior
        self.fstubs = fstubs

    def start(self):
        """The initial emit-frame score; ``0`` when there is no pierce to clear."""
        cur_lex, cur_pierce, relocated = self.cur_lex, self.cur_pierce, self.relocated
        _score = self._score
        cur_lex, cur_pierce = _score()
        if cur_pierce == 0:
            return 0        # no through-wire pierce on this flip frame → nothing to do

        relocated = 0
        self.cur_lex, self.cur_pierce, self.relocated = cur_lex, cur_pierce, relocated

    def relocate_one(self, ps):
        """Clear one pierced glyph: hand off its coincident flag, else re-face / re-stub
        it. The running score and count are written back even on an early return."""
        from ..sch.label_geometry import bboxes_for_power_symbol_rotations
        from .layer1_geometry.flag_riders import carry, flag_riders, move_glyph
        from .layer1_geometry.power_glyph_refine import _own_stub_pierces as _own_pierce
        from .occupancy import power_symbol_bbox
        geometry, syms, _FP_HARD = self.geometry, self.syms, self._FP_HARD
        _SEG_HARD, carries_flag = self._SEG_HARD, self.carries_flag
        _pin_on_segment_interior, fstubs = self._pin_on_segment_interior, self.fstubs
        cur_lex, cur_pierce, relocated = self.cur_lex, self.cur_pierce, self.relocated
        rot, owner_pin, _obstacle_pierced = self.rot, self.owner_pin, self._obstacle_pierced
        _pierced_at, _wire_segs_excluding = self._pierced_at, self._wire_segs_excluding
        build_occ, _score = self.build_occ, self._score
        try:
            sym_cur = ps.sym_at if ps.sym_at is not None else ps.at
            wsegs = _wire_segs_excluding(ps)
            own_segs = list(zip(ps.stub, ps.stub[1:]))
            if not _pierced_at(ps, sym_cur, wsegs, own_segs=own_segs):
                return
            if not work_bound.take("emit_pierce_clear"):     # ≤ _SCORE_CAP scores each
                return
            own = owner_pin(ps)
            occ = build_occ(exclude=ps)
            ox, oy = ps.outward
            orig_sym, orig_stub, orig_rot = ps.sym_at, list(ps.stub), ps.rotation
            tips = list(self.pin_tips.values())
            _scored = 0
            _SCORE_CAP = 40   # bound the emit-frame scores per glyph on dense banks

            # FLAG REASSIGNMENT, cheapest of all: when the pierced obstacle is the
            # COINCIDENT PWR_FLAG (its rot-0 body extends the opposite way from the
            # glyph's, so a through-wire can pierce the flag while the glyph is clear —
            # dual_ldo_power_tree / mcu_decoupling_congestion under the S0 flip), no
            # glyph re-face can move it and every relocation keeps the anchor inside
            # the wire's span. But the flag has no reason to ride THIS glyph: hand it
            # to another same-net glyph whose coincident spot is wire-clear.
            # Emitted as ``flag_at=<carrier anchor>`` with a single-point
            # ``flag_stub`` — no stub wire, the flag pin bonds at the carrier's own
            # connection node exactly like the standard coincident emit (and
            # ``build_pool_from_geometry`` mirrors that emit, so the score gate is
            # faithful). Nothing visible moves except the flag, so this is tried
            # before any glyph re-face/relocate.
            if (id(ps) in carries_flag
                    and _obstacle_pierced("power:PWR_FLAG", ps.net, sym_cur, 0,
                                          wsegs + own_segs)):
                moved = False
                for ps2 in syms:
                    if _scored >= _SCORE_CAP:
                        break
                    if (ps2 is ps or ps2.net != ps.net
                            or getattr(ps2, "lib", None) == "power:PWR_FLAG"):
                        continue
                    s2 = ps2.sym_at if ps2.sym_at is not None else ps2.at
                    if _obstacle_pierced("power:PWR_FLAG", ps.net, s2, 0, wsegs):
                        continue
                    if _carrier_draws_flag_up_its_pin(ps2):
                        continue
                    ftab = bboxes_for_power_symbol_rotations(
                        ps.net, s2, lib_id="power:PWR_FLAG")
                    if occ.collides(ftab[0], net=ps.net, exempt_key=own,
                                    kinds=frozenset({"body", "title"})):
                        continue
                    # SCORE GATE — same bar as the glyph moves below: the pierce
                    # count must STRICTLY drop and no production-visible
                    # lethal/HARD/SOFT may rise (a reassigned flag landing on a
                    # caption is exactly what this rejects).
                    ps.flag_at, ps.flag_stub = s2, [s2]
                    lex1, pierce1 = _score()
                    _scored += 1
                    if pierce1 < cur_pierce and _safety_holds(lex1, cur_lex):
                        cur_lex, cur_pierce = lex1, pierce1
                        relocated += 1
                        moved = True
                        break
                    ps.flag_at, ps.flag_stub = None, []
                if moved and not _obstacle_pierced(
                        power_symbol_for(ps.net) or "power:GND", ps.net, sym_cur,
                        rot(ps), wsegs + own_segs):
                    return    # flag clear + glyph body clear → this symbol is done

            # Candidates, cheapest-collateral first: (a) re-FACE in place (anchor held →
            # the glyph text doesn't move onto a caption, lowest collateral) at each other
            # rotation — a GND pierced by a wire on one body side clears by facing the
            # body the other way; then (b) RELOCATE via the placer's own stub fan (outward
            # axis first, then reverse / perpendicular exits). Each candidate carries the
            # rotation it is emitted at so the pierce / own-pierce tests are faithful.
            cands = []  # (sym, path, rot)
            for r in (0, 90, 180, 270):
                if r != int(orig_rot):
                    cands.append((sym_cur, list(orig_stub), r))
            for outward in ((ox, oy), (-ox, -oy), (-oy, ox), (oy, -ox)):
                for sym, path in _pwr_stub_candidates(ps, outward=outward):
                    cands.append((sym, path, int(orig_rot)))
            # (c) DE-STUB (SR-806), appended LAST so it can never preempt a candidate
            # the fan above already clears: anchor the glyph AT the pin tip (zero-
            # length stub — the standard "power symbol directly on the pin" idiom).
            # ``_PWR_STUBS_MM`` starts at 2.54, so the fan can only push the glyph
            # AWAY from the pin; when a foreign trunk runs just beyond the glyph's
            # own body (dual_ldo_power_tree under the S0 flip: the VIN_5V trunk
            # 1.27 mm below the C3 GND anchor), every fan position keeps the body —
            # or the stub — on the trunk, while PULLING the glyph back to the pin
            # lifts the body clear without claiming any new area. Every consumer
            # walks ``zip(stub, stub[1:])`` / ``len(stub)-1``, so the single-point
            # path emits no stub wire and the glyph pin bonds at the part pin.
            # Same prefilter + strict score gate as every other candidate.
            if _on_grid(ps.at):
                cands.extend(
                    (ps.at, [ps.at], r)
                    for r in (int(orig_rot),
                              *(x for x in (0, 90, 180, 270) if x != int(orig_rot))))

            # SR-2015 / #319: a candidate that leaves the glyph on its pin tip, turned
            # back along the pin, is REFUSED. ``own`` is exempt from the body test
            # below and the score gate has no kind for a glyph on its own pin
            # (``power_glyph_into_own_pin`` is reporter-only, SR-2059), so sorting it
            # last still let it win when nothing else cleared the pierce: one HARD
            # traded for another. With no legal candidate the glyph stays where it is.
            # SR-2820: then a stub whose first leg runs back up the pin (live pin pose)
            # goes last (stable — the order is otherwise unchanged).
            live_ow = _live_tip_outward(self.parts, self.catalog, own, self.pin_tips, ps.at)
            cands = [c for c in cands
                     if not faces_into_own_pin(ps, c[2], sym=c[0], path=c[1])]
            cands.sort(key=lambda c: _stub_retraces(c[1], live_ow))
            # SR-2815: a PWR_FLAG handed to THIS glyph's anchor (the reassignment above,
            # run for another symbol) has no wire of its own — it goes where this goes.
            riders = flag_riders(syms, ps)
            own_flag = ps.flag_at, list(ps.flag_stub)      # SR-3076: its own follows it too
            best = None
            for sym, path, r in cands:
                if _scored >= _SCORE_CAP:
                    break
                gb = power_symbol_bbox(ps.net, sym, rotation=r)
                if occ.collides(gb, net=ps.net, exempt_key=own, kinds=_FP_HARD):
                    continue
                segs = list(zip(path, path[1:]))
                if any(occ.segment_collides(a, b, net=ps.net, exempt_key=own,
                                            kinds=_SEG_HARD) for a, b in segs):
                    continue
                if _own_pierce(ps.net, sym, r, segs):
                    continue
                if _cand_rakes_foreign_pin(segs, fstubs, own):
                    continue
                if _cand_rides_body(segs, self.bodies):
                    continue    # SR-2023: the score gate below is blind to an edge ride
                # SR-1503: never land the glyph's PIN on a drawn segment's interior —
                # own trunk included. The score gate below cannot see this: the
                # production scorer exempts a same-net graze, so this pass was
                # relocating bus_with_third_consumer's VCC glyph from a clear L-stub
                # straight onto the midpoint of its own trunk (wofp 0 → 1 on the
                # exemption-free detector the selection guard reads). Same rule as
                # the placer's ``wire_segs`` refusal, same detector geometry.
                if _pin_on_segment_interior(sym, wsegs):
                    continue
                # Reject a candidate stub that CROSSES or CONTACTS a foreign-net wire — the
                # inter_net_wire_crossing LETHAL (lt3045). This must be an EXPLICIT geometric
                # check, NOT left to the score gate: ``build_pool_from_geometry``'s synthetic
                # wire obstacles carry no net identity, so ``score_pool`` cannot fire the
                # net-dependent inter_net_wire_crossing / _overlap kinds — the floor's
                # serialize→reparse score (which infers wire nets) does. Same test the
                # ``_relocate_crossing_stubs`` backstop uses, so it is detector-faithful.
                if any(_seg_pair_interior_cross(s, (w.a, w.b))
                       or _seg_foreign_contact(s, (w.a, w.b))
                       for s in segs for w in geometry.wires if w.net != ps.net):
                    continue
                # Cheap geometric pre-filter: the candidate glyph + coincident flag must be
                # wire-pierce-free (skip the expensive score for hopeless candidates).
                ps.rotation = float(r)
                still = _pierced_at(ps, sym, wsegs, own_segs=segs)
                ps.rotation = orig_rot
                if still:
                    continue
                # SCORE GATE (the collateral guard): apply the trial, score the true emit-
                # frame pool, revert. Keep the FIRST candidate whose ``wire_through_own_
                # power_body`` pierce count STRICTLY drops AND raises no production-visible
                # lethal / HARD / SOFT above the running best — so a pierce clear can never
                # buy a label_over_annotation / dense_anchor / overlay-short (the dense-
                # C-bank trap SR-245 flagged for placer-scoped guards). The re-face-first
                # candidate order means the accepted move is the lowest-collateral one.
                move_glyph(ps, sym, path, geometry, tips)
                ps.rotation = float(r)
                carry(riders, sym)
                lex1, pierce1 = _score()
                ps.sym_at, ps.stub, ps.rotation = orig_sym, list(orig_stub), orig_rot
                ps.flag_at, ps.flag_stub = own_flag[0], list(own_flag[1])
                carry(riders, None)
                _scored += 1
                if pierce1 < cur_pierce and _safety_holds(lex1, cur_lex):
                    best = (sym, list(path), float(r), lex1, pierce1)
                    break
            if best is not None:
                move_glyph(ps, best[0], best[1], geometry, tips)
                ps.rotation = best[2]
                carry(riders, best[0])
                cur_lex, cur_pierce = best[3], best[4]
                relocated += 1
        finally:
            self.cur_lex, self.cur_pierce, self.relocated = cur_lex, cur_pierce, relocated

    def finish(self):
        """SR-126 residual: slide the piercing wire's corner when a pierce survives."""
        geometry, syms, pin_tips = self.geometry, self.syms, self.pin_tips
        carries_flag, cur_lex, cur_pierce = self.carries_flag, self.cur_lex, self.cur_pierce
        relocated, rot, _clip, _score = self.relocated, self.rot, self._clip, self._score
        # ── SR-126 residual — move the piercing WIRE's approach, not the glyph ─────
        #
        # The loop above can only move a power SYMBOL (re-face / re-stub) or hand off
        # a COINCIDENT PWR_FLAG. A whole class of pierce survives that by
        # construction: when the pierced obstacle is a DE-STACKED PWR_FLAG — one that
        # got its own ``flag_at`` + ``flag_stub`` instead of riding the glyph anchor —
        # it is NOT in ``carries_flag``, so ``_pierced_at`` never tests its box. The
        # per-symbol trigger then reports False for every symbol while ``_score``
        # still counts the pierce, and the actor returns 0 having moved nothing. That
        # is the exact shape of SR-126's two named residuals, and it is why "no glyph
        # re-pose clears them" — the pierced obstacle was never a re-pose candidate.
        #
        # Measured on ``dual_ic_star_ground``: the Cu1→U1 GND riser sits at x=120.65
        # and the GND flag box spans x∈[120.41, 123.44] — the riser clips its
        # bottom-left corner by 0.24 mm, for 0.50 mm of run. Nothing about the GND
        # glyph is wrong; the WIRE passes 0.24 mm too far right.
        #
        # The only wire reshape that is connectivity-IDENTICAL *by construction* is a
        # Z-BEND SLIDE: three chained same-net segments ``P0 -h- C1 -v- C2 -h- P3``
        # (or the transpose) whose two interior corners are PRIVATE — no pin, label,
        # power stub vertex, junction or third wire touches them. Sliding the shared
        # corner coordinate moves C1/C2 only: P0 and P3 (the bonded ends) never move,
        # the chain stays a chain, and the emitted junction set is recomputed from
        # wire endpoints (``_junction_points_from``) so no dot appears or vanishes.
        # Endpoints untouched + chain intact ⇒ the netlist cannot change.
        #
        # Runs LAST and only on a still-pierced frame, so every fixture the glyph loop
        # already cleared — and every pierce-free fixture — is byte-identical.
        if cur_pierce > 0:
            relocated += _slide_pierced_wire_corner(
                geometry, syms, pin_tips, carries_flag, _clip, rot, _score,
                [cur_lex, cur_pierce])
        self.relocated = relocated


@work_bound.stage("emit_pierce_clear")
def _relocate_pierced_glyphs(parts, catalog, geometry, title_bboxes,
                             *, driven_power_nets=frozenset(),
                             subsys_boxes=None) -> int:
    """SR-247 (lever-carried): clear any power glyph — OR its coincident PWR_FLAG —
    whose body is pierced by a through-wire on the FINAL emitted frame.

    The SR-192 S0 ``label_outward_justify`` flip perturbs the plain-label footprints,
    which shifts the upstream power-glyph PLACEMENT (and the serializer's own
    relocate passes) so a GND glyph / a de-stack-failed coincident PWR_FLAG lands ON
    a foreign — or same-net trunk — horizontal wire: a ``wire_through_own_power_body``
    HARD. That pierce is a FOREIGN/through-wire crossing the glyph body, NOT the
    glyph's own connection stub (measured on max38641 / tps546c23 / tps65263 — the
    SR-245 "own-stub" hypothesis was refuted by per-wire attribution), so neither
    ``glyph_pierce_refine`` (own-stub re-face — and it scores a pre-serialize pool
    that DIVERGES from this post-translate/post-relocate frame, so it mis-targets)
    nor the S1 ``power_glyph_avoid_pierce`` relocate clears it.

    This runs as a serializer LAST actor on the post-translate, post-joint-relocate
    geometry — exactly the frame the floor scores. When the pierced obstacle is the
    coincident PWR_FLAG itself (the glyph body is clear), it first tries handing the
    flag to another same-net glyph whose coincident spot is wire-clear (no re-face
    can move the flag, and relocations keep the anchor inside the piercing wire's
    span); otherwise it re-stubs the pierced glyph via its OWN
    ``_pwr_stub_candidates`` to the closest position whose glyph AND
    coincident flag are wire-clear — falling back to the SR-806 DE-STUB (glyph
    anchored AT the pin tip, zero-length stub) when every fan position stays on
    the trunk — reusing the same HARD-clear / no-own-pierce /
    no-foreign-pin-rake bar the other relocate passes enforce, so the move introduces
    no short / overlap / body-cross / rake by construction. Connectivity-preserving:
    the stub still runs pin→glyph and the coincident flag rides the glyph. Only
    active under ``geometry.own_stub_pierce_guard`` (set from
    ``label_outward_justify``) OR the standalone ``geometry.pierce_clear`` (SR-126
    item 2 — the same actor without the unrelated S0 justify flip). Both OFF ⇒ the
    default path never runs it and is byte-identical.
    Leaves a glyph put when no clear candidate exists (never regresses). Returns the
    count relocated."""
    if not (bool(getattr(geometry, "own_stub_pierce_guard", False))
            or bool(getattr(geometry, "pierce_clear", False))):
        return 0

    syms = list(geometry.power_symbols)
    if not syms:
        return 0
    g = _GlyphPass(parts, catalog, geometry, title_bboxes, driven_power_nets, subsys_boxes,
                   syms)
    g.setup()
    early = g.start()
    if early is not None:
        return early
    for ps in syms:
        g.relocate_one(ps)
    g.finish()
    return g.relocated


def _point_on_other_wire(pt, segs, tol: float = 0.05) -> bool:
    """Would ``pt`` land on any of ``segs`` (interior OR endpoint)? A Z-bend corner
    that does creates a KiCad junction node the emit would draw a dot for — a
    topology change, so the slide must refuse it."""
    from .layer1_geometry.foreign_wire import _on_seg_interior_or_corner
    return any(_on_seg_interior_or_corner(pt, a, b, tol) for a, b in segs)


def _slide_pierced_wire_corner(geometry, syms, pin_tips, carries_flag,
                               _clip, rot, _score, state) -> int:
    """SR-126 — slide the private corner of a Z-bend whose middle leg pierces a power
    obstacle, so the wire's APPROACH moves off the body (the glyph stays put).

    See the call site for why a glyph move cannot reach these. Connectivity is
    preserved structurally: only the two interior corners of a 3-segment same-net
    chain move, and only when nothing else touches them.

    Candidate corners are the 1.27 mm grid positions strictly between the two
    fixed ends, nearest-first (least visual change). Each is filtered
    geometrically for the net-DEPENDENT lethals the in-memory pool cannot see —
    its synthetic wire obstacles carry no net identity, so ``score_pool`` can
    never fire ``inter_net_wire_crossing`` / ``_overlap`` / ``net_merge``; the
    same explicit ``_seg_pair_interior_cross`` / ``_seg_foreign_contact`` bar
    ``_relocate_crossing_stubs`` uses stands in. Everything else (body cross,
    pin-stub rake, overlay short, annotation stack) is left to the SCORE GATE,
    which is the same bar the glyph moves clear: the pierce count must STRICTLY
    drop and no production-visible lethal/HARD/SOFT may rise.

    ``state`` is the caller's running ``[safety_lex, pierce_count]``, carried as a
    mutable cell so an accepted slide raises the caller's bar exactly as an
    accepted glyph move does (the two passes share one monotone ratchet).

    Returns the number of Z-bends slid.
    """
    wires = geometry.wires
    if len(wires) < 3:
        return 0

    _SCORE_CAP = 24     # bound the emit-frame scores spent on wire slides

    # Vertices that must never move: every pin tip, label anchor and power
    # glyph/flag anchor or stub vertex. A corner sitting on one of those is a
    # BOND point, not a free bend, and sliding it would island something.
    pinned = {_vkey(xy) for xy in pin_tips.values()}
    for ps in syms:
        pinned.add(_vkey(ps.at))
        if ps.sym_at is not None:
            pinned.add(_vkey(ps.sym_at))
        if ps.flag_at is not None:
            pinned.add(_vkey(ps.flag_at))
        for pt in list(ps.stub) + list(ps.flag_stub):
            pinned.add(_vkey(pt))
    for lb in getattr(geometry, "labels", ()) or ():
        pinned.add(_vkey(lb.at))

    pierces_any = _pierce_probe(syms, carries_flag, rot, _clip)

    slid = 0
    scored = 0
    for mi in range(len(wires)):
        if scored >= _SCORE_CAP or state[1] == 0:
            break
        if not pierces_any((wires[mi].a, wires[mi].b)):
            continue
        zb = _zbend_around(wires, mi, pinned)
        if zb is None:
            continue
        moved, spent = _try_slide_zbend(wires, mi, zb, syms, pierces_any,
                                        _score, state, _SCORE_CAP - scored)
        scored += spent
        slid += int(moved)
    return slid


def _vkey(p) -> tuple:
    """Vertex identity for wire-graph adjacency (float noise tolerant)."""
    return (round(p[0], 3), round(p[1], 3))


def _pierce_probe(syms, carries_flag, rot, clip):
    """A ``seg -> bool`` closure: does this wire segment pierce ANY power obstacle?

    The obstacle set is every box the DETECTOR sees — glyph bodies AND flag
    bodies, **including DE-STACKED flags**. That last part is precisely what
    ``_relocate_pierced_glyphs._pierced_at`` is blind to, and it is what makes
    SR-126's residual reachable at all.

    ⚠ SNAP FIRST. ``_GLYPH_PIERCE_MIN_MM`` is a hard ``run > 0.5`` threshold and
    these residuals sit exactly ON it — dual_ic_star_ground's riser measures
    run = 0.50 mm dead. The emitted file carries grid-snapped coordinates and
    scores 0.5000000000000142 (fires); the raw in-memory geometry carries the
    translate's float noise (y = 111.75999999999999) and scores
    0.4999999999999858 (does not). A probe written on the unsnapped geometry is
    therefore blind to exactly the defect this pass exists to clear, while
    ``_score`` — which snaps, as the emit does — counts it. Snap the WIRE and the
    ANCHOR (both on-grid by construction); never the box edges, which are
    sub-grid offsets from the anchor and would move 0.5 mm if rounded.
    """
    from ..sch.boundary_score import _GLYPH_PIERCE_MIN_MM, _glyph_pierce_run_pen
    from ..sch.label_geometry import bboxes_for_power_symbol_rotations

    boxes = []
    for ps in syms:
        s = ps.sym_at if ps.sym_at is not None else ps.at
        entries = [(power_symbol_for(ps.net) or "power:GND", ps.net, s, rot(ps))]
        if ps.flag_at is not None:
            entries.append(("power:PWR_FLAG", ps.net, ps.flag_at, 0))
        elif id(ps) in carries_flag:
            entries.append(("power:PWR_FLAG", ps.net, s, 0))
        for lib_id, net, raw_anchor, r in entries:
            anchor = _snap(raw_anchor)
            table = bboxes_for_power_symbol_rotations(net, anchor, lib_id=lib_id)
            bb = table.get(int(r) % 360, table[0])
            boxes.append((clip(bb, anchor[0], anchor[1]), anchor))

    def pierces_any(seg) -> bool:
        snapped = (_snap(seg[0]), _snap(seg[1]))
        for box, anchor in boxes:
            run, pen = _glyph_pierce_run_pen(snapped, box, anchor)
            if run > _GLYPH_PIERCE_MIN_MM and pen > _GLYPH_PIERCE_MIN_MM:
                return True
        return False

    return pierces_any


def _zbend_around(wires, mi, pinned):
    """The Z-bend whose MIDDLE leg is ``wires[mi]``, or ``None``.

    A slidable Z is ``P0 -h- C1 -v- C2 -h- P3`` (or the transpose) where both
    interior corners are PRIVATE: degree exactly 2 in the wire graph and not a
    pin / label / power anchor or stub vertex. Anything else — a junction, a
    dead end, a mixed-net chain, a non-monotone U — is refused, because sliding
    it could not be proven connectivity-neutral.

    Returns ``(i1, i2, ax, p0, p3, ka, kb)``: the two outer segment indices, the
    axis the corner slides along (0 = x), the two fixed ends, and the corner
    vertex keys."""
    wm = wires[mi]
    ka, kb = _vkey(wm.a), _vkey(wm.b)
    if ka in pinned or kb in pinned:
        return None
    at_vertex: dict = {}
    for i, w in enumerate(wires):
        at_vertex.setdefault(_vkey(w.a), []).append(i)
        at_vertex.setdefault(_vkey(w.b), []).append(i)
    na = [i for i in at_vertex.get(ka, ()) if i != mi]
    nb = [i for i in at_vertex.get(kb, ()) if i != mi]
    if len(na) != 1 or len(nb) != 1:
        return None
    i1, i2 = na[0], nb[0]
    w1, w2 = wires[i1], wires[i2]
    if w1.net != wm.net or w2.net != wm.net:
        return None

    def horiz(w):
        return abs(w.a[1] - w.b[1]) < 1e-6 and abs(w.a[0] - w.b[0]) > 1e-6

    def vert(w):
        return abs(w.a[0] - w.b[0]) < 1e-6 and abs(w.a[1] - w.b[1]) > 1e-6

    if vert(wm) and horiz(w1) and horiz(w2):
        ax = 0
    elif horiz(wm) and vert(w1) and vert(w2):
        ax = 1
    else:
        return None
    p0 = w1.b if _vkey(w1.a) == ka else w1.a
    p3 = w2.b if _vkey(w2.a) == kb else w2.a
    lo, hi = sorted((p0[ax], p3[ax]))
    if not (lo + 1e-6 < wm.a[ax] < hi - 1e-6):
        return None     # not a monotone Z — a U-bend would change shape wholesale
    return (i1, i2, ax, p0, p3, ka, kb)


def _try_slide_zbend(wires, mi, zb, syms, pierces_any, _score, state, budget):
    """Try each candidate corner for one Z-bend, cheapest first; apply the first
    that clears the pierce without raising anything. Returns ``(moved, spent)``.

    Candidates are the 1.27 mm grid positions strictly between the two fixed
    ends, nearest-first (least visual change). Each is filtered geometrically for
    the net-DEPENDENT lethals the in-memory pool cannot see — its synthetic wire
    obstacles carry no net identity, so ``score_pool`` can never fire
    ``inter_net_wire_crossing`` / ``_overlap`` / ``net_merge``; the same explicit
    ``_seg_pair_interior_cross`` / ``_seg_foreign_contact`` bar
    ``_relocate_crossing_stubs`` uses stands in. Everything else (body cross,
    pin-stub rake, overlay short, annotation stack) is left to the SCORE GATE."""
    i1, i2, ax, p0, p3, ka, kb = zb
    wm, w1, w2 = wires[mi], wires[i1], wires[i2]
    lo, hi = sorted((p0[ax], p3[ax]))
    cur_c = wm.a[ax]
    steps = round((hi - lo) / _GRID_MM)
    cands = [lo + k * _GRID_MM for k in range(1, steps)
             if abs(lo + k * _GRID_MM - cur_c) > 1e-6]
    cands.sort(key=lambda c: abs(c - cur_c))
    if not cands:
        return False, 0

    others = [(w.a, w.b) for j, w in enumerate(wires) if j not in (mi, i1, i2)]
    foreign = [(w.a, w.b) for j, w in enumerate(wires)
               if j not in (mi, i1, i2) and w.net != wm.net]
    for ps in syms:
        if ps.net == wm.net:
            continue
        foreign += list(zip(ps.stub, ps.stub[1:], strict=False))
        foreign += list(zip(ps.flag_stub, ps.flag_stub[1:], strict=False))

    oa, ob = wm.a[1 - ax], wm.b[1 - ax]
    cur_lex, cur_pierce = state
    spent = 0
    for c in cands:
        if spent >= budget:
            break
        c1, c2 = ((c, oa), (c, ob)) if ax == 0 else ((oa, c), (ob, c))
        trial = [(p0, c1), (c1, c2), (c2, p3)]
        if any(pierces_any(s) for s in trial):
            continue
        # A corner landing on another wire bonds a new node — refuse.
        if _point_on_other_wire(c1, others) or _point_on_other_wire(c2, others):
            continue
        # Net-dependent lethals the pool is structurally blind to.
        if any(_seg_pair_interior_cross(s, f) or _seg_foreign_contact(s, f)
               for s in trial for f in foreign):
            continue
        snap = ((w1.a, w1.b), (wm.a, wm.b), (w2.a, w2.b))
        if _vkey(w1.a) == ka:
            w1.a = c1
        else:
            w1.b = c1
        if _vkey(w2.a) == kb:
            w2.a = c2
        else:
            w2.b = c2
        wm.a, wm.b = (c1, c2) if _vkey(snap[1][0]) == ka else (c2, c1)
        lex1, pierce1 = _score()
        spent += 1
        if pierce1 < cur_pierce and _safety_holds(lex1, cur_lex):
            state[0], state[1] = lex1, pierce1
            return True, spent
        (w1.a, w1.b), (wm.a, wm.b), (w2.a, w2.b) = snap
    return False, spent


def _seg_through_bbox(a, b, bbox, *, inset: float = 0.3, steps: int = 24) -> bool:
    """True if segment a→b passes through the (inset-shrunk) interior of bbox."""
    x0, y0, x1, y1 = bbox[0] + inset, bbox[1] + inset, bbox[2] - inset, bbox[3] - inset
    if x1 <= x0 or y1 <= y0:
        return False
    for i in range(steps + 1):
        t = i / steps
        px = a[0] + t * (b[0] - a[0])
        py = a[1] + t * (b[1] - a[1])
        if x0 < px < x1 and y0 < py < y1:
            return True
    return False
