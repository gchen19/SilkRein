# place_intent as default — investigation & negative result (2026-06-21)

## Goal
Make `build_project(place_intent=…)` (the datasheet-intent placement refine,
`refine_objective="intent"`) the **default** for recipe builds, with golden
regen. Shipped opt-in at `60228bb` (bq 0.738→0.791, adp5052 +0.027, tps25810
+0.004 on the intent rubric).

## What the attempt uncovered (3 real regressions, not goldens)
Flipping the default and running the full recipe-build sweep (229 tests) failed
7, in **three distinct classes**, none a stale snapshot:

1. **DRC.** `tps61235_split` → a real clearance violation: intent-refine moved
   C3's VOUT pad 0.05 mm from a **locked GND split-plane pour tie** (stamped
   after placement; the placer is blind to it). Power netclass needs 0.15 mm.
2. **Figure fidelity.** `tps61235_fig39` mean angle error 3°→6° (and a derive
   test 12°→14°): the refine walks parts off the datasheet-figure angles that
   `side_hint`/`datasheet_ref` place them on.
3. **Orientation/arrangement.** placement_suite M3 0.909 / M4 0.833 on bq +
   tps61235.

## The figure-anchor reconcile (built, measured)
Added a **seed-displacement regularizer** to the intent objective
(`intent_anchor_w`, `_seed_anchor_penalty` in `board_placer.py`): penalize each
part's drift (position + rotation) from the figure-faithful cascade seed, so the
refine keeps the figure and takes only gains that don't move parts off it.

At **w=0.2** this fixed 6 of 7 failures — DRC clean, fig39 6°→1.78°, M3/M4
restored, island spines restored. Genuinely good for those axes.

## The blocker that killed it (the 7th failure)
`test_orientation_improves_hot_loop_grade`: intent placement **degrades the real
commutation-loop inductance reduction** on bq, the flagship switcher:

| anchor w | hot-loop inductance reduction | intent-rubric gain |
|---|---|---|
| 0.0 (free) | 14.6 % | large |
| 0.2 | 14.6 % | moderate |
| 0.5 | 26.8 % | small |
| 1.0 | 34.0 % (> 32.5 % HPWL baseline) | ~0 (adp5052 +0.002) |

**There is no anchor weight that both protects the real hot loop and delivers a
meaningful intent gain.** Low anchor → the rubric "gains" by moving hot-loop
parts in ways that *wreck* the real loop (32.5%→14.6%). High anchor → the loop is
safe but intent ≈ the cascade seed, so there's no benefit. The intent rubric's
own loop term went *up* (0.55→0.62) while the real loop got *worse* — the proxy
is **anti-correlated with the real outcome** in exactly the regime where it
claims to improve.

## Conclusion (negative result)
**Intent-as-default is unsound at any anchor weight.** Optimizing the
`score_datasheet_intent` rubric trades against real quality measures it is
supposed to capture (DRC clearance, datasheet-figure angle, and most
importantly commutation-loop inductance). This is the project's recurring
PROXY≠OUTCOME lesson, now demonstrated for placement (cf. the routability
sensitivity finding: "C moves the rubric most, routability least").

**Decision: keep `place_intent` opt-in** (reverted to `60228bb`). The rubric is
fine as a *descriptive* score and the opt-in refine is available for
experimentation, but it must not be the default placement optimizer. A future
"safe intent" would need the refine to gate on the **real** loop inductance
(a hard non-worsening tier like the existing `gap_floor`/`overlap_ceil`), not on
the rubric — and even then the benefit looks marginal once loop + figure + DRC
are all protected.

## RESOLUTION (2026-06-21) — the real-loop gate closes it; default flipped
The "don't redo" note below pointed at the fix, and it works. Added a **hard
real-loop gate** to the intent refine: `intent_objective.hot_loop_inductance_nh`
(the same `mounting_loop_inductance` the recipe grader uses, with constant
cap_to_via/plane_depth so it's a faithful *relative* bound) + a non-worsening
tier in `_refine_once` (`intent_loop_gate`) alongside the existing
`gap_floor`/`overlap_ceil`. The refine now never accepts a move that raises the
hot-loop inductance above the cascade seed.

This **breaks the anchor-only tension**: the gate protects the loop
*independently*, so the low figure-anchor (w=0.2, which fixes figure+DRC but
alone tanked the loop to 14.6%) can be used while the loop stays safe.

Config = figure-anchor (0.2) **+** real-loop gate, measured:

| signal | HPWL baseline | intent default (anchor+gate) |
|---|---|---|
| bq hot-loop reduction | 32.5 % | **41.9 %** (gate ⇒ ≥ seed) |
| bq placement score | 0.738 | **0.758** (+0.020) |
| adp5052 placement score | 0.716 | **0.728** (+0.012) |
| tps61235 fig39 angle | (n/a) | **1.78°** (≤ 3°) |
| tps61235_split DRC | 0 | **0** |

**Default flipped to `place_intent=True`** for recipe builds
(`_INTENT_ANCHOR_W=0.2`, `intent_loop_gate=True` wired in `build_project`).
Full recipe-build sweep + solar_charger regression: **263 passed, 0 failed**.
Comparison/isolation tests that measure a *different* mechanism (intent_ref
realizer, datasheet_ref extracted placement, SYS-vs-SW anchoring) opt out with
`place_intent=False`. `place_intent=False` remains the HPWL opt-out.

**Still to run before merge:** the `@freerouting` routability capstones
(m5_routability; need FR 2.2.4 + Java 25) — placement shifted, so re-confirm the
routed-floor capstones.

## Don't redo
- Don't flip `place_intent` default without a real-loop-inductance guard in the
  refine; the rubric alone Goodharts the loop. (Now in place: `intent_loop_gate`.)
- The seed-displacement regularizer is correct but insufficient *alone* (protects
  figure/DRC, not the loop) — it needs the loop gate. The pad-aware-stamping idea
  was unnecessary — the regularizer already prevents the tie collision by keeping
  parts near the seed.
