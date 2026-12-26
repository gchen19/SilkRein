"""The build memo and budget, and the final-frame judges every lever and the rescue read: shorts,
lethal kinds, the diagnose lex, the netlist-preservation check.

Split out of :mod:`registry` (SR-1820); re-exported there.
"""
from __future__ import annotations

from typing import Optional

from silkrein.core import build_status
from silkrein.parts.authoring.pcb.spec_parse import parse_spec

from . import build_deadline, lethal_floor, work_bound
from .scoring import _orient_override_metrics, selection_lens_kwargs
from .selection import _build_candidate, _spec_key, candidate_cost_units

# --------------------------------------------------------------------------
# The generic selector
# --------------------------------------------------------------------------

# (spec_key, sorted combo items) -> build tuple. Pure-function memo (see module
# docstring); shared READ-ONLY RunResults.
_BUILD_CACHE: dict = {}
# the same key -> units of work that build spent (SR-3114, ``work_bound.Sweep``)
_BUILD_COST: dict = {}
# spec_key -> combo memo (the selector's whole-corpus cost saver; see the
# selection.py module docstring).
_REGISTRY_COMBO_CACHE: dict = {}


def _cached_build(spec, circuit, combo, spec_key):
    k = (spec_key, tuple(sorted(combo.items())))
    if spec_key is not None and k in _BUILD_CACHE:
        return _BUILD_CACHE[k]
    with work_bound.tally() as spent, build_deadline.building(k):
        t = _build_candidate(spec, circuit, combo)
    if spec_key is not None:
        _BUILD_CACHE[k] = t
        _BUILD_COST[k] = spent[0]
    return t


def _bounded_build(spec, circuit, combo, spec_key):
    """:func:`_cached_build` under the running selection's work bound (SR-3114): ``None``
    once it is spent. A build served from the memo is charged what it cost to build, so
    where a selection stops does not depend on what the process built before.

    #498: ``None`` too once an open :mod:`.build_deadline` has passed."""
    if build_deadline.stop("lever_candidates"):
        return None
    sweep = work_bound.sweep()
    if sweep is None:
        return _cached_build(spec, circuit, combo, spec_key)
    if not sweep.admit():
        return None
    build_status.count("lever_candidates", sweep.candidates, *work_bound.LIMITS["lever_candidates"])
    k = (spec_key, tuple(sorted(combo.items())))
    known = _BUILD_COST.get(k) if spec_key is not None and k in _BUILD_CACHE else None
    with work_bound.tally() as spent:
        try:
            t = _cached_build(spec, circuit, combo, spec_key)
        except Exception:
            sweep.charge(spent[0])
            sweep.failed += 1
            raise
    sweep.charge(spent[0] if known is None else known, t[1] if t is not None else None)
    build_status.count("lever_work", sweep.work, *work_bound.LIMITS["lever_work"])
    return t


class _Budget:
    """SR-708 slice 3: a DETERMINISTIC candidate allowance for one selection run.

    Counts candidate EVALUATIONS, not cache misses. ``_BUILD_CACHE`` is a
    module-global keyed on ``(spec_key, combo)`` and outlives any one selection,
    so metering cache misses would let a warm process explore further than a cold
    one on the same spec — process history leaking into the chosen combo, which is
    the very nondeterminism this design exists to avoid. Charging every evaluation
    makes the truncation point a function of the spec alone. The cost model then
    over-estimates on a warm cache, which spends FEWER candidates: the safe
    direction for a bound.

    ``limit=None`` is unlimited and is what every unbudgeted caller gets, so the
    default path is untouched (it does not even allocate one).

    SR-816: the allowance is denominated in PLAIN-pass units and each build is
    charged ``candidate_cost_units(n_parts, combo)`` — 1 for a grid candidate,
    ~2.23·N for an orient-carrying one (its gate is an O(N²) emit-and-score;
    charging it 1 unit let a k=8 budget overrun 15× wall-clock). A candidate
    whose cost exceeds the REMAINING allowance is refused and the walk goes on:
    cheaper later levers still fit, so the budget buys the affordable search
    instead of stopping at the orient boundary. Any refusal latches
    ``truncated`` (the search must never read as complete); ``exhausted``
    additionally latches — and hard-stops the fold — only when not even a
    1-unit build fits."""

    __slots__ = ("exhausted", "limit", "n_parts", "skipped", "spent", "tried",
                 "truncated")

    def __init__(self, limit: int | None = None, n_parts: int | None = None):
        self.limit = limit
        self.n_parts = n_parts
        self.tried = 0
        self.spent = 0
        self.skipped = 0
        self.exhausted = False
        self.truncated = False

    def take(self, cost: int = 1) -> bool:
        """Charge one candidate at ``cost`` units. False when it does not fit
        the remaining allowance (latching ``truncated``, and ``exhausted`` when
        nothing at all fits any more, so the report can distinguish a COMPLETE
        search from a truncated one — a partial search that reads as complete is
        exactly the failure slice 1 fixed for the size gate, one level up)."""
        if self.limit is not None and self.spent + cost > self.limit:
            self.truncated = True
            self.skipped += 1
            if self.limit - self.spent < 1:
                self.exhausted = True
            return False
        self.tried += 1
        self.spent += cost
        return True

    def settle(self, cost: int, combo: dict, served: bool = False) -> None:
        """The build ``take`` admitted is done. A count allowance has nothing to
        learn from it; a seconds budget (``lever_budget.SearchBudget``, SR-3277)
        times it here."""


