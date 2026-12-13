# sch_gd — toy-corpus gap review + proposed new fixtures (2026-06-08)

Scoped review against the five `sch_gd_scope_{A..E}_2026-06-08` planning docs on
`sch-gd-decrowd`. Question asked: *do the hand-wired fixtures cover a good stretch,
or should we construct more to hand-wire?*

## Coverage of the current 8 corpus fixtures (+ signal_chain spec-only)

| fixture | primary problem class | scope it drives |
|---|---|---|
| crystal_rotated | rotated-oscillator wire-on-body + inter-net crossing | **A** |
| bq25622_charger | asymmetric body, multi-side decap, LED indicator branch | **B**, C (dense QFN) |
| dual_ldo_power_tree | small-IC cap-bank crowding, multi-cluster handoff/ports | **C** |
| opamp_inverter | feedback wire-vs-label, external port labels | **D** |
| signal_bus_crossing | coupled-pair bus at cluster boundary | **E** |
| four_sided_chip | 4-side QFN decap rotation + channel separation | decrowd |
| mcu_quad_decoupling | Y-aware comb decap placement | decrowd |
| crystal_load_caps | tight critical 3-part cluster | placement floor |
| signal_chain_3block | R12 flow-order (spec-only, no gold) | flow-order |

**Read:** strong as *isolators* — one clean primary per scope. The gap is not
"another isolator"; it is the **anti-Goodhart negative space** every scope doc
promises to defend but the corpus can't currently exercise.

## The three structural gaps

1. **No decoy / negative fixtures.** Every scope's gate is "keep other fixtures
   byte-identical" — that catches cascade, not *specificity*. Nothing proves
   B/C/E *withhold* when they should. For the taste heuristics (D, E) a decoy is
   the only honest gate.
2. **D and E rest on one positive each** (one opamp, one signal_bus). A heuristic
   tuned to a single instance is overfit; each needs ≥1 structurally-different
   positive.
3. **No composition fixture.** B+C compose only *accidentally* on bq; A's flip-to-0
   is *gated* on B/C/E. Nothing is built to put two pressures in real competition
   and test the lex-monotone gate under load.

## Proposed fixtures (prioritized; each is hand-wireable from a small spec)

Priority = how much it de-risks the *encoded* heuristic vs. its hand-author cost.

### P0 — decoys (cheapest, highest anti-Goodhart value)

**1. `bus_with_third_consumer` — E negative.**
Same MCU→Rseries→DAC 4-bit bus as signal_bus, but each Di *also* fans to a test-point
/ header pin (a third consumer). E1's "point-to-point, no third consumer" test must
**not** fire → gold keeps the labeled bus (P1 layout), does **not** merge+mirror.
*Gold asserts:* aligned bus + exposed labels is CORRECT here. Proves E's trigger is
strict, not "any adjacent-pin pair."

**2. `indicator_not_anchored` — B negative.**
A series-R + LED that is NOT hung off a single IC status pin — it's a power-rail
indicator (R from +3V3, LED to GND, no IC pin). Superficially the same 2-part motif
B detects, but it has no IC anchor → B must leave it to the generic placer.
*Gold asserts:* the rail indicator sits at the rail, not fanned to a pin. Proves B's
pin-anchor trigger doesn't grab any series-R+LED.

**3. `same_net_doubled_wire` — A positive control (must stay 0 lethal).**
A net deliberately drawn with a doubled/redundant same-net wire and a wire crossing
its *own* connected body. A's faithful detector must score these **cosmetic, not
lethal** (the own-body + same-net exemptions). Proves the lethal promotion doesn't
over-flag — the failure mode that would make A's gate unusable.

### P1 — second positives for the thin taste scopes

**4. `diff_pair_mirror` — E second positive (different mirror axis).**
A differential signal pair (e.g. driver → two series R → receiver, INP/INN) where the
gold mirrors across the **horizontal** axis to keep the pair symmetric, vs signal_bus's
vertical-stack mirror. Forces E2's `half[]`-recompute on the other axis and proves the
"one coupled system" call generalizes past a 4-bit parallel bus.

**5. `i2c_bidir_ports` — D second positive (direction ambiguity).**
An I²C peripheral with SDA/SCL leaving the sheet. These are **bidirectional** — D3's
"derive in/out from pin electrical type" must emit a bidir port shape, not guess
input or output. Plus a power-input port (VDD) vs a signal port, so D must distinguish
port *classes*, not just direction. Directly stresses the part of D that opamp (clean
in vs out) cannot.

**6. `mosfet_gate_drive` — B second positive (active 3-terminal motif).**
A low-side N-MOSFET driven from one MCU GPIO via a gate R, with a pull-down — a
functional sub-cluster anchored to one IC pin, but the anchor part is a **transistor,
not an LED**. Proves B generalizes "indicator motif" → "functional motif off one pin"
rather than overfitting to series-R+LED.

### P2 — composition + scale

**7. `regulator_with_fb_and_indicator` — B×C×E composition.**
A switching/LDO regulator with (a) a fanned input/output cap bank (**C**), (b) a
feedback divider tapping the FB pin (**B**-class functional motif), and (c) a power-good
LED indicator (**B**). One IC, three competing placement pressures on the same right
edge. Tests the lex-monotone gate when B and C want the *same* outboard lane — the
interaction the docs only see accidentally on bq.

**8. `dual_ic_star_ground` — centralized-GND / split-return.**
Two ICs sharing a single star-ground node (the recent `comb_centralized_gnd` work +
the deferred AGND/PGND split). Gold shows one GND meeting-point, not scattered glyphs.
Exercises the centralized-GND comb on a topology distinct from the single-IC decap
fixtures it was tuned on.

## What I'd skip (out of scope for sch_gd as framed)

- **Hierarchy / cross-sheet sheet-pins** — `suite_e_cross_sheet` is DEFERRED; a
  single-sheet corpus shouldn't grow a hierarchy fixture until that scope reopens.
- **High-pin connectors / 40-pin headers** — real, but a *scale* problem closer to
  solar_charger than a taste/correctness isolator; validate there, not via a toy.

## Suggested sequencing

1. **P0 decoys first** — three cheap spec-only fixtures (no gold needed for #1/#2 if
   the assertion is "byte-identical to the labeled-bus / generic-placer output";
   #3 needs a tiny hand-wired gold). They make A/B/E's gates honest *before* the
   heuristics land, which is the right order (you want the negative control to exist
   when you flip the trigger on).
2. **P1 second-positives** alongside D and E implementation — one extra gold each.
3. **P2 composition** last, as the integration check once B/C/E are individually green.

Hand-author cost: P0 ≈ low (2 of 3 are decoys, assertion is "don't fire"); P1 ≈ one
gold each; P2 ≈ the two most expensive (richest topologies) — defer until needed.
