"""Power-glyph + label refine — the genuine LAST actor (opt-in, score-gated).

Step 0 (design/sch_gd_step0_verdict_2026-05-30.md
(NOT IN THE REPO, SR-1405)) proved the honest-cost gap is
recoverable at serialize stage by moves the pipeline never makes: relocating a
power symbol's GLYPH off its same-net siblings / a foreign body's pin band, and
re-orienting net labels / power glyphs. The upstream power placer
(``glue._place_power_keepout``) searches the same stub grid but (a) EXEMPTS
same-net glyph overlap (electrically fine — two GND flags may stack) and (b) is
BLIND to the honest legibility cost (``glue._to_pool`` omits labels/power/pin-text
→ ``res.score``=(0,0,0,0)). So ``same_net_power_symbol_overlap`` plus
``structural_pin_label`` / ``raw:power_symbol×label`` residue survives.

This MUST run AFTER ``wire_hygiene`` (which itself re-stubs power via
``restub_dirty_power`` and would otherwise clobber these moves) — i.e. as the very
last geometry actor in ``run_on_spec``, on the final emitted geometry. Putting it
inside ``legibility_refine`` (mid-pipeline) was MEASURED to backfire (its moves got
overwritten downstream → net cost rose).

Move set (all connectivity-preserving):
- power-glyph POSITION: relocate via the placer's own ``_pwr_stub_candidates``
  (stub length × lateral fan; the stub wire follows pin→glyph).
- net-label ROTATION (0/90/180/270): flips text-extend direction; anchor held.
- power-glyph ROTATION: glyph orientation only.

Gate (per accepted move): lethal/HARD counts held at baseline AND SOFT count not
risen AND the honest ``area_weighted_legibility_cost`` strictly drops. Reverts each
trial; greedy best-candidate coordinate descent to convergence. So it strictly
lowers the honest cost or no-ops — and on placement-saturated banks (mcu dense
quad-decoupling, where every candidate still overlaps a sibling) it correctly
no-ops. Step-0-validated: bq25622 81→24, dual_ldo 62→19 with lethal/HARD held.

Default OFF: each candidate is a full serialize+parse+score, so the
per-symbol × tier×lateral sweep is too slow for the default build path until an
in-memory honest pool lands. Opt in via ``run_on_spec(power_glyph_refine=True)``.
"""
from typing import Optional

from ...sch.boundary_score import score_pool
from .. import work_bound
from .._util import _GRID_MM, _XY, _BBox, _segs_cross, _segs_overlap_collinear
from ..diagnostics import Diagnostics
from ..glyph_reface import faces_into_own_pin
from ..ir import Geometry
from ..layer0_invariants.legibility import (
    LegibilityWeights,
    area_weighted_legibility_cost,
)

# Phase 2: the power-symbol keepout placer + PWR_FLAG de-stack moved here from
# glue.py (used by glue._run_once). Occupancy helpers + geom predicates resolve to
# sch_gd's leaf modules; nothing here imports glue.
from ..occupancy import Occupancy as _Occupancy
from ..occupancy import power_symbol_bbox as _power_symbol_bbox
from ..occupancy import rotation_for_outward as _rotation_for_outward
from . import flag_riders as _riders
from . import glyph_face_pin_fallback as _face_pin
from .glyph_contacts import pin_tips_by_net
from .port_label import pin_text_zones_by_pad
from .wire_label import _horizontalize_net_labels

_EPS = 1e-6
_ROTS = (0.0, 90.0, 180.0, 270.0)

#: SR-2505 / SR-2461: the honest cost's charge, per crossing, for a plain net label whose
#: text a foreign wire runs across (``wire_across_flag.plain_label_crossings``). The
#: area-weighted cost prices that pair by the area the two boxes share — a 0.1 mm
#: wire across 1.8 mm of text, a 0.18 mm² ``sub_threshold_graze`` — so the descent
#: saw a label lying across another net's wire and the same label turned along its
#: own wire as a tie (tps546c23: PMB_DATA rot 0 across R4's VIN lead 206.28, rot 90
#: 206.29), kept the crossing, and R4's Value was pushed 11 mm off its part. 2.0 is
#: the per-event floor ``area_weighted_legibility_cost`` gives the aggregate kinds
#: whose area is 0 by construction (``aggregate_area_floor_mm2``) at the default
#: severity. It is a cost, not a veto: a rotation that clears a crossing still has
#: to hold the gate (lethal / HARD / SOFT not risen). Only a LABEL's rotation is
#: charged; glyph relocations / rotations keep the plain honest cost (charging those
#: too re-placed tps546c23's GND glyphs onto one long stub across the GND pin wires,
#: which the blind judge read as worse). 0 turns it off.
LABEL_TEXT_CROSSING_COST: float = 2.0


def _label_crossing_cost(pool) -> float:
    """``LABEL_TEXT_CROSSING_COST`` per plain label drawn across a foreign wire."""
    if not LABEL_TEXT_CROSSING_COST:
        return 0.0
    from ...sch.wire_across_flag import plain_label_crossings
    return LABEL_TEXT_CROSSING_COST * len(plain_label_crossings(pool))


def _level_again(level, build_pool, lie_down, diag) -> None:
    """The names of ``level`` that the descent stood up pass R3's own test (#366): level again
    (``lie_down``), or upright because level covers something, with the record that says so. That
    test does not see wires, so a name that a foreign wire would cross stays upright too."""
    for lab in level:
        up, side = lab.rotation, lab.justify
        if not round(up) % 180:
            continue
        crossed = _label_crossing_cost(build_pool())
        lie_down(lab)
        if lab.rotation != up and _label_crossing_cost(build_pool()) > crossed:
            lab.rotation, lab.justify = up, side
            if diag is not None:
                diag.record(component="wire_hygiene", subject=lab.net, decision="kept_vertical",
                            rule="net_label_horizontal",
                            rationale=f"{lab.net} stays {int(up)}: level, a wire crosses it")


