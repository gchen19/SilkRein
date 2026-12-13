# sch_gd writer-improvement — next-session kickoff (2026-06-15c, REWRITTEN)

**Read this first, it overrides the priority order in the 6/13 / 6/15 / 6/15b
kickoffs.** Those drove the *production lex* to lethal/HARD (0,0) and called the
corpus "clean." **The rendered schematics are not clean — they are unreadable.**
A human compared all 8 sampled renders against the hand-authored references on
2026-06-15 and the verdict was blunt: *"nowhere close to the hand-authored
counterparts and filled with bbox errors."* They are right. This kickoff makes
**emitted-schematic legibility, judged by eye against the hand refs, THE goal** —
the lex is a proxy that has been over-trusted.

Branch `sch-gd-streamline-phase0`, PUSHED, PR SR-61 OPEN. Render to look at:
`kicad_mcp/renders/streamline/corpus-20260615-r2-overlay-clean/` (PNG per fixture +
`DIAG.md`). **Open the PNGs. Do not trust a green pytest run.**

## The core problem: green metric, unreadable artifact

The production lex (`score_schematic` defaults) gates only:
`net_merge` + `wire_over_pin_stub` + `wire_body` (lethal), `annotation_over_foreign_body`
+ `label_over_annotation` (HARD). It is **blind** to the defects that actually wreck the
renders, which are detect-OFF / diag-only or demoted to report-only SOFT:
`pin_text_pile`, `annotation_stack` (Reference/Value text stacking), `wire_over_pin_text`,
value-over-body, value-over-wire, net-label stacking, glyph_pierce.

The corpus_render DIAG line (all eyeball-truth detectors ON) is the honest signal — and
it shows **20-30 defects per fixture** that the gate ignores:

| fixture | DIAG lex (lethal,HARD,SOFT,cos) | what the eye sees |
|---|---|---|
| four_sided_chip | (0,**4**,**29**,7) | QFN16 pin NAMES piled unreadably in the IC body center; pin numbers on names; decap captions overlapping |
| bus_with_third_consumer | (0,2,**20**,12) | crammed; value/label overlaps |
| regulator_with_fb_and_indicator | (0,1,**12**,5) | VIN/VIN/VIN stacked on U1; 10uF on the wire; FB+PG chain stretched into a huge vertical span; VOUT caps stranded at the bottom |
| mosfet_gate_drive | (0,1,**11**,7) | GPIO/SENSE over U1 pins; LOAD over the LED; values on bodies |
| signal_bus_crossing | (0,1,**7**,3) | MCU_GPIO over pins; 100/R1-R4 on resistor bodies; Cdac caption on body |
| dual_ldo_power_tree | (0,1,6,**10**) | VDD_3V3 over U1 pins; caps + captions crammed |
| same_net / indicator / i2c | (0,0-2,5-8,4-7) | value-on-value, ref-on-value, +3V3-on-R1, 4k7 on resistor bodies |

(⚠ DIAG caveat: corpus_render serializes WITHOUT `driven_power_nets`, so its *lethal*
slot shows phantom overlay-shorts on driven-power fixtures — bq reads (2,…). Ignore the
lethal slot there; the **HARD/SOFT/cosmetic** counts are the real legibility defects. The
production gate measures lethal correctly WITH driven_power_nets.)

So "208 passed / overlay-clean" (this session) is TRUE of the proxy and MEANINGLESS for
legibility. Every prior kickoff's metric wins compounded this blind spot. The project's
own memory warned about exactly this: *metric ≠ legibility; eyeball CONNECTIVITY; don't
trust the lex tuple; zero wire/text defects corpus-wide is the END GOAL.*

## THE PRIORITY — legibility overhaul, hand-ref-as-bar

For each fixture: `render_schematic` the sch_gd output, put it side-by-side with
`<fixture>/hand_wired.kicad_sch` rendered, and drive the visible text/placement defects to
**zero / hand-ref parity**. The hand ref is the target — it has none of these overlaps.
Worst-first punch list (annotated from the 2026-06-15 renders):

