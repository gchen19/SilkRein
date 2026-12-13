# sch_gd — SCOPE: de-crowd annotations / net-labels on a pin-anchored bus column

**Date:** 2026-06-08  **Status:** scoped, NOT started (follow-up to the P1 pin_anchor
bus override, commit `59f0388`).

## The issue (user-observed on the P1 win)
The P1 bus override stacks a signal-resistor bus into one pin-order column
(`signal_bus`: R1-R4 flush, in pin order — the alignment win). But the tight column packs
each resistor's **Reference + Value + the per-net labels** into a narrow band, so they
**overlap each other and adjacent symbol bodies / parts**, and the topmost label rides the
subsheet title bar. This is the report-only cosmetic rise the P1 work documented
(signal_bus cosmetic 5→9; the aligned bus is electrically + faithfully clean, lethal/HARD/
overlay/crossing all 0 — the defect is purely label legibility). See the rendered pair
`renders/sch_gd_pin_anchor_bus_20260608/signal_bus_{BEFORE_orient_scatter,AFTER_pin_anchor_bus}.pdf`.

It is NOT specific to signal_bus — any time the bus override (or the comb) packs parts
into a dense lane, the refs/values/net-labels crowd. The alignment win is correct; the
labels need their own pass.

## Why it's separate from P1
P1's contract was the **placement** alignment (where the resistors sit) + staying
electrically/faithfully clean. Annotation/label placement is a different actor
(`serialize` / a label-de-crowd refine pass), and forcing it into P1 would have coupled two
concerns. The cosmetic slot is Tier-2 / report-only precisely so a placement win can ship
ahead of the label cleanup.

## Scope (next exercise)
1. **Measure** the crowding deterministically: which scorer terms fire on the AFTER bus
   column — `label_over_pin_text` / `wire_over_pin_text` / `label_over_annotation` /
   ref-value overlap / label-over-foreign-body. Confirm they account for the 5→9 cosmetic
   delta. (Gold's signal_bus is cosmetic 1 — that's the target.)
2. **Relocate refs/values** of a pin-anchored bus column to the OUTBOARD side of the
   column (away from the bus wires + pin tips), and stagger the net-label drops so D0-D3 /
   D0_T don't stack on one x. Reuse the existing label-de-crowd machinery
   (`legibility_refine` net-label de-crowd phase; `power_glyph_refine` is the analogous
   stub-relocator) rather than a new pass if possible.
3. **Keep the subsheet title bar clear** — the topmost column label must not ride it
   (a band-top keepout in the cluster placer).
4. **Gate**: cosmetic drops toward gold's 1 with NO regression in lethal/HARD/overlay/
   crossing/faithful family; the OTHER 7 fixtures byte-identical (the cleanup must self-gate
   to the crowded-bus case, like every other lever). Generalize the fix so it also helps the
   comb's dense lanes (four_sided soft 7→12, mcu) — those carry the same label crowding.

## Anti-Goodhart
Measure real label legibility (overlap counts the scorer already has), not "labels moved."
The pass must not trade a label-overlap fix for a wire crossing / body-cut / a worse rake —
the same lex-monotone discipline the orient/comb overrides use.