@work_bound.stage("glyph_label_refine")
def refine_power_glyphs(
    geometry: Geometry,
    parts: dict,
    catalog,
    *,
    driven_power_nets=frozenset(),
    weights: Optional[LegibilityWeights] = None,
    max_iters: int = 12,
    avoid_own_pierce: bool = False,
    avoid_inter_net_stack: bool = False,
    avoid_body_overlap: bool = False,
    diag: Optional[Diagnostics] = None,
    ref_bboxes: dict | None = None,
) -> dict:
    """Greedy honest-cost descent over power-glyph position + label/power rotation.

    Mutates ``geometry`` in place. Returns a small report dict. No-op (and cheap)
    when there are no power symbols and no labels.

    ``avoid_own_pierce`` (S1, opt-in, DEFAULT OFF): fold ``wire_through_own_power_body``
    (a power glyph pierced by ITS OWN pin→glyph stub) into the objective so the descent
    PREFERS the ``_pwr_stub_candidates`` relocation / rotation that puts the glyph body
    OFF its own stub. The move-set is unchanged (relocate + rotate); only the objective
    and gate grow a pierce term. Lexicographic objective ``(pierce, honest_cost)``: a
    candidate wins if the pierce count strictly drops, or ties and the honest cost
    strictly drops. The lethal/HARD/SOFT guard uses the FULLER safety detector set
    (``detect_overlay_short`` / ``detect_annotation_stack`` / ``detect_wire_over_pin_stub``
    / ``detect_wire_body_lethal``) — matching ``refine_glyph_pierce``'s ``sc_safe`` — so a
    relocation that trades a pierce for an overlay-short / annotation-stack the base
    ``detect_net_merge``-only score can't see is REJECTED (the crystal_load_caps trap).
    With the flag OFF the pierce count is held at 0 and the objective collapses to the
    original strict-cost-descent → byte-identical to the shipped lever. This runs AFTER
    the DEFAULT-ON ``glyph_pierce_refine`` (rotation-only re-face), so it only attacks the
    residual pierces pure rotation-in-place couldn't clear (adding the lateral-fan
    relocate DOF). Complements — does not replace — ``glyph_pierce_refine`` /
    ``_nudge_pierced_hosts``.

    ``avoid_inter_net_stack`` (SR-280, opt-in, DEFAULT OFF): additionally fold
    ``inter_net_power_symbol_overlap`` (a GND glyph drawn on a foreign rail's glyph —
    reads as the rails bonded, ERC-silent) into the objective, ABOVE pierce: the full
    lexicographic objective is ``((stack, pierce), honest_cost)`` (stack is the LETHAL
    kind, pierce the HARD one). Same move set, same fuller-safety-lex guard — the
    stack count comes from the guard's own ``sc_safe`` (``detect_overlay_short``
    classifies the cross-net glyph pair as INTER_NET_POWER_SYMBOL_OVERLAP), so no
    extra score pass. Neither counter may ever rise (componentwise gate — a stack
    win may not buy a new pierce, and vice versa). With both flags OFF the objective
    vector is pinned at ``(0, 0, 0)`` → byte-identical strict-cost descent.

    ``avoid_body_overlap`` (SR-325, opt-in, DEFAULT OFF): additionally fold
    ``power_glyph_on_body`` (a power glyph drawn ON a FOREIGN part body — reads as the
    rail bonded to that part, a genuinely misleading short-like glyph, one of the more
    common fallback artifacts around indicator LEDs / single-pin-to-GND parts) into the
    objective. Like ``inter_net_power_symbol_overlap`` it is a LETHAL kind under
    ``detect_overlay_short`` (POWER_GLYPH_ON_BODY ∈ OVERLAY_SHORT_KINDS), so it is
    counted off the SAME ``sc_safe`` pass and gets the same kind-honest lethal handling
    (its own instances subtracted from the guard lex, excluded from the identity set) —
    the descent PREFERS the ``_pwr_stub_candidates`` relocation / rotation that seats the
    glyph clear of the body. Objective vector is ``(stack, pierce, body)``; no counter
    may rise. With all three flags OFF the vector is pinned at ``(0, 0, 0)`` →
    byte-identical strict-cost descent.
    """
    weights = weights if weights is not None else LegibilityWeights()
    if not geometry.power_symbols and not geometry.labels:
        return {"n_accepted": 0}

    from ...sch.obstacle_pool_from_geometry import build_pool_from_geometry
    from ..serialize import _pwr_stub_candidates

    def _build_pool():
        """The production honest pool (labels + PIN_TEXT + power glyphs) for the
        CURRENT geometry, built in-memory — same obstacle set as
        serialize→build_pool_from_sch (proven byte-identical), without the
        serialize-text + sexpr-reparse round-trip. Models the #111c flag flip
        faithfully like every other caller (SR-622 re-unification)."""
        return build_pool_from_geometry(
            geometry, parts, catalog, driven_power_nets=driven_power_nets)

    def _score():
        """(lex, cost, pierce) of the current geometry on the honest ruler.

        SIDE-EFFECT-FREE w.r.t. geometry: ``_build_pool`` (like ``serialize``) runs
        ``_joint_relocate_boxed_ics``, which MUTATES power symbols' sym_at/stub in
        place. The candidate loops restore only the ONE glyph under trial, so without
        this guard those relocations accumulate across hundreds of candidates and the
        geometry DRIFTS — on four_sided_chip (an IC ringed by power on all 4 sides,
        where the relocation is active) the drift silently grew a HARD the gate never
        accepted. Snapshot every power symbol before scoring and restore after, so the
        score reflects the relocated state (correct) but the mutation never persists.

        ``obj`` is the safety-objective vector ``(stack, pierce)`` — pinned at
        ``(0, 0)`` unless a safety mode is on. Then ``lex`` is the FULLER safety lex
        (the crystal_load_caps guard); ``stack`` counts ``inter_net_power_symbol_
        overlap`` off that same safety score (``detect_overlay_short`` ON) when
        ``avoid_inter_net_stack``; ``pierce`` counts ``wire_through_own_power_body``
        (``detect_glyph_pierce`` ON) when ``avoid_own_pierce``. ``cost`` always comes
        from the base ``detect_net_merge``-only score so the honest-cost notion is
        identical in all modes.
        """
        snap = _riders.snap_glyphs(geometry)
        try:
            pool = _build_pool()
            sc = score_pool(pool, detect_net_merge=True)
            cost = area_weighted_legibility_cost(sc, pool, weights).total
            _xing["cost"] = _label_crossing_cost(pool) if _xing["on"] else 0.0
            if not (avoid_own_pierce or avoid_inter_net_stack or avoid_body_overlap):
                return sc.lex_tuple(), cost, (0, 0, 0), frozenset()
            # Safety mode: guard on the fuller safety detector set (so a relocation can't
            # trade a pierce for an overlay_short / annotation_stack the base score is
            # blind to — refine_glyph_pierce's sc_safe lesson), count the objective(s).
            sc_safe = score_pool(pool, detect_net_merge=True,
                                 detect_wire_over_pin_stub=True, detect_wire_body_lethal=True,
                                 detect_overlay_short=True, detect_annotation_stack=True)
            stack = (sum(1 for v in sc_safe.all() if v.kind.value == _STACK_KIND)
                     if avoid_inter_net_stack else 0)
            # SR-325 — power_glyph_on_body (a power glyph on a FOREIGN body — reads as the
            # rail bonded to that part). Like the stack it is itself LETHAL under
            # detect_overlay_short (POWER_GLYPH_ON_BODY ∈ OVERLAY_SHORT_KINDS), so it
            # comes from the same sc_safe pass and gets the same kind-honest treatment.
            body = (sum(1 for v in sc_safe.all() if v.kind.value == _BODY_KIND)
                    if avoid_body_overlap else 0)
            pierce = 0
            if avoid_own_pierce:
                sc_pierce = score_pool(pool, detect_net_merge=True, detect_glyph_pierce=True)
                pierce = sum(1 for v in sc_pierce.all() if v.kind.value == _PIERCE_KIND)
            lex = sc_safe.lex_tuple()
            ids = frozenset()
            # KIND-HONEST gate (measured on four_sided_chip): the stack / body kinds are
            # themselves LETHAL under detect_overlay_short, so a count-level lethal gate
            # lets the descent TRADE one for a DIFFERENT lethal (wire_through_foreign_pin)
            # at zero net count. Subtract the objective's OWN lethal kinds from the lex —
            # the gate then reads "no OTHER lethal may rise" and the trade is rejected,
            # not laundered. (Pierce needs no such exclusion: detect_glyph_pierce is not
            # in sc_safe, so the safety lex never counted it.)
            _lethal_obj_kinds = set()
            if avoid_inter_net_stack:
                _lethal_obj_kinds.add(_STACK_KIND)
            if avoid_body_overlap:
                _lethal_obj_kinds.add(_BODY_KIND)
            if _lethal_obj_kinds:
                _own = sum(1 for v in sc_safe.lethal
                           if v.kind.value in _lethal_obj_kinds)
                lex = (lex[0] - _own,) + lex[1:]
                # IDENTITY set of the non-objective lethals (measured, four_sided
                # second trap): the in-memory baseline can carry a lethal that
                # serialize's relocate_crossing_stubs FIXES at emit time, so a pure
                # count gate (1 <= 1) lets a candidate swap it for a DIFFERENT
                # lethal instance serialize can't fix. Gate on the instance set —
                # a candidate may only carry non-objective lethals the baseline
                # already had (subset), never new ones at equal count.
                ids = frozenset((v.kind.value, v.items) for v in sc_safe.lethal
                                if v.kind.value not in _lethal_obj_kinds)
            return lex, cost, (stack, pierce, body), ids
        finally:
            _riders.restore_glyphs(snap)

    # SR-2505: the label-crossing charge (``_label_crossing_cost``) of the geometry
    # ``_score`` last scored, computed only while ``on`` — the label-rotation loop.
    _xing = {"on": False, "cost": 0.0}

    lex0, cost0, obj0, ids0 = _score()
    lethal0, hard0, soft0, _cos0 = lex0
    cur_lex, cur_cost, cur_obj = lex0, cost0, obj0
    n_accepted = 0
    level = [lab for lab in geometry.labels if not round(lab.rotation) % 180]
    pin_tips = [xy for xy, _net in pin_tips_by_net(parts, catalog, None)]   # SR-3076

    def _better(o1: tuple, c1: float, o0: tuple, c0: float) -> bool:
        """Lexicographic ((stack, pierce), cost) — a strict improvement over (o0, c0)."""
        return o1 < o0 or (o1 == o0 and c1 < c0 - _EPS)

    def _gate(lex1: tuple, cost1: float, obj1: tuple, ids1: frozenset) -> bool:
        return (
            ids1 <= ids0                           # no NEW non-objective lethal instance
            and lex1[0] <= lethal0
            and lex1[1] <= hard0
            and lex1[2] <= cur_lex[2]              # SOFT never rises (no defect trades)
            and all(a <= b for a, b in zip(obj1, cur_obj))  # no safety counter rises
            and _better(obj1, cost1, cur_obj, cur_cost)  # counter↓ OR strict cost↓
        )

    for _ in range(max_iters):
        improved = False

        # --- power-glyph POSITION (the dominant lever) ---
        for i, ps in enumerate(geometry.power_symbols):
            orig_sym, orig_stub = ps.sym_at, list(ps.stub)
            orig_flag = ps.flag_at, list(ps.flag_stub)
            # SR-2815: a PWR_FLAG handed to this glyph's anchor moves with it, and
            # (SR-3076) the glyph's own de-stacked flag stays on its lead.
            riders = _riders.flag_riders(geometry.power_symbols, ps)
            best = None  # (sym, path, lex, cost, obj)
            for sym, path in work_bound.each("glyph_label_refine", _pwr_stub_candidates(ps)):
                _riders.move_glyph(ps, sym, path, geometry, pin_tips)
                _riders.carry(riders, sym)
                lex1, cost1, obj1, ids1 = _score()
                ps.sym_at, ps.stub = orig_sym, list(orig_stub)  # restore trial
                ps.flag_at, ps.flag_stub = orig_flag[0], list(orig_flag[1])
                _riders.carry(riders, None)
                if _gate(lex1, cost1, obj1, ids1) and (
                        best is None or _better(obj1, cost1, best[4], best[3])):
                    best = (sym, path, lex1, cost1, obj1)
            if best is not None:
                _riders.move_glyph(ps, best[0], best[1], geometry, pin_tips)
                _riders.carry(riders, best[0])
                cur_lex, cur_cost, cur_obj = best[2], best[3], best[4]
                n_accepted += 1
                improved = True
                if diag is not None:
                    diag.record(
                        component="power_glyph_refine", subject=ps.net,
                        decision="power_relocated", rule="power_glyph_off_overlap",
                        rationale=f"{ps.net}[{i}] → {best[0]} cost→{best[3]:.2f} "
                                  f"(stack,pierce)→{best[4]} lex {best[2]}",
                    )

        # --- net-label + power-glyph ROTATION (anchor/position held) ---
        # NB: the IncrementalScorer is NOT usable here. Its exactness precondition
        # is a STATIC pool, but this oracle re-derives the pool from geometry per
        # candidate, and `_annotation_overrides` is occupancy-aware — it adds each
        # glyph's ROTATION-dependent bbox to the occupancy, so rotating a glyph can
        # re-place nearby Reference/Value text and create a real HARD the static
        # scorer can't see (measured: it accepted a HARD-raising mcu rotation). So
        # rotation uses the full _build_pool oracle. (refine_region CAN use the
        # incremental scorer because there the pool is static — annotations are
        # frozen in the .kicad_sch it edits.)
        rot_targets = (
            [("label", obj) for obj in geometry.labels]
            + [("power", obj) for obj in geometry.power_symbols]
        )
        for kind, obj in rot_targets:
            if work_bound.spent("glyph_label_refine"):
                break
            orig_rot = obj.rotation
            best = None  # (rot, lex, cost, obj, crossing charge)
            # SR-2505: a LABEL's rotation is also judged on the crossing charge — the
            # current pose's charge is the baseline both sides of ``_gate`` add.
            # Glyph moves never see it (measured: charging every move re-placed
            # tps546c23's GND glyphs onto one long stub the judge read as worse).
            _xing["on"] = kind == "label" and bool(LABEL_TEXT_CROSSING_COST)
            x0 = 0.0
            if _xing["on"]:
                _score()
                x0 = _xing["cost"]
            for rot in _ROTS:
                if abs(rot - orig_rot) < _EPS:
                    continue
                if kind == "power" and faces_into_own_pin(obj, int(rot)):
                    continue    # SR-2015: no kind prices it, so the gate cannot (SR-2034)
                if not work_bound.take("glyph_label_refine"):
                    break
                obj.rotation = rot
                lex1, cost1, obj1, ids1 = _score()
                x1 = _xing["cost"]
                obj.rotation = orig_rot  # restore trial
                if _gate(lex1, cost1 + x1 - x0, obj1, ids1) and (
                        best is None
                        or _better(obj1, cost1 + x1, best[3], best[2] + best[4])):
                    best = (rot, lex1, cost1, obj1, x1)
            _xing["on"] = False
            if best is not None:
                obj.rotation = best[0]
                cur_lex, cur_cost, cur_obj = best[1], best[2], best[3]
                n_accepted += 1
                improved = True
                if diag is not None:
                    diag.record(
                        component="power_glyph_refine", subject=getattr(obj, "net", "?"),
                        decision=f"{kind}_rotated", rule="glyph_orient_off_overlap",
                        rationale=f"{kind} rot {orig_rot}->{best[0]} cost→{best[2]:.2f} "
                                  f"(stack,pierce)→{best[3]}",
                    )

        if not improved:
            break

    zones = list(pin_text_zones_by_pad(parts, catalog).values())
    _level_again(level, _build_pool, lambda lab: _horizontalize_net_labels(
        geometry, ref_bboxes or {}, diag, zones, only=[lab]), diag)
    lexf, costf, objf, _idsf = _score()
    return {
        "n_accepted": n_accepted,
        "cost_before": cost0, "cost_after": costf,
        "lex_before": lex0, "lex_after": lexf,
        "pierce_before": obj0[1], "pierce_after": objf[1],
        "stack_before": obj0[0], "stack_after": objf[0],
        "body_before": obj0[2], "body_after": objf[2],
    }


