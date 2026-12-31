"""Lever selection — the shared selector primitives (Phase 3, slice 6).

The 8-stage override CASCADE that used to live here was deleted in slice 6
(2026-06-12): selection is single-sourced in the declarative registry
(``registry.py``, default since slice 3, proven combo-identical by the (C)
differential gate before the cascade's removal). This module keeps the
primitives the registry composes: the candidate builder (``_build_candidate``),
the shared acceptance guard (``_override_holds``), the cheap base picker
(``_pick_best_lever_run``), the ``_AUTO_LEVER_*`` candidate grid, the spec
content key (``_spec_key``), and the bare-``run_on_spec`` entry
(``_auto_select_levers``).

Import direction: selection imports scoring + detectors at the top, and
``_run_once`` LAZILY from glue (glue imports selection at module top, so a
top-level back-import would cycle — the single ``from .glue import _run_once``
lives inside the functions that build candidates). Nothing else here touches
glue.
"""

from __future__ import annotations

import math

from silkrein.core import build_status
from silkrein.parts.authoring.symbol_text import with_generation

from . import build_deadline, search_stops, stopped_rescue, work_bound
from . import open_lanes as _open_lanes
from .scoring import (
    _honest_lex_area,
    _orient_override_metrics,
    _serialized_lex,
    _serialized_visual,
)

_DEFAULT_LEVER_CANDIDATES = (
    {},
    {"power_avoid_wires": True},
    {"decap_anchor": True},
    {"align_decaps": True},
    {"joint_power_annotation": True},
    {"decap_anchor": True, "align_decaps": True},
    {"power_avoid_wires": True, "joint_power_annotation": True},
)

# --- size-gated default lever selector (R8 win, default-ON for small designs) --
#
# A BARE ``run_on_spec(spec)`` on a SMALL design auto-selects the best placement-
# lever combo (R8: design/sch_gd_lever_measurement_2026-05-31.md + the 2026-06-01
# follow-up). The opt-in levers (``align_decaps``/``decap_anchor``/…) each help SOME
# fixtures and cascade on others, so none is a safe GLOBAL flag; the selector builds
# each candidate and picks per-design. Measured picks (corpus): bq→joint_power,
# dual_ldo→align, four_sided→align+decap (serial SOFT 13→7), opamp→decap_anchor, and
# crystal_load/crystal_rotated/mcu/signal_bus→default. Cost: one ``_run_once`` +
# serialize+score per candidate, so it is gated to small designs (large boards like
# solar don't route through this glue at all). Selection fires on a bare call only —
# ANY explicit lever/mechanism kwarg bypasses it, keeping mechanism A/B tests
# single-candidate.
#
# The gate is on the SERIALIZED production score, NOT the in-memory honest pool: the
# honest pool is BLIND to a serialize-stage HARD (``critical_attach_far`` on
# crystal_load align; ``power_pin`` cascade on bq decap_anchor) — it reports
# ``(0,0,…)`` where the real artifact is ``(0,1,…)``. Gating on serialized lex
# rejects those cascades. The OBJECTIVE stays the honest AREA cost (it cleanly
# rejects the mcu decap_anchor "mirage": serialize-clean but the layout sprawls,
# honest area 7.8→95.6). Curated candidate list (the productive levers only) bounds
# cost vs the exhaustive ``_DEFAULT_LEVER_CANDIDATES`` ``select_best_levers`` uses.
_AUTO_LEVER_MAX_PARTS = 30
_AUTO_LEVER_MIN_AREA_GAIN = 0.10   # see _pick_best_lever_run churn guard
_AUTO_LEVER_CANDIDATES = (
    {},
    {"decap_anchor": True},
    {"align_decaps": True},
    {"decap_anchor": True, "align_decaps": True},
    {"joint_power_annotation": True},
    # NOTE: connection_aware_orient is NOT a static auto-candidate — its emit-and-score
    # gate is O(N²) serialize+score builds per design (orient design doc §"Promotion
    # readiness"), too costly to run on every fixture in the sweep. Instead the selector
    # adds it LAZILY (the registry orient lever, rank 1): only when the chosen combo has
    # a residual serial LETHAL (an overlay short / wire-on-pin rake) orient could clear.
    # Clean fixtures (bq) skip it entirely, so the default-path cost is proportional to
    # need. Pairs with detect_overlay_short in the selector (_serialized_lex) so orient
    # is picked exactly where it drives an overlay short to 0 (signal_bus, opamp).
    # NOTE: bypass_rail_all_edges (left-edge cap rows) is NOT an auto-candidate. It
    # produces the gold row shape but the corpus's only left-edge case (dual_ldo)
    # has its left side occupied by the SHARED-net VDD_3V3 caps C3/C4, which
    # detect_bypass_banks structurally cannot own (a net with 2 consumer pins is
    # not a bank) — so the row collides → LETHAL, and the picker would reject it.
    # Kept as a lever-only capability (the right-edge default path is byte-identical)
    # pending multi-consumer cap-cluster coordination. See
    # project_sch_gd_legibility_placement_leftedge_20260602.
    # NOTE: pin_anchor is deliberately NOT a candidate. EXPERIMENT E1 (2026-06-06,
    # design/sch_gd_pin_anchor_experiments_2026-06-06.md) wired it in and ran the full
    # scorecard gate: byte-identical corpus-wide (never picked — it only RAISES honest
    # area, mcu 7.8->90, opamp 19.6->53.6, and the selector minimises area). A permanent
    # inert candidate is pure per-design selector cost, so it stays lever-only.
)

