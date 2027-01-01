"""SR-126 — the legibility guard, judged on the SHIPPED sheet of the POST-rescue pick.

The production lex the selector optimizes is blind to diagnose-only kinds
(``wire_through_own_power_body``, …), so the fold can pick a combo whose sheet
is less legible than doing nothing. The guard is the last word on that: when the
pick's shipped sheet is strictly worse than ``{}``'s on the ``(lethal, hard)``
slice of the full diagnose lex (**policy A**, 2026-09-28), fall back to ``{}``.
A soft/cosmetic-only delta never fires it. Both sides are judged AS RESCUED —
the pick as the SR-102 rescue would ship it, and ``{}`` likewise, since that is
what the fallback ships (SR-2470, :func:`rescued_base_lex`).

**Which sheet** (decision revised 2026-10-02, option (a)). The first
implementation judged ``registry._diag_lex_final``, and both of that lens's
frame choices were wrong for this job:

* it serialized with ``paper="A4"`` alone — none of ``SERIALIZE_KW``
  (``pierce_clear``, ``hide_placeholder_pin_numbers``, ``center_on_page``,
  ``relocate_crossing_stubs``, …), no ``net_intent``, no
  ``destack_escape_rings`` — so it charged HARDs the shipped sheet does not
  carry (tps59124's ``{}``: 27 HARD in that lens, 0 shipped;
  dual_ic_star_ground's pick: 3 vs 0);
* it judged the PRE-rescue pick, while users receive the combo the SR-102 rescue
  composes on top (i2c_pullup_pair: ``label_outward_justify`` clears the one
  real HARD).

Under that lens the guard moved dual_ic_star_ground and i2c_pullup_pair to
sheets that look worse — to the eye and on the shipped frame. So this lens
serializes with :func:`golden.shipped_text` — the SAME function the
goldens record, not a copy of its kwargs, so the two cannot drift — and asks
about the combo the rescue would ship.

``_diag_lex_final`` itself is unchanged: other levers (SR-954, SR-1471) consult it,
and moving their lens is a different issue.
"""
from __future__ import annotations

from . import build_deadline, search_stops, ship_finish

#: The lex tiers the guard compares — ``(lethal, hard)``. A HARD-tier floor, not
#: a whole-lex re-ranker: the soft/cosmetic tiers are what the production lex
#: already weighs (SR-126 policy A).
GUARD_TIERS = 2

#: (spec_key, sorted combo items) -> shipped diagnose lex (or None), asked once
#: per distinct post-rescue combo; plus ``("rescued_base", spec_key, metered)``
#: -> :func:`rescued_base_lex`, so ``{}``'s ladder is walked once per fixture
#: however many selections run.
SHIPPED_LEX_CACHE: dict = {}

#: (spec_key, sorted combo items) -> the shipped sheet's text, kept so the ink
#: lens (SR-2481) can be asked later without serializing a build twice
#: (``serialize_shipped`` mutates its input).
SHIPPED_TEXT_CACHE: dict = {}

#: a :data:`SHIPPED_LEX_CACHE` key whose answer is ``None`` -> why it is.
UNMEASURED: dict = {}

#: (spec_key, sorted INPUT combo items) -> the ink-lens lex of that pick's
#: post-rescue shipped sheet, recorded by :func:`guard_fires` when it fires.
PICK_INK_LEX: dict = {}

#: (spec_key, sorted INPUT combo items) -> the PRODUCTION-scorer lex
#: (:func:`shipped_prod_lex`) of that pick's post-rescue shipped sheet, recorded
#: by :func:`guard_fires` when it fires (SR-2863).
PICK_PROD_LEX: dict = {}


def guard_regresses(pick_lex, base_lex) -> bool:
    """True iff ``pick_lex`` is strictly worse than ``base_lex`` on the
    ``(lethal, hard)`` slice, lexicographically — so a pick that clears a LETHAL
    is held even if it adds HARDs, and a soft/cosmetic-only regression is held.
    ``None`` on either side (unmeasurable) → False: an unmeasurable side never
    flips a pick."""
    if pick_lex is None or base_lex is None:
        return False
    return tuple(base_lex[:GUARD_TIERS]) < tuple(pick_lex[:GUARD_TIERS])