# --- Phase 2: keepout-aware power-symbol placement + PWR_FLAG de-stack --------
# (moved verbatim from glue.py; called by glue._run_once after routing.)

# Power-placer obstacle classes — mirror the legacy placer's fp/seg asymmetry so
# the flag-OFF path stays behaviour-preserving:
#   * a candidate's GLYPH footprint must not OVERLAP a body, an already-placed
#     glyph, or a fixed subsystem title;
#   * its STUB segments must not CROSS a body, a foreign pin, or a foreign-net
#     power stub (the cross-net bridge);
#   * SOFT = a foreign net's signal wire / label — crossing one is cosmetic in
#     KiCad (two wires don't connect without a junction), so it only breaks ties.
_PWR_FP_HARD_KINDS = frozenset({"body", "power", "title"})
_PWR_SEG_HARD_KINDS = frozenset({"body", "pin", "pwrstub"})
# SOFT also covers "ann" — the parts' default Reference/Value boxes. A power
# glyph crossing one is the label_over_annotation HARD; as a SOFT tiebreaker the
# symbol yields (within its stub tier) to where the annotation wants to be, so the
# serializer can keep the annotation at its clear default (joint power↔annotation).
_PWR_SOFT_KINDS = frozenset({"wire", "label", "ann"})


# --- keepout-aware power-symbol placement ----------------------------------
_PWR_GLYPH_HALF_MM = 1.7          # half-size of the GND triangle / rail arrow glyph
_PWR_STUBS_MM = (2.54, 5.08, 7.62, 10.16)   # outward stub lengths to try
_PWR_LATS_MM = (0.0, 2.54, -2.54, 5.08, -5.08)  # perpendicular fan offsets (L-stub)


def _pwr_footprint(sym: _XY, outward: _XY, net: str) -> _BBox:
    """Approximate bbox of a power symbol's glyph + Value text at ``sym``.
    The text extends along ``outward`` by ~ (3 + len(name)) mm."""
    g = _PWR_GLYPH_HALF_MM
    tlen = 3.0 + len(net) * 0.85
    tx, ty = outward
    return (sym[0] - g + min(0.0, tx * tlen), sym[1] - g + min(0.0, ty * tlen),
            sym[0] + g + max(0.0, tx * tlen), sym[1] + g + max(0.0, ty * tlen))


def _own_stub_pierces(net: str, sym: _XY, rot: int, segs) -> bool:
    """SR-192 S0 enrollment: does any candidate STUB segment run through the
    candidate glyph's own BODY? Exactly the scorer's
    ``wire_through_own_power_body`` discriminator (run + penetration against
    the anchor-clipped glyph box), so a placement rejected here is precisely
    one the diagnose lens would flag. The dual_ldo cascade's second HARD was
    this class: an outward-up GND pin's tier-1 straight stub reaching the
    anchor THROUGH the bars (the conventional rot-0 body lies between anchor
    and pin) — a placement no downstream re-face could clear."""
    from ...sch.boundary_score import (
        _GLYPH_PIERCE_MIN_MM,
        _PWR_GLYPH_DEPTH_MM,
        _glyph_pierce_run_pen,
    )
    bb = _power_symbol_bbox(net, sym, rotation=int(rot))
    ax, ay = sym
    d = _PWR_GLYPH_DEPTH_MM
    box = (max(bb[0], ax - d), max(bb[1], ay - d),
           min(bb[2], ax + d), min(bb[3], ay + d))
    for a, b in segs:
        run, pen = _glyph_pierce_run_pen((a, b), box, (ax, ay))
        if run > _GLYPH_PIERCE_MIN_MM and pen > _GLYPH_PIERCE_MIN_MM:
            return True
    return False


#: SR-2275: the placer's own footprint for a rot-0 glyph (``_pwr_footprint``) fans the
#: text along the pin's ``outward`` — on a LATERAL pin that box is a 3.4 mm strip
#: beside the anchor, while KiCad draws the rail arrow 5.3 mm UP from it (a GND
#: triangle DOWN). So a lateral glyph was "clear" of the glyph or cap body above
#: it and drawn straight into them (solar_charger_full under ``STOCK_RAIL_GLYPHS``:
#: +3V0 arrows on C37/C38 and on the C37 GND triangle). Each candidate is now
#: also checked on the glyph's drawn INK — the scorer's glyph ink box plus its
#: name-text zone (SR-1954: not the keep-out box) — against the ink of every glyph
#: already placed and against part bodies (scorer glyph box, as
#: ``power_glyph_on_body`` prices it). It is a preference, not a new veto: when no
#: tier has an ink-clear candidate the placer takes the candidate the legacy check
#: picks, exactly as before, so a saturated bank never falls back to the bare pin
#: because of this check. Only inside the tier the legacy pick took, and a repair
#: sweep re-picks an early glyph a later bare-pin fallback landed on.
#:
#: Ships OFF — measured (``one_global_label.lex_after`` per sheet, 104
#: hand-reference specs + the six round-6 arm-E sheets, main b9540f85):
#:
#: * knob ON, ``STOCK_RAIL_GLYPHS`` OFF vs main: 95 identical; LETHAL or HARD up
#:   on lmr33630 (2,3)→(0,4), solar_charger_full (20,253)→(18,256),
#:   solar_charger_pd (20,69)→(22,62), tps546c23 (0,17)→(0,19), daq_node E_opus
#:   (0,38)→(0,42), daq_node E_fable (1,39)→(1,41). The moved glyph is rarely the
#:   one that gets worse: a glyph on a new lateral shifts the label / flag passes
#:   that run after it.
#: * both ON vs ``STOCK_RAIL_GLYPHS`` ON alone: solar_charger_full LETHAL 32→30
#:   (the ``power_glyph_on_body`` LETHALs go; the glyph-on-glyph ones left are
#:   bare-pin fallbacks — on main, 38 of the sheet's 149 placer glyphs have no
#:   clear candidate at all and sit on their pin),
#:   solar_mcu_display 10→10, rp2040_min E_sonnet 4→10. Not the gate SR-2266
#:   needed (solar_charger_full ≤ 20 with no sheet worse), so neither knob flips.
GLYPH_INK_AVOID: bool = False
_INK_KIND = "pwrink"
#: Overlap below this many mm² is a touch at a shared edge, not ink on ink.
_INK_TOL_MM2 = 0.05