#: SR-2573: the gate's second axis — CONNECTED pins (spec net nodes), because the
#: part count alone does not bound a candidate's cost. A pass's refine descent
#: scores the whole sheet per nudge, and the sheet grows with the pins drawn, not
#: the parts: the 26-part UFBGA-81 fixture (127 connected pins, 55 labels) costs
#: ~190 s per candidate — 2 365 full scores at ~60 ms — and the sweep, rescue and
#: ship guards made it 3 h 25 min with nothing emitted. Every golden under the
#: part gate is at <= 80 pins (ltm4644); over it at <= 96 (adp5052).
_AUTO_LEVER_MAX_PINS = 100


def _connected_pins(spec) -> int:
    """SR-2573: how many pins ``spec`` connects (sum of its nets' node counts);
    0 for a malformed spec."""
    try:
        return sum(len(n.get("nodes", ())) for n in spec.get("nets", ()))
    except Exception:
        return 0


def _design_is_small(spec) -> bool:
    """True if ``spec`` has few enough parts — and, since SR-2573, few enough
    connected pins — to afford the per-candidate selector cost. Defensive: a
    non-dict / malformed spec is treated as NOT small (skip selection, fall back
    to the single deterministic pass)."""
    try:
        return (0 < len(spec.get("parts", [])) <= _AUTO_LEVER_MAX_PARTS
                and _connected_pins(spec) <= _AUTO_LEVER_MAX_PINS)
    except Exception:
        return False


#: SR-2264: the levers a BARE build ABOVE the size gate runs with. Above
#: ``_AUTO_LEVER_MAX_PARTS`` nothing is selected and no rescue rung runs, so a
#: lever only reaches those sheets if it is named here (or pinned by the caller
#: through ``sch_gd_levers``). Applied only to the size-gated pass — an explicit
#: lever combo, a budget, and every design at or under the gate are untouched.
#:
#: OFF (``{}``) by measurement. ``{"interior_pin_labels": True}`` was measured on
#: all 14 over-gate sheets (the 5 corpus fixtures over the gate + the 9 round-6
#: arm specs), origin/main 43d069a5: it cut HARD on 6, but raised it on two —
#: daq_node E_sonnet +3 and rp2040_min E_fable +1 (``one_global_label``
#: ``lex_after``), every one a ``label_struck_by_own_wire``: the leader moves the
#: label but keeps its inward-reading pose, so the text runs back over the new
#: wire, and the lever's emit-frame gate does not price that kind. Re-measure per
#: sheet before turning a lever on here; numbers in the PR for SR-2264.
ABOVE_GATE_LEVERS: dict = {}


def above_gate_levers(spec) -> dict:
    """The levers a bare build of ``spec`` runs with when the size gate skips
    selection (SR-2264): :data:`ABOVE_GATE_LEVERS` for a design over the gate,
    ``{}`` for anything else (small, or malformed)."""
    if auto_lever_gate_report(spec)[1] not in ("size_gate", "pin_gate"):
        return {}
    return dict(ABOVE_GATE_LEVERS)


# --- SR-708 slice 3: the BUDGET is counted in CANDIDATES, never in seconds -----
#
# SR-3277: this block describes ``max_candidates`` (the count cap) and the
# part-count model behind ``candidate_budget``. ``lever_budget_seconds`` no
# longer goes through either: the model priced a 106-pin sheet at 12.3 s a pass
# against 27 s measured and a 120 s budget ran for 342-492 s. That budget is now
# metered in measured seconds by ``lever_budget.SearchBudget``, which does read
# a clock; what follows still holds for ``max_candidates``, and
# ``candidate_cost_units`` still supplies the orient-to-plain cost ratio.
#
# The kickoff (design/sch_gd_default_engine_kickoff_2026-08-02.md, Lane B)
# recommends running candidates against a WALL-CLOCK budget. Doing that literally
# would make selection a function of (spec, machine load) instead of of the spec
# alone, and this selector's output is locked in three places:
#
#   * ``tests/goldens/sch_gd_emit/<fx>.combo.json`` — the chosen combo itself;
#   * ``tests/goldens/sch_gd_emit/<fx>.canon.sch``  — the emit that combo produces;
#   * ``test_registry_order_independent``           — 8 lever permutations per fixture.
#
# A seconds-budget flakes all three: the same fixture truncates its search at a
# different point on a loaded box than on a quiet one, picks a different combo,
# and emits a different sheet. The box is shared by 8 repos and routinely runs at
# load 15–28 during a gate train (SR-801's own measurement note), and this project
# has already paid for one nondeterministic-emit class (SR-624).
#
# So the budget is spent in CANDIDATE BUILDS, and the seconds→candidates
# conversion uses a STATIC cost model, evaluated once from ``n_parts``. Same spec
# ⇒ same allowance ⇒ same truncation point ⇒ same combo, on any box under any
# load. Wall clock is what the model is CALIBRATED against; it is never READ at
# selection time. (Nothing here calls time.monotonic() — that is the invariant
# ``test_budget_is_not_wall_clock`` pins.)
#
# ORDER-INDEPENDENCE IS PRESERVED, not traded away. The kickoff's second
# condition offers the choice; the fold already walks ``sorted(LEVERS, key=rank)``,
# so truncating that walk after K accepted builds cuts at the same RANK boundary
# for every permutation of the input. The existing (D) gate proves it — budgeted
# mode does not need its own exemption.
#
# Cost model: fixed-combo ``_run_once`` emit, measured 2026-08-02 on a loaded box
# (SR-801, design/sch_gd_801_large_fixtures_2026-08-02.md):
#
#       47 parts   133.9 s
#       68 parts   479.3 s
#      115 parts  1897.1 s      ⇒ 47→115 exponent 2.96
#
# Anchored at the 47-part point rather than fitted across all three: the anchor is
# the cheapest real measurement, so the model over-estimates rather than under-
# estimates at the top end, and an over-estimate spends FEWER candidates — the
# safe direction for a cost bound. ⚠ Absolute seconds are box-specific and were
# taken under load; they set the SHAPE. Re-calibrate on the target box before
# reading any prediction as a wall-clock promise.
#
# ⚠ Part count is a coarse axis and SR-801 says so explicitly — cost tracks pins and
# density (``mcu_quad_decoupling`` is 8 parts / 4.3 s, ``led_bank4`` 9 parts /
# 0.3 s). This model is a BOUND for deciding how many candidates to afford, not a
# scheduler estimate.
_COST_ANCHOR_PARTS = 47
_COST_ANCHOR_SECONDS = 133.9
_COST_EXPONENT = 2.96