def _budgeted_build(spec, circuit, combo, spec_key, budget):
    """``_cached_build`` metered by ``budget``. ``None`` once the allowance is
    spent (or ``combo``'s priced cost exceeds what remains — SR-816) —
    indistinguishable, to every call site, from a candidate that failed
    to build, which is a case they all already handle by skipping.

    SR-3277: ``budget`` is told when the build it admitted is done, and whether
    the build memo served it, so a seconds budget can time the pass."""
    if budget is None:
        return _bounded_build(spec, circuit, combo, spec_key)
    cost = candidate_cost_units(budget.n_parts, combo)
    if not budget.take(cost):
        return None
    served = (spec_key is not None
              and (spec_key, tuple(sorted(combo.items()))) in _BUILD_CACHE)
    try:
        return _bounded_build(spec, circuit, combo, spec_key)
    finally:
        budget.settle(cost, combo, served)


def _family(ctx, build) -> tuple[int, int, int]:
    """The absolute-floor vector: (lethal, HARD, faithful visual-short family).
    The family = overlay + diff-net crossing + the exemption-free wire-on
    quartet — every class that READS as an electrical short or a body cut
    (user directive 2026-06-10: these must reach zero; soft pin-text grazes are
    NOT in it, so the floor can never Goodhart the soft tier — E2×E5).

    SR-997 note: this scalar deliberately stays CANDIDATE-frame and flat. A
    lexicographic shorts-first split here was measured to REGRESS lm2662 —
    the candidate frame's short counts diverge from the ship frame's, so a
    candidate-frame preference for "fewer shorts" picked a closure whose
    SHIPPED sheet carries 2 overlay shorts the incumbent didn't. The
    shorts-must-win rule lives in the floor rescue's SHIP-frame acceptance
    clause instead (see the rescue), where it is judged on the frame the user
    receives."""
    wf = _orient_override_metrics(build[1], ctx.circuit)
    return (build[3][0], build[3][1], build[5] + build[6] + sum(wf[1:]))


# (spec_key, sorted combo items) -> final-frame short counts (or None).
# Process-lifetime like _BUILD_CACHE; cached_run_once already memoizes the
# build, this additionally memoizes the serialize+score pass.
_FINAL_SHORTS_CACHE: dict = {}


