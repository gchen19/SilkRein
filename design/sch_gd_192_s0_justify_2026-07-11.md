# SR-192 S0 — per-side justify for plain net labels (+ S3 pad-reach calibration) (2026-07-11/12)

**Decision: S0 ships as a DEFAULT-OFF lever (`label_outward_justify`), not
default-ON.** The corpus lex A/B regresses HARD on 2 of the 8 lever-changed
goldens (dual_ldo_power_tree, signal_chain_3block — render-confirmed real).
**S3 (own-pin pad-only exemption) ships default-ON** in the measurement path —
byte-safe by construction, emit-golden gate green 17/17.

Branch `feat/192-s0-label-justify` off `cf36761b` (= origin/main + the SR-192
density measurement). Commits:

| hash | what |
|---|---|
| `986f71ab` | feat(sch_gd): SR-192 S0 — per-side justify for pin-anchored plain net labels (mechanics + justify-aware bbox models + unit tests) |
| `e6734c38` | fix(sch_gd): SR-192 S3 — exempt own-pin pad-only label contact (measurement calibration) + floor re-ratchet 72→71 |
| `075f1042` | feat(sch_gd): SR-192 S0 — gate the flip behind default-OFF `label_outward_justify` (threaded through the connection_aware_orient passthru) |
| `c35afd56` | fix(sch_gd): keep the title-strip `_label_glyph_bbox` justify-left — Scope-D PORT labels carry justify=right today, and modeling them truthfully moved opamp_inverter's 'amp' subsystem box −0.63 mm under the DEFAULT path |

## 1. The mechanism (unchanged from the measurement doc)

KiCad renders a horizontal label's text direction from **justify**, not
rotation (rot 180 collapses to 0). Plain labels never set justify, so the
rot-180 seed for a LEFT-side pin never flipped the text — every L-side
pin-anchored plain label drew INWARD across its own pin text/body. S0 mirrors
the port-label Scope-D rule into the plain path:
`occupancy.justify_for_label_outward(outward)` → `"right"` iff the
mirror-aware `pin_outward_unit` is horizontal-dominant with `ox < 0`, else
`""` (default left).

**Chosen scope: horizontal pin-anchored labels only.** Vertical seeds
(rot 90/270) return `""` and keep the byte-identical R3 horizontalize path —
the measured c0 class is 100 % horizontal-L-side, and widening to the
vertical→horizontal chooser would perturb an unmeasured population. All three
creation sites (per-pin emit, crossing-trunk convert, derake/uncross convert)
go through the lever-gated `_lab_justify`; the bbox models
(`wire_label._label_bbox`, `_horizontalize_net_labels`,
`_slide_labels_off_annotations`, the power-placer occupancy) read each glyph's
justify and degrade to the legacy left footprint on `""`.

## 2. S3 — the R-side pad-reach class is detector bookkeeping (default-ON)

Per `design/sch_gd_192_s3_padreach_analysis_2026-07-11.md`: geometric
exemption (own-pin ∧ pad-only, never an area signature), scoped to
`score_schematic(faithful_pin_text=True)`, precomputed after
`_trim_pin_text_overhang`, covering both `/pin/` name zones and `/pinnum/`
placeholder-number zones. `score_pool` gets an `exempt_pin_text_label_pairs`
kwarg defaulting None ⇒ every refine/selection surface byte-identical.
`Obstacle` grows a parser-populated `justify` field so the text-zone split
follows the render truth.

Verified S3-alone (S0 emitter reverted): **committed floor LoPT 5 → 4, NOT
5 → 0.** The S3 report's §5 claim that bus_with_third_consumer's 4×0.93 are
pad-only was WRONG — its census split the label bbox at the anchor by
*rotation*, the exact mis-model S0 fixes. Those 4 are rot-180 justify-LEFT
labels whose TEXT extends +X over the pin-number zone: real ink (render: D0–D3
struck through pin numbers 1–4), an S0-class defect. They clear under the
LEVER, not under S3. Floor baseline re-ratcheted bq25622_charger only
(total 72 → 71); bus re-ratchets with the lever enrollment.

Held-out S3-alone movement (default path, HEAD): sonde_u LoPT 21 → 18
(exactly the 3 P1.R pad-only), esp_prog unchanged (all L-side ink),
interf_u — see §4.

## 3. Corpus lex A/B (the default-ON vs lever evidence)

Full-diagnose serialized-frame lex, recorded golden combos, S3 exemption in
place on BOTH sides, all 17 committed fixtures. OLD = HEAD default (proven
byte-identical to `cf36761b` emit — emit-golden gate 17/17 green); NEW = same
combos + `label_outward_justify=True`.

| fixture | default lex | lever lex | Δ | bytes |
|---|---|---|---|---|
| bq25622_charger | [0,0,0,15] | [0,0,0,14] | cosmetic −1 | changed |
| bus_with_third_consumer | [0,3,7,9] | [0,3,3,9] | SOFT −4 (the D0–D3 LoPT) | changed |
| dual_ic_star_ground | [0,1,0,0] | [0,1,0,0] | = | changed |
| **dual_ldo_power_tree** | [0,1,0,10] | **[0,2,0,6]** | **HARD +1** (wire_through_own_power_body 1→2; power-placer cascade off the flipped L-side footprints) | changed |
| indicator_not_anchored | [0,2,0,4] | [0,2,0,3] | cosmetic −1 | changed |
| mosfet_gate_drive | [0,1,0,7] | [0,1,0,6] | cosmetic −1 | changed |
| regulator_with_fb_and_indicator | [0,1,4,3] | [0,1,4,2] | cosmetic −1 | changed |
| **signal_chain_3block** | [0,1,0,5] | **[0,2,0,5]** | **HARD +1** (label_inside_body: 'SIG_AMP', a crossing-convert-path label with no `label_pin_owner` entry — the slide pass skips ownerless labels — flips into the Cadc cap body; render-confirmed) | changed |
| other 9 (crystal×2, diff_pair, four_sided, i2c, mcu_quad, opamp, same_net, signal_bus) | — | — | = | identical |

