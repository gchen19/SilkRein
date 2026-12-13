# bq25622 LED-cluster + the placement-pass beachhead — findings (2026-06-01)

**User ask:** bq25622 should NOT split the LED (D1+R3, off U1's STAT pin) into a
separate `led` cluster far from the charger — keep them together (gold does).

**Outcome: the grouping fix is correct and well-scoped, but realizing it cleanly is
PLACEMENT work — it cannot ship as a standalone grouping change without violating the
lethal/HARD=0 + no-wire-through-body bar. Reverted; this doc captures the path.**

## The grouping heuristic (prototyped, reverted)

`grouping._merge_support_blocks`: merge a SUPPORT-ONLY block — every member a ≤2-pin
part (R/C/L/D/LED; no multi-pin IC) — into the block it shares the most nets with, and
propagate to `part.subsystem` (so the serializer's box/keepout matches). Measured to
fire on EXACTLY ONE corpus fixture — bq's `led` (D1+R3) → `charger`:

| fixture | blocks | support-only block? |
|---|---|---|
| bq25622 | charger, **led** | led (D1,R3 both 2-pin) → merges |
| signal_bus | mcu, dac | both have an 8-pin IC → no |
| dual_ldo | vdd_3v3, vdd_1v8 | both have a 3-pin LDO → no |
| signal_chain_3block | sensor, gain, adc | all have a ≥3-pin IC → no |
| (5 single-block fixtures) | — | nothing to merge |

So the merge is cleanly scoped (no cascade beyond bq). The visible result is the desired
ONE `charger` box containing U1 + caps + R1/R2 + D1/R3 (render:
`renders/sch_gd/bq-led-merge-2026-06-01/`). **But the resulting layout is broken:**

## Why it can't ship — the merged single cluster doesn't place/route cleanly

bq merged → 1 block. Deterministic (4/4 runs identical) regressions vs the clean 2-block
default:
- `light lethal = 1` (a short), `collinear_wire_overlap = 2`, `wire_over_foreign_pin = 1`,
  and `wire_through_body = 1` (a GND wire reaches C2.2 THROUGH C2's body — the Task-C
  own-body class). The serialized lex shows `(0,0,…)` because the scorer DEMOTES
  wire-through-own-body to a cosmetic `structural_pin_label` — gate-blind; caught only by
  the geometry detectors / the absolute scaffold invariants.

Two root causes, both placement:
1. **Single-block mode drops the band-seeder.** `glue` only band-seeds when
   `len(plan.blocks) > 1`; a single block keeps each part's spec `at_mm`. bq's hand-set
   seeds are poor — only the 2-block band-seeder rescued them. **Verified:** forcing the
   band-seeder on the merged 1-block bq clears the lethal short + collinear + foreign-pin
   (light_lethal 1→0, collinear 2→0, foreign 1→0). So a *band-seed-on-merge* signal
   (band-seed when a merge collapsed a multi-subsystem design) fixes 3 of the 4.
2. **The residual `wire_through_body=1` at C2 persists even band-seeded** — it's a
   routing/repair issue, not seeding. C2.2 (GND) gets reconnected through C2's own body
   because, in the dense merged cluster, C2's outward approach side is blocked and the
   own-body-aware `_repair_floating_pins` (Task C) falls back through the body. Needs the
   repair generalised and/or C2 placed with a clear outward side.

## The path (the placement pass, Task 10 — first concrete slice)

To deliver clean bq-one-cluster:
1. `_merge_support_blocks` (done, scoped) +
2. **band-seed-on-merge**: add a signal to `LayoutPlan` that a support-merge collapsed a
   multi-subsystem design, and have `glue` band-seed that single block (verified to clear
   the short/collinear/foreign). bq-only cascade. +
3. **own-body repair for C2**: generalise the Task-C outward-approach repair so a 2-pin
   cap in a dense cluster never has its own pin reconnected through its body (→
   wire_through_body 0). This is the harder, placement-coupled piece.

Steps 1–2 are bounded (bq-only). Step 3 is the routing/repair work that makes it pass the
absolute invariant. Together they ARE the start of the legibility-aware placement pass —
the same root as the opamp wire-overlap and the power-glyph orientation (all
placement-caused).

## UPDATE 2026-06-01 — slice 1 SHIPPED to WIP; slice 2 (C2) designed

- **Step 1+2 (support-merge + band-seed-on-merge) IMPLEMENTED + verified** on branch
  `sch-gd-placement-wip` (1 commit on `sch-gd-flow-order`@d39e0ed; KNOWN-RED, bq wtb=1).
  grouping `_merge_support_blocks` + `LayoutPlan.merged_support` → glue band-seeds the
  merged single block. Clears bq's lethal short + collinear + foreign-pin (3/4,
  deterministic). Only bq affected corpus-wide.

- **Step 3 (C2 decap-off-path) — design, with dead-ends ruled out (the valuable part):**
  Exact geometry: C2 is a VERTICAL cap (C2.1=VBUS top, C2.2=GND bottom); the VBUS trunk
  drops vertically at x=199.4, taps C2.1, then runs STRAIGHT DOWN THROUGH C2's body (past
  the GND pin) to the horizontal run to C1. So:
  - ❌ **Naive pre-route placement nudge** (shift cap off the straight P_c→other-member
    segment) MISSES C2 — the straight U1/18→C1 segment doesn't cross C2; only the router's
    ORTHOGONAL (vertical-then-horizontal) trunk does. Predicting that pre-route =
    re-implementing the router. Don't build the straight-segment heuristic.
  - ❌ **Naive post-route cap shift** orphans C2's pin connections (old trunk wire dangles;
    C2.1/C2.2 unhooked) → needs a per-net re-route, not just a `replace(at_mm=…)`.
  - ✅ **Two viable designs:** (i) ROUTER-side — when a same-net trunk must pass a *member*
    cap that is in `small_2pin`, tap the pin and dogleg the continuation AROUND the body
    (the trunk currently starts at C2.1 on the body edge and is not penalised for
    continuing through); (ii) POST-route — detect the cut, drop net N's wires at the cap,
    nudge the cap perpendicular, re-route net N. Insertion point for a placement nudge is
    `glue.run_on_spec` after the decap de-collision (`_spread_decoupler_caps` /
    `_evict_decaps_from_pin_field`, ~line 1351, operating on placed `parts` pre-route);
    for the router approach it's the per-net hop router's member-body obstacle handling.
  - **Validation:** bq wtb→0 AND no new wtb on the other 7 fixtures + signal_chain_3block;
    full gate. Each cycle = a build + the ~20-min gate, so this is an iterative
    multi-step effort, not a one-shot — budget a focused session.

