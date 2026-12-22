"""SR-1692 — the widened arm of the selector's ship-frame LETHAL floor.

SR-1679 (which closed SR-1596) gave ``select_lever_combo_registry`` a floor that
judges the pick on the frame the user receives, with the oracle's ruler rather
than the selector's, and falls back when the DEFAULT ``{}`` build's final emit
is strictly cleaner on the LETHAL tier. That covers the case where the clean
candidate IS ``{}``. It misses the case SR-1596's own title names — "it picks a
combo that ships one WHEN A CLEAN CANDIDATE EXISTS" — when that clean candidate
is some OTHER combo and ``{}`` merely TRADES one LETHAL kind for another, so the
(correct) strictly-cleaner test declines and the floor stops looking.

``tps61088`` is the live instance. Measured with the combo as the only variable
and ``registry._final_frame_lethal_kinds`` as the oracle, on the tree where
SR-1429's ``dense_anchor_cluster`` gap test moves its pick:

    {connection_aware_orient, pin_anchor, port_labels}  (1,0,7,17)  {power_glyph_on_label: 1}
    {}                                                  (0,0,5,13)  {wire_on_body: 1}
    {decap_anchor, port_labels}                         (0,0,6,10)  {wire_on_body: 1}

Row 2 is a TRADE against row 1, so SR-1679's arm declines. Row 3 is in the pool of
closures the selection ALREADY BUILT, and it is the combo ``main`` itself picks
— the SR-102 rescue's ``derake_body_ride`` rung clears its edge-ride one stage
later and the sheet ships ``(0, 0, 6, 11)``, LETHAL-free.

This module is a sibling rather than more of ``registry.py`` because that module
is over the SR-1663 size ratchet's threshold: features go next door.
"""
from __future__ import annotations

from .search_stops import at_limit

#: How many EXTRA ship-frame oracle passes the widened arm may buy beyond
#: SR-1679's two, per selection. A hard integer rather than a clock, for the same
#: reason the SR-708 search budget is (``selection.py``'s cost-model note): the
#: truncation point has to be a function of the spec alone. Paid ONLY by a pick
#: that ships a LETHAL the scorer itself prices and whose ``{}`` fallback has
#: already declined.
MAX_PROBES = 4

#: (spec_key, sorted combo items) -> {"bare", "wob", "lex"}. Filled as a SIDE
#: EFFECT of ``registry._final_frame_lethal_kinds`` so this arm's extra
#: dimensions cost nothing: the score pass that counts the LETHAL kinds already
#: knows all three. A second ``score_schematic`` call site would also have to be
#: enrolled in ``test_text_eclipse_984``'s ``_ORACLE_CALLS``, and a second
#: unpinned oracle is exactly what that gate exists to notice.
DETAIL_CACHE: dict = {}


def record_detail(key, counts: dict, wire_on_body: int, lex) -> None:
    """Store the oracle pass's three dimensions under ``key``.

    ``bare`` is the SCORER's own LETHAL kind counts — ``counts`` minus the
    ``wire_on_body`` injection ``registry._final_frame_lethal_kinds`` adds — and
    is the ruler ``invariants.shipped_lex`` and therefore
    ``test_corpus_lethal_hard_floor`` use. ``lex`` is that same bare tier tuple.
    """
    DETAIL_CACHE[key] = {
        "bare": {k: v for k, v in counts.items() if k != "wire_on_body"},
        "wob": wire_on_body, "lex": tuple(lex)}


def kinds_cleaner(a: dict | None, c: dict | None) -> bool:
    """SR-1596's floor predicate: is ``a`` STRICTLY CLEANER than ``c`` on the
    ship-frame LETHAL kinds — per-kind ``<=`` with at least one strict ``<``?

    Sibling of ``registry._ship_shorts_cleaner``, one tier up, and
    strictly-cleaner rather than SR-997's "does the pick RAISE anything" for a
    measured reason. The bare raise test fires on a TRADE: on
    ``regulator_with_fb_and_indicator`` the pick ships a ``power_glyph_on_label``
    the default does not, so a raise test declines it — but the default's own
    emit rides a body edge (``wire_on_body``) and prints two more labels into
    bodies, i.e. it is not a clean candidate at all, and the train caught the
    swap as a wire-body ratchet regression. SR-1596's exit is "do not pick a
    lethal-carrying combo WHEN A CLEAN CANDIDATE EXISTS", so the predicate has
    to be exactly that: fall back only to a closure demonstrably cleaner on the
    whole LETHAL tier.

    Ties keep the incumbent, and an unmeasurable side returns False so a harness
    error cannot flip picks corpus-wide (blind-oracle posture, SR-770/SR-997). Both
    sides are parameterised because the SAME question is asked twice in the
    pipeline — of the default build against the registry's pick, and of the pick
    against each SR-102 rescue rung composed on top of it."""
    if a is None or c is None:
        return False
    kinds = set(a) | set(c)
    return (all(a.get(k, 0) <= c.get(k, 0) for k in kinds)
            and any(a.get(k, 0) < c.get(k, 0) for k in kinds))