**Byte-changed set under the lever: 8 fixtures** (bq25622_charger,
bus_with_third_consumer, dual_ic_star_ground, dual_ldo_power_tree,
indicator_not_anchored, mosfet_gate_drive, regulator_with_fb_and_indicator,
signal_chain_3block). opamp_inverter byte-changed only via the title-strip
site pre-`c35afd56`; after the revert it is byte-identical. **Default path:
zero byte changes corpus-wide** — no goldens re-recorded.

Componentwise non-regression FAILS on 2 fixtures ⇒ per the decision rule the
flip gates default-OFF. Enrollment path for the main-session re-baseline:

1. `label_pin_owner` coverage for the convert-path labels (sites 2/3) so the
   slide pass can rescue a flipped label from a foreign body (fixes the
   signal_chain class);
2. the S1 label-lane gutter (fixes the dual_ldo power-cascade class and the
   held-out c0+gutter rows);
3. un-hardwire `serialize._label_glyph_bbox`'s justify (title strips
   currently under-model right-justified labels — pre-existing for Scope-D
   ports, noted in `c35afd56`);
4. registry enrollment + golden re-record for the 8-fixture byte-changed set.

## 4. Held-out movement (density script, HEAD)

LoPT per board (production diagnose; default = S3 only; lever = S3 + S0):

| board | baseline (2026-07-11) | default (S3) | lever ON (S3+S0) |
|---|---|---|---|
| sonde_u | 21 | 18 (−3 = P1.R pad-only) | **0** (J1.L 6, J2.L 5, U1.L 4, U2.L 1, P1.L 2 all cleared) |
| esp_prog | 30 full-board (the report's "12" was the U1-only table row) | 30 (S3 no-op — all L-side ink) | **1** (CON2.L 1; U1.L 12→0) |
| interf_u | 199 (L 93 / R 106) | 95 (−104, exactly the S3 census; residual = 93 L-side ink + the 2 predicted R outliers U8.R 0.59 / U9.R 1.91 mm²) | **0** (all refs; U9.L 36→0, U5.L 14→0) |
| **total** | **250** | **143 (−107, S3)** | **1 (−249 cumulative)** |

interf_u lever-ON lex [3,16,114,161] → [3,13,18,92]: every tier improves
(structural_pin_label 101→7, wire_through_own_power_body 10→8,
label_over_foreign_wire 2→3 the one riser, inside SOFT −96 net). Build 1022 s
default / 1569 s lever under load ~50-70.

Per-side (all three boards, lever ON): every table L side hits LoPT 0 with no
R-side growth — including the (c0)+gutter rows (J1.L/U1.L/U2.L/U9.L/BUS1.L…)
the measurement predicted would need S1, because the label-slide pass (now
seeing truthful bboxes) recovered them on these boards. The lever therefore
beats the measurement's own S0 forecast (−47) on the held-out surface: −142
beyond S3 (143 → 1). `structural_pin_label`
30→12 (sonde_u), 36→8 (esp_prog).

Cascade residuals under the lever (same family as the corpus regressions):
sonde_u wire_through_body 2→3 (LETHAL +1), label_over_annotation +1,
annotation_over_annotation +1, same_net_label_overlap +1 (the U1 crop's
caption jumble); esp_prog strictly improves everywhere (HARD 7→6, SOFT 38→9,
cosmetic 48→26).

## 5. Renders (eyeball, per CLAUDE.md step 3)

`kicad_mcp/renders/schematic/2026-07-12/issue192-s0-justify/` (uncommitted per
the render-outputs convention):

- `sonde_u_{before,after}_J2.png` — before: /TMS-PROG…/PWR_3,3-5V struck
  through pins 1–5 + body, /PWR_3,3-5V through the D2 diode; after: all five
  extend leftward, pin numbers legible, D2 clean.
- `sonde_u_{before,after}_U1.png` — labels off the pins/names; NEW visible
  left-side text collisions where companions sit (C2 "100pF" caption vs
  flipped labels) — the S1-gutter class, matches the +1s in §4.
- `bus_with_third_consumer_{before,after}_crop.png` — D0–D3 struck through
  pin numbers 1–4 → clean.
- `signal_chain_3block_{before,after}_crop.png` — the regression: SIG_AMP
  before lies across U3's own body edge (cosmetic class); after it strikes
  through the Cadc capacitor glyph (foreign body = HARD). A lex win elsewhere
  does not excuse this frame; it is the ownerless-label slide gap.

## 6. Verification summary

- Unit tests: `tests/test_sch_gd_scaffold.py` (justify rule, mirror-aware
  outward, bbox rot-collapse truth, lever default-OFF/ON) +
  `tests/test_boundary_score.py` (S3 exemption: pad-only own-pin exempt at
  both /pin/ and /pinnum/ zones incl. justify=right; real ink still flagged;
  foreign pin still flagged). All green.
- Emit-golden fast gate at HEAD: **17/17 committed fixtures PASS** (byte
  identity of the default path); the other 21 failures are the pre-existing
  golden-gap set (missing `canon.sch`, deselected via `.github/ci_deselect.py`
  group 1).
- `tests/test_pool_from_geometry.py` parity green (Obstacle.justify set
  identically by both pool builders).
- Floor baseline: 72 → 71 (bq25622_charger LoPT −1, S3). bus stays 4 until
  the lever enrolls.