def estimated_pass_seconds(n_parts: int) -> float:
    """Modelled wall-clock of ONE fixed-combo build+serialize+score at ``n_parts``.

    Deterministic and pure — a closed form in ``n_parts``, never a measurement.
    See the cost-model note above for calibration and its limits."""
    try:
        n = int(n_parts)
    except (TypeError, ValueError):
        return float("inf")
    if n <= 0:
        return float("inf")
    return _COST_ANCHOR_SECONDS * (n / _COST_ANCHOR_PARTS) ** _COST_EXPONENT


# --- SR-816: per-candidate pricing — an orient build is not a 20 s build -------
#
# ``estimated_pass_seconds`` prices every candidate identically, but actual
# candidate cost in the pool spans ~2 orders of magnitude:
# ``connection_aware_orient``'s gate is an O(N²) emit-and-score (orient design
# doc §"Promotion readiness"), so ONE orient-carrying build costs ~N× the plain
# pass the base model prices. Measured (SR-816): on tps65263 (31 parts) a grid
# candidate is ~20 s while the orient emit is 28–45 min (the ci_deselect ledger's
# own measurement) — charging both 1 unit let a k=8 budget overrun 15×.
#
# The multiplier is anchored at that ledger measurement's UPPER end (2700 s at
# 31 parts, vs the 39.1 s modelled plain pass ⇒ ~2.23 extra per part) — an
# over-estimate spends FEWER candidates, the safe direction for a bound, same
# doctrine as the base anchor. Static and pure: cost is a function of
# (n_parts, combo) alone, never a clock, so budgeted selection stays a pure
# function of the spec (``test_budget_is_not_wall_clock`` covers these too).
_ORIENT_COST_ANCHOR_PARTS = 31
_ORIENT_COST_ANCHOR_SECONDS = 2700.0
_ORIENT_UNITS_PER_PART = _ORIENT_COST_ANCHOR_SECONDS / (
    _COST_ANCHOR_SECONDS * (_ORIENT_COST_ANCHOR_PARTS / _COST_ANCHOR_PARTS)
    ** _COST_EXPONENT) / _ORIENT_COST_ANCHOR_PARTS      # ≈ 2.23


def estimated_candidate_seconds(n_parts: int, combo: dict | None) -> float:
    """Modelled wall-clock of ONE candidate build under ``combo`` at ``n_parts``.

    A plain candidate prices at :func:`estimated_pass_seconds`; a combo carrying
    ``connection_aware_orient`` prices at its O(N²) gate cost (see the SR-816 note
    above). Deterministic and pure, like the base model."""
    per = estimated_pass_seconds(n_parts)
    if (combo or {}).get("connection_aware_orient"):
        return per * max(1.0, _ORIENT_UNITS_PER_PART * n_parts)
    return per


def candidate_cost_units(n_parts: int, combo: dict | None) -> int:
    """How many base-candidate UNITS a build under ``combo`` charges against a
    :func:`candidate_budget` allowance — ``ceil(candidate_seconds / pass_seconds)``,
    floored at 1. The budget stays counted in candidates (SR-708 doctrine); this is
    what makes an O(N²) candidate spend its real share of the allowance instead
    of a 20 s one's (SR-816)."""
    per = estimated_pass_seconds(n_parts)
    if per == float("inf"):
        return 1
    est = estimated_candidate_seconds(n_parts, combo)
    return max(1, math.ceil(est / per))