def _glyph_ink_rects(net: str, at: _XY, rot: int) -> tuple[list, _BBox]:
    """``(ink rects, glyph box)`` of the glyph drawn at ``at`` / ``rot``: the
    scorer's ``_power_glyph_ink_box`` + ``_power_name_text_zones`` (what
    ``inter_net_power_symbol_overlap`` / ``power_glyph_on_label`` see as ink), and
    ``_power_glyph_box`` (what ``power_glyph_on_body`` prices)."""
    from types import SimpleNamespace

    from ...sch.boundary_score_geometry import (
        _power_glyph_box,
        _power_glyph_ink_box,
        _power_name_text_zones,
    )
    ob = SimpleNamespace(anchor=at, bbox=_power_symbol_bbox(net, at, rotation=int(rot)))
    return [_power_glyph_ink_box(ob), *_power_name_text_zones(ob)], _power_glyph_box(ob)


def _ink_clear(occ: _Occupancy, net: str, at: _XY, rot: int, own, *,
               bodies: bool = True, self_key=None) -> bool:
    """No placed glyph's ink under this glyph's ink (its own, ``self_key``, aside),
    and (``bodies``) no part body under its glyph box."""
    rects, gbox = _glyph_ink_rects(net, at, rot)
    if any(occ.overlap_area(r, exempt_key=self_key, kinds=frozenset({_INK_KIND}))
           > _INK_TOL_MM2 for r in rects):
        return False
    return not bodies or occ.overlap_area(gbox, exempt_key=own,
                            kinds=frozenset({"body"})) <= _INK_TOL_MM2


def _lethal_drop(cand, base, lethal_kinds) -> bool:
    """#319: does the trial measured as ``cand`` hold fewer LETHAL defects than the
    running ``base`` (both per-kind counters of ``refine_glyph_pierce``'s gate)?"""
    return (sum(cand.get(k, 0) for k in lethal_kinds)
            < sum(base.get(k, 0) for k in lethal_kinds))


def _record_into_pin(diag, ps, rot, taken: bool, pierce0: int) -> None:
    """Record what ``refine_glyph_pierce`` did with a spin back up the glyph's own
    pin: taken (it cleared a LETHAL) or refused (the glyph keeps its pose)."""
    if diag is None:
        return
    where = f"{ps.net}@{tuple(round(v, 1) for v in ps.at)}"
    if taken:
        diag.record(component="glyph_pierce_refine", subject=ps.net,
                    decision="re-faced", rule="pure_rotation_into_own_pin",
                    rationale=(f"{where} -> rot{rot:.0f}, drawn back along its own "
                               f"pin: the pose it leaves carries a LETHAL the spin "
                               f"clears; pierce down to {pierce0}"))
    else:
        diag.record(component="glyph_pierce_refine", subject=ps.net,
                    decision="kept", rule="refused_rotation_into_own_pin",
                    rationale=(f"{where} kept rot{ps.rotation:.0f}: rot{rot:.0f} "
                               f"would draw it back along its own pin, and no "
                               f"outward stub passed the gate"))


def _lands_on_glyph(ps, syms) -> bool:
    """#319: does ``ps``, as it stands, draw its glyph over another default glyph?

    ``refine_glyph_pierce``'s lateral slide is gated on kinds up to SOFT, and a
    same-net glyph stack is COSMETIC, so with the rotation into its own pin refused
    the slide piled two FT232H GND glyphs half a pitch onto the bank glyph between
    them, the bank's wire through all three. Not a repair."""
    from ...sch.bbox_touch import overlap_area

    def ink(q):
        at = q.sym_at if q.sym_at is not None else q.at
        return _glyph_ink_rects(q.net, at, int(q.rotation or 0))[0][0]
    mine = ink(ps)
    return any(overlap_area(mine, ink(q)) > _INK_TOL_MM2
               for q in syms if q is not ps and q.lib is None)


def _add_glyph_ink(occ: _Occupancy, net: str, at: _XY, rot: int, key=None) -> None:
    for r in _glyph_ink_rects(net, at, rot)[0]:
        occ.add(r, kind=_INK_KIND, key=key)


def _place_power_keepout(
    syms: list,                       # list[PowerSym] (mutated: sym_at, stub set)
    occ: _Occupancy,                  # live occupancy (bodies, pins, wires, labels, titles)
    pin_owner: dict,                  # id(PowerSym) → (ref,pad) of its pin
    *,
    avoid_wires_hard: bool = False,   # promote a foreign WIRE under the glyph footprint
                                      # from SOFT tiebreaker to HARD-reject
) -> None:
    """Assign each power symbol a stubbed position clear of everything in the
    live :class:`_Occupancy` — bodies, foreign pins, OTHER NETS' WIRES + LABELS,
    other power symbols, and subsystem titles — with the same-net / own-ref
    exemptions. Adding the routed wires to the query is the fix for power symbols
    and PWR_FLAGs landing on a foreign net's wire (crystal_rotated).

    Search order (the key to not regressing dense boards): accept the SHORTEST
    stub tier that has any HARD-clear candidate — same distance-from-pin the old
    placer used, so anchors stay as spread as before — and WITHIN that tier pick
    the lateral offset that crosses the fewest SOFT obstacles (foreign wires +
    labels). Wire-avoidance is thus a tiebreaker, never a reason to push a symbol
    onto a longer stub (which would bunch the anchors into a dense_anchor_cluster).
    With no SOFT entries in ``occ`` (the default), every candidate scores soft=0
    and the first clear lateral wins — i.e. the legacy first-clear behaviour.

    Each placed GLYPH footprint joins the occupancy as net=None so EVERY later
    symbol avoids it — including same-net ones: two same-net GND triangles are
    electrically fine but visually a stack, so glyphs never overlap regardless of
    net. The STUB stays net-tagged (a same-net stub may share the rail; a
    foreign-net stub crossing is the cross-net bridge and is avoided). Falls back
    to the bare pin if no tier has a hard-clear candidate.

    ``avoid_wires_hard`` (set by the caller when ``power_avoid_wires`` put the
    routed wires into ``occ``): a foreign-net wire UNDER the glyph footprint becomes
    a HARD reject, not a SOFT tiebreaker — so the glyph never lands ON a wire (the
    R2 GND/PWR_FLAG-on-rail fix). Inert when no wires are in ``occ`` (default path),
    and scoped to THIS placer so ``refine_glyph_pierce`` (shared ``_PWR_FP_HARD_KINDS``)
    is unaffected."""
    fp_hard = _PWR_FP_HARD_KINDS | {"wire"} if avoid_wires_hard else _PWR_FP_HARD_KINDS
    picked_here: list = []                     # (ps, own, rot) the fan chose for (SR-2275)
    done: list = []                            # every glyph registered so far (SR-3127)
    fan: set = set()                           # id() of the ones this loop placed
    for ps in syms:
        tag = ("glyph", id(ps))                # SR-2275: lets the repair pass lift ps out
        # A glyph with a PRE-PLACED stub (sym_at already set — the comb planner's
        # explicitly co-planned outboard glyph) is respected: register its faithful
        # footprint so every other symbol avoids it, but don't re-enumerate it (the
        # narrow comb corridor would otherwise pick a shortest-tier stub that grazes
        # the cap body — the placer's footprint model disagrees with the scorer there).
        if ps.sym_at is not None:
            occ.add(_power_symbol_bbox(ps.net, ps.sym_at,
                                       rotation=_rotation_for_outward(ps.net, ps.outward)),
                    kind="power", key=tag)
            if GLYPH_INK_AVOID:
                _add_glyph_ink(occ, ps.net, ps.sym_at,
                               _rotation_for_outward(ps.net, ps.outward), tag)
            for a, b in zip(ps.stub, ps.stub[1:]):
                occ.add_segment(a, b, net=ps.net, kind="pwrstub", key=tag)
            done.append(ps)
            continue
        # EXP-1 "one geometry": emit at the rotation whose glyph body extends back
        # along +outward, and model that EXACT scorer-faithful footprint here so
        # the placer's "clear" decision agrees with the scored file. Footprint
        # extent is then ∥ the stub/candidate-fan axis instead of perpendicular.
        rot = _rotation_for_outward(ps.net, ps.outward)
        ps.rotation = float(rot)
        own = pin_owner.get(id(ps))             # (ref, pad) of this symbol's pin
        picked = _pick_stub(ps, occ, own, rot, fp_hard, ink=False)
        # SR-2275: within the tier the legacy pick took, prefer an ink-clear lateral.
        # Never a LONGER stub: a glyph pushed outward takes the room a later glyph
        # on the next pin needs, and that one falls back to its bare pin (SR-2015's
        # J3: +5V on a 5.08 mm stub left the GND below it no clear spot at all).
        if GLYPH_INK_AVOID and picked is not None:
            picked = _pick_stub(ps, occ, own, rot, fp_hard, ink=True,
                                max_tier=picked[2]) or picked
        # SR-3127: no clear spot on a sideways pin — draw its run facing the pins.
        if picked is None and _face_pin.face_run(ps, occ, own, done, fan, pin_owner,
                                                 fp_hard=fp_hard):
            done.append(ps)
            continue
        _commit_glyph(ps, occ, rot, picked, tag)
        done.append(ps)
        fan.add(id(ps))
        if picked is not None:
            picked_here.append((ps, own, rot, picked[2]))
    if GLYPH_INK_AVOID:
        _repair_ink_order(picked_here, occ, fp_hard)


def _pwr_fp(ps, at: _XY, rot: int) -> _BBox:
    """The placer's footprint for ``ps`` at ``at``. "One geometry": model EXACTLY
    the emitted footprint. rot==0 (the conventional + lateral cases — the dense
    PROTECTED GND banks) keeps the legacy outward-text footprint so they are
    byte-unperturbed; only a genuinely re-rotated symbol switches to the faithful
    rotated bbox it is actually emitted as (same ``power_symbol_bbox`` the scorer
    uses, so a "clear" decision agrees with the scored file)."""
    if rot == 0:
        return _pwr_footprint(at, ps.outward, ps.net)
    return _power_symbol_bbox(ps.net, at, rotation=rot)


