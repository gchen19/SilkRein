# SR-192 S0 enrollment — remove the two lever-ON regressions (2026-07-12)

Goal: make the `label_outward_justify` lever's held-out win (LoPT 250→1)
enrollable as a production default by removing the two HARD regressions that
kept it default-OFF, without introducing any new corpus regression and without
flipping the default or re-recording goldens.

Branch `feat/192-s0-enrollment` off `feat/192-s0-label-justify @ a28da2b1`
(PR SR-231's head). Three blocker-fix commits + this report. **The lever stays
default-OFF and no goldens are re-recorded here** — the main session owns the
coordinated default flip + golden re-record + full gate train.

| commit | blocker |
|---|---|
| `3c65dc73` | 1 — slide-owner rescue for convert-path labels (signal_chain) |
| `88c9c015` | 2 — own-stub-pierce guard in the serializer relocate passes (dual_ldo) |
| `76446059` | 3 — model the title-strip label bbox's true justify |

All measurements: full-diagnose serialized-frame lex (the superset lens the
honest floor consults), recorded golden combos, S3 exemption in place on both
sides. OLD = `a28da2b1`, NEW = `76446059` (HEAD).

## Blocker 1 — convert-path labels had no slide owner (`3c65dc73`)

`signal_chain_3block` lever-ON `[0,1,0,5]→[0,2,0,5]`: `label_inside_body` +1.
`SIG_AMP` is emitted by the L3 crossing-trunk→label conversion, which runs
*after* the EXP-4 label-slide pass, so it carried no `label_pin_owner` entry —
nothing could ever slide it off a foreign body. Under the justify flip it
turned `justify=right` and its text extended −X straight into the `Cadc` cap
body (render-confirmed, `renders/schematic/2026-07-12/issue192-s0-justify/`).

Fix (lever-gated ⇒ committed goldens byte-identical on the default path):
- An owner ledger (`convert_label_owner` + a strong-ref list, so a reverted
  glyph's recycled `id()` can never alias a live entry) populated on
  **accepted** conversions at both convert sites (L3 crossing-trunk +
  S3 derake/uncross).
- A post-convert **slide rescue**: re-run `_slide_labels_off_annotations` for
  just those labels against a freshly rebuilt occupancy (the EXP-4 one is
  stale by then — reroutes, legibility nudges, hygiene, the conversions
  themselves), kept only if the full-diagnose serialized lex does not rise
  (the EXP-4 cascade-proof guard shape). Factored the EXP-4 occupancy build
  into `_build_label_slide_occ` so the rescue can rebuild it.
- `_slide_labels_off_annotations(horizontal_only=…)`: the R3 horizontalize
  pass force-flattens every vertical net label last-actor, so a slide that
  picks a rot-90/270 anchor judges a rotation that won't survive (SIG_AMP slid
  clear at rot 90, then flattened flat into the same cap body). Under the lever
  the anchor must clear at a horizontal rotation or the label stays put. Wired
  on both the main EXP-4 slide and the rescue.

Result: `signal_chain_3block` lever-ON `[0,2,0,5]→[0,1,0,5]`.

## Blocker 2 — dual_ldo cascade: the self-piercing relocate backstop (`88c9c015`)

`dual_ldo_power_tree` lever-ON `[0,1,0,10]→[0,2,0,6]`:
`wire_through_own_power_body` 1→2.

**Cascade chain (diagnosed via diag records + before/after geometry diff):**
1. The justify flip changes the L-side plain-label footprints the power
   placer's occupancy sees (two `VDD_3V3` labels move; the label-slide anchors
   shift), so the GND glyph feeding U1's ground pin lands at a **different
   anchor** than under the default (`sym_at (118.11,115.57)→(114.3,115.57)` and
   a companion glyph `(123.19,113.03)→(119.38,113.03)`).
