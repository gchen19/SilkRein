# SR-708 slice 3 — budgeted lever selection (Lane B)

Epic SR-710, Lane B of `design/sch_gd_default_engine_kickoff_2026-08-02.md`.
Unblocked by Lane A (SR-801 / PR SR-804), which is what made "validate against
larger fixtures" possible at all.

## The problem slice 3 inherits

`_AUTO_LEVER_MAX_PARTS = 30` is a **cost** bound, not a correctness one. Above
it, `run_on_spec` runs one deterministic pass with no levers. Slice 1 (PR SR-732)
made that skip *visible* (`lever_selection: {ran: false, reason: "size_gate"}`);
slice 2 measured *why it cannot simply be raised*:

| parts | one fixed-combo pass | source |
|---|---|---|
| 47 | 133.9 s | SR-801 |
| 68 | 479.3 s | SR-801 |
| 115 | 1897.1 s | SR-801 |

47→115 exponent **2.96**. With the selection multiplier (×14 measured @ 8 parts,
rising with lever-richness), a *selected* 115-part design is **≥ 7 h**. Doubling
the ceiling to 60 costs ~70 min per design. Raising it is not viable.

## The design decision: candidates, not seconds

The kickoff recommends a **wall-clock** budget. Implemented literally, that makes
selection a function of `(spec, machine load)` rather than of the spec alone —
and this selector's output is locked in three places:

    tests/goldens/sch_gd_emit/<fx>.combo.json   the chosen combo
    tests/goldens/sch_gd_emit/<fx>.canon.sch    the emit that combo produces
    test_registry_order_independent             8 lever permutations per fixture

A seconds-budget flakes all three. The same fixture truncates its search at a
different point on a loaded box than on a quiet one, picks a different combo, and
emits a different sheet. This is not hypothetical on this box: SR-801's own
measurement note records load 15–28 during its run, the box is shared by 8 repos,
and gate trains, Freerouting and openEMS benches contend on it. The project has
already paid for one nondeterministic-emit class (SR-624).

