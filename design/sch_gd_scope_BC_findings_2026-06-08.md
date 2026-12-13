# Scope B + C findings — comb functional fan-out (bq) + cap-bank caption de-crowd (dual_ldo)

Worktree `sch-gd-scope-bc` (off `sch-gd-decrowd`). Two composed placement levers,
both de-crowding their target fixture; measured on the SERIALIZED artifact.

## Premise check (anti-Goodhart)

- **Scope B premise CONFIRMED.** The bq25622 STAT_DRV indicator (R3 1K + D1 LED →
  +3V3, off U1.STAT/pin 10, right edge) IS stranded top-left by the generic
  cluster placer. Measured: R3/D1 land ~88.2 mm from the STAT pin in the default
  build (R3 at (129.5, 95.2), D1 at (143.5, 95.2); STAT pin at (195.6, 153.7)).
  The `pin_anchor` and `bypass_rail` detectors DELIBERATELY exclude R3 (its
  IC-side STAT_DRV net fans to D1, so it is not a pull-up) — that exclusion is
  exactly the gap Scope B fills.
- **Scope C premise CONFIRMED but RE-FRAMED.** dual_ldo's cap *bodies* do NOT
  overlap (C1/C2/C3 bodies clear in x/y). The visible defect is **caption-box
  (Reference/Value text) overlap**: 2 pairs — `[Reference] C1 × [Value] 1uF (C2)`
  and `[Reference] C5 × [Value] 100nF (C6)`. Each pair's overlap is **sub-0.5 mm²**,
  so the production scorer's `annotation_over_annotation` check DEMOTES it to a
  free COSMETIC and `score_schematic(..., detect_annotation_stack=True)` reports
  **0** — the lever-is-on trap a body-only metric would also miss. The faithful
  defect is RAW pairwise FREE_TEXT bbox overlap (what the oracle + the new
  refine-descent term count).

## Scope B — `stat_fanout` lever

Detects a status-INDICATOR motif (2-pin `R*` whose IC-side net connects EXACTLY
{R, one ≥3-pin IC, one LED/diode} + the other R net is a ≥2-member rail), then
re-places the branch beside the driving pin AFTER templates (so it sees the final
bypass-rail right-edge layout and drops the chain clear of it): R flush outboard
of the pin, +rail glyph up toward the pin row, the LED one chain-gap further
outboard (cathode→GND down), with a lateral caption hint so the LED Value strip
clears the cathode→GND glyph column.

| metric (bq25622) | default `{}` | `{stat_fanout}` |
|---|---|---|
| serialized lex (lethal,hard,soft,cosmetic) | (0,0,11,13) | (0,0,**10**,13) |
| STAT_DRV indicator stranding (mm from STAT pin) | **88.2** | **31.2** |
| caption overlaps | 0 | 0 |
| cap-body overlaps | 0 | 0 |
| faithful wire-hygiene (through/on-body+foreign-pin+cross) | 0 | **0** |

No new lethal / HARD / visual-short / wire-on-pin. Soft 11→10. The render now reads
gold-like: R3+D1 sit on the right below STAT (pin 10), +3V3 → R3 → STAT_DRV node →
D1 → GND vertical stack, no longer stranded top-left.