def _final_frame_shorts(spec, combo) -> tuple[int, int, int, int] | None:
    """The SHORT-family counts ``(net_merge, overlay, crossing,
    wire_over_pin_stub)`` of the FINAL shipped emit under ``combo`` — the frame
    lens for SR-734's sole-overlay decline and SR-997's whole-pick short floor.

    Mirrors ``invariants.shipped_lex`` frame for frame: the full-default
    ``cached_run_once`` build (pierce refine / terminal fuse / dangling-label
    gates ON — the actors ``_build_candidate`` deliberately disables) serialized
    under the exact ship kwargs (``golden.SERIALIZE_KW``), scored with
    ``detect_net_merge=True`` + ``detect_overlay_short=True``; overlay/crossing
    counted by the ONE shared ``visual_short_counts`` measure. Serializes a
    DEEP COPY: the ship frame's ``relocate_crossing_stubs`` mutates geometry in
    place and ``cached_run_once`` returns the SHARED cache entry (emit_cache
    contract).

    Returns ``None`` when the emit can't be built/scored — the caller then keeps
    the incumbent rather than guessing (same posture as ``_diag_lex_final``)."""
    key = (_spec_key(spec), tuple(sorted((combo or {}).items())))
    if key[0] is not None and key in _FINAL_SHORTS_CACHE:
        return _FINAL_SHORTS_CACHE[key]
    import copy
    import tempfile
    from pathlib import Path
    try:
        from ..sch.boundary_score import (
            ViolationKind,
            score_schematic,
            visual_short_counts,
        )
        from .serialize import serialize_to_file
        from .verification.emit_cache import cached_run_once
        from .verification.golden import SERIALIZE_KW
        res = cached_run_once(spec, combo)
        circuit = parse_spec(spec, strict=False)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "final.kicad_sch"
            serialize_to_file(copy.deepcopy(res.geometry), copy.deepcopy(res.parts),
                              res.catalog, out, **SERIALIZE_KW,
                              driven_power_nets=getattr(res, "driven_power_nets",
                                                        frozenset()))
            sc = score_schematic(out, spec=circuit, detect_net_merge=True,
                                 **selection_lens_kwargs(overlay_short=True))  # SR-1548
        overlay, crossing = visual_short_counts(sc)
        merges = sum(1 for v in sc.all() if v.kind is ViolationKind.NET_MERGE)
        wops = sum(1 for v in sc.all()
                   if v.kind is ViolationKind.WIRE_OVER_PIN_STUB)
        val: tuple[int, int, int, int] | None = (merges, overlay, crossing, wops)
    except Exception:
        val = None
    if key[0] is not None:
        _FINAL_SHORTS_CACHE[key] = val
    return val


def _final_frame_overlay(spec, combo) -> int | None:
    """SR-734's sole-overlay lens — the overlay slot of ``_final_frame_shorts``
    (one shared score pass + cache with the SR-997 floor)."""
    shorts = _final_frame_shorts(spec, combo)
    return None if shorts is None else shorts[1]


def _ship_shorts_cleaner(spec, alt_combo, chosen_combo) -> bool:
    """SR-997's floor-rescue tie-break: is ``alt_combo``'s FINAL emit strictly
    cleaner on the short family than ``chosen_combo``'s — per-kind ``<=`` on
    ``(net_merge, overlay, crossing, wire_over_pin_stub)`` with at least one
    strict ``<``? Judged on the ship frame (the candidate frame's short counts
    measurably diverge — see the rescue's inline note). Unmeasurable either
    side → False (keep the incumbent; blind-oracle posture)."""
    a = _final_frame_shorts(spec, alt_combo)
    c = _final_frame_shorts(spec, chosen_combo)
    return (a is not None and c is not None
            and all(x <= y for x, y in zip(a, c, strict=True)) and a != c
            and not _splits_more(spec, alt_combo, chosen_combo))       # SR-3446


def _pick_raises_shorts(spec, combo) -> bool:
    """SR-997's whole-pick floor predicate: does ``combo``'s FINAL emit RAISE any
    short-family count — ``(net_merge, overlay, crossing, wire_over_pin_stub)``
    — over the default ``{}`` build's final emit?

    Per-kind comparison, deliberately: trading one short kind for another is
    still manufacturing a NEW short. Ties (including "both carry the same
    pre-existing shorts") return False; an unmeasurable side returns False
    (blind-oracle posture — a harness error must not flip picks corpus-wide,
    same as the SR-770 netlist floor's ``is not False``).

    SR-3446: or does it split more spec nets than ``{}``'s
    (:func:`_final_frame_splits`) — an open is the other half of the netlist."""
    cs = _final_frame_shorts(spec, combo)
    bs = _final_frame_shorts(spec, {})
    return ((cs is not None and bs is not None
             and any(c > b for c, b in zip(cs, bs, strict=True)))
            or _splits_more(spec, combo, {}))                           # SR-3446


# (spec_key, sorted combo items) -> spec nets the final build splits (or None).
_FINAL_SPLITS_CACHE: dict = {}