def _pick_stub(ps, occ: _Occupancy, own, rot: int, fp_hard, *,
               ink: bool, max_tier: int = len(_PWR_STUBS_MM) - 1) -> tuple | None:
    """``(sym, path, tier)`` of the shortest stub tier (up to ``max_tier``) with a
    HARD-clear candidate, the lateral offset crossing the fewest SOFT obstacles
    within it; None if no tier clears. ``ink`` (SR-2275) also requires
    :func:`_ink_clear`."""
    ox, oy = ps.outward
    for ti, stub in enumerate(_PWR_STUBS_MM[:max_tier + 1]):
        base = (ps.at[0] + ox * stub, ps.at[1] + oy * stub)
        tier_best: tuple | None = None      # (soft_hits, lat_idx, sym, path)
        for li, lat in enumerate(_PWR_LATS_MM):
            sym = (round((base[0] - oy * lat) / _GRID_MM) * _GRID_MM,
                   round((base[1] + ox * lat) / _GRID_MM) * _GRID_MM)
            path = [ps.at, sym] if lat == 0.0 else [
                ps.at, (round(base[0] / _GRID_MM) * _GRID_MM,
                        round(base[1] / _GRID_MM) * _GRID_MM), sym]
            fp = _pwr_fp(ps, sym, rot)
            segs = list(zip(path, path[1:]))
            if occ.collides(fp, net=ps.net, exempt_key=own, kinds=fp_hard):
                continue
            if any(occ.segment_collides(a, b, net=ps.net, exempt_key=own,
                                        kinds=_PWR_SEG_HARD_KINDS) for a, b in segs):
                continue
            if ink and not _ink_clear(occ, ps.net, sym, rot, own):
                continue
            soft = occ.count(fp, net=ps.net, exempt_key=own, kinds=_PWR_SOFT_KINDS)
            soft += sum(occ.segment_count(a, b, net=ps.net, exempt_key=own,
                                          kinds=_PWR_SOFT_KINDS) for a, b in segs)
            cand = (soft, li, sym, path)
            if tier_best is None or cand[:2] < tier_best[:2]:
                tier_best = cand
        if tier_best is not None:
            return tier_best[2], tier_best[3], ti   # shortest clear tier wins
    return None


def _commit_glyph(ps, occ: _Occupancy, rot: int, picked: tuple | None, tag) -> None:
    """Set ``ps``'s position (the bare pin when nothing cleared) and register it."""
    if picked is None:
        ps.sym_at, ps.stub = ps.at, []          # fallback: at the pin (no stub)
    else:
        ps.sym_at, ps.stub = picked[0], picked[1]
    occ.add(_pwr_fp(ps, ps.sym_at, rot), kind="power", key=tag)
    if GLYPH_INK_AVOID:
        _add_glyph_ink(occ, ps.net, ps.sym_at, rot, tag)
    for a, b in zip(ps.stub, ps.stub[1:]):
        occ.add_segment(a, b, net=ps.net, kind="pwrstub", key=tag)


def _repair_ink_order(picked: list, occ: _Occupancy, fp_hard) -> None:
    """SR-2275, the order half: a glyph only sees the glyphs placed BEFORE it, so one
    placed early can sit under a later glyph that had no clear candidate at all and
    fell back to its bare pin (solar_charger_full: U1's +3V0 arrows under the C37 /
    C38 GND triangles). One sweep: each fan-placed glyph whose ink now meets
    another glyph's is lifted out and re-picked against everything, taking an
    ink-clear candidate on its own stub tier if one exists and otherwise staying
    exactly where it was."""
    for ps, own, rot, tier in picked:
        tag = ("glyph", id(ps))
        if _ink_clear(occ, ps.net, ps.sym_at, rot, own, bodies=False, self_key=tag):
            continue
        others = occ.without_key(tag)
        cand = _pick_stub(ps, others, own, rot, fp_hard, ink=True, max_tier=tier)
        if cand is None:
            continue
        occ.clear()
        for bb, n, k, kind in others.items:
            occ.add(bb, net=n, key=k, kind=kind)
        _commit_glyph(ps, occ, rot, cand, tag)


_PIERCE_KIND = "wire_through_own_power_body"
_STACK_KIND = "inter_net_power_symbol_overlap"
_BODY_KIND = "power_glyph_on_body"  # SR-325 — power glyph on a FOREIGN body
#: SR-2857: the kinds ``refine_glyph_pierce`` also holds on the sheet as it ships
#: (``_ship_frame_counts``), and the prefix its counters carry them under — the
#: prefixed keys are not scorer kinds.
_SHIP_KINDS = ("inter_net_wire_crossing", "power_glyph_on_label")
_SHIP = "ship_frame:"