Intermediate dead-ends (recorded so the next session doesn't repeat them):
- Running the fanout at PLACEMENT time put R3/D1 into the band the bypass-rail
  template later fills (caps + pull-ups) → body_overlap + foreign-pin LETHAL.
  FIX: run it AFTER `apply_templates`, with an occupancy-aware drop past every
  right-edge body in the chain's lane.
- At rot-270 the LED Value text is a vertical strip the cathode→GND glyph corner
  overlaps (HARD `label_over_annotation`). FIX: a lateral annotation hint pushes
  the LED caption off the GND column (gold custom-places it left).
- Chain gap 8.89 mm crowded the STAT_DRV junction label into R3's body (HARD);
  11.43 mm opens the gap (gold keeps it open). HARD → 0.

## Scope C — `cap_caption_decrowd` lever

Adds caption-box overlap as the PRIMARY objective of the `legibility_refine`
descent (lexicographic `(caption_overlap, pin_text_soft, cost)`), so the existing
cap-nudge pass actively spreads a piled bank until its labels stop colliding —
gated on no new lethal/HARD and no rise in the exemption-free wire-hygiene family.
The term is **opt-in** (`caption_decrowd=`) AND self-gated to a layout that STARTS
with a caption overlap, so it is BYTE-IDENTICAL on any caption-clean fixture.

| metric (dual_ldo) | `{align_decaps}` (prior pick) | `{align_decaps, cap_caption_decrowd}` |
|---|---|---|
| serialized lex | (0,0,6,7) | (0,0,6,**8**) |
| caption overlaps | **2** | **0** |
| cap-body overlaps | 0 | 0 |
| faithful wire-hygiene | 0 | 0 |

No new lethal / HARD / visual-short. Soft held at 6; cosmetic 7→8 (one extra
sub-threshold graze the spread adds — the accepted report-only Tier-2 trade, same
class as the comb's soft 7→12 on four_sided). Render: the vdd_3v3 + vdd_1v8 cap
labels are now readable + non-overlapping (was a `C1`/`C2`/`1uF`/`10uF` mash).

## Composition on bq (B+C as one)

bq's bypass caps are BypassCapRail-owned (excluded from `legibility_refine`) and
bq has **0** caption overlaps in the `{stat_fanout}` build, so the caption-decrowd
override does NOT fire — B and C compose with no interaction. The selector
auto-picks **`{stat_fanout}`** for bq (C is a clean no-op there).

## Selector wiring (auto-select)

Two LAZY overrides added after the pin_anchor bus override, each gated to its
fixture's trigger so the other 6 fixtures skip the extra build:
- `stat_fanout`: fires only when `_has_indicator_motif(spec)` (the LED+R off a
  status pin). Accept gate: lethal/HARD held, faithful overlay+crossing held,
  exemption-free wire-on-pin/-body family held.
- `cap_caption_decrowd`: fires only when the chosen build STILL has an
  overlapping caption pair (`_serialized_caption_overlaps > 0`). Accept gate:
  strict caption reduction + the same lethal/HARD/visual-short/hygiene holds.

Auto-selected combos (modified selector):
- bq25622 → `{stat_fanout}`  (was `{}`)
- dual_ldo → `{align_decaps, cap_caption_decrowd}`  (was `{align_decaps}`)
- crystal_load/rotated, four_sided, mcu, opamp, signal_bus → UNCHANGED.

## _GD_FLOOR

Lethal/HARD (the asserted slots 0,1) stay `(0,0)` on both fixtures → the scorecard
ratchet test passes WITHOUT a floor change. Soft/cosmetic (report-only slots 2,3)
moved: bq soft 11→10 (improved), dual_ldo cosmetic 7→8 (the spread's accepted
trade). Both verified by `test_sch_gd_does_not_regress_toward_gold` (2 passed).

## Byte-identity (the other 6)

`stat_fanout=True` is byte-identical on all 7 non-bq fixtures (no indicator motif
→ no-op). `cap_caption_decrowd` is byte-identical in the DEFAULT path on all 8 and
is only auto-selected for dual_ldo. The other 6 fixtures' auto-selected combos are
unchanged (the lazy overrides are trigger-gated). crystal_load_caps is
PRE-EXISTINGLY nondeterministic in soft/cosmetic (id()-ordered placer); its stable
hash matches baseline.

## Residuals

- dual_ldo reads cleaner (labels separated) but is not yet fully fanned ALONG the
  in/out rails like gold — the caps stay clustered around the small 3-pin LDO; the
  caption-clear spread is the measurable win, rail-anchored fan is a further step.
- bq STAT branch lands on the right but the STAT_DRV junction still carries a net
  label (the U1↔R3 hop is long → label, gold does the same); cosmetic.