def _key(spec, combo):
    from .selection import _spec_key
    return (_spec_key(spec), tuple(sorted((combo or {}).items())))


def _unmeasured(combo, key, why: str) -> None:
    """The sheet ``combo`` ships has no lex, for the reason ``why``: each selection that
    asks is told (``stopped_early``), also when the memo answers. A caller reads ``None`` as
    "unmeasured", never as a clean or a worse sheet."""
    UNMEASURED[key] = why
    with search_stops.about(combo):
        search_stops.note("ship_guard", "shipped_sheet_not_measured", detail=why)


def _remembered(combo, key):
    """``SHIPPED_LEX_CACHE[key]``, with the reason said again when it is ``None``."""
    val = SHIPPED_LEX_CACHE[key]
    if val is None:
        _unmeasured(combo, key, UNMEASURED.get(key, "not measured when first asked"))
    return val


def shipped_diag_lex(spec, combo, res=None):
    """The full diagnose ``(lethal, hard, soft, cosmetic)`` lex of the sheet
    ``combo`` SHIPS: the full-default build (``cached_run_once`` — pierce
    refine and every final-frame actor ON) serialized by
    ``golden.shipped_text`` and diagnosed with the selector's ink ruler
    (``selection_lens_kwargs``; OFF today, as in ``_diag_lex_final``).

    ``res`` lets a caller hand in the build it already holds (the rescue's
    returned build) instead of re-fetching it; it is shipped and serialized in
    place, so it must be a private copy. ``None`` when the sheet can't be built
    or scored — the guard then keeps the incumbent rather than guessing, and the
    sheet is on record as not measured (:func:`_unmeasured`). A programming error
    (``RESCUE_BUG_EXCEPTIONS``) is raised: as ``None`` it would switch the guard off
    without a word. Both hold for the ink and production readers below too.

    SR-2580: ``res`` goes through ``golden.shipped_text`` — the SAME ship step
    ``golden.emit_shipped`` takes (SR-2124's member-body repair rebuild, SR-2209's
    struck-label flip) and the same ship-frame serializer rungs (SR-2077, SR-2167,
    SR-2314), keeping only the invented cluster title (SR-2003). Without them the
    lens charged what the shipped sheet does not carry: on tps546c23 the ink
    lens read (0,23,8,20) where the emitted sheet diagnoses (0,8,7,23), and
    SR-2481's ink clause compared that number; the op-amp fixtures' own-pin
    PWR_FLAGs (SR-2314) were HARDs no user receives."""
    import tempfile
    from pathlib import Path
    key = _key(spec, combo)
    if key[0] is not None and key in SHIPPED_LEX_CACHE:
        return _remembered(combo, key)
    from .registry_rescue import RESCUE_BUG_EXCEPTIONS
    try:
        from silkrein.parts.authoring.pcb.spec_parse import parse_spec

        from .scoring import selection_lens_kwargs
        from .verification.corpus_render import diagnose
        from .verification.emit_cache import cached_run_once
        from .verification.golden import shipped_text
        if res is None:
            res = cached_run_once(spec, combo)
        circuit = parse_spec(spec, strict=False)
        ink = bool(selection_lens_kwargs()["detect_ink_overlaps"])
        # SR-2580: the sheet ``emit_shipped`` writes (the ship step + every
        # ship-frame rung), the invented cluster title kept (SR-2003).
        from .glyph_clear_for_flip import candidate_frame  # #438: never re-ranks
        with candidate_frame():
            text = shipped_text(spec, res, combo, omit_invented_titles=False)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "shipped.kicad_sch"
            out.write_text(text)
            val = tuple(diagnose(out, circuit, ink_overlaps=ink)["lex"])
    except RESCUE_BUG_EXCEPTIONS:
        raise
    except Exception as exc:
        val, text = None, None
        _unmeasured(combo, key, f"diag lens: {type(exc).__name__}: {exc}")
    if key[0] is not None:
        SHIPPED_LEX_CACHE[key] = val
        SHIPPED_TEXT_CACHE[key] = text
    return val