@work_bound.stage("power_glyph_pierce")
def refine_glyph_pierce(
    geometry: Geometry,
    parts: dict,
    catalog,
    *,
    spec=None,
    driven_power_nets=frozenset(),
    diag: Optional[Diagnostics] = None,
    settle=None,
) -> dict:
    """Pierce-aware power-glyph rotation, gated on the post-all-passes geometry
    (the item-① fix). MUST run as the final geometry actor (after _place_flags +
    the de-stack gate + port labels).

    A power glyph on a LATERAL pin is emitted at the conventional rotation
    (``rotation_for_outward`` keeps lateral pins at rot-0 to protect dense GND
    banks), so its OWN connection stub runs THROUGH the triangle body to reach the
    anchor — the ``wire_through_own_power_body`` pierce ("a power/ground flag on a
    wire"). This re-faces each such glyph toward its pin (body extends +outward,
    anchor pin-side → a straight stub that never cuts the body), keeping the new
    rotation ONLY when the score (``build_pool_from_geometry`` → ``score_pool`` with
    every detector — byte-identical to serialize→score but skipping the reparse,
    item-① perf) gains no defect of any gated kind AND the pierce count strictly drops.

    Scoring the FINAL post-all-passes geometry — not a pool built mid-pipeline — is
    what makes it safe on dense boards: re-facing a glyph cascades into the
    annotation re-placement and (via the cleared flag below) the PWR_FLAG, defects a
    pool built before those passes can't see (four_sided's wire_on_body +
    annotation_over_annotation, 2026-06-14). A re-faced glyph's de-stacked flag is
    stale, so it is cleared to coincident (always connected, no stub to ride a
    body); the only cost is a same_net_power_symbol_overlap (cosmetic, ungated).
    A re-face that can't clear without raising a gated kind keeps its conventional
    rotation — the deliberate dense-bank trade-off, lifted only where it's free.

    Default-cheap: one baseline serialize+score, then a re-score only per glyph
    whose conventional rotation differs from the face-the-pin rotation. SKIPPED
    during selection candidate scoring (``glyph_pierce_refine=False``), so it
    never moves the pick. Mutates ``geometry``; returns a report.

    ``settle`` (SR-2857): the crossing-trunk conversion that runs after this pass,
    as a callable on ``geometry`` — see :func:`_ship_frame_counts`."""
    syms = list(geometry.power_symbols)
    if not syms:
        return {"n_cleared": 0}
    from collections import Counter

    from ...sch.boundary_score import (
        _pin_nets_from_spec,
        _spec_get,
        build_critical_attach_plan,
        derive_critical_attachments,
        pin_xy_from_pool,
        score_pool,
    )
    from ...sch.obstacle_pool_from_geometry import (
        PartRegistryCache,
        build_pool_from_geometry,
    )
    from ...sch.pair_classify import count_glyph_pierces
    from ..occupancy import glyph_extent_table

    def _face_pin_rot(net: str, outward: _XY) -> int:
        """The rotation whose glyph BODY extends along +outward (anchor pin-side →
        straight, non-piercing stub). No conservative lateral gate — the emit gate
        below decides acceptance. Direction table from the glyph actually drawn
        (SR-412: ``glyph_extent_table``), matching ``rotation_for_outward``."""
        table = glyph_extent_table(net)
        best_rot, best_dot = 0, -2.0
        for rot, (ex, ey) in table.items():
            d = outward[0] * ex + outward[1] * ey
            if d > best_dot:
                best_rot, best_dot = rot, d
        return best_rot

    # S5.3 (SR-197): spec half of derive_critical_attachments, built ONCE per
    # pass (spec never changes across _counts calls). None → derive rebuilds.
    try:
        _ca_plan = (build_critical_attach_plan(
            _spec_get(spec, "parts", []) or [], _spec_get(spec, "nets", []) or [])
            if spec is not None else None)
    except Exception:
        _ca_plan = None

    _lethal_seen: set[str] = set()     # kinds any measurement priced LETHAL (SR-2015)

    # SR-1865: one registration memo for the whole pass. A trial re-faces ONE glyph,
    # so every part symbol re-emits the same obstacles frame after frame; the memo
    # replays them (S6-b1, SR-197 — keyed on the part's exact node surface, so a part
    # whose annotation the re-face displaced misses and re-registers). SR-2015's
    # ``strict`` frame changes a measurement flag the key does not carry, so each
    # frame keeps its own memo.
    _part_caches = {False: PartRegistryCache(), True: PartRegistryCache()}

    def _ship() -> dict:                # SR-2857: the kinds held on the shipped sheet
        return _ship_frame_counts(geometry, parts, catalog, driven_power_nets, settle)

    def _pool(strict: bool = False):
        """The SERIALIZED emit's pool, built IN MEMORY.

        ``strict`` (SR-2015) drops the pin names KiCad does not draw from the
        pool, as ``score_schematic`` has since SR-1290. Only the outward re-stub
        offer asks for it; every other measurement is unchanged.

        ``build_pool_from_geometry`` is byte-identical to serialize ->
        build_pool_from_sch (test_pool_from_geometry) but skips the serialize-text
        + sexpdata reparse, which the profiler showed is the dominant per-build cost
        (this gate re-scores per trial re-face). Like serialize, it runs
        _joint_relocate_boxed_ics, which MUTATES sym_at/stub in place; snapshot/
        restore every power sym around it so repeated gate scores don't ACCUMULATE
        the relocation (the GATE FIX #5 drift, crystal_load_caps overlay 1→2
        2026-06-14). The TRIAL re-face set on ps before this call is part of the
        snapshot, so it survives; only the relocation undoes."""
        _snap = [(q, q.sym_at, list(q.stub), q.rotation, q.flag_at, list(q.flag_stub))
                 for q in syms]
        try:
            # Faithful flag modeling like every caller (SR-622 re-unification).
            return build_pool_from_geometry(geometry, parts, catalog,
                                            driven_power_nets=driven_power_nets,
                                            part_cache=_part_caches[strict],
                                            drop_hidden_pin_names=strict)
        finally:
            for q, _sa, _st, _r, _fa, _fs in _snap:
                q.sym_at, q.stub, q.rotation, q.flag_at, q.flag_stub = _sa, _st, _r, _fa, _fs

    def _safety(pool) -> Counter:
        """Per-kind LETHAL+HARD+SOFT counts under the PRODUCTION detector set
        (``detect_glyph_pierce`` OFF): exactly what the scorecard ratchets and the
        shipped lex see. The gate holds EVERY such kind <= baseline, so a re-face
        can never raise a production-visible defect. SOFT included (the scorecard
        ratchets cover annotation_over_annotation, a SOFT); COSMETIC excluded so the
        cleared flag's coincident same_net_power_symbol_overlap doesn't self-block
        the re-face.

        The objective — ``wire_through_own_power_body`` — is measured SEPARATELY
        (``count_glyph_pierces``), because ``detect_glyph_pierce`` short-circuits a
        wire×power-glyph overlap into the pierce kind BEFORE the
        ``wire_over_power_glyph`` (overlay-short) check, and the pierce branch does
        NOT exempt foreign nets. So a foreign wire that both pierces AND rakes the
        glyph reads as pierce when ``detect_glyph_pierce`` is ON but as an
        overlay-short when it is OFF (the scorecard). Folding both into one gp-ON
        score made the gate see ``wire_over_power_glyph``=0 and accept a re-face that
        the scorecard then measured at overlay 1→2 (crystal_load_caps, 2026-06-14).

        Replicates score_schematic EXACTLY on the in-memory pool: same spec-derived
        critical_attachments + pin_nets, and the score_schematic DEFAULTS for
        net_merge / wire_over_pin_stub / wire_body_lethal (score_pool defaults those
        OFF — omitting them would change the score and drift the gate's decisions)."""
        ca = (derive_critical_attachments(_spec_get(spec, "parts", []) or [],
                                          _spec_get(spec, "nets", []) or [],
                                          pin_xy_from_pool(pool),
                                          plan=_ca_plan)
              if spec is not None else None)
        pn = _pin_nets_from_spec(spec)
        sc_safe = score_pool(pool, critical_attachments=ca, pin_nets=pn,
                             detect_net_merge=True, detect_wire_over_pin_stub=True,
                             detect_wire_body_lethal=True, detect_overlay_short=True,
                             detect_annotation_stack=True)  # NO glyph_pierce
        _lethal_seen.update(v.kind.value for v in sc_safe.lethal)
        return Counter(v.kind.value for v in (*sc_safe.lethal, *sc_safe.hard, *sc_safe.soft))

    def _counts(strict: bool = False) -> tuple[Counter, int]:
        """``(safety, pierce)`` of the geometry as it stands, from one pool — the
        two measurements SR-2015's outward re-stub offer compares (``strict`` drops
        the hidden pin names, see ``_pool``)."""
        pool = _pool(strict)
        safety = _safety(pool)
        safety.update(_ship())
        return safety, count_glyph_pierces(pool)

    def _trial(base: Counter, pierce0: int):
        """Score the geometry as it stands (one trial re-face applied) against the
        running baseline: ``(safety, pierce)`` when it is accepted — pierce (item ①)
        strictly drops AND no production-visible kind rises — else None.
        _PIERCE_KIND is absent from the gp-OFF safety counters, so the objective
        alone governs it; every other lethal/hard/soft kind is held <= baseline.

        SR-1865: the objective is asked FIRST, and it is the cheap question
        (``count_glyph_pierces`` is exactly the pierce count a full gp-ON
        ``score_pool`` reports). Most trials fail it, and a trial that fails it is
        rejected whatever its safety counts are — so the full safety score is paid
        only by a trial that could be accepted. Same decisions, same order."""
        pool = _pool()
        pierce1 = count_glyph_pierces(pool)
        if pierce1 >= pierce0 or body_ink.rose():
            return None
        cand = _safety(pool)
        if all(cand.get(k, 0) <= base.get(k, 0) for k in (set(base) | set(cand))):
            # SR-2857: asked last — it is a second pool, and only a trial every
            # other check accepts pays for it.
            cand.update(_ship())
            if all(cand[_SHIP + k] <= base[_SHIP + k] for k in _SHIP_KINDS):
                return cand, pierce1
        return None

    _pool0 = _pool()
    pierce0 = count_glyph_pierces(_pool0)
    if pierce0 == 0:
        return {"n_cleared": 0}
    body_ink = _GlyphBodyInk(syms, parts, catalog)      # SR-2794
    base = _safety(_pool0)
    base.update(_ship())
    del _pool0
    n_cleared = 0
    for ps in syms:
        want = _face_pin_rot(ps.net, ps.outward)
        if want == int(ps.rotation):
            continue                       # already faces the pin
        ox, oy = ps.outward
        snap = (ps.sym_at, list(ps.stub), ps.rotation, ps.flag_at, list(ps.flag_stub))
        ps.rotation = float(want)
        kept = False
        # straight stub along +outward, tier order
        for stub in work_bound.each("power_glyph_pierce", _PWR_STUBS_MM):
            sym = (round((ps.at[0] + ox * stub) / _GRID_MM) * _GRID_MM,
                   round((ps.at[1] + oy * stub) / _GRID_MM) * _GRID_MM)
            ps.sym_at, ps.stub = sym, [ps.at, sym]
            ps.flag_at, ps.flag_stub = None, []     # stale flag → coincident
            # pierce (item ①) strictly drops AND no production-visible kind rises.
            accepted = _trial(base, pierce0)
            if accepted is not None:
                base, pierce0 = accepted
                n_cleared += 1
                kept = True
                if diag is not None:
                    diag.record(
                        component="glyph_pierce_refine", subject=ps.net,
                        decision="re-faced", rule="face_pin_emit_gated",
                        rationale=(f"{ps.net}@{tuple(round(v,1) for v in ps.at)} "
                                   f"→ rot{want}; pierce↓ to {pierce0}"))
                break
        if not kept:
            ps.sym_at, ps.stub, ps.rotation, ps.flag_at, ps.flag_stub = snap

    def _restub_outward(ps) -> bool:
        """SR-2015 — the second offer for a stubless glyph whose only gate-clean
        spin was INTO its own pin.

        The straight-outward re-face above already tried to give this glyph a
        stub and was refused. On the sheet this was measured on (J3, a 1x6
        header placed ``mirror: "y"``; GND on pin 5, bare) the refusal at the
        two stub lengths that clear the neighbouring ``+5V`` glyph was one SOFT:
        ``wire_over_pin_text`` on ``Pin_5`` — the new stub leaves the pin's tip
        and grazes that pin's name box, and ``Connector_Generic`` hides its pin
        names. That is SR-2002's phantom in this pass's gate. So the same stubs
        are offered again with base and candidate both scored WITHOUT hidden
        pin names. No LETHAL / HARD / SOFT kind may rise and the pierce count
        may not rise; one of the two must fall — the pierce count (the pass's
        own objective) or the LETHAL count. The second is there because the
        glyph the placer leaves on a bare sideways pin usually hangs on the
        next pin's wire or glyph: a stub that clears that LETHAL is worth
        taking even where the pool counts the same number of pierces after.

        Reached only where the first gate would have turned the glyph into its
        pin, so a sheet without that defect never gets here. When no stub
        passes, a neighbour whose jogged stub holds this row is straightened
        first (``_restub_past_neighbour``, same gate); failing that too, the
        rotation into its pin is refused unless it clears a LETHAL (#319).
        """
        nonlocal base, pierce0
        want = _face_pin_rot(ps.net, ps.outward)
        snap = (ps.sym_at, list(ps.stub), ps.rotation, ps.flag_at, list(ps.flag_stub))
        base_s, pierce_s = _counts(strict=True)

        def _ok() -> bool:
            if not work_bound.take("power_glyph_pierce"):
                return False
            cand, pierce1 = _counts(strict=True)
            return (pierce1 <= pierce_s and not body_ink.rose()
                    and all(cand.get(k, 0) <= base_s.get(k, 0)
                            for k in (set(base_s) | set(cand)))
                    and (pierce1 < pierce_s
                         or sum(cand.get(k, 0) for k in _lethal_seen)
                         < sum(base_s.get(k, 0) for k in _lethal_seen)))
        ps.rotation = float(want)
        how = next((f"a {stub} mm stub" for stub in _PWR_STUBS_MM
                    if _straight_stub(ps, stub) and _ok()), None)
        if how is None:     # SR-2015 residue: a neighbour's jogged stub holds the row
            how = _restub_past_neighbour(ps, syms, _face_pin_rot, _ok)
        if how is not None:
            base, pierce0 = _counts()               # the loose frame the pass runs in
            if diag is not None:
                diag.record(
                    component="glyph_pierce_refine", subject=ps.net,
                    decision="re-faced", rule=("outward_stub_not_into_own_pin"
                                               if how.startswith("a ") else
                                               "outward_stub_past_neighbour"),
                    rationale=(f"{ps.net}@{tuple(round(v,1) for v in ps.at)} "
                               f"→ rot{want} on {how}; the only "
                               f"gate-clean spin faced into its own pin"))
            return True
        ps.sym_at, ps.stub, ps.rotation, ps.flag_at, ps.flag_stub = snap
        return False

    # --- FALLBACK (item ①-b, SR-126): a residual pierce the straight-outward re-face
    # above could NOT clear. That re-face REPLACES the stub with a straight one along
    # +outward and is gate-rejected whenever the outward slot is occupied — so the
    # glyph keeps its ORIGINAL (often L-shaped) stub whose final leg drops into the
    # body from a direction ``outward`` doesn't describe (signal_bus_crossing: VCC
    # dropped below its rail, the vertical leg pierces the up-pointing body). Here we
    # keep the stub / sym_at / flag EXACTLY and only spin the triangle so it points
    # away from the incoming leg. Same gate (pierce strictly drops, no gp-OFF safety
    # kind rises); 180° preferred (flip fully away), then the laterals. Connectivity-
    # preserving: the glyph's electrical pin is at sym_at for every rotation.
    if pierce0 > 0:
        for ps in syms:
            # Only default rail/GND glyphs (``lib is None``): their body extent is
            # what ``_RAIL_EXTENT``/``_GND_EXTENT`` — and hence the in-memory pierce
            # score this gate reads — actually model. A ``lib``-overridden glyph
            # (``power:PWR_FLAG`` for an op-amp's V±/named supply) has a DIFFERENT
            # body the tables mismodel, so an in-memory rotation gate mis-optimizes
            # it and regresses the SERIALIZED emit (opamp_inverting gained a lethal
            # V- pierce, 2026-07-02). The straight-outward re-face above is unaffected
            # (it relocates + straightens the stub, not the body model).
            if ps.lib is not None:
                continue
            snap_rot = ps.rotation
            spun, into_pin = False, None
            for rot in (180.0, 270.0, 90.0, 0.0):
                if rot == float(ps.rotation):
                    continue
                if not work_bound.take("power_glyph_pierce"):
                    break
                ps.rotation = rot
                accepted = _trial(base, pierce0)
                # SR-2015: a glyph with NO stub has one incoming leg — its own pin.
                # "Away from the incoming leg" is then +outward and nothing else:
                # the rotation along −outward draws the triangle over the pin
                # line and pin number, into the part, and the gate cannot refuse
                # it (no scored kind prices a glyph on its own pin). #319: it is
                # REFUSED (only the outward re-stub below may follow it) unless the
                # pose it would leave carries a LETHAL the spin clears.
                if accepted is not None and faces_into_own_pin(ps, rot):
                    into_pin = (rot, *accepted)
                    ps.rotation = snap_rot
                    continue
                if accepted is not None:
                    base, pierce0 = accepted
                    n_cleared += 1
                    spun = True
                    if diag is not None:
                        diag.record(
                            component="glyph_pierce_refine", subject=ps.net,
                            decision="re-faced", rule="pure_rotation_keep_stub",
                            rationale=(f"{ps.net}@{tuple(round(v,1) for v in ps.at)} "
                                       f"→ rot{rot:.0f} (stub held); pierce↓ to {pierce0}"))
                    break
                ps.rotation = snap_rot
            if into_pin is not None and not spun:
                if _restub_outward(ps):
                    n_cleared += 1
                else:
                    # #319: refused, unless the pose it leaves holds a LETHAL the
                    # spin clears (SR-1688: mcu_quad_decoupling's pin-28 VDD on GND).
                    take = _lethal_drop(into_pin[1], base, _lethal_seen)
                    if take:
                        ps.rotation, base, pierce0 = into_pin
                        n_cleared += 1
                    _record_into_pin(diag, ps, into_pin[0], take, pierce0)
            if pierce0 == 0:
                break

    # --- FALLBACK 2 (item ①-c, SR-126): LATERAL relocation for a residual pierce
    # rotation couldn't clear — the GND body sits in the CROOK of an L-corner where
    # both wire legs clip it, so no single orientation dodges both (i2c_bidir_ports,
    # indicator_not_anchored). Slide the glyph one grid PERPENDICULAR to ``outward``
    # on an L-stub (anchor → normal tip → lateral offset), clearing the now-stale
    # de-stacked flag (as the re-face does). Same gate; ``lib is None`` only (the
    # in-mem pierce/box the gate reads is faithful only for default glyphs — a graze
    # like dual_ic even reads in-mem pierce=0 vs serialized=1, so the gate correctly
    # never fires there). Byte-identical when no residual pierce remains.
    if pierce0 > 0:
        for ps in syms:
            if ps.lib is not None:
                continue
            ox, oy = ps.outward
            tx, ty = -oy, ox                     # unit perpendicular to outward
            bx = ps.at[0] + ox * _GRID_MM        # the straight (normal) stub tip
            by = ps.at[1] + oy * _GRID_MM        # = the L-corner elbow
            snap = (ps.sym_at, list(ps.stub), ps.rotation, ps.flag_at, list(ps.flag_stub))
            # ±1, ±2 grid lateral, nearest first
            for k in work_bound.each("power_glyph_pierce", (1, -1, 2, -2)):
                nsym = (round((bx + tx * k * _GRID_MM) / _GRID_MM) * _GRID_MM,
                        round((by + ty * k * _GRID_MM) / _GRID_MM) * _GRID_MM)
                ps.sym_at, ps.stub = nsym, [ps.at, (bx, by), nsym]
                ps.flag_at, ps.flag_stub = None, []     # stale flag → coincident
                accepted = None if _lands_on_glyph(ps, syms) else _trial(base, pierce0)
                if accepted is not None:
                    base, pierce0 = accepted
                    n_cleared += 1
                    if diag is not None:
                        diag.record(
                            component="glyph_pierce_refine", subject=ps.net,
                            decision="relocated", rule="lateral_relocate_keep_pin",
                            rationale=(f"{ps.net}@{tuple(round(v,1) for v in ps.at)} "
                                       f"→ lateral k={k}; pierce↓ to {pierce0}"))
                    break
                ps.sym_at, ps.stub, ps.rotation, ps.flag_at, ps.flag_stub = snap
            if pierce0 == 0:
                break
    return {"n_cleared": n_cleared}