1. **four_sided_chip — the QFN pin-name pile (worst).** All 16 pin names render on top of
   each other in the IC body center, with pin numbers over names. Item ② (`02ee75e`,
   "44→16") moved the metric but the RENDER is still an illegible pile — the fix did not
   solve the eyeball problem. Root: the inline QFN symbol's pin-name text geometry (the
   names are drawn inside the body, not outside the pins). Likely needs the symbol's
   pin-name placement reworked (names outboard of pins, or a body large enough that names
   don't collide), measured by `pin_text_pile` driven to the hand ref's count.
2. **regulator_with_fb_and_indicator — vertical over-stretch + top label pile.** VIN/VIN/VIN
   stack on U1's right-edge power pins; `10uF` sits on the input wire; the FB divider + PG
   indicator chain is strung into a ~full-sheet vertical span while the VOUT caps are
   stranded at the bottom. The hand ref is compact. Needs (a) net-label de-confliction at
   the IC power pins, (b) a tighter vertical placement for the divider/indicator chain.
   (NB: this is the fixture promoted today — its production lex is "clean" yet it reads badly.)
3. **value-over-body / value-over-wire, corpus-wide.** Rotated Value text (`1uF`, `4k7`,
   `100`, `10uF`, `100nF`) is printed across the component body or an adjacent wire on
   nearly every fixture (i2c 4k7, signal_bus 100/Cdac, dual_ldo 1uF, mosfet values). The
   serializer's Reference/Value placement is not de-conflicting against bodies/wires.
4. **net-label / pin-label over pins.** `VDD_3V3` (dual_ldo), `MCU_GPIO`/`GPIO`/`SENSE`
   (mosfet, signal_bus), `+3V3 over R1` (i2c/indicator) print over IC pins or adjacent
   refs. Label-placement de-confliction.
5. **global cram.** Every fixture packs into a tiny central region of the A4 sheet with no
   breathing room; the hand refs use the sheet. The placer/centering is too tight — clusters
   need more inter-cluster whitespace so labels have somewhere to go.

Method (per fixture): render output + render hand ref → diff by eye → fix the producer →
re-render → repeat until it reads like the hand ref. Use the DIAG counts to TRACK, but the
EYE decides done. Do NOT ratchet a metric down and declare victory without the render.

## Make the metric track the eye (so this can't happen again)

Promote the eyeball-truth detectors from diag-only into a REAL gate, with the hand refs as
the proven-zero bar (every hand ref renders clean, so the floor is legitimately ~0):
`pin_text_pile`, `annotation_stack`, and a value/ref/label-overlap measure. Add them to a
legibility gate test (like the scorecard ratchets) keyed to each hand ref's count, and
EYEBALL each fixture when tightening (the rotation-revert lesson: a metric drop can hide a
connectivity break). Until the gate counts what the eye sees, "green" will keep lying.

## Demoted — narrow lex items (do AFTER legibility, or in parallel if cheap)

- **R1 — i2c pin-side staggered pull-up column** (16th fixture). Real but narrow (one
  wire_body family). Full plan: `sch_gd_R1_i2c_pullup_pinside_investigation_2026-06-15.md`.
- **R3 — overlay_short / strict_visual_short to production** (unblocked: all 15 overlay-clean).
  Lower value than legibility; the overlay family is a small slice of what's wrong.
- **Determinism test timeout** — environmental (slow box hits the 2700s/seed cap; the test's
  documented non-regression mode). Run the gate on an unloaded box, or bump/split the helper.

## What landed this session (real, but NARROW — not legibility)
- item C (`a4f110d`): crystal_rotated + dual_ldo overlay ceilings ratcheted to 0.
- item A (`7c35443`): regulator promoted (15th fixture) — *but see #2 above, it reads badly*.
- R2 (`2395f6f`): GND/PWR_FLAG-on-wire overlay shorts cleared (crystal + indicator); all 15
  overlay-clean. Mechanism: footprint wire-HARD in `_place_power_keepout` + `_place_flags`
  (gated behind `power_avoid_wires`) + a sole-overlay-scoped rank-12 lever. Findings:
  `sch_gd_R2_gnd_glyph_rake_investigation_2026-06-15.md`.
These removed real electrical-short-looking overlaps; they did **nothing** for the text
pile-ups. Don't let the green gate suggest otherwise.

## Infra notes
- **Env footgun:** p0 shares the MAIN venv; repoint its editable MAPPING
  (`.venv/.../__editable___kicad_mcp_0_0_1_finder.py` line 9) to `…-p0/kicad_mcp/kicad_mcp`
  to test p0 code, RESTORE after.
- **Render:** `python -m kicad_mcp.authoring.sch_gd.verification.corpus_render <YYYYMMDD-label>`
  (PNGs + DIAG.md + per-fixture .diag.json). Render hand refs via `render_schematic` on
  `<fixture>/hand_wired.kicad_sch` for the side-by-side.
- **FAST re-measure:** recorded-combo `cached_run_once` + scorecard metric fns; serialize WITH
  `driven_power_nets` (a bare serialize fabricates phantom overlay-shorts).
- **Gate train:** `scripts/sch_gd_gate_train.sh full` (~55 min on a fast box; today it ran
  2-2.7h/suite — the box is slow, budget accordingly).
- **PR SR-61:** sync to main (2 behind: KRT submodule) before merge; golden_harness +
  faithfulness post-sync.