def shipped_ink_lex(spec, combo, res=None):
    """:func:`shipped_diag_lex` of the same sheet under the INK lens
    (``ink_overlaps=True``: label/annotation ink over parts and wires) — the lens
    the eye, the blind judge and the legibility floor agree with (SR-2481).
    ``None`` when unmeasurable."""
    import tempfile
    from pathlib import Path
    key = ("ink", *_key(spec, combo))
    if key[1] is not None and key in SHIPPED_LEX_CACHE:
        return _remembered(combo, key)
    if shipped_diag_lex(spec, combo, res) is None:
        return None
    from .registry_rescue import RESCUE_BUG_EXCEPTIONS
    try:
        from silkrein.parts.authoring.pcb.spec_parse import parse_spec

        from .verification.corpus_render import diagnose
        text = SHIPPED_TEXT_CACHE.get(_key(spec, combo))
        if text is None:
            _unmeasured(combo, key, "ink lens: the sheet's text was not kept")
            return None
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "shipped.kicad_sch"
            out.write_text(text)
            val = tuple(diagnose(out, parse_spec(spec, strict=False),
                                 ink_overlaps=True)["lex"])
    except RESCUE_BUG_EXCEPTIONS:
        raise
    except Exception as exc:
        val = None
        _unmeasured(combo, key, f"ink lens: {type(exc).__name__}: {exc}")
    if key[1] is not None:
        SHIPPED_LEX_CACHE[key] = val
    return val


def shipped_prod_lex(spec, combo, res=None):
    """SR-2863 — the PRODUCTION scorer's lex (``score_schematic`` at its defaults,
    the ruler ``check_score_golden`` and every user-facing ``score_schematic``
    call read) of the same shipped sheet :func:`shipped_diag_lex` diagnoses.
    ``None`` when unmeasurable.

    The guard's own lens is NOT a superset of it. ``diagnose(ink_overlaps=False)``
    prices a power glyph on its own net's pin axis on the legacy path, where it is
    always the COSMETIC ``structural_pin_label``; the production default (ink ON,
    SR-1536) applies SR-1552's rule, so 3 mm² or more of glyph inside the body is the
    HARD ``power_symbol_inside_body``. When SR-2863 was measured, tps61088's rescued
    ``{}`` drew GND 3.82 mm² inside C7: (0, 1, 3, 9) here, (0, 0, 2, 10) in the guard's
    lens. That glyph was a PWR_FLAG and has since moved out (#915, #1145), so tps61088
    no longer shows the split. lm2662 does, by another kind: its rescued ``{}`` reads
    (0, 2, 0, 3) here and (0, 0, 0, 5) to the guard, the two HARDs being
    ``label_on_connector_strip`` (``test_ship_guard_prod_veto_2863``). No recorded fixture
    holds the ``power_symbol_inside_body`` form of the split in a real-lens test today."""
    import tempfile
    from pathlib import Path
    key = ("prod", *_key(spec, combo))
    if key[1] is not None and key in SHIPPED_LEX_CACHE:
        return _remembered(combo, key)
    if shipped_diag_lex(spec, combo, res) is None:
        return None
    from .registry_rescue import RESCUE_BUG_EXCEPTIONS
    try:
        from silkrein.parts.authoring.pcb.spec_parse import parse_spec

        from ..sch.boundary_score import score_schematic
        text = SHIPPED_TEXT_CACHE.get(_key(spec, combo))
        if text is None:
            _unmeasured(combo, key, "prod lens: the sheet's text was not kept")
            return None
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "shipped.kicad_sch"
            out.write_text(text)
            sc = score_schematic(out, spec=parse_spec(spec, strict=False))
            val = (len(sc.lethal), len(sc.hard), len(sc.soft), len(sc.cosmetic))
    except RESCUE_BUG_EXCEPTIONS:
        raise
    except Exception as exc:
        val = None
        _unmeasured(combo, key, f"prod lens: {type(exc).__name__}: {exc}")
    if key[1] is not None:
        SHIPPED_LEX_CACHE[key] = val
    return val