class _GlyphBodyInk:
    """SR-2794: how much of each glyph's drawn box stands on a part body, as the pass
    found it — and whether a trial has put more of any glyph on one.

    ``refine_glyph_pierce``'s gate counts defects per kind in the loose in-memory
    frame, and that frame files a glyph on a body carrying its own net as a pin
    label (``_body_x_power_symbol_legacy``), whatever its area. On
    solar_charger_full a ``+5V`` arrow on U5's IN pin was turned to face its pin
    and so laid across the plates of C15, a ``+5V`` decoupler a legibility nudge had
    parked beside that pin: the gate saw one pierce fewer and no kind rise, the
    shipped sheet reads ``power_symbol_inside_body`` (3.21 mm² of glyph). The box is
    the one that kind is priced on (``_power_glyph_box``), and the line is that
    kind's own: under ``_OWN_AXIS_GLYPH_INSIDE_BODY_HARD_MM2`` a glyph on its own
    net's part is the pin label the gate takes it for, and a glyph on another net's
    part is ``power_glyph_on_body``, which the gate already counts.
    ``lib``-overridden glyphs are not measured (their body is not this box), nor is
    a part whose body the catalog cannot model."""

    def __init__(self, syms, parts, catalog) -> None:
        from ..glyph_reface import _safe_body_bbox
        self._syms = [ps for ps in syms if ps.lib is None]
        self._bodies = [bb for bb in (_safe_body_bbox(p, catalog) for p in parts.values())
                        if bb is not None]
        self._found = [self._area(ps) for ps in self._syms]

    def _area(self, ps) -> float:
        from ...sch.bbox_touch import overlap_area
        at = ps.sym_at if ps.sym_at is not None else ps.at
        box = _glyph_ink_rects(ps.net, at, int(ps.rotation or 0))[1]
        return sum(overlap_area(box, bb) for bb in self._bodies)

    def rose(self) -> bool:
        from ...sch.boundary_score_model import _OWN_AXIS_GLYPH_INSIDE_BODY_HARD_MM2
        return any(self._area(ps) > max(a0 + _INK_TOL_MM2,
                                        _OWN_AXIS_GLYPH_INSIDE_BODY_HARD_MM2 - _EPS)
                   for ps, a0 in zip(self._syms, self._found, strict=True))


