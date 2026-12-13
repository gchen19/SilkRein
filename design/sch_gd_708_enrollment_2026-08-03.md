# SR-708 enrollment — measuring what budgeted selection actually picks (2026-08-03)

Epic SR-710, Lane 1 of `design/sch_gd_default_engine_kickoff_2026-08-03.md`.
Follows SR-708 slice 3 (PR SR-807, `design/sch_gd_708_budgeted_selection_2026-08-02.md`),
which shipped the mechanism **default-OFF**. This is the measurement that was to
decide enrollment.

⚠ Measurements anchored at `main@a1807d96`, taken in a detached worktree on the
**idle** box (load 0.7–2.4, 24 cores, no gate train holding the flock). Re-anchor
before quoting.

## Verdict up front

**Do not enroll budgeted selection as it stands.** The mechanism is sound in its
determinism argument, but the seconds→candidates contract that the caller's
budget rests on is broken in two independent places, and on the one fixture where
enrollment clearly pays, *the entire gain comes from a phase the budget does not
meter*. Two defects to file first; enrollment is cheap and low-risk afterwards,
and for one fixture it is a bug fix rather than a feature.

## The cost model is fine; the *pool* is not

`estimated_pass_seconds(n)` was calibrated in SR-801 against a bare fixed-combo
`_run_once`. Re-measured on an idle box it holds up well at both anchors — the
error is conservative (model ≥ actual) in every case:

| fixture | parts | modelled | measured `_run_once` | model/actual |
|---|---|---|---|---|
| `tps65263` | 31 | 39.1 s | 39.5 s, 40.2 s | 0.99 |
| `adp5052` | 34 | 51.4 s | 39.8 s | 1.29 |
| `solar_mcu_display` | 47 | 133.9 s | 99.3 s | 1.35 |