def _final_frame_splits(spec, combo) -> int | None:
    """SR-3446: how many spec nets the FINAL build under ``combo`` draws as two or
    more disconnected pieces — an OPEN, the other half of the netlist that
    ``_final_frame_shorts``' ``net_merge`` does not see. SR-3391 shipped one
    (NE555 DIS, R1.2 alone on its label).

    The build is ``cached_run_once(spec, combo)``, the one
    ``_final_frame_shorts`` scores, so every caller here has already paid for it;
    this adds the in-process union-find (``verification.netlist``, ~10 ms) and
    ``netlist_partition.compare_partition``'s ``split`` rule, the same rule
    ``build_project``'s kicad-cli report applies. ``None`` when unmeasurable."""
    key = (_spec_key(spec), tuple(sorted((combo or {}).items())))
    if key[0] is not None and key in _FINAL_SPLITS_CACHE:
        return _FINAL_SPLITS_CACHE[key]
    try:
        from silkrein.core.authoring.netlist_partition import compare_partition

        from .verification import netlist as _NL
        from .verification.emit_cache import cached_run_once
        emitted = _NL.emitted_netlist_inprocess(cached_run_once(spec, combo), spec)
        val: int | None = len(compare_partition(
            [(n["name"], n["nodes"]) for n in spec.get("nets", [])], emitted)["split"])
    except Exception:
        val = None
    if key[0] is not None:
        _FINAL_SPLITS_CACHE[key] = val
    return val


def _splits_more(spec, alt_combo, chosen_combo) -> bool:
    """``alt_combo``'s final build splits MORE spec nets than ``chosen_combo``'s
    (SR-3446). A veto, like a merge: a sheet that opens a net is never preferred
    to one that does not, whatever it buys. Unmeasurable either side → False,
    so a harness error cannot flip a pick (SR-770's posture)."""
    a = _final_frame_splits(spec, alt_combo)
    c = _final_frame_splits(spec, chosen_combo)
    return a is not None and c is not None and a > c


# (spec_key, sorted combo items) -> final-frame LETHAL kind counts (or None).
# Sibling of _FINAL_SHORTS_CACHE, memoised for the same reason: the BUILD is
# memoised by cached_run_once, the serialize+score pass on top of it is not,
# and the floor re-asks for the same two combos.
_FINAL_LETHAL_CACHE: dict = {}


def build_ctx_key(ctx) -> tuple:
    """A hashable, order-free key for a build CONTEXT dict (SR-1875) — the
    caller's ``hex_label_nets`` / ``wire_net_names`` (see
    ``selection._auto_select_levers``). ``()`` for an empty context."""
    return tuple(sorted(
        (k, tuple(sorted(v)) if isinstance(v, (set, frozenset)) else v)
        for k, v in (ctx or {}).items()))