def no_time_to_compare(spec, *combos) -> bool:
    """Has a deadline no room left to build the sheets ``combos`` ship (#960)? Those already
    read cost nothing. False when no deadline is open."""
    if not build_deadline.timed():
        return False
    unread = {k for k in (_key(spec, c) for c in combos)
              if k[0] is None or k not in SHIPPED_LEX_CACHE}
    return build_deadline.no_room_to_ship(unread)


def shipped_lethal_holds(spec, cand_combo, chosen_combo) -> bool:
    """SR-2841 — the per-step twin of the whole-pick floors: does the sheet
    ``cand_combo`` SHIPS carry no more LETHALs than the one ``chosen_combo``
    ships, in :func:`shipped_diag_lex` (the selector's own ruler, on the sheet
    the goldens record)?

    ``_build_candidate`` scores a build with ``glyph_pierce_refine`` OFF. On
    lmr33630 ``{fb_divider}`` reads (0,4) -> (0,2) there and the lever accepts,
    while the default-on refine then re-faced two power glyphs on the posed
    column, and the crossing-trunk conversion that runs after it then left
    BOOT's trunk across a foreign wire: the shipped sheet read lethal 0 -> 1
    (``inter_net_wire_crossing``) in the selector's OWN ruler. The stage, not
    the ruler, is what the candidate frame cannot see. SR-2857 fixed that sheet
    at the refine's gate (it ships LETHAL-free); this stays as the backstop
    for the next stage the candidate frame skips.

    The SHIPPED sheet rather than ``_final_frame_lethal_kinds`` / the raw
    ``SERIALIZE_KW`` emit, measured: on lt8640 ``{bootstrap_cap}`` those read a
    ``power_glyph_on_label`` that SR-2209's ship-step label flip clears, and the
    sheet that ships is LETHAL-free and better than ``{}``'s in every lens.

    A veto, so an unmeasurable side HOLDS (returns True): a harness error must
    not turn into a pick change (the SR-770 floor's ``is not False`` posture). No time to
    measure (#960) is not that: the candidate is declined, as by any check past a deadline."""
    if no_time_to_compare(spec, cand_combo, chosen_combo):
        return False
    c = shipped_diag_lex(spec, cand_combo)
    h = shipped_diag_lex(spec, chosen_combo)
    return c is None or h is None or c[0] <= h[0]


def _worse_on_ink(spec, chosen, combo, res=None) -> bool:
    """SR-2481: would shipping ``combo`` (post-rescue) instead of the refused pick
    ``chosen`` regress ``(lethal, hard)`` under the ink lens? The guard's own
    lens is ink-off, and on tps546c25 it refused a pick shipping (0,5,10,12)
    with the ink lens on for a closure shipping (0,7,10,26) — a label pile-up
    the blind judge (both orders) and the legibility floor both rated worse.
    Unmeasurable on either side → False (the guard's verdict stands)."""
    pick_ink = PICK_INK_LEX.get(_key(spec, chosen[0]))
    return guard_regresses(shipped_ink_lex(spec, combo, res), pick_ink)


def _worse_in_production(spec, chosen, combo, res=None) -> bool:
    """SR-2863: would shipping ``combo`` (post-rescue) instead of the refused pick
    ``chosen`` regress ``(lethal, hard)`` in the PRODUCTION scorer
    (:func:`shipped_prod_lex`)? The guard's lens can read a sheet clean that
    ships a HARD the production scorer counts (lm2662's rescued ``{}`` today; it was
    tps61088's when this was written), so it
    may not buy its own verdict with a defect the production lex sees.
    Unmeasurable on either side → False (the guard's verdict stands)."""
    pick_prod = PICK_PROD_LEX.get(_key(spec, chosen[0]))
    return guard_regresses(shipped_prod_lex(spec, combo, res), pick_prod)


