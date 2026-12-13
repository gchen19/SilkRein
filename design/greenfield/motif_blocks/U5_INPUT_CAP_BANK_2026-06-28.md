# U5 +5V input-cap staircase → clean comb (named-rail decap bank)

**Branch:** `greenfield-sch-motifs` · files: `experiments/greenfield_sch/motif_blocks.py`
(`synth_decap_array`, `_bond_edge_pins`, `_band_extent_x`, `_clear_array_origin`) +
`_eval_corpus.py` (band strategy, `_bank_refs`). Eval: `_eval_corpus.py oracle`.

## Symptom (user: "review other decap motifs")

U5's four +5V input caps (C12/C16/C17/C18 on IN1 pins 2,3 + IN2 pin 4) were placed as
**independent per-cap decaps that staircased** diagonally down the left edge — C17 stranded
45.8 mm from the IC, two +5V glyphs overlapping (`same_net_power_symbol_overlap`). The
`synth_decap_array` comb placer existed (built for exactly this) but only ran under the
`decap_array` knob, which **broke U5's netlist** (`(6,2,…)` lethal), so the oracle never used it.

The session-13 bank fix was scoped to **co-pin autonet** banks (C2/C3 PMID); U5's +5V comb is a
**named rail across 3 IC pins**, a case the bank machinery couldn't ship. Four fixes closed it.

## Fixes

1. **Tie-leg → autonet-only** (`synth_decap_array`). The bank's geometric tie-leg (bus → nearest
   IC pin) caused all 3 of U5's lethals: from a far-outboard comb it can't reach the IN pin without
   crossing C19 (+3V0) and overlapping foreign wires. A NAMED rail already merges by name (bank rail
   marker + `bind_rail_remnants` on the IC pins), so the leg is redundant there — keep it ONLY for
   the nameless autonet bank (co-pin, one short clean leg). → netlist-whole.

2. **`_bond_edge_pins`** — bonding the bare anchor IC pins (IN1 2/3 + IN2 4) with one short edge-bus
   + one marker, instead of N separate `bind_rail_remnants` glyphs that chain-cluster into a
   `dense_anchor_cluster` HARD (4 +5V anchors within 15 mm). One edge-bus is how a doubled input pin
   is actually drawn, and it marks the pins bound so the remnant pass skips them. → 0 hard.

3. **`array_origin="band"`** (`_band_extent_x` + `_clear_array_origin`) — places the comb just past
   the obstacles in its own ROW (the IN-pin y-band: only C19), NOT the global placed extent that the
   relocated divider inflated to 66 mm. Cuts genuine stranding from 4 banked caps to 2.

4. **Segmented bus** (`synth_decap_array`) — the rail/GND bus is now SEGMENTS between consecutive cap
   taps, not one min→max wire. With a single wire the MIDDLE caps (C16/C17) tapped mid-segment
   T-junctions the oracle's in-process union-find netlist pre-filter can't trace, so it read the
   4-cap comb as a split net (a FALSE POSITIVE — kicad-cli handled the T's) and rejected the bank.
   Segments put every pad at a shared endpoint. 2-cap banks are byte-identical (one segment).

The 2 residual banked-cap `critical_attach_far` are the SAME user-endorsed bank-vs-proximity trade
as the C2/C3 PMID bank — `_bank_refs` now covers every array (autonet + named-rail), so they're
exempt from the oracle's RANKING lex (reported honestly). The clean comb is a real geometric win
(staircase → bank), and the proximity soft is a PCB-intent heuristic in tension with the clean
schematic — resolved at PCB layout, not here.

## Result

- U5 oracle now ships `{route_vconf:relocate, decap_array:True, array_origin:band}` →
  **`(0,0,10,17)` netlist-whole** (was the staircase `(0,0,8,19)`). Ranking lex `(0,0,8,17)` (2
  banked `critical_attach_far` exempt) beats the staircase `(0,0,8,19)` on clutter. Eyeball: one
  clean 4-cap +5V comb, one +5V marker, one GND, a clean IN-pin edge-bus — staircase + glyph
  pile-up gone.
- U2/U3/U4 oracle builds + toy + all default builds **byte-identical** (SHA-256). U3's 2-cap
  autonet bank unaffected by the segmented bus.
- `erc_floor` (u5 netlist_ok=True COMPLETE), `oracle_floor` (debt unchanged), `clutter_floor` green.

## Trade flagged for review

This extends the U3-precedented bank exemption (`critical_attach_far` on banked caps dropped from
ranking) to NAMED-rail banks. The comb's reported `(0,0,10,17)` is +2 soft / −2 clutter vs the
staircase `(0,0,8,19)`; the +2 soft is the banked-cap proximity. If the proximity is preferred over
the clean comb for U5, revert the `_bank_refs` named-rail extension + the band strategy (the
foundation fixes 1/2/4 stay — they're correctness/robustness and byte-identical for shipping).