(SR-801's 133.9 s at 47 parts was measured under load; idle it is 99.3 s. The
kickoff's "~74 s" for `tps65263` was likewise load-inflated — it is ~40 s idle.)

So the `n_parts` curve is not the problem. The problem is that
`candidate_budget` prices **every candidate identically**, while actual candidate
cost in this pool spans ~2 orders of magnitude.

### Defect A (SR-816) — the rank-1 candidate is O(N²) and priced like the others

`_AUTO_LEVER_CANDIDATES` is 5 wide. `sorted(LEVERS, key=rank)[0]` is
**`connection_aware_orient`** — so candidate **#6** is the orient candidate, whose
gate is an O(N²) emit-and-score (`selection.py:70-77` says so explicitly, and
`ci_deselect.py:397` independently records it costing **28–45 min per emit on
`tps65263`**).

Measured on `tps65263`, cold process, one row per budget:

| budget | candidates | wall | vs stated |
|---|---|---|---|
| 39.1 s | 1 | 157.0 s | 4.0× (incl. one-time warm-up) |
| 78.1 s | 2 | 56.7 s | 0.7× |
| 156.3 s | 4 | 96.7 s | 0.6× |
| **312.5 s** | **8** | **4694.1 s** | **15.0×** |
| **625.1 s** | **16** | **7554.5 s** (2 h 06 m) | **12.1×** |

Grid candidates cost ~20 s each. Crossing from 4 to 8 candidates crosses the grid
boundary into candidate 6, and the run goes from 97 s to **78 minutes**. The cliff
sits at a fixed, knowable index, which is what makes this cheap to fix: price the
pool per-candidate, or refuse to spend budget past the grid unless it covers a
modelled orient pass.

⚠ k=16 still reports `budget_exhausted` — 16 candidates does not complete the fold
on a 31-part design. A *complete* search here is out of reach at any budget a
caller would pass.

### Defect B (SR-817) — the budget does not meter the dominant phase

`_auto_select_levers` calls `rescue_levers(spec, combo, res, ...)` (`glue.py:429`)
**after** the budgeted search returns. Its signature takes no budget parameter.
Its ladder is **9 rungs** (`power_glyph_destack`, `derake_uncross`, `host_nudge`,
`power_glyph_avoid_pierce`, `power_glyph_avoid_body_overlap`, `fb_divider`,
`stack_divider_floaters`, `derake_body_ride`, `label_outward_justify`) and each
eligible rung runs a **fresh, uncached `_run_once`** (`registry.py:1085` — the glue
entry, not `_cached_build`, so the `_BUILD_CACHE` the budget meters against does
not apply) plus `_final_frame_legibility` / `_shipped_tuple` / `_override_holds` /
`_netlist_preserved` guards.

Note this is **not** the rescue the slice-3 doc says is budget-gated. There are
two: the registry's *absolute-floor* rescue inside `select_lever_combo_registry`
**is** correctly skipped when exhausted; the glue-level `rescue_levers` is not.

Consequence on `solar_mcu_display` (47 parts), cold process:

| budget | cand | combo | lex | wall | vs stated |
|---|---|---|---|---|---|
| none (ships today) | — | *size-gated* | `(4, 10, 131, 122)` | 99.3 s | — |
| 133.9 s | 1 | `{power_glyph_destack}` | `(4, 7, 127, 113)` | 1635.2 s | **12.2×** |
| 267.8 s | 2 | `{power_glyph_destack}` | `(4, 7, 127, 113)` | 433.2 s | 1.6× |
| 535.6 s | 4 | `{power_glyph_destack}` | `(4, 7, 127, 113)` | 500.6 s | 0.93× |
| 1071.2 s | 8 | `{power_glyph_destack}` | `(4, 7, 127, 113)` | 794.1 s | 0.74× |

⚠ Only the **k=1 row is an honest cost measurement**. `_RESCUE_COMBO_CACHE`
(`registry.py:1058`) is keyed on the spec and short-circuits the entire rescue on
every later call in the same process, so k=2/4/8 are warm and understate. Any
future measurement of this must use one cold process per budget level.

This also **falsifies a stated contract**. The slice-3 doc says "the base sweep
evaluates `{}` first, so even a 1-candidate budget yields the default build". At
k=1 the registry did return `{}` — and the unbudgeted rescue then composed
`power_glyph_destack` on top. A 1-candidate budget does not yield the default
build.

Measured at k=1 on all three fixtures, the returned combo is decided by the
**rescue**, never by the metered search:

| fixture | k=1 combo | source | cold wall vs stated |
|---|---|---|---|
| `tps65263` | `{}` | rescue found nothing (tier already clean) | 157.0 s / 39.1 s |
| `solar_mcu_display` | `{power_glyph_destack}` | ladder rung 1 | 1635.2 s / 133.9 s |
| `adp5052` | `{derake_body_ride}` | ladder rung 8 | 198.7 s / 51.4 s |

Every cold k=1 row overruns its stated budget (4.0×, 12.2×, 3.9×), and in each
case the overrun is the unmetered phase.

## What enrollment would actually buy, per fixture

### `solar_mcu_display` (47) — real value, but none of it from the search

Today's size-gated emit carries **4 LETHAL** (`(4, 10, 131, 122)`). Enrolling at
*any* budget from 1 to 8 candidates gives `(4, 7, 127, 113)` — HARD 10→7, SOFT
131→127, cosmetic 122→113 — with an **identical `emit_hash 3645debab0d3` at every
budget**, all `budget_exhausted`. The fold never completed at any budget tested.

So the gain is entirely `rescue_levers`, which runs regardless of budget. Paying
8× more budget buys literally the same sheet. **The cheapest way to capture this
win is not a budgeted search at all** — it is letting the rescue run on
over-ceiling designs.

⚠ The 4 lethals are *not* cleared by any of this. That is a separate open problem
and should not be lost: a 47-part design ships today with 4 lethal defects.

### `tps65263` (31) — enrollment is a bug fix, not a re-record

Production ships `{}` (`reason: size_gate`), lex `(0, 3, 43, 30)`,
`emit_hash a17dc24ffb8b` — and **does not match its own committed golden**
(`matches_golden: false`). `tps65263.combo.json` records
`{connection_aware_orient: true}`, because `golden.select_combo` calls the
registry selector **directly, bypassing the size gate** that production obeys.

This is the class `ci_deselect.py:147` already names for
`bus_with_third_consumer` / `debug_header_cortex10` / `indicator_not_anchored` —
*"`emit_fixed(recorded) == canon` but `emit_auto != canon` — the FAST emit gate
that actually gates emit work is green against a sheet nobody receives."* For
those three the cause is a stale pre-SR-630 recorded combo. **For `tps65263` the
cause is different and structural: the size gate, which `select_combo` does not
model.**

⚠ **Enrollment does NOT close this gap** — measured, and this corrects an earlier
reading in this document's own drafting. The budgeted pick is `{}` at k=1, 2, 4,
8 and **16**, the last of those after 2 h 06 m of search; `matches_golden` is
false at every one. The fold never accepts `connection_aware_orient`, so it never
reaches the recorded combo. Enrolling this fixture leaves it diverging exactly as
it diverges today.

The repair is therefore independent of enrollment: either make
`golden.select_combo` model the size gate (so the recorded combo is what
production actually ships), or re-record the golden down to `{}` with a reviewed
diff. The first is preferable — it fixes the recorder for every future
over-ceiling fixture rather than one sheet.

⚠ `test_emit_golden_fast[tps65263]` is deselected (`ci_deselect.py:400`) precisely
because verifying it costs an orient sweep. So nothing currently gates this
fixture's emit in either frame.

### `adp5052` (34) — the genuine re-record case, and the least attractive one

Production ships `{}`, lex `(0, 2, 42, 36)`, `emit_hash f9c015db8838`, and
**matches** its recorded golden (recorded combo is `{}`).

At the *minimum possible budget* (k=1, `budget_exhausted`, 198.7 s wall for a
stated 51.4 s — 3.9× cold):

| | combo | lex | emit_hash | matches_golden |
|---|---|---|---|---|
| today | *size-gated* | `(0, 2, 42, 36)` | `f9c015db8838` | **true** |
| k=1 | `{derake_body_ride}` | `(0, 2, 42, 36)` | `581def773ae5` | **false** |

`derake_body_ride` is rung 8 of the rescue ladder — again the rescue, not the
search. So enrolling this fixture at *any* budget breaks its committed golden
while moving the serialized lex **not at all**.

⚠ That is not the same as "no benefit". The rescue gates on a strict
**legibility-tier** drop (`tier_lex`), a different lens from `_serialized_lex`; by
construction it can improve its own lens while the serialized lex holds. Judging
whether the trade earns a re-record needs the diag detectors and a render, not
the lex tuple (`dont_trust_lex_tuple_alone`, `run_diag_detectors_before_clean_claim`).

⚠ The ledger's (`ci_deselect.py:191`) predicted `joint_power_annotation` pick did
**not** appear at k=1 — that comes from the search, which never ran. Whether it
appears at k=8/16 is still open at time of writing.

### `solar_charger_pd` (68) and `solar_charger_full` (115) — cannot be enrolled usefully

`candidate_budget` is a closed form, so this needs no wall clock:

| fixture | n | est_pass | 300 s | 600 s | 1800 s | 3600 s | 4 h |
|---|---|---|---|---|---|---|---|
| `tps65263` | 31 | 39.1 s | 7 | 15 | 46 | 92 | 368 |
| `adp5052` | 34 | 51.4 s | 5 | 11 | 35 | 70 | 280 |
| `solar_mcu_display` | 47 | 133.9 s | 2 | 4 | 13 | 26 | 107 |
| `solar_charger_pd` | 68 | 399.6 s | 1 | 1 | 4 | 9 | 36 |
| `solar_charger_full` | 115 | 1892.5 s | 1 | 1 | 1 | 1 | 7 |

At 115 parts **any budget under ~63 min buys exactly one candidate**; at 68 parts,
any budget under ~13 min. Since one candidate is the `{}` grid build, budgeted
mode at these sizes degenerates to today's behaviour *by construction*. This is a
property of the cost model, not something more measurement can overturn.

Neither fixture has a committed golden (nor does `solar_mcu_display`) — the SR-801
large fixtures shipped without `canon.sch`/`combo.json`, so three of the five
over-ceiling designs are unguarded by any selection golden today.

## The finding that decides it: the metered search never decided anything

Across all three fixtures measured, at every budget tested, **the budgeted search
did not change the emitted result**. The pick was fixed at k=1 by the rescue, and
every additional candidate bought a byte-identical emit:

| fixture | parts | pick @ k=1 | deepest search | its wall | emit moved by search? |
|---|---|---|---|---|---|
| `tps65263` | 31 | `{}` | `{}` @ k=16 | 7554.5 s (12.1× stated) | **no** |
| `adp5052` | 34 | `{derake_body_ride}` | same @ k=8 | 2424.4 s (5.9× stated) | **no** |
| `solar_mcu_display` | 47 | `{power_glyph_destack}` | same @ k=8 | 794.1 s (warm) | **no** |

Every emit above is byte-identical to that fixture's own k=1 emit. The k=8 rows on
`tps65263`/`adp5052` crossed the grid→orient boundary, paid 40 and 78 minutes, and
returned the k=1 emit unchanged; `tps65263` then spent a further **2 h 06 m** at
k=16 and returned it again. Orient was evaluated and rejected every time.
`adp5052`'s ledger-predicted `joint_power_annotation` pick never appeared.

⚠ Scope: three fixtures, and **every** search terminated `budget_exhausted` — even
k=16 at 31 parts. So this establishes that the search adds nothing **within
reachable budgets**, not that a completed sweep would add nothing. Since 16
candidates does not complete a 31-part fold, "reachable" is the only regime that
exists in practice, and it is the decision-relevant one.

## Recommendation

1. **Fix SR-816 and SR-817 first.** Neither is a regression from SR-807 — SR-816 is the
   constant-cost model meeting a non-uniform pool, SR-817 predates budgeting
   entirely (the rescue was never metered). Both must be fixed before a caller's
   `lever_budget_seconds` means anything. Filed 2026-08-03.
2. **Do not enroll a default budget yet.** And when enrolling, note that a default
   budget applied naively would change the ≤30-part path too: `run_on_spec`
   routes to `_auto_select_levers(..., lever_budget_seconds=…)` whenever a budget
   is present (`glue.py:4913-4918`), and the budgeted branch **bypasses the combo
   memo and caps the search**. Enrollment must apply the budget *only* above the
   ceiling so the 99 routine fixtures keep the unbudgeted path verbatim.
3. **Split `tps65263` out as its own fix.** Its golden/production divergence is a
   live defect independent of enrollment, and enrollment provably does not repair
   it (the pick is `{}` through k=16 / 2 h 06 m). Make `golden.select_combo` model
   the size gate, so the recorded combo is what production actually ships — that
   fixes the recorder for every future over-ceiling fixture, not one sheet.
   Re-recording this golden down to `{}` is the fallback.
4. **Strongly consider un-gating the rescue instead of enrolling the search.**
   The search changed the emitted result on **no fixture at any budget tested**;
   the rescue supplied 100% of every measured gain and runs free of the budget
   either way. Running `rescue_levers` on over-ceiling designs — without a
   budgeted search — is a much smaller change with, on this evidence, the entire
   benefit. This is the recommendation that most likely supersedes enrollment
   altogether, and it is testable cheaply: it needs no budget, no cost model, and
   no changes to SR-816/SR-817.

## Traps this run paid for

- **A background probe launched from a tool call is reaped when the call
  returns.** `nohup … &` was not enough; `setsid nohup … & disown` is. And a
  recovery command containing `sleep` is rejected *wholesale* before any of it
  runs — which silently left the launcher script unwritten while `nohup`'s "No
  such file or directory" sat in a log that looked merely empty.
- **`pgrep -af … | head` truncated the probe off its own output**, which read as
  "the process died" and cost an hour. Count first, then list.
- **`_RESCUE_COMBO_CACHE` and `_BUILD_CACHE` make every row after the first in a
  process a lie about cost.** One cold process per budget level, or report only
  the cold row.