2. On the emitted frame that glyph's connection stub crosses a foreign wire, so
   the serializer's crossing-stub relocate backstop (`_relocate_crossing_stubs`
   / `_joint_relocate_boxed_ics`) re-stubs it. The backstop tries the pin's
   outward axis, then **reverse/perpendicular exits that KEEP the glyph
   rotation** — so an exit chosen against the glyph's facing runs the stub the
   full depth of the rot-0 GND body (anchor pin-side, body between anchor and
   pin) = a second `wire_through_own_power_body` HARD.
3. `glyph_pierce_refine` (the pierce-aware re-face) cannot clear it: re-facing
   this glyph on that dense C-bank raises another gated kind, so its gate
   reverts.

Fix (lever-gated): in the two serializer relocate passes, skip any candidate
whose **own** stub pierces its **own** glyph body, using the scorer's exact
`wire_through_own_power_body` discriminator (`_own_stub_pierces`: run +
penetration vs the anchor-clipped glyph box). Carried to the serializer (which
runs outside `_run_once`, on the final emit) via a `Geometry.own_stub_pierce_guard`
flag set from `label_outward_justify`; it survives `_translate_geometry`'s
page-centering copy.

**Scope note (why relocate-only, not the placer):** an equivalent reject in
the upstream `_place_power_keepout` placer was measured to be pure collateral —
it forces longer stubs that land a foreign overlay-short **LETHAL** on
`crystal_rotated` (`[0,0,0,7]→[1,3,0,8]`) and a HARD on `diff_pair_mirror`,
while giving dual_ldo *no* gain (the placer never produced the pierce; the
relocate backstop did). A within-tier soft-preference in the placer both
failed to fix dual_ldo and perturbed signal_chain. The guard is therefore
applied **only** in the relocate passes, which is collateral-free corpus-wide.

Result: `dual_ldo_power_tree` lever-ON `[0,2,0,6]→[0,1,0,7]` (the +1 HARD
cleared; one own-pin GND pierce shared with the default path remains, and
cosmetics improve 10→7 vs the default).

## Blocker 3 — title-strip label bbox justify (`76446059`)

`serialize._label_glyph_bbox` (the subsystem title-strip union) was hardwired
`justify="left"` in `c35afd56` for default byte-safety: Scope-D boundary PORT
labels already carry `justify=right`, and modeling that truthfully moved
`opamp_inverter`'s 'amp' subsystem box left edge −0.63 mm. Un-hardwired to read
the glyph's true justify.

**Default-path byte impact (enumerated over all 17 committed fixtures):**
`opamp_inverter` **only** — its diagnose lex is unchanged (`[0,0,0,3]` before
and after, default and lever). Its committed emit-golden therefore no longer
matches HEAD's default emit; that golden is part of the re-record set (below).
The other 16 committed fixtures are byte-identical on the default path.

## Corpus lever-ON A/B (OLD=a28da2b1 vs NEW=HEAD)

Default lex is byte/lex-identical OLD vs NEW on **all 17** fixtures. Under the
lever, only three fixtures move — **all improvements, zero new regressions**:

| fixture | default lex | OLD lever | NEW lever | |
|---|---|---|---|---|
| bq25622_charger | [2,0,0,15] | [2,0,0,14] | [2,0,0,14] | |
| bus_with_third_consumer | [0,3,7,9] | [0,3,3,9] | [0,2,3,5] | **improved** |
| crystal_load_caps | [0,2,0,2] | [0,2,0,2] | [0,2,0,2] | |
| crystal_rotated | [0,0,0,7] | [0,0,0,7] | [0,0,0,7] | |
| diff_pair_mirror | [0,1,1,6] | [0,1,1,6] | [0,1,1,6] | |
| dual_ic_star_ground | [0,1,0,0] | [0,1,0,0] | [0,1,0,0] | |
| **dual_ldo_power_tree** | [0,1,0,10] | **[0,2,0,6]** | **[0,1,0,7]** | **regression fixed** |
| four_sided_chip | [1,4,1,7] | [1,4,1,7] | [1,4,1,7] | |
| i2c_bidir_ports | [1,3,0,8] | [1,3,0,8] | [1,3,0,8] | |
| indicator_not_anchored | [0,2,0,4] | [0,2,0,3] | [0,2,0,3] | |
| mcu_quad_decoupling | [4,0,0,3] | [4,0,0,3] | [4,0,0,3] | |
| mosfet_gate_drive | [0,1,0,7] | [0,1,0,6] | [0,1,0,6] | |
| opamp_inverter | [0,0,0,3] | [0,0,0,3] | [0,0,0,3] | |
| regulator_with_fb_and_indicator | [0,1,4,3] | [0,1,4,2] | [0,1,4,2] | |
| same_net_doubled_wire | [0,0,1,5] | [0,0,1,5] | [0,0,1,5] | |
| signal_bus_crossing | [0,1,0,5] | [0,1,0,5] | [0,1,0,5] | |
| **signal_chain_3block** | [0,1,0,5] | **[0,2,0,5]** | **[0,1,0,5]** | **regression fixed** |

