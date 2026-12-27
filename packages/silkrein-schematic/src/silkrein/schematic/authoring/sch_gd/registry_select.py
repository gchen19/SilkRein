"""The fold and ``select_lever_combo_registry`` — THE selector.

Split out of :mod:`registry` (SR-1820); re-exported there.
"""
from __future__ import annotations

import functools
from typing import Optional

from silkrein.core import build_status
from silkrein.parts.authoring.pcb.spec_parse import parse_spec

from . import build_deadline, search_stops, work_bound
from . import fold_reoffer as _fold_reoffer
from . import lead_clear as _lead_clear
from . import lever_wire_first as _wire_first
from . import open_lanes as _open_lanes
from . import ship_guard as _ship_guard
from .registry_frames import (
    _BUILD_CACHE,
    _REGISTRY_COMBO_CACHE,
    _Budget,
    _budgeted_build,
    _cleaner_built_alternative,
    _default_is_lethal_cleaner,
    _family,
    _final_frame_lethal_kinds,
    _pick_raises_shorts,
    _ship_shorts_cleaner,
)
from .registry_levers import (
    LEVERS,
    WIRE_PREFER,
    WIRE_PREFER_MIN_GAIN,
    _Ctx,
)
from .selection import _AUTO_LEVER_CANDIDATES, _pick_best_lever_run, _spec_key


def _best(build, displaced_by="") -> None:
    """#498: tell the build's status record the pick so far."""
    build_status.best(build[0], build[3], cost=build[2], displaced_by=displaced_by)
    build_deadline.holds(build[0])


def _checkable(spec, chosen, runs):
    """The pick to check on the sheet it ships: ``chosen``, or #669 the default build when a
    deadline cut the search short and that sheet carries a LETHAL, or there is no time to
    look. The time a complete search spends on other picks is the last repair's there."""
    _best(chosen)
    build_status.doing("checking the pick on the sheet it ships")
    base = next((t for t in runs if not t[0]), None)
    if not chosen[0] or base is None or not build_deadline.checks_cut():
        return chosen
    if build_deadline.no_room_to_check():
        refused = "no time was left in the budget to check it on the sheet it ships"
    else:
        from .ship_lethal_guard import said, shipped_lethal_kinds
        from .verification.emit_cache import cached_run_once
        try:
            refused = said(shipped_lethal_kinds(spec, cached_run_once(spec, chosen[0])) or {})
        except Exception as exc:
            refused = f"its sheet could not be built: {type(exc).__name__}"
    if not refused:
        return chosen
    _best(base, refused)
    return base


def _fallback_picks(built, steps):
    """The other picks the guard's fallback may probe: the closures ``built`` and the
    first fold's ``steps`` (#428). None once a deadline cut the search short (#669): each
    probe is a rescue ladder, and that time is the last repair's."""
    if build_deadline.why() == build_deadline.DEADLINE:
        return [], []
    return built, steps


def _fold(ctx, spec, circuit, key, seed, ordered, budget=None, seen=None,
          accepted=None, top=False):
    """The rank-ordered lever fold from one seed build → its final chosen.

    ``budget`` (SR-708 slice 3) truncates the walk. ``ordered`` is always
    ``sorted(..., key=rank)``, so a truncation cuts at the same RANK boundary for
    every permutation of the caller's lever list — order-independence survives
    budgeting by construction, which is why ``test_registry_order_independent``
    covers budgeted mode without an exemption.

    ``seen`` (SR-2035), when given, collects EVERY candidate the walk built —
    accepted or declined — so the absolute-floor rescue can weigh the ones a
    lever's guard turned away (see ``_cleanest_fold_candidate``). ``top``: this fold's
    pick is the selection's own, not a rescue seed's.

    ``accepted``, when given, collects each closure the walk ACCEPTED, in order:
    the steps the fold took, which the guard's fallback may walk back (see
    ``ship_guard.guarded_fallback``)."""
    chosen = seed
    ledger = _fold_reoffer.Declined()        # SR-3365

    def out_of_budget():
        return (budget is not None and budget.exhausted) or _swept_out()

    for lever in ordered:
        if out_of_budget():
            break
        if not lever.trigger(ctx, chosen):
            continue
        took = False
        build_status.doing(f"offering lever {lever.name}")
        for cand_combo in lever.candidates(ctx, chosen):
            try:
                cand = _budgeted_build(spec, circuit, cand_combo, key, budget)
            except Exception:
                continue
            if (cand is not None and seen is not None
                    and _lead_clear.weighable(cand, chosen)):        # SR-3496
                seen.append(cand)
            if cand is not None and lever.accept(ctx, cand, chosen):
                chosen, took = cand, True
                ledger.accepted()
                if accepted is not None:
                    accepted.append(cand)
                if top:
                    _best(chosen)
        if not took:
            ledger.declined(lever)
    # SR-3365: a lever declined against a pick a later lever then changed is judged
    # once more, against the pick as it ends. See ``fold_reoffer``.
    return _fold_reoffer.reoffer(
        ctx, chosen, ledger, stop=out_of_budget, seen=seen,
        build=lambda combo: _budgeted_build(spec, circuit, combo, key, budget))