def _final_frame_lethal_kinds(spec, combo, ctx=None) -> dict | None:
    """Per-kind LETHAL counts of the FINAL SHIPPED emit under ``combo``.

    SR-1596. Every lens the selector already owns is structurally blind to a whole
    class of ship-frame LETHAL, for two independent reasons that compound:

    * FRAME — ``_family`` reads the CANDIDATE frame, and ``_build_candidate``
      deliberately runs with ``glyph_pierce_refine`` / ``terminal_fuse_gate`` /
      ``dangling_label_gate`` / ``pin_tip_declash_gate`` OFF. Those actors MOVE
      power glyphs, so a glyph that ends up printed on a net label exists only
      after they run.
    * RULER — ``scoring._serialized_lex`` (the selector's own score frame) pins
      ``detect_ink_overlaps=False`` and ``detect_overlay_short=False``, and
      ``_final_frame_shorts`` pins the ink ruler off too, to keep selection
      byte-identical with the in-memory refine passes (SR-1548 is the lane that
      would flip it). SR-1547's ``power_glyph_on_label`` needs BOTH flags — ink to
      be priced at all, overlay-short to be LETHAL rather than HARD.

    Measured on ``tps61088`` (issue SR-1596): its candidate frame reports lethal 0
    for a pick whose SHIPPED sheet scores ``(1, 0, 3, 21)`` — a GND glyph drawn
    over 67 % of the ``COMP`` label's text — while a candidate that ships
    ``(0, 0, 2, 15)`` exists. ``any(fam)`` was False, so even the absolute-floor
    rescue never looked.

    So this lens asks the question the corpus lethal/HARD floor asks, on the
    frame the user receives: it mirrors ``invariants.shipped_lex`` EXACTLY —
    full-default ``cached_run_once`` build, ship kwargs (``golden.SERIALIZE_KW``)
    plus the faithful ``driven_power_nets``, scored with BARE ``score_schematic``
    defaults. That the bare defaults differ from ``_final_frame_shorts``'s pinned
    ones is the whole point: this is not a selection ruler, it is the floor's
    oracle.

    ``wire_on_body`` is injected from ``detect_wire_hygiene`` on the SAME file,
    exactly as ``_final_frame_legibility`` does and for the same reason: the
    boundary scorer NEVER emits that kind (its 0.3 mm-inset interior test misses
    an edge-ride), yet the scorecard's ``test_wire_body_ratchet`` treats it as
    LETHAL-class. An oracle that could not see it would happily trade a
    ``power_glyph_on_label`` for a body-edge ride — measured on
    ``regulator_with_fb_and_indicator``, where the default ``{}`` emit rides one.

    Serializes a DEEP COPY — the ship frame's ``relocate_crossing_stubs`` mutates
    geometry in place and ``cached_run_once`` hands back a shared entry. Returns
    ``None`` when the emit cannot be built or scored, so the caller keeps the
    incumbent rather than guessing (blind-oracle posture).

    SR-1875: ``ctx`` (a build-context dict — ``hex_label_nets`` /
    ``wire_net_names``) builds the sheet THAT caller ships instead of the
    context-free ``cached_run_once`` one, and keys the memo on it. Empty/``None``
    is the historical lens, byte for byte."""
    key = (_spec_key(spec), tuple(sorted((combo or {}).items())))
    if ctx:
        key = (*key, build_ctx_key(ctx))
    if key[0] is not None and key in _FINAL_LETHAL_CACHE:
        return _FINAL_LETHAL_CACHE[key]
    import copy
    import tempfile
    from pathlib import Path
    val: dict | None
    try:
        from ..sch.boundary_score import Tier, score_schematic
        from .layer1_geometry.wire_hygiene import detect_wire_hygiene
        from .serialize import serialize_to_file
        from .verification.emit_cache import cached_run_once
        from .verification.golden import SERIALIZE_KW
        res = cached_run_once(spec, combo, ctx)            # SR-2291: ctx memoised too
        circuit = parse_spec(spec, strict=False)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "final.kicad_sch"
            serialize_to_file(copy.deepcopy(res.geometry), copy.deepcopy(res.parts),
                              res.catalog, out, **SERIALIZE_KW,
                              driven_power_nets=getattr(res, "driven_power_nets",
                                                        frozenset()))
            sc = score_schematic(out, spec=circuit)
            try:
                won = getattr(detect_wire_hygiene(out), "wire_on_body", 0)
            except Exception:
                won = 0
        counts: dict = {}
        for v in sc.all():
            if v.tier is Tier.LETHAL:
                k = getattr(v.kind, "value", v.kind)
                counts[k] = counts.get(k, 0) + 1
        if won:
            counts["wire_on_body"] = won
        val = counts
        if key[0] is not None and not ctx:   # SR-1692 — same pass, three dimensions
            lethal_floor.record_detail(key, counts, won, sc.lex_tuple())
    except Exception:
        val = None
    if key[0] is not None:
        _FINAL_LETHAL_CACHE[key] = val
    return val


def _final_frame_detail(spec, combo) -> dict | None:
    """``_final_frame_lethal_kinds``'s pass, split into the three dimensions
    ``lethal_floor`` judges on (SR-1692). ``None`` when unmeasurable — including
    when the kinds lens is STUBBED, so a lens the caller replaced can never
    authorise a swap on dimensions it never measured (blind-oracle posture)."""
    _final_frame_lethal_kinds(spec, combo)
    key = (_spec_key(spec), tuple(sorted((combo or {}).items())))
    return lethal_floor.DETAIL_CACHE.get(key) if key[0] is not None else None


def _lethal_kinds_cleaner(spec, alt_combo, chosen_combo, ctx=None) -> bool:
    """SR-1596's floor predicate: is ``alt_combo``'s FINAL emit STRICTLY CLEANER
    than ``chosen_combo``'s on the ship-frame LETHAL kinds? The lens stays HERE
    so a caller stubbing it reaches every consumer; the comparison itself is
    ``lethal_floor.kinds_cleaner`` (moved there by SR-1692 to pay the SR-1663 size
    ratchet), which carries the why. ``ctx`` (SR-1875) reaches the lens only when
    set, so a stubbed two-argument lens still serves the default."""
    kw = {"ctx": ctx} if ctx else {}
    return lethal_floor.kinds_cleaner(
        _final_frame_lethal_kinds(spec, alt_combo, **kw),
        _final_frame_lethal_kinds(spec, chosen_combo, **kw))


def _default_is_lethal_cleaner(spec, combo) -> bool:
    """``_lethal_kinds_cleaner`` with the default ``{}`` build as the
    alternative — the selector's own whole-pick floor."""
    return _lethal_kinds_cleaner(spec, {}, combo)