Both target regressions gone; every fixture's lever lex is now ≤ its default
lex componentwise (the pre-existing lethals on bq25622/i2c/four_sided/mcu are
floor artifacts present identically in the default path — the lever does not
touch them). `bus_with_third_consumer` is a bonus win from the blocker-1 slide
rescue.

## Held-out (density script, lever ON, HEAD)

| board | S3-only (lever OFF) LoPT | lever ON LoPT | lever-ON lex |
|---|---|---|---|
| sonde_u | 18 | **0** | [16,10,29,63]→[16,9,13,44] |
| esp_prog | 30 | **1** | [0,7,38,48]→[0,6,7,33] |
| **total** | 48 | **1** | |

The 250→1 result **holds** (LoPT total 1 under the lever). Every tier improves
or holds on both boards — sonde_u's 16 lethals are pre-existing (present with
the lever OFF too; the lever adds none), hard 10→9, soft 29→13, cosmetic 63→44;
esp_prog hard 7→6, soft 38→7, cosmetic 48→33. `interf_u` deferred (optional,
box-load-bound; the mechanism is board-independent).

## Would-be re-record set (the main session owns this)

Two parts, both left for the coordinated default-flip + full train:

1. **Default-path (already needed at this HEAD):** `opamp_inverter` — blocker 3
   changes its default emit bytes (lex unchanged `[0,0,0,3]`). Its fast
   emit-golden gate is RED at HEAD until re-recorded.
2. **Lever-ON flip (when the default is flipped to `label_outward_justify=True`):**
   the 9 committed fixtures whose lever emit differs byte-wise from their
   default emit —
   `bq25622_charger, bus_with_third_consumer, dual_ic_star_ground,
   dual_ldo_power_tree, indicator_not_anchored, mosfet_gate_drive,
   opamp_inverter, regulator_with_fb_and_indicator, signal_chain_3block`.
   (The other 8 — the two crystals, diff_pair, four_sided, i2c, mcu, same_net,
   signal_bus — are byte-identical under the lever and need no re-record.)

Plus the floor-baseline re-ratchets the original decision doc noted
(`bus_with_third_consumer` from 4, `dual_ldo`/`bq25622` cosmetics), to be
folded into the enrollment.

## Verification

- Unit tests (`tests/test_sch_gd_scaffold.py`, surrounding style): justify
  rule + rot-collapse bbox (pre-existing); title-strip bbox models justify;
  slide `horizontal_only` never yields a vertical anchor (+ the default control
  that does); `_own_stub_pierces` discriminator (pierce vs pin-side vs
  edge-graze); the lever-carried guard flag survives `_translate_geometry`.
  **11 passed.**
- Emit-golden fast gate at HEAD: 16/17 committed fixtures byte-identical on the
  default path; `opamp_inverter` is the single intended default-path byte
  change (re-record set item 1).
- Corpus + held-out as tabled above.

## Addendum (2026-07-13) — default flip attempted, BLOCKED on the vendor floor