def candidate_budget(n_parts: int, budget_seconds: float) -> int:
    """How many candidate builds ``budget_seconds`` buys at ``n_parts``.

    The seconds→candidates conversion, done ONCE up front. Floors at 1: a budget
    too small for even a single candidate still gets the default ``{}`` build, so
    a budgeted run never emits less than an unbudgeted one — it only searches
    less. Returns 0 only for a malformed/empty design, which selects nothing
    anyway.

    SR-816: the allowance is denominated in PLAIN-pass units; candidates that cost
    more than a plain pass (orient) charge :func:`candidate_cost_units` units
    against it, so the stated seconds actually bound the modelled spend.

    SR-3277: not what ``lever_budget_seconds`` uses any more (see
    ``lever_budget.SearchBudget``); kept for callers that want a count cap."""
    per = estimated_pass_seconds(n_parts)
    if per == float("inf"):
        return 0
    try:
        b = float(budget_seconds)
    except (TypeError, ValueError):
        return 0
    if b <= 0:
        return 1
    return max(1, int(b // per))


def auto_lever_gate_report(spec) -> tuple[bool, str, int]:
    """SR-708: ``(would_select, reason, n_parts)`` for ``spec`` — the size gate's
    verdict WITH its reason, so ``run_on_spec`` can report a skip instead of
    swallowing it.

    Same predicate as :func:`_design_is_small` (which stays the decision function,
    unchanged, so no caller's behaviour moves); this only names WHY. ``size_gate``
    is a COST bound, not a correctness one — the per-candidate build+serialize+score
    is what is being avoided — which is why a skipped design still emits fine, just
    unselected."""
    try:
        n = len(spec.get("parts", []))
    except Exception:
        return (False, "malformed_spec", 0)
    if n <= 0:
        return (False, "malformed_spec", 0)
    if n > _AUTO_LEVER_MAX_PARTS:
        return (False, "size_gate", n)
    if _connected_pins(spec) > _AUTO_LEVER_MAX_PINS:
        return (False, "pin_gate", n)          # SR-2573: same bound, pin axis
    return (True, "selected", n)


def pin_gate_warnings(lever_selection: dict) -> list[str]:
    """SR-2573: the build warning when the pin gate skipped selection (``[]``
    otherwise) — a sheet that was never swept says so where callers look."""
    if (lever_selection or {}).get("reason") != "pin_gate":
        from .lever_budget import budget_warnings  # SR-3277: too small to search
        return budget_warnings(lever_selection)
    return [(f"lever selection skipped (pin_gate): {lever_selection.get('pins')} "
            f"connected pins > {lever_selection.get('max_pins')}, so the schematic "
            f"is one unselected pass; pass lever_budget_seconds to sweep a bounded "
            f"number of candidates anyway")]


def pin_gate_report(spec) -> dict:
    """SR-2573: the pin axis of the gate for the ``lever_selection`` report —
    ``{"pins", "max_pins"}`` when the pin gate is what skipped selection, else
    ``{}`` (so every other report is unchanged)."""
    if auto_lever_gate_report(spec)[1] != "pin_gate":
        return {}
    return {"pins": _connected_pins(spec), "max_pins": _AUTO_LEVER_MAX_PINS}

def _pick_best_lever_run(runs):
    """Pick the best ``(combo, RunResult, honest_area, serial_lex)`` tuple.

    Gate = candidates whose SERIALIZED ``(lethal, HARD, SOFT)`` does not regress past
    the DEFAULT (``{}``) build's; among those, minimise the honest AREA-weighted cost
    (the project's real ratchet), serial SOFT/cosmetic breaking ties. So the
    selection is MONOTONE on every serialized lex slot — it can only HOLD or LOWER
    lethal/HARD/SOFT — while optimising area. Three failure modes this jointly avoids:
      * serialize-stage HARD the honest pool can't see (crystal_load ``align_decaps``
        → ``critical_attach_far``; bq ``decap_anchor`` → power cascade): the serial
        lethal/HARD gate rejects them (honest-pool gating would have shipped them).
      * area-blind count trade (bq ``decap_anchor`` SOFT 11→17): the serial SOFT
        constraint rejects it (keeps joint_power, serial SOFT 11, cosmetic 13→10).
      * count-blind area mirage (mcu ``decap_anchor`` serial SOFT 13→11 but honest
        area 7.8→95.6 — sprawled layout): the honest-area objective rejects it.
    Ties favour the earlier candidate (``{}`` first → default wins, minimal
    perturbation).

    CHURN GUARD: the honest-area objective and the serial-SOFT gate are both BLIND
    to some gold-validated cosmetic defects (a wire_wire_crossing / wire_over_pin_stub
    a separate HygieneReport analyzer catches). So a NON-default combo must cut honest
    area by at least ``_AUTO_LEVER_MIN_AREA_GAIN`` to be chosen — otherwise keep the
    default. This rejects opamp ``decap_anchor`` (honest area 19.6→19.4 = 1%, but it
    adds a wire crossing the gold/default lack — eyeballed, renders/.../lever-selector-
    2026-06-01) while keeping the real wins (bq 21%, dual_ldo 27%, four_sided 52%)."""
    base = next((t for t in runs if not t[0]), runs[0])
    bl, bh, bs = base[3][0], base[3][1], base[3][2]   # default SERIAL lethal/HARD/SOFT
    _xn = lambda t: t[4] if len(t) > 4 else 0          # geometry.wires crossing (legacy)
    _ov = lambda t: t[5] if len(t) > 5 else 0          # H2 faithful overlay-short count
    _cr = lambda t: t[6] if len(t) > 6 else 0          # H2 faithful diff-net crossing
    bx, bov, bcr = _xn(base), _ov(base), _cr(base)     # default counts
    # A candidate must not regress serial lethal/HARD/SOFT, NOR raise the FAITHFUL
    # visual-short family (H2): overlay-short OR different-net crossing (incl. wire×
    # stub, off the serialized artifact). This is the MONOTONE guard — the picker can
    # never pick a lever/comb movement that introduces a visual short (the legacy
    # geometry.wires _xn guard is kept; the faithful _cr supersedes it for stubs). It
    # also still blocks trading a wire-on-pin rake fix for a crossing (opamp).
    safe = [t for t in runs
            if (t[3][0], t[3][1]) <= (bl, bh) and t[3][2] <= bs and _xn(t) <= bx
            # Visual-short non-regression — EXCEPT for a combo that strictly clears a
            # genuine lethal (net_merge / wire-on-pin rake): clearing a rake is the
            # primary goal, and the orient override below then cleans any overlay the
            # rake-clearer introduces (opamp: {} has 3 rake-lethals; align_decaps clears
            # them but adds 2 overlay → exempt here so it stays a candidate → override
            # swaps to orient, which is rake-0 AND overlay-0). The comb reduces overlay/
            # crossing (NOT slex lethal), so it never hits this exemption — it stays
            # fully guarded.
            and (t[3][0] < bl or (_ov(t) <= bov and _cr(t) <= bcr))] or [base]
    # objective: serial lethal/HARD (all == default in `safe`), then honest area, then
    # visual-short (tiebreak among ~equal-area combos — prefer fewer shorts WITHOUT
    # ranking above area, so the anti-sprawl objective is preserved), then SOFT/cosmetic.
    best = min(safe, key=lambda t: (t[3][0], t[3][1], t[2], _ov(t) + _cr(t),
                                    t[3][2], t[3][3]))
    # Churn guard: a non-default combo whose AREA gain is negligible isn't worth the
    # layout churn — EXCEPT when it strictly improves serial lethal/HARD (e.g. clears
    # a LETHAL wire-on-pin rake the default leaves). A correctness fix is never
    # "negligible", so only churn-protect when lethal/HARD are unchanged vs default.
    if (best[0] and (best[3][0], best[3][1]) == (bl, bh)
            and _ov(best) + _cr(best) >= bov + bcr   # H2: not a visual-short fix either
            and base[2] > 0 and best[2] > base[2] * (1.0 - _AUTO_LEVER_MIN_AREA_GAIN)):
        return base   # negligible area gain, same lethal/HARD + visual-short — keep default
    return best

# Spec → winning lever combo. The candidate sweep (build + serialize + score per
# combo) is the selector's whole cost, but the WINNER is deterministic per spec
# (the combo pick is hash-seed-stable — verified across 3 seeds; only the
# soft/cosmetic geometry WITHIN a combo drifts on the nondeterministic fixtures).
# So the registry memoises the combo per spec-content key
# (_REGISTRY_COMBO_CACHE): the corpus builds the same fixtures dozens of times
# across the gate, and a repeat bare call then costs ONE build instead of ~6.

def _spec_key(spec):
    """Stable cache key for a spec dict, or None if it can't be canonicalised
    (then selection runs uncached — correct, just not memoised)."""
    try:
        import json as _json
        return with_generation(_json.dumps(spec, sort_keys=True, default=str))
    except Exception:
        return None

def _override_holds(cand, chosen, circuit, *, soft: bool = False, cosmetic: bool = False,
                    overlay: bool = True, crossing: bool = True, xnet: bool = True,
                    wofp: bool = True, wops: bool = True, wtb: bool = True,
                    wob: bool = True, lethal: bool = True, hard: bool = True,
                    wire: bool = False) -> bool:
    """Shared acceptance guard for the LAZY placement-lever overrides — single-sources
    the "regress NOTHING in the correctness/visual contract" predicate that
    pin_anchor / stat_fanout / cap_caption_decrowd / port_labels / coupled_mirror
    each open-coded identically (kickoff #4). A candidate build ``cand`` is accepted
    over ``chosen`` only if it holds (``<=``) on EVERY guarded dimension: the lethal
    + HARD lex tiers, the faithful visual shorts (overlay + diff-net crossing incl.
    wire×stub), the geometry.wires crossing, and the exemption-free wire-on-pin/-body
    family. ``soft`` / ``cosmetic`` add the SOFT / COSMETIC lex tiers — port_labels
    guards those too (it must not trade a rake/overlap or its own de-crowd target for
    the recovered port label).

    Phase 3 (slice 2): the remaining dimensions are now individually declinable
    (``overlay``/``crossing``/``xnet``/``wofp``/``wops``/``wtb``/``wob``) so the
    orient + comb acceptance — which guard a strict SUBSET of these (orient skips
    wob + holds overlay via its strict-reduction improvement instead; comb skips
    xnet + overlay likewise) — route through this ONE predicate as registry
    GuardPolicy data instead of bespoke control flow. Lethal + HARD are NOT
    declinable: no lever may ever regress them (and slice 3's absolute floor
    tightens here). Defaults preserve the historical contract exactly — the
    cascade's call sites are unchanged.

    ``cand`` / ``chosen`` are ``_build`` results: [1]=RunResult, [3]=lex
    tuple (lethal,hard,soft,cosmetic), [4]=geometry.wires crossing, [5]=overlay short,
    [6]=faithful diff-net crossing."""
    # Lethal + HARD are never declinable. ``lethal``/``hard`` do not make them so:
    # they let ONE caller — SR-1661's final-frame lens in ``Lever.accept`` — ask
    # "does everything ELSE hold?" before re-judging these two tiers on the frame
    # that ships. No other call site passes them.
    if lethal and cand[3][0] > chosen[3][0]:
        return False
    if hard and cand[3][1] > chosen[3][1]:
        return False
    if soft and cand[3][2] > chosen[3][2]:
        return False
    if cosmetic and cand[3][3] > chosen[3][3]:
        return False
    if overlay and cand[5] > chosen[5]:    # overlay short
        return False
    if crossing and cand[6] > chosen[6]:   # faithful diff-net crossing
        return False
    if xnet and cand[4] > chosen[4]:       # geometry.wires crossing
        return False
    if wire and len(cand) > 7 and len(chosen) > 7:   # SR-1634: no detour past tolerance
        from .objective import wire_holds as _wire_holds
        if not _wire_holds(cand[7], chosen[7]):
            return False
    if wofp or wops or wtb or wob:
        cw = _orient_override_metrics(chosen[1], circuit)[1:]   # wofp/wops/wtb/wob
        xw = _orient_override_metrics(cand[1], circuit)[1:]
        for on, p, c in zip((wofp, wops, wtb, wob), xw, cw):
            if on and p > c:               # faithful wire-on-pin/-body
                return False
    return True

def _build_candidate(spec, circuit, combo):
    """Build + serialize-score one candidate → its selector tuple, or None. The
    cheap area ranking stays OVERLAY-BLIND (slex omits overlay) so it is NOT folded
    into the anti-sprawl objective (folding it in makes mcu pick the sprawled
    decap_anchor to shave one overlay short). H2 instead carries the faithful
    visual-short counts as a MONOTONE GUARD (picker never picks a combo that RAISES
    overlay/crossing past the default) — prevention without sprawl; the orient
    override below remains the clean overlay-REDUCTION step.

    Module-level (Phase 3): the SINGLE build-tuple constructor shared by the
    cascade and the registry selector, so the two paths can never diverge on
    what a candidate's score IS. Tuple shape: (combo, RunResult, honest_area,
    serial_lex, xnet, overlay, crossing)."""
    # Phase 2: _run_once lives in the glue core; import it lazily so glue can
    # import selection at module top without a cycle.
    from .glue import _run_once
    from .layer1_geometry.wire_hygiene import wire_cross_different_net as _xnet

    # glyph_pierce_refine OFF for candidate SCORING: the pierce pass is a cosmetic
    # last actor (pierce is not in the production objective), and re-facing glyphs
    # shifts SOFT/cosmetic tiebreaks that drift the pick (4 fixtures, 2026-06-14).
    # Selection must be neutral to it; the FINAL emit build (_auto_select_levers /
    # bare _run_once) runs it ON, so the shipped artifact is still cleaned.
    # terminal_fuse_gate OFF for the same reason (SR-271): the gate's label
    # conversions shift lex tiebreaks; selection stays neutral, the FINAL emit
    # always gates — a fused artifact still can never ship. dangling_label_gate
    # OFF likewise (SR-277): its drops shift label-tier tiebreaks; the FINAL emit
    # always gates, so a dangling label still can never ship.
    # pin_tip_declash_gate OFF likewise (SR-1125): its re-entry re-places a part,
    # which moves every lex tiebreak downstream of it; the FINAL emit always
    # gates, so a pin-tip net merge still can never ship.
    res = _run_once(spec, **combo, glyph_pierce_refine=False,
                    terminal_fuse_gate=False, dangling_label_gate=False,
                    pin_tip_declash_gate=False)
    slex = _serialized_lex(res, circuit)        # serialize FIRST (pristine geometry)
    if slex is None:
        return None
    _, harea = _honest_lex_area(res)            # honest AFTER (snapshots/restores)
    # Different-net wire crossings — the OTHER half of the user's directive
    # ("wires crossing wires"). Carried so the picker never trades a rake
    # fix for a NEW crossing (opamp decap_anchor: rake 0 but xnet 0->1).
    xnet = _xnet([(w.a, w.b, w.net) for w in res.geometry.wires])
    # H2 faithful visual-short guard (overlay-short + diff-net crossing incl.
    # wire×stub, off the serialized artifact). Supersedes the geometry.wires xnet.
    overlay, crossing = _serialized_visual(res, circuit)
    # SR-1634: slot [7] — routed wire length + bend penalty (mm). The guard's
    # ``wire`` dimension reads it; nothing else in the tuple prices a detour.
    from .objective import wire_cost as _wire_cost
    return (combo, res, harea, slex, xnet, overlay, crossing, _wire_cost(res.geometry))


# --------------------------------------------------------------------------
# Slice 6 (2026-06-12): the 8-stage override CASCADE (_select_lever_combo,
# ~255 lines) is DELETED. The declarative registry (registry.py) had been the
# default selector since slice 3 and was proven combo-identical by the (C)
# differential gate on the full corpus (the only sanctioned divergences: the
# absolute-floor rescue, decap_power_hop, lane_arbiter — all correctness
# strict-wins). Selection is single-sourced in registry.LEVERS; this module
# keeps the shared primitives (_build_candidate, _override_holds,
# _pick_best_lever_run, the _AUTO_LEVER_* candidate grid, _spec_key) the
# registry composes. Stage-rationale comments preserved in git history.
# --------------------------------------------------------------------------


def ship_build(spec, res, build=None, **kw):
    """SR-2124: the build that SHIPS for ``res``'s combo. Every build but this one
    only COUNTS the runs still cut through their own net's member body
    (``res.member_body_repair_pending``); when there are any, rebuild the same
    combo with the repair on. Called after lever selection (and the rescue), so
    no candidate, selector frame or rescue decision ever sees the repair. ``build``
    defaults to ``glue._run_once``; ``kw`` is the combo plus context.

    SR-2209: the shipped build's struck labels are then turned to read away from
    their own conductor (``struck_label_flip.ship_label_flip``) — ship-only for the
    same reason: a justify-only last actor, kept only where it adds nothing to the
    production lex, that no selection frame should be steered by."""
    from .struck_label_flip import ship_label_flip
    if getattr(res, "member_body_repair_pending", 0):
        if build is None:
            from .glue import _run_once as build
        res = build(spec, **kw, _ship_member_body_repair=True)
    return ship_label_flip(spec, res, diag=kw.get("diag"))


def _rescued(spec, combo, res, diag, kwargs):
    """``rescue_levers`` on the pick (split out of :func:`_auto_select_levers`, #498).

    SR-1875: a rescue FAILURE keeps the pick (the ladder must never take down a good
    emit), but it is recorded, and signature drift / a missing import is re-raised —
    this ``except`` used to be bare, and it hid a TypeError that switched the rescue
    off for every wire_net_names/hex_label_nets caller."""
    from .registry import rescue_levers
    from .registry_rescue import RESCUE_BUG_EXCEPTIONS
    try:
        return rescue_levers(spec, combo, res, diag=diag, **kwargs)
    except Exception as exc:
        if diag is not None:
            diag.record(component="legibility_rescue", subject="(sheet)",
                        decision="failed", rule="rescue_exception",
                        rationale=f"{type(exc).__name__}: {exc}")
        if isinstance(exc, RESCUE_BUG_EXCEPTIONS):
            raise
        search_stops.note("legibility_rescue", "failed", detail=f"{type(exc).__name__}: {exc}")
        return combo, res


def _say_pick(combo, before: dict) -> None:
    """Tell the build's status record a pick that is no longer ``before``."""
    if dict(combo or {}) != before:
        build_status.best(combo, ())


def _build_context(pinned_refs, hex_label_nets, wire_net_names) -> dict:
    """What the caller's emit fixes about every build of a selection's pick, and no lever
    decides (split out of :func:`_auto_select_levers`)."""
    # SR-720: the pin set is CONTEXT, not a lever — it must reach the build without
    # bypassing selection (a locked design deserves the same combo sweep as any
    # other). Forwarded here and into the rescue's rebuilds.
    _ctx = {"pinned_refs": pinned_refs} if pinned_refs else {}
    # SR-1293: same contract — which nets serialize as global/hier labels is
    # CONTEXT about the caller's emit, and those labels draw a hex chevron that
    # the geometry passes must size for. Forwarded here and into the rescue's
    # rebuilds so every candidate is measured against the same glyph widths.
    if hex_label_nets:
        _ctx["hex_label_nets"] = frozenset(hex_label_nets)
    # SR-1001: same contract again. `wire_net_names` is the caller's naming POLICY,
    # so it must reach the build AND the rescue's rebuilds — a flag forwarded to
    # only one of them would emit a candidate whose names differ from the pick's,
    # and a small design (which takes this path) would silently lose the names it
    # asked for. It is a last-actor, so it cannot change what the sweep chooses
    # between; it only has to be present in every build the sweep produces.
    if wire_net_names:
        _ctx["wire_net_names"] = True
    return _ctx


@search_stops.reported
def _auto_select_levers(spec, *, diag=None, pinned_refs=None,
                        lever_budget_seconds=None, hex_label_nets=(),
                        wire_net_names=False):
    """The bare ``run_on_spec`` default for a small design: pick the best lever combo
    (``registry.select_lever_combo_registry``, memoised) and return a FRESH
    single-candidate build under it. Returning a fresh ``_run_once`` (rather than the
    serialize-poked candidate from the sweep) keeps the result pristine and identical
    on cache hit vs miss; the serialized output is the same either way (power-symbol
    relocation is idempotent — measured)."""
    from .glue import _run_once

    # Slice 6: the registry IS the selector (the cascade + its
    # KICAD_MCP_SCH_GD_SELECTOR escape hatch are deleted).
    from .registry import select_lever_combo_registry
    from .registry_select import sweep_report
    from .ship_finish import without_lanes
    # SR-708 slice 3: unbudgeted stays EXACTLY the old call — no stats dict, no cap,
    # so the combo memo still serves it and every recorded golden is untouched.
    _stats: dict = {}
    _allowance = None
    build_status.enter("schematic_search")
    if lever_budget_seconds is None:
        combo = select_lever_combo_registry(spec)
    else:
        # SR-3277: the budget is metered in measured seconds while the search runs.
        from .lever_budget import SearchBudget
        _budget = SearchBudget(spec, lever_budget_seconds)
        _allowance = _budget.key
        combo = select_lever_combo_registry(spec, budget=_budget, stats=_stats)
        _budget.close()
    _swept = sweep_report(spec, _allowance)         # SR-3114: what the selection spent
    search_stops.replay(_swept.stops if _swept is not None else ())   # a memo's too
    build_status.enter("schematic_rescue")
    _ctx = _build_context(pinned_refs, hex_label_nets, wire_net_names)
    if _ctx and _allowance is None:         # #1125: a build with a context opens no lanes
        _shared, combo = combo, without_lanes(spec, combo)
        _say_pick(combo, _shared)
    res = _run_once(spec, diag=diag, **combo, **_ctx)
    # SR-102 legibility fallback rescue: when the shipped frame still carries
    # LEGIBILITY_KINDS defects (the motif/lever solve failed the readability
    # contract), compose the kind-matched default-OFF legibility levers onto the
    # pick — strict final-frame tier drop + full guard stack, else unchanged.
    # SR-817: budgeted callers meter the rescue from the SAME allowance the
    # search drew on — the ladder's builds are candidate builds, and whatever
    # the search left over is what the rescue may spend (at k=1 that is 0,
    # which is what makes the slice-3 contract "a 1-candidate budget yields
    # the default build" actually hold; the unmetered rescue was overrunning
    # every cold k=1 row 4-12x and was the only phase that changed the pick).
    # Unbudgeted stays EXACTLY the old call — no meter, no stats — so the
    # combo memo, the rescue cache, and every recorded golden are untouched.
    # SR-3277: the leftover is the passes the rest of the seconds budget buys at
    # the measured pass cost (0 once the search stopped on the budget).
    _rescue_kw = {} if _allowance is None else {
        "max_builds": _budget.passes_left(), "stats": _stats}
    # SR-3114: a selection that ran out of work does not go on to spend the ladder's.
    if (_swept is not None and _swept.hit) or build_deadline.cut_short():   # #498 too
        _rescue_kw = stopped_rescue.rescue_kwargs(             # #619, #669: one last repair
            _stats, _rescue_kw.get("max_builds"))
    _pre_rescue = dict(combo or {})          # SR-2209: an incumbent of the ship guard
    combo, res = stopped_rescue.start(spec, combo, res, diag, _ctx)
    combo, res = stopped_rescue.finish(
        lambda: _rescued(spec, combo, res, diag, {**_rescue_kw, **_ctx}), _stats)
    build_status.enter("schematic_lanes")
    # SR-3166: open a lane before a label, on the combo the ladder leaves.
    combo, res = _open_lanes.after_rescue(spec, combo, res, diag=diag, context=_ctx,
                                          metered=bool(_rescue_kw))
    if diag is not None and combo:
        diag.record(component="lever_select", subject="(sheet)", decision="selected",
                    rule="serial_gated_honest_area",
                    rationale=f"combo={'+'.join(sorted(combo))} "
                              f"(best of {len(_AUTO_LEVER_CANDIDATES)} candidates)")
    _say_pick(combo, _pre_rescue)             # the ladder or a lane may have changed it
    build_status.enter("schematic_write")
    # SR-2124; #768: the passes over this build end at a build deadline (``written``)
    res = build_deadline.written(ship_build, spec, res, diag=diag, **(combo or {}), **_ctx)
    # SR-2209 item 1: the frame-split guard — the shipped sheet may not carry a
    # LETHAL kind the pre-rescue pick or the unselected build would not ship.
    from .ship_lethal_guard import guard_ship

    def _ship_incumbent(c):
        from .glue import _run_once as _build
        return ship_build(spec, _build(spec, **c, **_ctx), **c, **_ctx)
    _picked = dict(combo or {})
    # It tells the status record its verdict, and the pick it went back to (#669).
    combo, res = guard_ship(spec, _picked, res,
                            incumbents=stopped_rescue.incumbents(
                                spec, _pre_rescue, _ctx, _rescued),
                            ship=_ship_incumbent, diag=diag)
    # SR-708: stamp the report here, where the POST-rescue combo is known (the
    # rescue can replace the registry's pick, so reading it earlier would name
    # the wrong combo).
    _, _reason, _n = auto_lever_gate_report(spec)
    res.lever_selection = {"ran": True, "reason": _reason, "parts": _n,
                           "max_parts": _AUTO_LEVER_MAX_PARTS,
                           "combo": dict(combo or {})}
    if _swept is not None and _swept.hit:           # SR-3114: best so far, not best of all
        res.lever_selection.update(reason="work_bound", rescue_truncated=True)
    if lever_budget_seconds is not None:
        # SR-708 slice 3: a TRUNCATED search must never read as a complete one —
        # the same failure slice 1 fixed for the size gate, one level up. Reason
        # names the truncation so a caller can tell "swept everything, this was
        # best" from "ran out of budget, this was best SO FAR".
        # SR-3277: the budget, the pass cost it was priced at, what ran and why it
        # stopped (``SearchBudget.report``) — and ``ran: False`` when the budget
        # was too small to search at all. SR-817: a truncated ladder must never
        # read as "no rung engaged".
        res.lever_selection.update(
            _budget.report(_stats, res.lever_selection["reason"]))
    work_bound.note_sweep(res, _swept)              # SR-3114
    # #498, #619: best so far, on the clock or because the caller asked
    res.lever_selection.update(build_deadline.selection_verdict())
    return res