def _worse_than_pick(spec, chosen, combo) -> bool:
    """A fallback may not be worse than the refused pick in the ink lens
    (SR-2481) or the production lex (SR-2863), as the guard read both: unfinished.
    Before that keeps the refused pick, ``ship_finish.second_look`` asks again."""
    return (_worse_on_ink(spec, chosen, combo)
            or _worse_in_production(spec, chosen, combo))


def post_rescue(spec, combo, *, metered=False):
    """``(combo, res)`` the SR-102 rescue would ship for the pick ``combo`` —
    ``registry_rescue.rescue_levers`` run on the pick's full-default build.

    The rescue memo's bare entry is keyed on the SPEC alone and serves any
    later caller, so this asks it with the entry removed and restores it
    afterwards: the guard's question must neither read a stale answer (an
    earlier selection, an explicit-levers gate) nor plant one under that key
    for ``_auto_select_levers``, whose own rescue runs on a build carrying the
    caller's context (pins, hex labels). The answer goes on only through the
    input-combo-keyed SR-2026 hand-off, and only from :func:`guard_fires`.
    ``metered`` (a budgeted selection) skips the ladder — the budget did not
    grant its builds — and judges the pick as built. Any failure → the pick
    unchanged, as ``_auto_select_levers`` swallows a rescue failure — except
    signature drift / a missing import, which it re-raises (SR-1875) and so does
    this."""
    out, res, _records = _post_rescue(spec, combo, metered=metered)
    return out, res


def _post_rescue(spec, combo, *, metered=False, max_builds=None, stats=None):
    """:func:`post_rescue` plus the walk's decision records — a list when the
    answer is a COMPLETE unmetered rescue (hand-off-able, SR-2026), else
    ``None``.

    ``max_builds`` (unmetered callers only) caps the ladder in
    ``rescue_levers``' build units, and ``stats`` receives its
    ``rescue_builds_used`` / ``rescue_truncated`` report — how
    :func:`probe_rescue` tells a complete answer from a cut-off one. A capped
    walk hands nothing on (``records`` stays ``None``)."""
    from .registry_rescue import (
        _RESCUE_COMBO_CACHE,
        RESCUE_BUG_EXCEPTIONS,
        rescue_levers,
    )
    from .selection import _spec_key
    from .verification.emit_cache import cached_run_once
    res = cached_run_once(spec, combo)
    key = _spec_key(spec)
    held = key is not None and key in _RESCUE_COMBO_CACHE
    prev = _RESCUE_COMBO_CACHE.pop(key, None) if held else None
    capped = not metered and max_builds is not None
    records = None if metered or capped else []
    if metered:
        kw = {"max_builds": 0}
    elif capped:
        kw = {"max_builds": max_builds, "stats": stats if stats is not None else {}}
    else:
        kw = {}
    try:
        out, out_res = rescue_levers(
            spec, dict(combo), res, records=records, **kw)
    except RESCUE_BUG_EXCEPTIONS:
        raise
    except Exception:
        return dict(combo), res, None
    else:
        return out, out_res, records
    finally:
        if key is not None:
            _RESCUE_COMBO_CACHE.pop(key, None)
            if held:
                _RESCUE_COMBO_CACHE[key] = prev