def _cleaner_built_alternative(ctx, spec, chosen, pool):
    """SR-1692's widened fallback — see ``lethal_floor`` for the whole argument."""
    return lethal_floor.cleaner_built_alternative(
        chosen, pool, detail_of=lambda combo: _final_frame_detail(spec, combo),
        family=lambda t: _family(ctx, t))


# (spec_key, sorted combo items) -> final-frame diagnose lex (or None). Sibling of
# _FINAL_SHORTS_CACHE and memoised for the same reason: `cached_run_once` memoises
# the BUILD, but the serialize + `diagnose` pass on top of it is the expensive half
# (diagnose runs every eyeball-truth detector), and both consumers re-ask for the
# SAME combo repeatedly — the SR-954 soft lens re-measures the incumbent on every
# declined candidate, and SR-1471's lane_arbiter clause re-measures it once per seed
# re-fold. `_run_once` is a pure function of (spec, combo) (Phase 0a), which is what
# makes this sound.
_DIAG_LEX_FINAL_CACHE: dict = {}


def _diag_lex_final(spec, combo):
    """The FULL diagnose ``(lethal, hard, soft, cosmetic)`` lex of the FINAL
    shipped emit under ``combo`` — the SECONDARY lens for the SR-126/SR-200 lens gap.

    Two deliberate choices, both frame/lens lessons (kickoff §1.5):

    * FINAL frame: the production serial lex (``_serialized_lex``) scores the
      sweep's ``glyph_pierce_refine=False`` candidate frames, which carry
      TRANSIENT defects the default-on refine clears downstream (tlv70033's
      ``{}`` candidate frame reads serial lethal=1; its final emit is
      lethal-free). So this scores the artifact the user actually receives:
      ``cached_run_once(spec, combo)`` — ``_run_once`` with pierce refine ON,
      the same emission ``run_on_spec`` ships — serialized and diagnosed.
    * FULL lens: ``corpus_render.diagnose`` runs every eyeball-truth detector
      (glyph pierce, overlay shorts, annotation stacks, …) — a SUPERSET of the
      production lex, so comparing its whole lex tuple already ranks the
      never-declinable lethal/HARD tiers above any legibility win; no separate
      production-tier clause can disagree with it on the final frame.

    Returns ``None`` when the emit can't be built/scored — the caller SKIPS the
    guard (keeps the incumbent) rather than guessing."""
    import tempfile
    from pathlib import Path
    key = (_spec_key(spec), tuple(sorted((combo or {}).items())))
    if key[0] is not None and key in _DIAG_LEX_FINAL_CACHE:
        return _DIAG_LEX_FINAL_CACHE[key]
    try:
        from .serialize import serialize_to_file
        from .verification.corpus_render import diagnose
        from .verification.emit_cache import cached_run_once
        res = cached_run_once(spec, combo)
        circuit = parse_spec(spec, strict=False)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "cand.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out,
                              paper="A4",
                              driven_power_nets=getattr(res, "driven_power_nets",
                                                        None))
            diag = diagnose(out, circuit, ink_overlaps=False)  # selection frame pinned
        val = tuple(diag["lex"])
    except Exception:
        val = None
    if key[0] is not None:
        _DIAG_LEX_FINAL_CACHE[key] = val
    return val


def _netlist_preserved_or_unknown(res, spec) -> Optional[bool]:
    """``True``/``False`` when the partition could be MEASURED, ``None`` when the
    harness itself failed.

    The three-valued form exists for ``Lever.accept`` (SR-770): a rejection there
    changes the SELECTION, so "could not measure" must be distinguishable from
    "measured a change". Collapsing them would let one harness exception silently
    re-pick a fixture."""
    try:
        from .verification import netlist as _NL
        return _NL.compare(_NL.emitted_netlist_inprocess(res, spec),
                           _NL.spec_netlist(spec))[0]
    except Exception:
        return None


def _netlist_preserved(res, spec) -> bool:
    """True iff ``res``'s in-process netlist partition equals the spec's — the
    host_nudge gate generalised to the rescue level (a lever pass that survives
    its own gates must still never ship a changed partition).

    Unmeasurable ⇒ False: the rescue only ever ADDS a lever on top of an
    already-shipping pick, so declining on a bad measurement keeps the incumbent
    and is the safe direction. ``Lever.accept`` needs the opposite default and
    uses ``_netlist_preserved_or_unknown``."""
    return _netlist_preserved_or_unknown(res, spec) is True