So the budget is denominated in **candidate builds**. The caller still states
seconds — that is the unit they actually have — but the conversion happens
**once, up front**, through a static cost model:

    estimated_pass_seconds(n)  = 133.9 * (n / 47) ** 2.96      # closed form
    candidate_budget(n, secs)  = max(1, secs // estimated_pass_seconds(n))

Same spec ⇒ same allowance ⇒ same truncation point ⇒ same combo, on any box under
any load. Wall clock is what the model is **calibrated against**; it is never
**read** at selection time. `test_budget_is_not_wall_clock` greps the selector's
own source for `time.monotonic` / `perf_counter` / … so the invariant cannot rot
into a clock read later.

Anchored at the 47-part point rather than least-squares fitted across all three:
the anchor is the cheapest real measurement, so the model **over**-estimates at
the top end, and an over-estimate spends **fewer** candidates — the safe
direction for a cost bound.

⚠ Absolute seconds are box-specific and were taken under load. They set the
SHAPE. Re-calibrate before reading a prediction as a wall-clock promise.
⚠ Part count is a coarse axis and SR-801 says so: cost tracks pins and density
(`mcu_quad_decoupling` 8 parts / 4.3 s vs `led_bank4` 9 parts / 0.3 s). This is a
bound for deciding what to afford, not a scheduler estimate.

## Order-independence: preserved, not traded

The kickoff offers the choice — preserve it, or state that budgeted mode trades
it away. **No trade is needed.** `_fold` walks `sorted(LEVERS, key=lambda lv:
lv.rank)`, so truncating after K candidates cuts at the same *rank* boundary for
every permutation of the caller's list. The existing (D) gate therefore covers
budgeted mode with no exemption, and
`test_budget_truncation_is_permutation_invariant` asserts forward vs reversed
directly under a binding budget.

## Two traps the implementation paid for

**1. Metering cache misses would have reintroduced nondeterminism by a side
door.** `_BUILD_CACHE` is module-global, keyed `(spec_key, combo)`, and outlives
any one selection. Charging only cache *misses* would let a warm process explore
further than a cold one on the same spec — process history leaking into the
chosen combo, which is precisely what this design exists to prevent. The budget
charges every candidate **evaluation**. The model then over-estimates on a warm
cache: fewer candidates, safe direction.

**2. Budget-exhausted-before-any-build is not "this design cannot build".** The
`if not runs:` path memoizes `{}` into `_REGISTRY_COMBO_CACHE`. Under a stingy
budget that would poison the memo with `{}` for every later *unbudgeted* caller
on the same spec. Now only the genuine can't-build case memoizes.

## Best-so-far is inherent, not bolted on

The fold only ever replaces `chosen` through `lever.accept`, which is the same
monotone gate the unbudgeted search uses. So whatever `chosen` holds when the
allowance runs out **is** the best combo reached — there is no separate
"best-so-far" bookkeeping to get wrong. The base sweep evaluates `{}` first, so
even a 1-candidate budget yields the default build: a budgeted run searches less,
it never *emits* less.

The floor rescue is skipped once the budget is exhausted rather than half-run.
It is strictly-cleaner-or-unchanged by construction, so skipping only forfeits a
possible improvement — it can never leave the pick worse than the fold's.

## The report

`lever_selection` gains, only when a budget was passed:

    budget_seconds, budget_exhausted, candidates_tried,
    candidates_available, est_pass_seconds

and `reason` becomes `"budget_exhausted"` on a truncated search. This is the
kickoff's first Lane-B condition: *a partial search must not read as a complete
one* — the same failure slice 1 fixed for the size gate, one level up.

## Default OFF, and asserted so

`lever_budget_seconds` is **context**, not a lever — grouped with `diag` and
`pinned_refs` in `_CONTEXT_KWARGS`. Counting it as an override would make asking
for a budget *bypass* the selection the budget exists to enable.

Without it nothing moves: `select_lever_combo_registry(spec)` takes the identical
call it always did (no `stats` dict, no cap), the combo memo still serves it, and
`test_no_budget_leaves_the_size_gate_exactly_as_it_was` pins the slice-1 contract
verbatim. The unbudgeted path is a structural no-op — `budget is None` ⇒
`_budgeted_build` delegates straight to `_cached_build`, the `break`s never fire,
`_finish` returns its argument.

## Deliberately NOT in this slice

**Enrolling budgeted mode by default.** Two corpus fixtures sit *above* the
ceiling and today get no selection: `tps65263` (31 parts) and `adp5052` (34).
Flipping the default would move their emits and their goldens. That is a measured
enrollment decision — the SR-126 pattern: build the capability, measure it, enroll
separately — not a mechanism change.

The natural next step is to measure what a budgeted selection actually picks on
those two plus the three SR-801 large fixtures, at a few budget levels, and decide
enrollment from the table.

## Verification

    test_sch_gd_budgeted_selection.py     13 passed   (3.5 s)
    test_sch_gd_lever_selection_report.py  passed     (slice 1 contract intact)
    test_sch_gd_registry.py -m slow -k "order_independent or escape_hatch
                             or harness_detects"   4 passed (70 s)
    ruff clean; lint ratchet OK vs merge-base (87 rules at or below baseline)

⚠ The full registry combo-lock group (`-m slow`, ~9 h) has **not** been run on
this branch. The unbudgeted path is a structural no-op, and the order-
independence gate — the one invariant budgeting could plausibly break — passes;
but per repo convention the canonical train is the gate for sch_gd changes and it
is outstanding here.

---

## SR-817 correction (2026-08-19)

The claim above that *"the base sweep evaluates `{}` first, so even a
1-candidate budget yields the default build"* was **false as shipped**: the
glue-level `rescue_levers` ran AFTER the budgeted search, unmetered — it was
both the expensive phase (every cold k=1 row measured 4–12× over the stated
budget) and the only phase that changed the pick (`adp5052` k=1 shipped
`{derake_body_ride}` from ladder rung 8; the deepest budgeted search never
moved any emit). Note the registry's *absolute-floor* rescue was always
budget-gated — there are two rescues, and only that one was.

Fixed by metering the ladder from the SAME allowance (`rescue_levers(...,
max_builds=remaining, stats=...)`): each eligible rung's fresh `_run_once`
charges one candidate build, the ladder stops before exceeding the allowance,
`0` skips it entirely (the contract above now holds cold), a truncated ladder
never writes `_RESCUE_COMBO_CACHE` (the registry's memo-poisoning rule), and
the truncation is stamped into `res.lever_selection`
(`rescue_builds_used` / `rescue_truncated`). Unbudgeted callers are
byte-identical — `max_builds=None` is the historical contract.

Unfixed and out of scope here: SR-816 (the cost model prices an O(N²) candidate
like a 20 s one, so the *search* still overruns at k≥6 where orient is
eligible).

## SR-816 resolution (2026-08-21)

The remaining half after SR-817: `candidate_budget` priced every candidate at one
plain pass while `connection_aware_orient`'s gate is an O(N²) emit-and-score —
28–45 min on tps65263 (31 parts) vs the 39.1 s modelled pass — so any allowance
that reached the orient boundary overran its stated seconds 6–15×.

Fixed by **per-candidate pricing**, keeping the SR-708 doctrine intact (budget in
CANDIDATES, static model, no clock):

* `estimated_candidate_seconds(n, combo)` / `candidate_cost_units(n, combo)`
  (selection.py): a plain candidate stays 1 unit; an orient-carrying combo
  prices at `ceil(~2.23·N)` units, anchored at the ledger's tps65263
  measurement's UPPER end (2700 s at 31 parts ⇒ over-estimate ⇒ fewer
  candidates, the safe direction — same doctrine as the base anchor).
* `_Budget.take(cost)` (registry.py): a candidate whose priced cost exceeds the
  REMAINING allowance is REFUSED and the walk continues — cheaper later levers
  still fit, so a k=8 budget buys 8 plain passes' worth of search instead of
  stopping at the orient boundary (and instead of silently starting a 45-min
  build). Any refusal latches `truncated` (reported through
  `budget_exhausted` — a search with unmeasured candidates never reads
  complete); `exhausted` hard-stops only when not even a 1-unit build fits.
  New report keys: `budget_units_spent`, `candidates_skipped_cost`,
  `est_orient_pass_seconds`.
* The SR-817 rescue ladder prices its rungs the same way (the
  `connection_aware_orient` rung charges its real units), and the search hands
  the ladder its leftover in UNITS, not builds.
* A budget that genuinely covers the O(N²) price still buys the orient build
  (`test_generous_budget_still_buys_the_orient_candidate`).

Gates in `tests/test_sch_gd_budgeted_selection.py` (§SR-816), each sabotage-
verified red against the old flat `take(1)` accounting; the discriminating
allowance is derived from the recorded build sequence, not hardcoded.
Unbudgeted callers are byte-identical — the pricing only runs under a budget.