def rescued_base_lex(spec, *, metered=False):
    """The shipped diagnose lex of ``{}`` AS RESCUED — the sheet the guard's
    fallback really ships, and so the one baseline both :func:`guard_fires` and
    :func:`guarded_fallback` compare against.

    SR-2470: ``guard_fires`` used to compare against ``{}`` as BUILT
    (``shipped_diag_lex(spec, {})``) while ``guarded_fallback`` (SR-2034) compared
    against ``{}`` as rescued. Where the rescue clears a HARD on ``{}``, the two
    disagree: on ce1f7588 tps61088's post-rescue pick read (0,1,3,13), bare
    ``{}`` read (0,1,3,13) — a tie, so the guard passed it — while ``{}``'s
    rescued ``{derake_body_ride, power_glyph_avoid_pierce}`` read (0,0,2,13), a
    HARD the pick regresses. Memoised per ``(spec, metered)``: a metered rescue
    skips the ladder, so its answer is a different question."""
    from .selection import _spec_key
    key = ("rescued_base", _spec_key(spec), bool(metered))
    if key[1] is not None and key in SHIPPED_LEX_CACHE:
        known = SHIPPED_LEX_CACHE[key]
        if known is None:                   # the reader says again why there is no baseline
            shipped_diag_lex(spec, SHIPPED_LEX_CACHE.get(("rescued_base_combo", *key[1:]), {}))
        return known
    base_combo, base_res = post_rescue(spec, {}, metered=metered)
    val = shipped_diag_lex(spec, base_combo, base_res)
    # #941: a ladder cut short in here is the metered question, not this one
    if key[1] is not None and (metered or not build_deadline.cut_short()):
        SHIPPED_LEX_CACHE[key] = val
        SHIPPED_LEX_CACHE[("rescued_base_combo", *key[1:])] = dict(base_combo)
    return val


def guard_fires(spec, combo, *, metered=False) -> bool:
    """The SR-126 verdict: does the POST-rescue pick's shipped sheet regress
    the sheet the fallback ships — ``{}``'s POST-rescue shipped sheet
    (:func:`rescued_base_lex`, SR-2470) — on ``(lethal, hard)``?

    SR-2026: when it does NOT fire, the pick ships, and ``_auto_select_levers``
    is about to ask the rescue the very question just answered. A complete,
    unmetered answer is therefore handed to the rescue memo under the
    input-combo-keyed slot (``registry_rescue.GUARD_HANDOFF_TAG``), which only
    a context-free, unmetered caller rescuing this exact combo reads — so the
    ladder runs once per selection instead of twice. A fired guard plants
    nothing: the selection ships ``{}``, a different question."""
    from .registry_rescue import _RESCUE_COMBO_CACHE, guard_handoff_key
    shipped_combo, res, records = _post_rescue(spec, combo, metered=metered)
    pick_lex = shipped_diag_lex(spec, shipped_combo, res)
    # SR-2470: the baseline is what the FALLBACK ships — ``{}`` as rescued, the
    # same sheet ``guarded_fallback`` measures — not ``{}`` as built. A pick
    # clean on (lethal, HARD) cannot regress anything, so it never pays for
    # ``{}``'s ladder walk.
    fired = (pick_lex is not None
             and guard_regresses(pick_lex, (0,) * GUARD_TIERS)
             and guard_regresses(pick_lex, rescued_base_lex(spec, metered=metered)))
    if fired:
        ship_finish.REFUSED[_key(spec, combo)] = (dict(shipped_combo), bool(metered))
        PICK_INK_LEX[_key(spec, combo)] = shipped_ink_lex(spec, shipped_combo, res)
        PICK_PROD_LEX[_key(spec, combo)] = shipped_prod_lex(spec, shipped_combo, res)
    slot = guard_handoff_key(spec, combo)
    # #941: a ladder a build deadline cut inside the guard is not a complete answer
    if (not fired and records is not None and slot is not None
            and not build_deadline.cut_short()):
        build_deadline.keep(_RESCUE_COMBO_CACHE, slot, (dict(shipped_combo), list(records)))
    return fired


#: Built closures :func:`guarded_fallback` may judge after the guard fires. Each
#: probe pays a SR-102 rescue ladder plus a shipped diagnose pass.
MAX_FALLBACK_PROBES = 4

#: Steps of the first fold :func:`guarded_fallback` may walk back to once every
#: built end closure has failed. Each one costs what a fallback probe costs.
MAX_STEP_PROBES = 2