## UPDATE 2 (2026-06-01, deeper) — the C2 defect is ROUTING-inherent, not refine-induced

Built the router-side path (the user's choice) and instrumented it. Corrected diagnosis:

- **The cut is NOT created by `refine_for_legibility`.** Measured `_run_once(bq,
  legibility_refine=False)` → **wtb=1** (refine OFF still cuts C2). So the band-seeded
  VBUS routing ITSELF leaves the defect; refine doesn't cause it.
- **A `refine_for_legibility` accept-gate guard was added anyway** (correct hardening):
  it rejects a nudge that INCREASES the raw `detect_wire_hygiene` defect total
  (wtb + wire_on_body + collinear + over_foreign — the lex-blind geometry defects) vs a
  running baseline, reusing `_score`'s serialized artifact (no predicate mismatch — an
  earlier `segment_enters_bbox_interior` version false-positived on crystal_rotated's
  Cvcc graze). This stops refine from EVER manufacturing a body cut. But for bq it can
  only SHUFFLE the inherent defect: refine ON → **collinear=1**, refine OFF → **wtb=1**
  (sum stays 1). So the guard doesn't make bq pass — fix the routing upstream.
- **Root: the band-seeded C2 sits on the VBUS trunk (VBUS={U1/18,C1/1,C2/1}).** C2 IS in
  `small_2pin` (a router obstacle), yet a same-net VBUS segment ends up through its body.
  Remaining fix: (i) the VBUS trunk doglegs around C2's body when tapping C2.1, or
  (ii) band-seed C2 off the U1/18→C1 trunk line. Both routing/placement work.

**Net:** band-seed-on-merge (slice 1) delivers the one-cluster layout (the user's ask),
but bq carries ONE inherent VBUS-routing raw-defect on C2 that fails the absolute
no-wire-through-body / no-collinear scaffold invariant — eliminating it is the deep
router/placement piece (the cluster-autoplacer cascade). The refine wtb-guard is a keeper
regardless. WIP `sch-gd-placement-wip` holds band-seed + the guard; `sch-gd-flow-order`
stays green.
