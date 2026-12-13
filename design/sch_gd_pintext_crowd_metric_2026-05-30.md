# sch_gd — the metric-eyeball gap was NOT density. It was pin-text-crowding blindness.

**2026-05-30, session 3.** This CORRECTS the root cause in
`sch_gd_metric_eyeball_gap_2026-05-30.md`, which proposed adding a DENSITY /
crowding term. Measurement refuted that hypothesis and located the real cause.
Shipped a metric-only fix. Branch `schematic-gd`, gate green (302 passed).

## What the prior doc claimed (and why it was wrong)
Prior hypothesis: `area_weighted_legibility_cost` scores OVERLAPS not CROWDING;
gold is legible because it SPREADS parts out (whitespace), ours is illegible
because it CRAMS them; fix = a density term that penalizes low whitespace-per-
element. Clincher cited: four_sided refine 3.31 ≈ gold 0.32, "two near-zero
costs, opposite legibility."

**Refuted by measurement (`scripts/density_probe_20260530.py`).** I computed
body packing ratio, nearest-neighbour gaps, all-pairs whitespace, and solid-
glyph packing for all 8 × {default, refine, gold}. Result: **GOLD is DENSER /
TIGHTER than our output, not sparser** —
- `body_pack_ratio`: bq gold 0.192 vs refine 0.116; mcu gold 0.087 vs 0.050;
  signal_bus gold 0.092 vs 0.046. Gold packs bodies tighter.
- `body_nn_gap_mean`: bq gold 8.2 mm vs refine 12.7 mm; four_sided gold 9.4 vs
  11.3. Gold's parts sit CLOSER together.

A density-penalty term would have scored GOLD WORSE than our output — exactly
backwards. (Consistent with the R1 NO-GO finding that a position-only congestion
proxy was ~identical ours/gold.) The "crammed vs spread" framing is wrong at the
body level: gold clusters net-related parts tightly (the known hand-wired
finding) — tightness is GOOD when it's the right parts.

## The real root cause (measured, `scripts/pintext_crowd_probe_20260530.py`)
The visible four_sided "smear" is decoupling caps + VCC glyphs + "100nF" value
annotations piled onto the IC's pin NUMBERS/NAMES. Gold pushes the same 4 caps
~2× further out so the pin text breathes; ours leaves them against the pins.

The metric is **BLIND to this**:
- The scorer (`_classify_pair`) classifies `pin_text × {label, wire}`
  (LABEL/WIRE_OVER_PIN_TEXT) but lets `pin_text × {body, power_symbol,
  free_text}` fall through to `None` (Unclassified).
- `area_weighted_legibility_cost`'s raw scan excludes `PIN_TEXT` from
  `_RAW_SOLID_KINDS`.
- So a VCC glyph / value annotation / foreign body landing on pin text scores 0.

**Foreign-glyph-over-pin-text overlap area (excluding same-symbol/inherent):**

| fixture | default | refine(old) | GOLD |
|---|---|---|---|
| bq25622 | 11.66 | 11.66 | **0** |
| crystal_rotated | 6.05 | 6.05 | **0** |
| dual_ldo | 14.32 | 14.32 | **0** |
| four_sided | 9.79 | 9.79 | **0** |
| mcu | 3.69 | **8.25** | **0** |
| opamp | 4.65 | 4.65 | **0** |
| signal_bus | 10.50 | 10.50 | **0** |

**GOLD = 0 on all 8 — a perfect discriminator.** The missed portion is
`power_symbol` (four_sided, mcu) and `free_text`/value annotations (bq,
crystal_rotated); the `label` portion was already counted (LABEL_OVER_PIN_TEXT).
Note mcu: power_glyph_refine, steered by the BLIND metric, ROTATED a VCC glyph
ONTO pin text (3.69→8.25) and the metric rewarded it.

The internal `pin_text × pin_text` QFN pile (74.6 mm²) is IDENTICAL in all three
— inherent to the symbol, correctly NOT the differentiator.

## The fix (metric-only, `legibility.py`, commit 0d27c64)
Added **source (2b)** to `area_weighted_legibility_cost`: count `pin_text ×
{body, power_symbol, free_text}` overlaps by area, weight
`pin_text_crowd_weight = 2.0` (== LABEL_OVER_PIN_TEXT — pin-text legibility
severity, area-scaled), with a same-symbol exemption via `_symbol_owner` (uuid
prefix before `/pin/`, `/prop/`, or the bare body uuid). Labels/wires excluded
(already counted via source 1). `seen_pairs`-guarded against double counting.

**Metric-only — does NOT touch the scorer or the lex tuple.** So the accept
gate, the scorecard, and the "all 8 lethal/HARD=0" correctness property are
untouched. `IncrementalScorer` stays byte-identical because it delegates the
area-cost to the same (now-corrected) function on the mutated pool.

## Results (gate 302 passed; `measure_pgr_default_20260530.py`)
- **Metric is now honest.** four_sided refine 3.31 (fake "fixed") → **14.26**
  vs gold 0.32 — the fake win is gone; the residual is correctly flagged.
- **mcu regression eliminated.** The honest oracle now REJECTS the glyph-onto-
  pin-text move: refine pin-text crowd held at 3.69 (was 8.25); cost +0.04
  (honest no-op — mcu is placement-saturated).
- **four_sided got a real (small) improvement.** With pin-text crowd in its
  oracle, power_glyph_refine's existing rotation lever cleared 2 of 5 glyph-on-
  pin-text overlaps (9.79→5.47 mm²). Visible in the render (left VCC glyph off
  the pin band) but marginal — the rest is placement-bound.
- **All 8: lethal/HARD/SOFT held, cost drops monotonically** (dcost +0.04 to
  +97.94). No fixture regresses. ~unchanged build time (pin-text scan is cheap).

## Consequence (the honest conclusion)
Most of the residual pin-text crowding is **placement-bound**: a serializer pass
can rotate a power glyph off the pin band but can't push a decoupling cap 2×
further from its IC. The honest metric now SHOWS this (our outputs score 5–14
mm² of pin-text crowd that gold scores 0) instead of hiding it behind a fake
overlap-cleared win — correctly routing the work to the placement track
(`solve_layout`: cap-to-IC spacing), not the serializer. See
`sch_gd_placement_scout_2026-05-30.md` for the (killed) placement attempts.

## Process note
Measure, don't predict — again. The density hypothesis was plausible, cited a
real clincher (3.31 ≈ 0.32), and was WRONG; ten minutes of `density_probe`
killed it before any code. The pin-text-crowd cause was then nailed with a
gold=0-on-all-8 discriminator before touching `legibility.py`.

Scripts: `density_probe_20260530.py` (refutes density),
`pintext_crowd_probe_20260530.py` (the gold=0 discriminator),
`breakdown_probe_20260530.py` (per-kind cost decomposition),
`render_triples_20260530.py`, `measure_pgr_default_20260530.py`.