def fallback_probe_builds(spec) -> int:
    """The build allowance of ONE fallback probe's rescue ladder, in
    ``rescue_levers``' units (``selection.candidate_cost_units``): every plain
    rung of the ladder, plus ONE orient-priced build.

    Why a cap. Each probe used to walk the ladder unmetered. On a closure that
    carries ``connection_aware_orient`` every rung's rebuild runs the orient
    gate (the O(N²) emit-and-score, its per-cap drop loop included), so the
    walk costs one orient build per rung. Since SR-2940, tps546c25's fallback
    probes ``{connection_aware_orient, pullup_column}`` second: three rungs,
    about 2 h on the weekly heavy box (5244 s alone, 7727 s under load), and the
    guard then refuses the result anyway, so the selection is unchanged. A
    probe whose ladder needs more than this allowance is UNMEASURED and skipped
    (:func:`guarded_fallback`), never judged on a cut-off rescue.

    Sized so a plain closure's ladder always fits (12 plain rungs at 1 unit,
    plus the orient rung itself at most once): on tps546c25 the probes that
    fit measured 55 and 56 units against an allowance of 64; each orient-
    carrying probe would have needed 156."""
    from .registry_rescue import _LEGIBILITY_RESCUE_LADDER
    from .selection import candidate_cost_units
    n_parts = len(spec.get("parts", []) or []) if isinstance(spec, dict) else 0
    return (candidate_cost_units(n_parts, {"connection_aware_orient": True})
            + len(_LEGIBILITY_RESCUE_LADDER))


def probe_rescue(spec, combo, *, metered=False):
    """``(combo, res)`` a fallback probe's closure would ship as rescued, or
    ``None`` when its ladder does not fit :func:`fallback_probe_builds` (the
    answer is then unknown, not "no rescue"). A metered selection keeps
    :func:`post_rescue`'s skip-the-ladder answer."""
    if metered:
        return post_rescue(spec, combo, metered=True)
    stats: dict = {}
    out, res, _records = _post_rescue(
        spec, combo, max_builds=fallback_probe_builds(spec), stats=stats)
    if stats.get("rescue_truncated"):
        return None
    return out, res


def _fallback_walk(cands, steps, chosen):
    """The closures the fallback probes, in order: the end closures up to the probe
    limit, then the fold's own accepted ``steps`` from its end (#428)."""
    tried = {tuple(sorted(t[0].items())) for t in cands[:MAX_FALLBACK_PROBES]}
    back = []
    for t in reversed(list(steps)):
        k = tuple(sorted(t[0].items()))
        if t[0] and k not in tried and t[0] != chosen[0]:
            tried.add(k)
            back.append(t)
    for i, t in enumerate(cands):
        if search_stops.at_limit("ship_guard", i, MAX_FALLBACK_PROBES, "fallback picks checked"):
            break
        yield t
    yield from back[:MAX_STEP_PROBES]