def cleaner_built_alternative(chosen, pool, *, detail_of, family,
                              max_probes: int = MAX_PROBES):
    """The best alternative AMONG THE CLOSURES THIS SELECTION ALREADY BUILT
    whose final emit repairs ``chosen``'s ship-frame LETHAL. ``None`` when there
    is none — the pick stands.

    ``detail_of(combo)`` returns the oracle's ``{"bare", "wob", "lex"}`` (or
    ``None``); ``family(build)`` is the selector's candidate-frame family
    vector. Both are injected so this module never imports ``registry``.

    Acceptance — three clauses, each measured:

    1. STRICTLY CLEANER on the SCORER's own LETHAL kinds (per-kind ``<=`` with
       one strict ``<``), SR-1679's contract: a trade is not a repair.

       On the ``bare`` counts, NOT on the ``wire_on_body``-injected ones the
       ``{}`` arm compares. The injected edge-ride is the one LETHAL-class kind
       the boundary scorer never emits and the one the SR-102 rescue OWNS — its
       ``derake_body_ride`` rung is kind-matched to it and runs on the shipped
       build immediately after this selector. Pricing it here makes the floor
       arbitrate a defect the next stage clears: on ``main``, ``tps61088``'s pick
       carries exactly one edge-ride and nothing else, the rung clears it, the
       sheet ships ``(0, 0, 6, 11)`` LETHAL-free — and counting it would send the
       floor hunting a "repair" for a sheet that is already fine (the pool holds
       a LETHAL-clean closure shipping ``(0, 2, 9, 30)``). The ``{}`` arm keeps
       the injection because SR-1679 measured that it needs it
       (``regulator_with_fb_and_indicator``), and that arm is untouched.

    2. Not worse on ``wire_on_body`` than the DEFAULT ``{}`` build. Clause 1
       deliberately stops pricing the edge-ride and clause 3 cannot bound it
       (the scorer emits no such tier), which would otherwise leave that trade
       unbounded. The ceiling is ``{}``'s count rather than the pick's on
       purpose: the rescue clears the default build's rides routinely, so "no
       worse than what production already ships here" is the honest envelope,
       whereas a pick that happens to ride nothing would veto every candidate —
       which is exactly ``tps61088``'s shape.

    3. The alternative's ship-frame LEX componentwise ``<=`` the pick's, so the
       repair cannot be bought with HARD/soft/cosmetic. This guard does NOT
       apply to the ``{}`` arm and must not: SR-1679's ``bq25622_charger``
       fallback raises cosmetic 11 -> 12 and that mover is kept. It applies HERE
       because widening the alternative set re-opens a failure the ``{}``-only
       floor was immune to by construction — ``{}`` is the minimal-perturbation
       baseline, an arbitrary built closure is not.

    ORDER is the selector's own preference — candidate-frame family, then serial
    lex, then honest area, then the combo's sorted flags as a total tie-break —
    so the strongest closure is probed first and the search is a pure function of
    the spec. Capped at ``max_probes`` oracle passes.

    Only ALREADY-BUILT closures are considered, deliberately: the oracle's build
    is the expensive half (a full-default ``_run_once``), so asking it about
    combos the selector never reached would make the floor the dominant cost of
    selection. ``pool`` is collected during ONE selection rather than read out of
    ``registry._BUILD_CACHE``, which outlives it — a floor whose alternatives
    depended on process history would be exactly the nondeterminism ``_Budget``
    refuses.
    """
    pick = detail_of(chosen[0])
    if pick is None or not pick["bare"]:
        return None
    base = detail_of({})                     # already paid by the `{}` arm
    wob_ceiling = max(pick["wob"], base["wob"] if base else 0)
    seen, cands = set(), []
    for t in pool:
        k = tuple(sorted(t[0].items()))
        if not t[0] or k in seen or t[0] == chosen[0]:
            continue          # `{}` is the arm above; it has already declined
        seen.add(k)
        cands.append(t)
    cands.sort(key=lambda t: (family(t), tuple(t[3]), t[2], tuple(sorted(t[0]))))
    for probes, t in enumerate(cands):
        if at_limit("lethal_floor", probes, max_probes, "fallback picks checked"):
            break
        alt = detail_of(t[0])
        if alt is None or alt["wob"] > wob_ceiling:
            continue
        a, c = alt["bare"], pick["bare"]
        kinds = set(a) | set(c)
        if not (all(a.get(k, 0) <= c.get(k, 0) for k in kinds)
                and any(a.get(k, 0) < c.get(k, 0) for k in kinds)):
            continue
        if all(x <= y for x, y in zip(alt["lex"], pick["lex"], strict=True)):
            return t
    return None
