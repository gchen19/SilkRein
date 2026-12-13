# Scope B — relax comb placement to fan a functional sub-cluster to its IC pin

**Class:** placement. **Evidence:** `corpus_review_2026-06-08/bq25622_charger_current.png` —
the **STAT_DRV indicator** (D1 LED + R3 1K to +3V3) is stranded **top-left**, far from U1,
with a long STAT_DRV wire down to pin 10 (STAT, right side). The R1/R2 I2C pull-ups sit
bottom-right near their pins, but the LED branch does not.
Review verdict: *"should have handled a better fanout pattern on the right side so that the
LED + resistor to STAT_DRV could have been placed on the right side of the BQ25622.
Therefore, the combing planner needs to relax placement more."*

## Problem
The comb planner re-places **decap banks** into pin-adjacent lanes, but leaves NON-decap
functional motifs (an indicator: series-R + LED off a status pin) to the generic cluster
placer, which strands them. STAT_DRV's natural home is **beside U1.STAT (pin 10, right
edge)** — a short fan: `U1.STAT → R3 → D1 → +3V3`, placed on the right with the I2C pull-ups.
Today it floats top-left → a long sweeping STAT_DRV wire (cosmetic + reads disconnected).

## Approach (deterministic, no VLM)
Generalize the comb's pin-adjacency from "decaps only" to a **functional sub-cluster anchor**:
a small motif whose anchor part connects a single IC SIGNAL/STATUS pin (here R3 on STAT_DRV,
the same point-to-point shape `pin_anchor` already detects) is placed flush outside that pin,
and its chained companion (D1) + rail (+3V3 glyph) fan OUTBOARD on that pin's side — a short
lane, like a comb tooth but for a 2–3-part indicator instead of a decap.

- Reuse the `pin_anchor` detection (2-pin R, one net = {R, one ≥3-pin IC}) to find the anchor
  (R3↔U1.STAT). Then place the LED + supply glyph in the anchor's outboard lane (the
  `detour_anchor` short-ideal-star idea, but pin-anchored + chained like the comb).
- "Relax placement more" = let this motif claim space on the IC's pin side even though it is
  not a decap and not on a power rail — the comb's lane machinery already does outboard
  placement + rails; extend the candidate set to status/indicator motifs.

## VLM role
None to drive. Optionally VLM to *confirm* the right-side fan reads better than the stranded
top-left (a quick A/B), but the deterministic win (shorter STAT_DRV wire-tree span +
indicator beside its pin) is measurable without it (reuse `_max_wire_tree_span` / the
detour-span proxy from the bend-penalty work).

## Anti-Goodhart + gate
- Trigger only on a real indicator motif (series-R + LED/component off ONE IC status pin) —
  not any 2-pin part. Measure the win as a wire-tree-span drop on that net (long→short) AND
  no new lethal/HARD/visual-short/wire-on-pin.
- bq is BypassCapRail-owned for its caps; this motif is independent of that (it's the LED
  branch, not a bypass cap), so it composes. Keep other fixtures byte-identical (only bq has
  an indicator motif on the corpus).
- Success: bq's STAT_DRV indicator lands beside U1.STAT (right), short fan; cosmetic drops
  toward gold (bq cosmetic 12→ closer to gold 3); no regression elsewhere.

## Effort / risk
Medium. Reuses pin_anchor detection + comb lane placement; the new part is generalizing the
motif (indicator vs decap) + chaining the LED. Interacts with Scope C (bq cap fanout) — both
de-crowd bq; do them together and re-measure bq as one.