# SR-2035: the absolute-floor rescue also weighs fold candidates a lever DECLINED
# (not only each fold's end closure). A module flag so the census can run both
# arms in one process; production is ON.
RESCUE_WEIGHS_FOLD_CANDIDATES = True


def _swept_out(clocked: str | None = None) -> bool:
    """SR-3114: has the running selection refused a candidate for its work bound?
    #498: or has an open build deadline stopped it, or #619 the caller? ``clocked`` (#960)
    names a stage whose builds no other check stands before: the clock is read for it."""
    sweep = work_bound.sweep()
    return (bool(sweep is not None and sweep.hit)
            or (build_deadline.stop(clocked) if clocked is not None
                else build_deadline.interrupted("lever_search")))


def _cleanest_fold_candidate(ctx, spec, chosen, pool):
    """The fold candidate STRICTLY cleaner than ``chosen`` on the rescue's own
    ``(lethal, HARD, family)`` vector — lethal and HARD each not worse — whose
    netlist partition is not MEASURED as changed (SR-770, ``is not False``: the
    same posture as ``Lever.accept``) and whose emit does not regress the
    legibility floor's tier lex (``_legibility_not_worse``), and which leaves
    no more nets on labels than the pick (SR-3493, ``family_keeps_wires``). ``None`` when
    there is none.

    Ordered by the selector's own preference — family, serial lex, honest area,
    then the combo's sorted flags as a total tie-break — so the result is a pure
    function of the spec. Only already-built candidates are weighed: no
    candidate build is added, so the cost is one ``_family`` pass per candidate,
    plus a netlist check and two memoised full emits per strictly-cleaner one,
    paid only where the rescue already runs."""
    from .registry_frames import _netlist_preserved_or_unknown
    cf = _family(ctx, chosen)
    seen, ranked = set(), []
    for t in pool:
        k = tuple(sorted(t[0].items()))
        if k in seen or t[0] == chosen[0]:
            continue
        seen.add(k)
        af = _family(ctx, t)
        if (af < cf and af[0] <= cf[0] and af[1] <= cf[1]
                and _wire_first.family_keeps_wires(t, chosen)):      # SR-3493
            ranked.append(((af, tuple(t[3]), t[2], k), t))
    for _, t in sorted(ranked, key=lambda r: r[0]):
        if (_netlist_preserved_or_unknown(t[1], spec) is not False
                and _legibility_not_worse(spec, t[0], chosen[0])):
            return t
    return None


