# Comb planner — next-session dev kickoff (VLM-independent, 2026-06-07)

> **STATUS 2026-06-07 (commit `3239274`, branch `sch-gd-decrowd`, NOT pushed):**
> **Slice A SHIPPED — mcu comb AUTO-LANDS.** A0 confirmed (spread alone insufficient;
> R1 in-channel over-constrained). A1 implemented as the gold gnd-anchored top tooth:
> conflict tooth claims the ADJACENT gnd pin + anchors the cap on its GND pad (supply
> rail jogs) + lifts the straddled pull-up off the new gnd rail + emits the stranded
> top-GND pin's own standalone L-stub glyph; the shared-tooth caption tuck is
> generalized to the conflict tooth. Slice C (straight pull-up wire) FOLDED IN. mcu
> overlay 6→0, wob 1→0, crossing 0, HARD 0 (beats gold's 2) → selector auto-selects;
> four_sided + the 7 other fixtures canonical-identical. **Slice B SHIPPED** (commit
> `5611aee`): a shared tooth orders caps `(is_bulk, dist)` → bulk reservoir cap takes
> the OUTER slot, HF bypass stays innermost → mcu `critical_attach_far` 1→0 (the
> measured violation was C3 pushed outer, NOT Cbulk's tooth — the premise below was
> stale). Gates: test_comb 6 + scaffold 222 + scorecard 79. **Slice D PARTIAL** (see
> `sch_gd_comb_slice_d_findings_2026-06-08.md`): shipped topology-inferred supply
> detection + net-aware cap→pin assignment (corpus auto-select byte-identical; comb now
> forms net-correct teeth on bq25622's real QFN via direct call). BOUNDARY: bq25622 is
> BypassCapRail-owned (comb no-op in pipeline); centralized single-GND breaks the
> per-side tooth model (left-side caps can't comb); solar_charger is on the build_sch
> path (comb not wired in). **REMAINING (research):** centralized-GND tooth model +
> comb↔bypass_rail arbitration + wire comb into build_sch.

Pure-geometric continuation of the channel-aware comb planner. **No VLM** — the VLM
unification is a *separate* fork (`sch-gd-bend-penalty/design/sch_gd_decrowd_vlm_
unification_kickoff_2026-06-07.md` + my refinement there). This doc is the
faithful-metric, gold-as-target dev path.

## Where we are (merged to main, PR SR-42 `25dd62f`)
- **four_sided: comb AUTO-LANDS** (`{comb_planner}`, fully clean).
- **mcu: comb is HARD-clean and BEATS gold on HARD (2→0)** — slice 3 (shared-tooth
  caption tuck) shipped — but **lever-only**, blocked from auto-land by a single
  **`wob=1`** (the C4-tooth GND rail rides the nRESET pull-up R1's body edge).
- mcu comb residuals today (`comb_planner`+`pin_anchor`, faithful scorer):
  `(overlay 1, crossing 0, lethal 0, HARD 0, wob 1)` + soft/cosmetic
  `{critical_attach_far:1, wire_over_pin_text:10, inter_net_label_overlap:4,
  sub_threshold_graze:3, same_net_power_symbol_overlap:1}`.
- Gates green; default-off / selected-combo byte-identical. main now pins
  `PYTHONHASHSEED` (`tests/conftest.py`) → deterministic corpus.

**The one thing standing between mcu and auto-land is the wob.** The auto-land guard
(`_select_lever_combo`, the comb-override `ct_wob <= cur_wob` line) accepts the comb
the instant `wob` reaches 0 — **no guard change needed; just eliminate the wob.**

## The headline: Slice A — reproduce gold's top band (mcu auto-land)

**Root cause (proven this session, `scratch/diag_mcu_slice23_20260607.py` +
`probe_r1_outboard_20260607.py`):** the wob is geometrically over-constrained in the
channel — R1's 7.62 mm pad span EXACTLY fills the C4-tooth rail gap (GND@64.77 →
VDD@72.39), so no in-channel grid position clears both R1's body and pads from the two
rails. Moving R1 alone trades the wob for a `wire_through_body` (the nRESET wire crosses
C4's cap-pad lead, because **the comb's caps sit AT the pin rows**). Gold escapes with a
**holistic top-band re-layout** the comb must replicate:

1. caps **spread off the pin rows** (gold's caps at y≈76, leaving a clean nRESET lane);
2. the top tooth is the **shared bulk tooth (Cbulk+C1) on pins 3-4** with a **jogged**
   VDD rail (NOT the comb's straight-rail-to-pin-1);
3. R1 placed **outboard-above** the tooth, nRESET connecting pad aligned to its pin;
4. pin-1 (top GND) is a **short standalone glyph**, not a rail through R1's column.

### A0 — cheap probe FIRST (may partially clear it, no architecture change)
The comb **owns its cap positions** (`_comb_replace_decaps`); a generic `place_spread`
would be clobbered. So spread *within the comb*: widen `_COMB_REACH_MM` (17.78) and/or
the lane stagger so the bank's caps don't all sit on consecutive pin rows. Measure on
`scratch/comb_oracle.py --fx mcu_quad_decoupling comb_planner pin_anchor` (faithful
wob/wtb/overlay) + eyeball. ⚠ Likely **partial**: spreading caps opens the nRESET *lane*
(helps the wtb) but the C4 GND rail still rides R1 while R1 is in the channel and the
straight-rail invariant claims pin 1. Use A0 to learn how much spread buys before A1.

### A1 — the structural re-layout (the real slice)
Make the comb's **conflicting top tooth** (the one whose band holds a pin-anchored
pull-up) reproduce gold:
- **Pairing:** put the SHARED tooth (with the bulk cap) at the TOP (gold's Cbulk+C1),
  not the bottom. This ALSO fixes `critical_attach_far:1` (bulk on the wrong tooth — see
  Slice B, which folds in here).
- **Jogged claim:** allow the top tooth's GND rail to claim the pin BELOW the pull-up's
  pin (pins 3-4) with an L-jog — i.e. relax the straight-rail invariant **for this tooth
  only**. `_emit_comb_rail` already L-jogs (the fallback); the change is in the *claiming*
  (`_comb_replace_decaps`'s straightest-gnd pick) + a per-tooth "jog allowed" flag.
- **Pull-up:** place R1 outboard-above the tooth (out of the rail channel), connecting
  pad aligned to its IC pin (this is Slice C, which folds in here).
- **Standalone glyph:** emit a short GND glyph for the now-unclaimed top GND pin
  (mirrors the existing leftover-pin glyph path; the power placer already avoids R1's body).

⚠ **The straight-rail invariant is load-bearing** for four_sided + the rest of mcu's
teeth — relax it ONLY for the conflicting top tooth, behind a guard, and re-confirm
four_sided stays `(0,0,0,0)` + the other 6 fixtures byte-identical. Target: mcu
`(overlay≤1, crossing 0, lethal 0, HARD 0, wob 0)` → **auto-lands** (the existing guard
passes). Render must look like gold's top band (`renders/sch_gd_comb_slice23_20260607/
mcu_gold.png`).

## Slice B — bulk cap to the TOP tooth (folds into A1; do standalone if A1 slips)
`critical_attach_far:1` is the bulk cap (Cbulk) on the BOTTOM tooth; gold puts it on the
TOP. Changing the comb's cap→tooth assignment so the bulk shares the top tooth kills this
cosmetic AND is a prerequisite for gold's top band. If A1 is too big to land at once,
ship B alone first (assignment-only, no jogged-rail) and measure.

## Slice C — straighten the pull-up wire (folds into A1; shared with bq25622)
`pin_anchor` centers R1 ON its IC pin, so the connecting pad lands 3.81 mm off → the
nRESET wire jogs. Align the **connecting pad** (not the resistor center) to the IC pin
for a straight wire. ⚠ `pin_anchor` is **shared with bq25622** (I2C pull-ups) → either
comb-gate the change (only when `comb_planner` is active) or re-validate bq25622
byte-identity. This is the last-mile to a *perfect* gold mcu.

## Slice D — generalize beyond the synthetic fixtures
The comb has only been exercised on `mcu_quad_decoupling` (single-column) and
`four_sided_chip` (radial QFN). Validate it on a **real dense IC** — solar_charger's U2/U3
or a real `bq25622` decap bank — to confirm the per-side generalization + the lane
planner hold on production geometry (variable pin pitch, mixed cap values, more pins).
This is where the comb earns "production-ready" vs "fixture-tuned."

## Validation contract (every slice)
- **Faithful metric only:** `emitted_segments` (wires+stubs) wire×wire AND wire×stub
  crossings + `wire_on_body`/`wofp`/`wtb` (scaffold `test_exp_d_*`), overlay-short count,
  and the lethal/HARD lex. A win lowers a defect WITHOUT raising another. Gold ≤ ours.
- **Iterate on `scratch/comb_oracle.py`** (seconds), NOT the 25–55 min gate. Run the full
  gate (`test_comb.py` + `test_sch_gd_scorecard.py` + `test_sch_gd_scaffold.py`) only
  before commit. ⚠ **Run scorecard + scaffold SEQUENTIALLY** — in parallel they OOM-kill
  the scaffold with no FAILED marker.
- **Default-off byte-identical** + the other 7 fixtures byte-identical with the lever ON
  (canonical/normalized diff if comparing without the hash-seed pin:
  `scratch/canon_compare_20260607.py`). The mcu comb stays lever-only until its wob→0.
- **Anti-Goodhart:** the comb beats gold on HARD by *placing captions clear*, not by
  hiding a real short — keep the electrical family (lethal/net_merge/wofp/wtb) at 0.

## Key files / hooks
- `glue.py`: `_comb_replace_decaps` (placement + straightest-gnd claim), `_emit_comb_teeth`
  (+ `_comb_shared_tooth_hints` = slice 3), `_emit_comb_rail` (obstacle-aware + L-jog
  fallback), `_select_lever_combo` (the comb override + the `ct_wob <= cur_wob` auto-land
  gate), constants `_COMB_REACH_MM` / `_COMB_CAP_X_PITCH_MM` / `_COMB_GLYPH_STUB_MM`.
- `_snap_signal_resistors` (= `pin_anchor`, the R1 placer — Slice C).
- Diags: `scratch/diag_mcu_slice23_20260607.py`, `scratch/probe_r1_outboard_20260607.py`.
- Renders: `renders/sch_gd_comb_slice23_20260607/` (gold = `mcu_gold.png`).
- Scope history: `design/sch_gd_channel_aware_rail_router_scope_2026-06-06.md`.

## Recommended order
**A0** (cheap, learn the spread budget) → **A1** (the re-layout = B+C folded in; the
headline) → if A1 is too big, ship **B** then **C** incrementally → **D** (generalize).
Each measured on the oracle; mcu auto-lands automatically the moment its wob hits 0.
