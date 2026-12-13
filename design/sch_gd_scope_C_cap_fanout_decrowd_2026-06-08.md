# Scope C — fan cap banks out further (de-crowd small-IC decoupling)

**Class:** placement. **Evidence:** `corpus_review_2026-06-08/dual_ldo_power_tree_current.png`
— the 3.3 V caps (C1/C2/C3 around U1 MCP1700-3.3) are **stacked nearly on top of each other**,
refs/values colliding (`C1`/`C2`/`10uF`/`1uF` overlap); the 1.8 V bank (C4/C5/C6) similar.
Compare `dual_ldo_power_tree_gold.png`. Review verdict: *"the caps need to be fanned out
further like in gold."*

## Problem
A small IC (3-pin MCP1700 LDO) has few pins, so its input + output caps have little natural
column to spread along; the de-collision / `legibility_refine` spread (`refine_spread_mm=3.81`)
leaves them piled with overlapping bodies and labels. The gold fans them out along the
in/out rails with clear gaps so each cap + its caption is readable. (Same crowding shows on
bq's right side — Scope B/C overlap there.)

## Approach (deterministic, no VLM)
A **cap-bank fan-out** pass keyed off pin-inclusive non-overlap (the refine pass already has
the passive pin-inclusive non-overlap guard — it *prevents* worse overlap but does not
actively SPREAD a pre-piled bank). Options to prototype on the oracle:
1. **Rail-anchored spread**: place each LDO bank cap along its supply rail (input rail vs
   output rail) at ≥ a body+caption pitch, like the `bypass_rail` row motif but for a 2–3-cap
   small-IC bank (bypass_rail self-gates to ≥2-cap right-edge clusters → doesn't fire on the
   LDO today; extend/relax it, or a sibling pass).
2. **Spread-until-clear**: raise the effective spread for a bank whose pin-inclusive boxes
   (incl. caption boxes) overlap, cascading along the rail axis until the caption boxes clear
   — bounded by the page, gated on no new lethal/HARD.

Caption boxes must be part of the non-overlap test (the visible defect is label collision,
not just body collision) — reuse the rotated/justified text-bbox geometry from the scorecard.

## VLM role
None to drive. Optionally VLM to confirm "fanned enough / reads like gold" as an A/B sanity
check; the deterministic signal is caption-box overlap count → 0 + cap-body non-overlap.

## Anti-Goodhart + gate
- Measure the REAL defect: count overlapping cap **bodies** and overlapping **caption boxes**
  (ref/value), faithfully on the serialized artifact. Drive those to 0; don't just "spread by
  N mm" (that's the lever-is-on trap — spread only enough to clear, gated on the overlap count).
- Lex-monotone: spreading must not introduce a wire-on-body / crossing / pin-rake (a fanned
  cap whose rail now crosses a pin is a bad trade — reject). Keep other fixtures byte-identical
  (gate the pass to a piled small-IC bank; mcu/four_sided comb banks already spread).
- Success: dual_ldo cap bodies + captions non-overlapping (reads like gold);
  cosmetic/soft drops toward gold (dual_ldo cosmetic 7→3, soft toward gold).

## Effort / risk
Medium. Caption-box-aware spread is the new bit; the placement machinery (rail rows, refine
spread, pin-inclusive non-overlap) exists. Compose with Scope B (both de-crowd bq); re-measure
bq + dual_ldo together.