The coordinator decided to enroll S0 default-ON. Executed the flip
(`6af93612`: `label_outward_justify` default False→True, escape hatch kept) +
the emit-golden re-record (`8c8622fb`: exactly the predicted 9 goldens). Both
verifications the flip needed passed:

- **Threading**: the flip propagates through every emit path with the single
  `_run_once` default change (`run_on_spec`→`_auto_select_levers`→`_run_once`,
  the registry `_build_candidate` sweep, `emit_fixed`/`cached_run_once`, the
  `connection_aware_orient` passthru). Verified: bare `run_on_spec(dual_ldo)`
  emits justify=right labels; `=False` restores the legacy frame.
- **Emit-golden mismatch set** = exactly the predicted 9 (combos unchanged).

**BLOCKER — the flip regresses 6 vendor fixtures the corpus A/B never covered.**
The legibility-floor delta over the full 33-fixture floor set (which includes
16 vendor switcher ICs — adp5052, lm2662, lt*, max38641, tps*, … — NOT in the
17-fixture hand-authored corpus or the 2 held-out boards) under the flip:

| fixture | floor tier OLD | flip-ON | class |
|---|---|---|---|
| lm2662 | (0,1,0) | **(2,0,0)** | +2 LETHAL `wire_over_pin_stub` (own-pierce cleared) |
| tlv70033 | (0,1,0) | **(2,1,0)** | +2 LETHAL `wire_over_pin_stub` |
| tps59124 | (0,4,2) | **(2,1,2)** | +2 LETHAL `wire_over_pin_stub` (HARD 4→1) |
| max38641 | (0,1,0) | **(0,3,0)** | +2 HARD |
| tps546c23 | (0,1,0) | **(0,3,0)** | +2 HARD |
| tps65263 | (0,3,3) | **(0,4,3)** | +1 HARD |
| adp5052 | (0,6,4) | (0,4,4) | improved |
| bus_with_third_consumer | (0,2,4) | (0,2,0) | improved |
| lt3045 | (0,1,1) | (0,0,1) | improved |
| (other 24) | — | — | unchanged |

**Root cause** (characterized on tlv70033 / lm2662): the outward-justify flip
moves more labels, and a slid label's connectivity STUB rakes a foreign IC pin
stub → `wire_over_pin_stub` LETHAL. The EXP-4 label-slide's own accept/revert
guard scores with `detect_wire_over_pin_stub=False` (deliberate, for default
byte-stability), so it is **blind to the lethal it creates** — it accepts a
slide that rakes a pin. On the dense vendor switcher ICs (many close-pitch
L-side pins) this fires; the 17 hand-authored fixtures never exercised it.

**Consequence**: `test_legibility_floor_no_regression` will be RED on these 6
fixtures, and they are genuine tier RISES (new lethals/HARDs), NOT improvements
to ratchet. The full gate train was therefore **not run** (known-red;
wasteful on the loaded box), and the floor baseline was **not ratcheted** (the
test's own directive: "fix it, do not raise the baseline").

**The flip is NOT merge-ready.** It needs the vendor-IC label-slide-rake class
fixed first — the natural fix is to make the EXP-4 slide guard (and the convert
rescue) score `detect_wire_over_pin_stub=True` under the lever so a
pin-raking slide is rejected, plus investigate the max38641/tps546c23/tps65263
HARD rises (likely the same slide/relocate family on a different geometry).
That is the S1-gutter-scale work the original decision doc anticipated as the
enrollment path beyond the 2 corpus regressions.

**Disposition (2026-07-13):** the default flip + its 9 re-recorded goldens were
**reverted** — the branch keeps only the three blocker-fix commits
(`3c65dc73`/`88c9c015`/`76446059`) + this report, with the flag back at its
`False` default (goldens byte-identical to `feat/192-s0-label-justify`). The
flip is a one-line change (`glue.py:840` `False→True`) reproducible on top of
this branch once the vendor-IC label-slide-rake class is fixed; this report is
the durable spec for that slice. S0 stays a default-OFF lever (as PR SR-231
ships it) until then.