def _legibility_not_worse(spec, alt_combo, chosen_combo) -> bool:
    """SR-2035's second guard: the legibility floor's ``(lethal, hard, soft)`` tier
    lex of ``alt_combo``'s emit is not above ``chosen_combo``'s, and neither is
    its count of captions drawn over their own part's body.

    The family above is the candidate frame; the corpus legibility floor
    (``test_legibility_floor``) gates the shipped emit on kinds the family does
    not price. Measured on ``lmr33630`` (with the since-retired ``bootstrap_cap``
    lever, SR-2842): ``{bootstrap_cap, orient, pin_anchor}``
    clears the pick's ship-frame LETHAL (``power_glyph_on_label``) yet raises the
    floor's HARD tier 1 -> 4 (``label_over_annotation`` x2 +
    ``annotation_over_foreign_body``) — a trade between two gates no selector
    stage should make silently. Unmeasurable either side declines (the clause
    widens the pick set, so the conservative answer keeps the incumbent). Paid
    only when a strictly-cleaner fold candidate exists: two memoised emits and
    two ship serializations."""
    from .verification.legibility_floor import (
        legibility_measure,
        shipped_own_body_captions,
        tier_lex,
    )
    ok_a, a = legibility_measure(spec, alt_combo)
    ok_c, c = legibility_measure(spec, chosen_combo)
    if not (ok_a and ok_c and tier_lex(a) <= tier_lex(c)):
        return False
    # Captions over their OWN part's body — a corpus-gated count
    # (``test_shipped_goldens_rarely_draw_a_caption_over_its_own_part``) that
    # every scorer lens exempts by design, so the tier lex above cannot see it.
    # Measured on ``tps56a37`` (before SR-2842 retired the ``bootstrap_cap``
    # lever, so no fold builds it now): ``{bootstrap_cap, decap_anchor}`` clears HARD
    # 1 -> 0 but draws C4's ``22uF`` across C4 (the crowding is placement,
    # SR-2142); with this guard the pick is ``{decap_anchor, pin_anchor,
    # fb_divider}``, shipping (0, 1, 9, 11) with no own-body caption.
    oa = shipped_own_body_captions(spec, alt_combo)
    oc = shipped_own_body_captions(spec, chosen_combo)
    return oa is not None and oc is not None and oa <= oc


# Slice 6 (2026-06-12): ``registry_enabled()`` + the KICAD_MCP_SCH_GD_SELECTOR
# escape hatch are deleted with the cascade — the registry IS the selector.
# (spec_key, max_candidates) -> the work_bound.Sweep of the selection that answered it
_SWEEP_REPORTS: dict = {}
#: the same, of the last selection under a build deadline (#941): its spend is no other's
_TIMED_SWEEP_REPORTS: dict = {}


def _file_sweep(slot: tuple, sweep) -> None:
    """Keep ``sweep`` for :func:`sweep_report`. One that built nothing was answered by the
    memo, whose own report stands, unless a deadline ended it before its first build."""
    cut = build_deadline.timed() and build_deadline.cut_short()
    if build_deadline.timed() and (sweep.candidates or cut):
        _TIMED_SWEEP_REPORTS[slot] = sweep
    if sweep.candidates and not cut:
        _SWEEP_REPORTS[slot] = sweep


def _work_bounded(select):
    """Run the selector under its work bound (SR-3114), which counts candidate builds and
    the work inside them. The spend and hits are kept beside the combo
    (:func:`sweep_report`) — beside the MEMOISED combo too, so a served pick still says
    the search that made it was cut short."""
    @functools.wraps(select)
    def bounded(spec, levers=None, legibility_guard=True, max_candidates=None, stats=None,
                budget=None):
        with work_bound.sweeping() as sweep, search_stops.collecting() as stops:
            combo = select(spec, levers, legibility_guard, max_candidates, stats, budget)
            if sweep.failed:
                search_stops.note("lever_search", "candidate_failed_to_build",
                                  count=sweep.failed, unit="candidate builds")
        sweep.stops = list(stops.values())
        key = _spec_key(spec)
        if key is not None and levers is None:
            _file_sweep((key, max_candidates if budget is None else budget.key), sweep)
        return combo
    return bounded


def sweep_report(spec, max_candidates=None) -> work_bound.Sweep | None:
    """The spend of the selection that answered ``spec`` (under that budget: its
    ``max_candidates``, or a seconds budget's ``key``)."""
    reports = _TIMED_SWEEP_REPORTS if build_deadline.timed() else _SWEEP_REPORTS
    return reports.get((_spec_key(spec), max_candidates))