def _ship_frame_counts(geometry, parts, catalog, driven_power_nets, settle=None) -> dict:
    """SR-2857: how many foreign-net wire crossings (``inter_net_wire_crossing``) and
    glyphs drawn on another net's label (``power_glyph_on_label``) the sheet
    carries where it ships, as far as this pass can know: after ``settle``
    — the crossing-trunk → label conversion (L3), which runs right after this
    pass and is what takes a pierced trunk off the sheet — and after the ship
    frame's own glyph actors (``build_pool_from_geometry(ship_glyph_passes=True)``:
    the crossing-stub relocate, then pierce-clear, where ``serialize`` runs them).

    ``refine_glyph_pierce``'s gate counts every kind in the loose in-memory pool,
    which is the sheet before any of that. There a trunk the conversion is about
    to remove is a crossing on both sides of a trial, so a count held at baseline
    says nothing about it. But the conversion is itself gated on no tier rising,
    measured from the sheet this pass leaves: a re-face that clears a HARD takes
    away the room the conversion's new pin labels needed, the conversion is
    reverted, and the trunk ships with its crossing. lmr33630 under
    ``fb_divider``: BOOT's trunk crosses two foreign wires; with the two GND
    glyphs of the posed column left alone it is converted (crossings 3 -> 1,
    HARD 2 -> 2), with them re-faced it is refused (HARD 1 -> 2) and the shipped
    sheet carries an ``inter_net_wire_crossing`` the un-refined build does not.
    A trial may therefore not raise this count either.

    Nor the second: it is an ink kind, which the loose gate's detector set does
    not run, so a glyph turned onto a label was free there. With the 0 -> 180
    turn of the upper glyph refused for the crossing, the pass's next offer was
    270, onto the ``VIN`` label beside it (4.7 mm² of its text), which the
    SR-1991 pass that runs next could not undo.

    ``settle`` works on ``geometry`` in place and the pool builder moves glyphs
    in place: wires, labels and every power symbol are restored. Keys carry the
    ``_SHIP`` prefix."""
    from ...sch.obstacle_pool_from_geometry import build_pool_from_geometry
    wires, labels = list(geometry.wires), list(geometry.labels)
    snap = [(q, q.sym_at, list(q.stub), q.rotation, q.flag_at, list(q.flag_stub))
            for q in geometry.power_symbols]
    try:
        if settle is not None:
            settle()
        pool = build_pool_from_geometry(geometry, parts, catalog,
                                        driven_power_nets=driven_power_nets,
                                        ship_glyph_passes=True)
    finally:
        geometry.wires[:], geometry.labels[:] = wires, labels
        for q, sa, st, r, fa, fs in snap:
            q.sym_at, q.stub, q.rotation, q.flag_at, q.flag_stub = sa, st, r, fa, fs
    kinds = [v.kind.value for v in score_pool(pool, detect_overlay_short=True,
                                              detect_ink_overlaps=True).all()]
    return {_SHIP + k: kinds.count(k) for k in _SHIP_KINDS}


def _straight_stub(ps, stub: float) -> bool:
    """Put ``ps`` on a straight stub of ``stub`` mm along its outward (grid-snapped)
    and clear its now-stale de-stacked flag to coincident. Always True, so it can
    sit in a generator's condition."""
    ox, oy = ps.outward
    sym = (round((ps.at[0] + ox * stub) / _GRID_MM) * _GRID_MM,
           round((ps.at[1] + oy * stub) / _GRID_MM) * _GRID_MM)
    ps.sym_at, ps.stub = sym, [ps.at, sym]
    ps.flag_at, ps.flag_stub = None, []
    return True


def _row_blockers(ps, syms) -> list:
    """Default glyphs whose JOGGED stub or symbol sits on ``ps``'s outward row,
    within the longest stub ``ps`` could be given (SR-2015)."""
    ox, oy = ps.outward
    reach = _PWR_STUBS_MM[-1] + _GRID_MM
    out = []
    for q in syms:
        if q is ps or q.lib is not None or len(q.stub or ()) < 3:
            continue
        for p in (q.sym_at, *q.stub):
            dx, dy = p[0] - ps.at[0], p[1] - ps.at[1]
            if abs(dx * -oy + dy * ox) < 0.01 and 0.01 < dx * ox + dy * oy <= reach:
                out.append(q)
                break
    return out


def _restub_past_neighbour(ps, syms, face_rot, ok) -> str | None:
    """SR-2015's residue: the stubless glyph ``ps`` is about to be spun back along its
    own pin because every outward stub is refused — and the reason is a NEIGHBOUR's
    jogged stub. The placer stepped that glyph one pitch sideways onto ``ps``'s row
    (rs485_node arm E: J3.6's ``+5V`` turned up into pin 5's row, so J3.5's GND had
    nowhere to go and was drawn over pin 5, pointing into the header). Straighten
    the neighbour onto its own row, facing out, then offer ``ps`` the outward stubs
    again. ``ok()`` is the caller's gate on the geometry as it stands; the first
    pair it accepts is kept (shortest stubs first). On refusal every glyph touched
    is restored and None is returned."""
    want = ps.rotation
    for q in _row_blockers(ps, syms):
        q_snap = (q.sym_at, list(q.stub), q.rotation, q.flag_at, list(q.flag_stub))
        q.rotation = float(face_rot(q.net, q.outward))
        for q_stub in _PWR_STUBS_MM:
            _straight_stub(q, q_stub)
            for stub in _PWR_STUBS_MM:
                _straight_stub(ps, stub)
                ps.rotation = want
                if ok():
                    return (f"{q.net}@{tuple(round(v, 1) for v in q.at)} "
                            f"straightened onto its own row ({q_stub} mm), "
                            f"then a {stub} mm stub")
        q.sym_at, q.stub, q.rotation, q.flag_at, q.flag_stub = q_snap
    return None


def _place_flags(
    syms: list,                       # list[PowerSym] (mutated: flag_at, flag_stub)
    occ: _Occupancy,                  # live occupancy AFTER power symbols are placed
    driven: set,                      # nets driven by a power_out pin (get NO flag)
    pin_owner: dict,                  # id(PowerSym) → (ref,pad) of its pin
    busy_nodes: set,                  # coords where a routed wire already terminates
    wire_segs: list,                  # [(a,b)] every routed wire — stub must not cross
    *,
    avoid_wires_hard: bool = False,   # promote a foreign WIRE under the flag footprint
                                      # from ignored to HARD-reject (R2 PWR_FLAG-on-wire)
) -> None:
    """De-stack each net's PWR_FLAG. A flag emitted coincident with its net's
    power symbol is a full-glyph ``same_net_power_symbol_overlap`` — the single
    largest term in the honest area-cost gap to the hand gold (gold never stacks
    them). Place it instead on a SHORT lateral stub off the symbol, clear of
    bodies / foreign pins / other power glyphs in the live occupancy (the same
    HARD kinds the power placer avoids — so the stub can't rake a chip's pin
    column, the lethal a naive fixed offset hit on four_sided / mcu). Sets
    ``flag_at`` + ``flag_stub`` on the ps that carries each net's flag; leaving
    ``flag_at`` None when nothing clears makes the serializer fall back to the
    coincident emit, so the change never regresses a dense board.

    Net selection mirrors the serializer: the FIRST power symbol of each net not
    in ``driven`` carries the flag.

    ``avoid_wires_hard`` (set when ``power_avoid_wires`` is active): a foreign-net
    wire UNDER the flag GLYPH footprint is a HARD reject (the R2 PWR_FLAG-on-EN-wire
    case — ``occ`` always carries the routed wires here, so the flag glyph can
    otherwise land ON one; the stub-crossing check below only covers the STUB, not
    the glyph footprint). Inert by default → byte-identical when the lever is off."""
    fp_hard = _PWR_FP_HARD_KINDS | {"wire"} if avoid_wires_hard else _PWR_FP_HARD_KINDS
    flagged = set(driven)
    for ps in syms:
        if ps.net in flagged:
            continue
        # SR-319: an explicit PWR_FLAG glyph (a completeness-driven driver flag on a
        # net with no recognised rail glyph — VBUS, a ferrite-isolated rail) IS the
        # net's flag. It's positioned by its injector (coincident or on its own
        # clear stub); don't de-stack it (that would emit a SECOND, coincident flag
        # via ``flag_at``) and mark its net flagged so no rail sym gets one too.
        if getattr(ps, "lib", None) == "power:PWR_FLAG":
            flagged.add(ps.net)
            continue
        flagged.add(ps.net)
        sym = ps.sym_at if ps.sym_at is not None else ps.at
        # If a routed wire already terminates at this power node, branching a flag
        # stub here makes a multi-way junction with an existing (often same-net)
        # wire, which KiCad won't always auto-connect (a floating-pin ERC error on
        # dual_ldo C1 / crystal_rotated Y1). Leave the flag coincident there — the
        # safe fallback; only de-stack at clean, single-stub power nodes.
        if (round(sym[0], 2), round(sym[1], 2)) in busy_nodes:
            continue
        ox, oy = ps.outward
        tx, ty = -oy, ox                       # axis-aligned perpendicular to outward
        own = pin_owner.get(id(ps))
        for mag in (5.08, 7.62, 10.16):
            for sgn in (1.0, -1.0):
                fa = (round((sym[0] + tx * mag * sgn) / _GRID_MM) * _GRID_MM,
                      round((sym[1] + ty * mag * sgn) / _GRID_MM) * _GRID_MM)
                fp = _pwr_footprint(fa, ps.outward, ps.net)
                if occ.collides(fp, net=ps.net, exempt_key=own, kinds=fp_hard):
                    continue
                if occ.segment_collides(sym, fa, net=ps.net, exempt_key=own,
                                        kinds=_PWR_SEG_HARD_KINDS):
                    continue
                # Don't let the flag stub CROSS or run COLLINEAR-OVER any routed
                # wire / power stub — both are exemption-free raw-geometry defects
                # (inter_net_wire_crossing / collinear_wire_overlap / wire_over_pin
                # _stub) the lethal/HARD gate can't see. four_sided's stacked power
                # symbols block both lateral signs → it correctly falls back to
                # coincident; clean nodes still de-stack.
                if any(_segs_cross(sym, fa, a, b)
                       or _segs_overlap_collinear(sym, fa, a, b) for a, b in wire_segs):
                    continue
                ps.flag_at = fa
                ps.flag_stub = [sym, fa]
                occ.add(fp, kind="power")
                occ.add_segment(sym, fa, net=ps.net, kind="pwrstub")
                break
            if ps.flag_at is not None:
                break