def guarded_fallback(spec, chosen, pool, base, *, family, metered=False,
                     steps=()):
    """The build to select once :func:`guard_fires` has refused ``chosen``.

    SR-2034. The guard used to hand the selection to ``{}`` alone, while the
    SR-1692 LETHAL floor just above it falls back over every closure the selection
    built. The two floors agreed only while the LETHAL floor fired first. On
    tps61088 the sweep folds to ``{connection_aware_orient, pin_anchor,
    port_labels}``. On main that pick ships a ``power_glyph_on_label``, so the
    LETHAL floor moves it to the built ``{align_decaps, decap_anchor}``, which
    the guard passes. Once SR-2034's glyph gate clears that LETHAL, the guard is
    the one that refuses the pick, and it lands on ``{}``. The rescue then
    composes ``{derake_body_ride, power_glyph_avoid_pierce}`` onto ``{}``, and
    that sheet ships a ``power_symbol_inside_body`` HARD that neither
    alternative carries. The guard never saw that, because it measured ``{}``
    as built, not as rescued (since SR-2470 it measures the rescued ``{}`` too).

    So the guard probes the built closures in the selector's own preference
    order (candidate-frame family, then serial lex, then honest area, then the
    sorted flags; ``lethal_floor.cleaner_built_alternative``'s key), at most
    :data:`MAX_FALLBACK_PROBES` of them. It takes the first one that the guard
    passes and whose post-rescue shipped sheet is no worse on ``(lethal,
    hard)`` than ``{}``'s post-rescue shipped sheet, i.e. than what the
    fallback really ships. With no such closure the answer is ``base`` (the
    ``{}`` build), as before. An unmeasurable side never selects an
    alternative.

    SR-2481: and the replacement must not be worse than the refused pick under
    the INK lens (:func:`_worse_on_ink`). The guard trades a defect its ink-off
    lens sees; it may not buy that with more of what the eye sees. A closure
    that is worse on ink is skipped, and when ``{}`` as rescued is too, the
    pick ships.

    SR-2863: the same veto in the PRODUCTION lex (:func:`_worse_in_production`).
    The guard's ink-off lens prices an own-axis glyph inside a body as COSMETIC
    where the production scorer charges a HARD, so when SR-2863 was measured its baseline
    read tps61088's rescued ``{}`` (0, 0) while it shipped ``power_symbol_inside_body``
    (it no longer does, #1145); on SR-2794's
    first head the guard then traded a pick at production (0, 0, 3, 6) for that
    sheet at (0, 1, 3, 9).

    #1125: both vetoes read unfinished sheets, before the lane search and with
    the #438 pass off. So when they leave nothing but the refused pick, the vetoed
    closures and then ``{}`` are compared with it once more as they would ship
    (:func:`ship_finish.second_look`), and one that finishes cleaner is taken.

    And each probe's rescue ladder is capped at :func:`fallback_probe_builds`;
    a probe that outgrows it is skipped as unmeasured (:func:`probe_rescue`).

    ``steps``: the closures the selection's first fold accepted, in order. When
    no built end closure passes, the fold's own steps are probed walking back
    from its end, at most :data:`MAX_STEP_PROBES` of them, under the same
    tests, before the answer is ``base``. The pool above holds END closures
    only, ordered by candidate-frame family, so a step the fold passed through
    is never in it. On tps546c25 the fold goes ``{port_labels}`` then
    ``{port_labels, pullup_column}``; the family rescue moves to
    ``{decap_anchor}``, the guard refuses that, all four probes fail, and the
    selection used to land on ``{}``, whose rescued sheet reads (0, 0, 8, 38)
    while ``{port_labels}`` ships (0, 0, 7, 30) and passes the guard."""
    base_lex = rescued_base_lex(spec, metered=metered)
    if base_lex is None:
        return base
    seen, cands, vetoed = set(), [], []
    for t in pool:
        k = tuple(sorted(t[0].items()))
        if not t[0] or k in seen or t[0] == chosen[0]:
            continue
        seen.add(k)
        cands.append(t)
    cands.sort(key=lambda t: (family(t), tuple(t[3]), t[2], tuple(sorted(t[0]))))
    for t in _fallback_walk(cands, steps, chosen):
        probed = probe_rescue(spec, t[0], metered=metered)
        if probed is None:
            search_stops.note("ship_guard", "probe_over_its_build_allowance",
                              limit=fallback_probe_builds(spec), unit="candidate builds",
                              detail="+".join(sorted(t[0])))
            # Its ladder outgrew the probe allowance: unmeasured, so it can
            # never be selected (see fallback_probe_builds).
            continue
        alt_combo, alt_res = probed
        alt_lex = shipped_diag_lex(spec, alt_combo, alt_res)
        if alt_lex is None or guard_regresses(alt_lex, base_lex):
            continue
        if _worse_than_pick(spec, chosen, alt_combo):
            vetoed.append((t[0], alt_combo))
            continue
        if not guard_fires(spec, t[0], metered=metered):
            return t
    from .selection import _spec_key
    base_combo = SHIPPED_LEX_CACHE.get(("rescued_base_combo", _spec_key(spec), bool(metered)))
    if base_combo is not None and _worse_than_pick(spec, chosen, base_combo):
        combo = ship_finish.second_look(
            spec, chosen[0], [*vetoed, (base[0], base_combo)],
            lambda c: bool(c) and guard_fires(spec, c, metered=metered))
        return next(t for t in (chosen, base, *cands, *steps) if t[0] == combo)
    return base