@_work_bounded
def select_lever_combo_registry(spec, levers: Optional[list] = None,
                                legibility_guard: bool = True,
                                max_candidates: int | None = None,
                                stats: dict | None = None,
                                budget=None) -> dict:
    """THE production selector (slice 6 deleted the legacy cascade): cheap base
    pick, then the declared levers folded in RANK order, then the ABSOLUTE
    FLOOR rescue (kickoff slice 3). ``levers`` (any permutation of ``LEVERS``,
    or a subset) exists for the (D) order-independence gate — the fold sorts by
    ``rank``, so permutations select identically. When ``levers`` is given
    explicitly the combo memo is bypassed (gates must hit the real path).

    THE FLOOR (lazy — clean fixtures never pay): when the folded pick still
    carries a lethal/HARD or a faithful visual short, the greedy walk may have
    missed a cleaner closure for one of two measured reasons (canonical-order
    repro, 2026-06-10): the cheap gate ranks SOFT pin-text counts above the
    visual-short family (four_sided: family-CLEAN ``decap_anchor`` rejected for
    soft 10→13 while the kept default draws 5 overlay shorts), or a stage-1
    lever judged ALONE loses to an incumbent it would beat composed (signal_bus:
    orient-alone carries a lethal the fold's later levers clear — the clean
    ``{orient, pin_anchor, coupled_mirror}`` closure exists but is unreachable).
    So: re-fold from (a) every base candidate whose family beats the pick's and
    (b) the orient seed, and take a closure that is STRICTLY cleaner on
    (lethal, HARD, family) and not worse on lethal/HARD. Ties keep the
    incumbent — on a fixture where no cleaner closure exists the selection is
    UNCHANGED, which is what keeps the floor selection-preserving in practice
    ((C) gate verifies; a divergence must be a strict correctness win).

    ``legibility_guard`` (default ON since SR-126; ``False`` is the explicit
    opt-out): the production lex this selector optimizes is BLIND to
    diagnose-only kinds (``wire_through_own_power_body``), so the fold can pick
    a combo LESS legible than doing nothing. The guard is the selection's LAST
    word: it takes the combo the SR-102 rescue would ship for the pick, scores its
    SHIPPED sheet (``golden.serialize_shipped`` — the goldens' own serializer)
    under the full diagnose lex, and falls back to ``{}`` only when that is
    strictly worse than ``{}``'s shipped sheet on the ``(lethal, hard)`` slice
    (policy A, 2026-09-28; frame per option (a), 2026-10-02 — see
    ``ship_guard``). Additive: it never re-optimizes or flips between non-``{}``
    combos, and a tie keeps the incumbent. The opt-out also bypasses the combo
    memo, which caches the default guarded pick.

    ``max_candidates`` (SR-708 slice 3, opt-in, default ``None`` = unlimited): cap
    how many candidate builds this selection may evaluate, so a design too large
    to afford the full sweep gets a TRUNCATED search instead of NO search.
    Deterministic — the cap is a number, never a clock (see the cost-model note in
    ``selection.py``). Best-so-far is inherent rather than bolted on: the fold
    only ever replaces ``chosen`` via ``lever.accept``, so whatever it holds when
    the allowance runs out is the best combo it had reached, and the base sweep
    evaluates ``{}`` first — even a 1-candidate budget yields the default build.

    ``stats`` (optional out-dict) is filled with ``candidates_tried`` /
    ``budget_exhausted`` / ``candidates_available``. A budgeted or ``stats`` call
    BYPASSES the combo memo: a truncated pick must never be served to a later
    unbudgeted caller, nor a full pick be counted as a budgeted one.

    ``budget`` (SR-3277, opt-in): a ``lever_budget.SearchBudget`` — the same
    truncation, metered in measured seconds instead of a count. It does read a
    clock; ``max_candidates`` does not."""
    explicit = levers is not None
    budgeted = max_candidates is not None or budget is not None
    key = _spec_key(spec)
    # The memo caches the DEFAULT (guarded, SR-126) pick; the opt-out bypasses it.
    use_memo = (not explicit and legibility_guard
                and not budgeted and stats is None)
    known = (build_deadline.recall(_REGISTRY_COMBO_CACHE, key)          # #941
             if use_memo and key is not None else None)
    if known is not None:
        return known

    circuit = parse_spec(spec, strict=False)
    ctx = _Ctx(spec, circuit, {p.ref: p for p in circuit.parts})
    if budget is None and budgeted:
        budget = _Budget(max_candidates, len(circuit.parts))

    def _finish(combo):
        if stats is not None:
            stats["candidates_tried"] = budget.tried if budget is not None else None
            # SR-816: "exhausted" reports ANY budget truncation — allowance spent
            # OR a priced candidate refused for cost. Either way candidates went
            # unmeasured, and a truncated search must never read as complete.
            stats["budget_exhausted"] = bool(
                budget is not None and (budget.exhausted or budget.truncated))
            stats["candidates_available"] = max_candidates
            stats["budget_units_spent"] = (budget.spent
                                           if budget is not None else None)
            stats["candidates_skipped_cost"] = (budget.skipped
                                                if budget is not None else None)
        return combo

    runs = []
    for combo in _AUTO_LEVER_CANDIDATES:
        try:
            t = _budgeted_build(spec, circuit, combo, key, budget)
        except Exception:
            continue
        if t is not None:
            runs.append(t)
    build_deadline.refuse_without_pick()                      # #619
    if not runs:
        # "budget gone before any base candidate built" is NOT "this design cannot
        # build" — memoizing the former would poison the memo with {} for every
        # later unbudgeted caller on the same spec.
        if (key is not None and not (budget is not None and budget.exhausted)
                and not build_deadline.cut_short()):          # #498
            build_deadline.keep(_REGISTRY_COMBO_CACHE, key, {})
        return _finish({})
    cheap_best = _pick_best_lever_run(runs)
    _best(cheap_best)

    ordered = sorted(levers if explicit else LEVERS, key=lambda lv: lv.rank)
    fold_seen: list = []                     # SR-2035 — every fold candidate built
    fold_steps: list = []                    # the steps the first fold took
    chosen = _fold(ctx, spec, circuit, key, cheap_best, ordered, budget,
                   seen=fold_seen, accepted=fold_steps, top=True)
    _best(chosen)

    # SR-1692: every closure this selection BUILT, in build order — the alternative
    # set the ship-frame LETHAL floor falls back over. Collected here rather than
    # read out of the module-global `_BUILD_CACHE`, which outlives the selection:
    # a floor whose alternatives depended on which combos an earlier spec left
    # warm would be process history leaking into the pick.
    built = [*runs, chosen]

    # --- the absolute floor rescue ---------------------------------------
    # Budget-aware: the rescue is the single most expensive phase (a full re-fold
    # PER seed), so a truncated search skips it rather than half-running it. It is
    # strictly-cleaner-or-unchanged by construction, so skipping only forfeits a
    # possible improvement — it can never leave the pick worse than the fold's.
    fam = _family(ctx, chosen)
    if any(fam) and not (budget is not None and budget.exhausted) and not _swept_out():
        seeds = []
        build_status.doing("re-folding from other seeds: the pick carries a defect")
        chosen_sum = fam[2]
        for t in runs:                       # (a) family-cleaner base candidates
            if t[0] != cheap_best[0] and _family(ctx, t)[2] < chosen_sum:
                seeds.append(t)
        try:                                 # (b) the orient seed (stage-1-alone
            ot = _budgeted_build(spec, circuit,  # loser that may win composed)
                                 {"connection_aware_orient": True}, key, budget)
            if ot is not None:
                seeds.append(ot)
        except Exception:
            pass
        # (c) the known family-CLEARING levers composed onto the pick. pin_anchor
        # is deliberately not a base candidate (it only raises honest area — E1)
        # and its two registry triggers (scattered bus / FB divider) are strict
        # motif detectors that miss other chain shapes — yet it is what clears a
        # gate-drive chain's wire-through-body family (mosfet_gate_drive under
        # canonical order: every base candidate carries wtb/wob; {pick,
        # pin_anchor} is family-0). The floor's strictly-cleaner acceptance is
        # the guard; a fixture it can't help is unchanged.
        if not chosen[0].get("pin_anchor"):
            try:
                pa = _budgeted_build(spec, circuit,
                                     {**chosen[0], "pin_anchor": True}, key, budget)
                if pa is not None:
                    seeds.append(pa)
            except Exception:
                pass
        built.extend(seeds)                  # SR-1692 — built, and weighed
        for seed in seeds:
            if (budget is not None and budget.exhausted) or _swept_out():
                break
            alt = _fold(ctx, spec, circuit, key, seed, ordered, budget,
                        seen=fold_seen)
            built.append(alt)
            if not _wire_first.family_keeps_wires(alt, chosen):
                continue                     # SR-3493 — not for a wire
            af, cf = _family(ctx, alt), _family(ctx, chosen)
            if af < cf and af[0] <= cf[0] and af[1] <= cf[1]:
                chosen = alt
            elif af[0] <= cf[0] and af[1] <= cf[1] and _ship_shorts_cleaner(
                    spec, alt[0], chosen[0]):
                # SR-997 — the SHIP-frame shorts clause. The scalar family above
                # flattens the SHORT subfamily (what a human reads as a
                # connection the netlist never makes) and the wire-on quartet
                # into one candidate-frame sum, so a closure that clears 2
                # overlay SHORTS at the cost of 2 wire-over-foreign-pin ties
                # and is discarded (bus_with_third_consumer under the SR-247
                # flip: the shorted incumbent shipped while the short-free
                # orient closure was measured and dropped). A candidate-frame
                # shorts-first split was tried and REVERTED: it regressed
                # lm2662, because the candidate frame's short counts diverge
                # from the shipped sheet's. So the tie-break is judged on the
                # FINAL emit frame of both closures — strictly cleaner
                # per-kind on (net_merge, overlay, crossing, wire_over_pin_
                # stub), lethal/HARD not worse — the frame the user receives.
                chosen = alt
        # SR-2035 — (d) the candidates a fold BUILT and a lever DECLINED. The
        # loop above weighs only each seed fold's END closure, so a clean
        # candidate one lever turned away on a single guard dimension is
        # discarded unseen (tps56a37, before SR-2842 retired bootstrap_cap:
        # {bootstrap_cap, decap_anchor} is
        # (lethal, HARD) (0, 0) in every frame, yet the pick shipped HARD 1).
        # Same strictly-cleaner test, plus the SR-770 netlist floor the lever's
        # accept would have applied and the legibility floor's tier lex.
        if RESCUE_WEIGHS_FOLD_CANDIDATES:
            alt = _cleanest_fold_candidate(ctx, spec, chosen, fold_seen)
            if alt is not None:
                chosen = alt
                built.append(alt)

    # --- the wire-first rescue (SR-3245) ------------------------------------
    # A pick that left a label standing in for a crossed wire is not clean
    # either. Its own block, after the family rescue and before every
    # ship-frame floor: the rescue above is unchanged, and the floors below
    # still have the last word on whatever this takes. See ``lever_wire_first``.
    weighed: list = []
    _best(chosen)
    build_status.doing("looking for a pick that keeps its wires")
    chosen = _wire_first.rescue(
        ctx, chosen, runs=runs, cheap_best=cheap_best, pool=fold_seen, built=built,
        build=lambda combo: _budgeted_build(spec, circuit, combo, key, budget),
        fold=lambda seed, seen: _fold(ctx, spec, circuit, key, seed, ordered, budget, seen=seen),
        stop=lambda: (budget is not None and budget.exhausted) or _swept_out(), weighed=weighed)

    # --- open a lane before a label (SR-3166) --------------------------------
    # The pick still draws a net as labels because its wire crossed or rode
    # something: shift the two-pin part in the way by whole lanes and build
    # again, keeping a shift only under the wire-first guards. The floors
    # below have the last word on what it takes. See ``open_lanes``.
    _best(chosen)
    chosen = _open_lanes.rescue(
        ctx, chosen, built=built,
        build=lambda combo: _budgeted_build(spec, circuit, combo, key, budget),
        stop=lambda: (budget is not None and budget.exhausted) or _swept_out("open_lanes"))

    # --- wires win over port names (SR-3378) ----------------------------------
    # Only now, after the repairs that cost no name: a closure the rescue built
    # that keeps a wire the pick still has on a last-resort label, at the price
    # of a port name no sheet keeps beside that wire. See ``lever_wire_first``.
    chosen = _wire_first.wires_win(
        ctx, chosen, pool=weighed, built=built,
        build=lambda combo: _budgeted_build(spec, circuit, combo, key, budget),
        stop=lambda: (budget is not None and budget.exhausted) or _swept_out())

    chosen = _checkable(spec, chosen, runs)
    # SR-1634 arm 2 (default OFF): the wire re-rank runs BEFORE every whole-pick
    # ship-frame floor below (SR-997 shorts, SR-1596 lethal, SR-126 guard), so those
    # floors still have the last word on whatever it picks.
    if WIRE_PREFER and key is not None:
        from .objective import wire_prefer_rerank
        chosen = wire_prefer_rerank(key, chosen, spec, _BUILD_CACHE,
                                    _spec_key, WIRE_PREFER_MIN_GAIN)

    # --- the whole-pick SHORT floor (SR-997; always ON — correctness) ---------
    # A candidate-frame guard cannot see this class: on bq25622_charger every
    # per-step measurement of the pick is clean (candidate lethal 0, overlay 0,
    # crossing 0) yet the FINAL ship frame — where relocate_crossing_stubs /
    # center_on_page / pierce refine have run — carries a net_merge the default
    # {} ship frame does not. The pick therefore ships a sheet that reads as
    # shorted while every gate in the sweep stayed green (SR-543's fuse
    # blindness, restated one frame later). So the LAST word on the pick is the
    # frame the user receives: if the chosen combo's final emit RAISES any
    # short-family count (net_merge, overlay, crossing, wire_over_pin_stub)
    # over the default build's final emit, fall back to the default — a short
    # the pick manufactures can never be paid for by legibility, the same
    # non-declinable posture as the SR-770 netlist floor. Per-kind comparison:
    # trading one short kind for another is still manufacturing a new short.
    # Ties (incl. "both carry the same pre-existing shorts") keep the pick; an
    # unmeasurable side skips the floor (blind-oracle posture — a harness
    # error must not flip picks corpus-wide). Cost: two memoised ship-frame
    # score passes, only when the fold chose a non-{} combo; the SR-734 overlay
    # lens shares the same cache.
    if chosen[0]:
        base = next((t for t in runs if not t[0]), None)
        if base is not None and _pick_raises_shorts(spec, chosen[0]):
            chosen = base

    # --- the whole-pick SHIP-frame LETHAL floor (SR-1596/SR-1692; always ON) ----
    # The same argument as the short floor above, one tier up — and for a class
    # the selector is blind to TWICE OVER (see _final_frame_lethal_kinds): the
    # candidate frame runs with the glyph-moving actors OFF, and the selector's
    # ruler pins `detect_ink_overlaps` / `detect_overlay_short` off. SR-1547's
    # `power_glyph_on_label` needs both flags, so on tps61088 the pick measured
    # lethal 0 at every step of the sweep while its SHIPPED sheet draws a GND
    # glyph over 67 % of the COMP label — and a candidate shipping (0,0,2,15)
    # existed. `any(fam)` was False, so the absolute-floor rescue never even
    # looked for it.
    #
    # So the LAST word on the pick is the frame the user receives, asked with
    # the oracle's ruler rather than the selector's: if the DEFAULT build's final
    # emit is strictly cleaner on the LETHAL tier than the pick's, fall back to
    # it. Strictly cleaner, not "the pick raised something" — the issue's exit is
    # "do not ship a lethal WHEN A CLEAN CANDIDATE EXISTS", and a bare raise test
    # also fires on a trade (see _lethal_kinds_cleaner for the measurement).
    # Ties keep the pick; an unmeasurable side skips the floor (blind-oracle
    # posture).
    #
    # SR-1692 — `{}` is not the only fallback. Where `{}` merely TRADES one LETHAL
    # kind for another (tps61088), fall back over the closures this selection
    # ALREADY BUILT; `lethal_floor` carries that whole argument and its guards.
    # Cost: the pick's own pass now GATES the rest, so a LETHAL-clean pick pays
    # ONE ship-frame pass where SR-1679 paid two (the floor cannot fire against an
    # empty incumbent), and only a pick that ships one pays more.
    if chosen[0]:
        base = next((t for t in runs if not t[0]), None)
        if base is not None and _final_frame_lethal_kinds(spec, chosen[0]):
            if _default_is_lethal_cleaner(spec, chosen[0]):
                chosen = base
            else:
                alt = _cleaner_built_alternative(ctx, spec, chosen, built)
                if alt is not None:
                    chosen = alt

    # --- the SR-126 legibility guard (default ON, policy A; LAST word) --------
    # Judged on the sheet the user receives — the POST-rescue pick, serialized
    # exactly as the goldens are — against {}'s shipped sheet as the rescue
    # ships it (SR-2470, the sheet the fallback ships); falls back only on a
    # (lethal, HARD) regression. Last, so it judges whatever the floors
    # above left. SR-2034: the fallback is the first closure this selection
    # BUILT that the guard would let ship (``ship_guard.guarded_fallback``),
    # and {} only when none is.
    if legibility_guard and chosen[0] and _ship_guard.guard_fires(
            spec, chosen[0], metered=budget is not None or _swept_out()):
        pool, steps = _fallback_picks(built, fold_steps)
        chosen = _ship_guard.guarded_fallback(
            spec, chosen, pool, next((t for t in runs if not t[0]), chosen),
            family=lambda t: _family(ctx, t),
            metered=budget is not None or _swept_out(), steps=steps)

    _best(chosen, "a check of the sheet as drawn for shipping preferred another pick")
    combo = chosen[0]
    if use_memo and key is not None and not build_deadline.cut_short():   # #498
        build_deadline.keep(_REGISTRY_COMBO_CACHE, key, combo)
    return _finish(combo)
