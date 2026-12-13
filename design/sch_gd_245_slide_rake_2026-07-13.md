# SR-245 — vendor-IC pin-stub rake under the S0 outward-justify flip (2026-07-13)

Branch `fix/245-slide-rake` off `feat/192-s0-enrollment @ efdd98c5`. Delivers the
FIX for the vendor-floor label-slide/relocate-rake class that blocked the SR-192 S0
`label_outward_justify` default-ON enrollment. **Does NOT flip the default, re-record
goldens, or ratchet the floor baseline** — that coordinated enrollment step is the
main session's, run once SR-245 is green.

| commit | fix |
|---|---|
| `58863585` | reject foreign-pin-stub rakes in the serializer power-stub relocate passes (the LETHAL class) |
| `ee5e36a7` | harden the EXP-4 label-slide accept/revert guard against pin-raking slides (defensive) |

All floor numbers are the `(lethal, hard, soft)` tier tuple over
`LEGIBILITY_KINDS` from `legibility_floor.tier_lex`, apples-to-apples with
`test_legibility_floor_no_regression`. The flip is reproduced (never committed) by
adding `label_outward_justify=True` to each fixture's recorded floor combo — the
exact `cached_run_once(spec, combo)` path the gate uses.

## 1. Reproduction — the 6 flip-ON regressions (full 33-fixture floor)

Confirmed at HEAD (before the fix), matching the SR-245 issue table exactly:

| fixture | floor OLD → flip-ON | class |
|---|---|---|
| lm2662 | (0,1,0) → **(2,0,0)** | +2 LETHAL `wire_over_pin_stub` |
| tlv70033 | (0,1,0) → **(2,1,0)** | +2 LETHAL |
| tps59124 | (0,4,2) → **(2,1,2)** | +2 LETHAL (HARD 4→1) |
| max38641 | (0,1,0) → **(0,3,0)** | +2 HARD `wire_through_own_power_body` |
| tps546c23 | (0,1,0) → **(0,3,0)** | +2 HARD (1 own-pierce + 1 `label_over_annotation`) |
| tps65263 | (0,3,3) → **(0,4,3)** | +1 HARD |

adp5052 / bus_with_third_consumer / lt3045 improve; 24 unchanged.

## 2. Root cause — TWO distinct mechanisms, not one

The issue hypothesized a single "EXP-4 label-slide guard blind to
`detect_wire_over_pin_stub`" cause. Direct characterization (per-fixture geometry
diff + `own_stub_pierce_guard` toggle) shows the LETHAL class comes from the
**serializer relocate pass**, and the HARD class is a **distinct label-justify
placement perturbation** — the label slide is not the culprit for any of the six.

### 2a. LETHAL class = the serializer power-stub relocate (lm2662, tlv70033, tps59124)

lm2662 has **zero net labels** (`geometry.labels == []`), yet gains 2 rakes — so the
label slide cannot be involved. Diffing the emit off vs on:

- Under the flip, a `power:GND` glyph's anchor moves (`sym_at (130.81,111.76)→
  (130.81,114.30)`) and the serializer draws a 2.54 mm vertical stub wire
  `(130.81,111.76)→(130.81,114.30)` that **rakes U1 pins 6 & 7's stubs** —
  `wire_over_pin_stub` LETHAL ×2.
- Toggling the lever-carried `own_stub_pierce_guard` (blocker 2) in isolation is
  the ENTIRE cause: OFF→(0,1,0), ON→(2,0,0); forcing it False under the flip
  restores (0,1,0), forcing it True under the DEFAULT reproduces (2,0,0).

Chain: on a dense vendor L-side the pierce guard skips the own-pierce exit
(good — that was blocker 2's job) but the relocate then falls through to the next
"clear" exit — clear of the occupancy's 0.6 mm pin-TIP boxes, but **raking the full
pin-STUB band** the `wire_over_pin_stub` detector scores. The relocate traded a
`wire_through_own_power_body` HARD for two `wire_over_pin_stub` LETHAL. tps59124 is
the same family (rake persists with the guard both on and off — its only occupancy-
"clear" exits all rake).

### 2b. HARD class = label-justify placement perturbation (max38641, tps546c23, tps65263)

These are NOT the relocate rake. Toggling `own_stub_pierce_guard` does not fix them
(max38641 is even WORSE with the guard off: 4 vs 3 own-pierces — the guard HELPS).
The justify flip changes the plain-label footprints (`justify ''→'right'`, and on
max38641 two `EN` labels drop out), which shifts the upstream power-glyph placement
so multiple GND glyphs land with their own stub piercing their own body —
`wire_through_own_power_body` the DEFAULT-ON `glyph_pierce_refine` (rotation-in-place
re-face) cannot clear:

- max38641: own-pierce 1→3 (new pierces at (135.89,115.57) & (140.97,109.22), not
  the baseline (129.66,114.30)).
- tps546c23: own-pierce 1→2, plus a `label_over_annotation` HARD.
- tps65263: own-pierce 1→3 (net hard 3→4).

The opt-in S1 `power_glyph_avoid_pierce` lever (stronger lateral-fan relocate) only
partially helps (max38641 3→2, still > baseline 1) and does nothing for
tps546c23/tps65263 — so this is a genuinely separate, larger problem (see §5).

## 3. The fix (LETHAL class) — `58863585`

In BOTH serializer relocate passes (`_relocate_crossing_stubs` and
`_joint_relocate_boxed_ics`), lever-carried via `own_stub_pierce_guard` (default OFF
⇒ default byte-exact):

- `_foreign_pin_stub_obstacles` rebuilds the exact `PIN_STUB` bands (tip→body-edge
  root, ≥3-pin parts only) the detector scores, keyed `(ref,pad)` for own-pin
  exemption. Reasoned in the same raw pre-`_translate_geometry` coords as the
  candidate stubs — the rake relation is translation-invariant with the emitted
  frame (verified: reconstructed U1 bands match the parsed emit bands exactly).
- `_cand_rakes_foreign_pin` reuses the detector's own `_wire_crosses_pin_stub`, so
  the count matches the floor with no over/under-flag.
- The per-symbol candidate search becomes **two-pass**: first prefer an exit that is
  NEITHER self-piercing NOR foreign-pin-raking; only if none exists fall back to the
  un-guarded original choice. So the pierce guard never trades its own-body pierce
  for a strictly-worse foreign-pin rake. dual_ldo still finds its clean exit
  (blocker 2 preserved); lm2662/tlv70033, whose only non-raking exit IS the
  own-pierce, keep the baseline own-pierce placement.

### The fix (EXP-4 guard) — `ee5e36a7` (defensive)

The EXP-4 net-label slide's accept/revert guard scored its before/after serialized
lex with `detect_wire_over_pin_stub=False`, so a slide that raked a foreign pin stub
would be accepted unseen — a latent blind spot. Opting the detector IN only when
`label_outward_justify` is active closes it. **No current corpus/floor fixture
exercises this guard's rake path** (the measured rakes are all from §2a's relocate),
so this is belt-and-suspenders for the default-ON enrollment; it is byte-exact on the
default path. The blocker-1 convert-label slide rescue already scores via
`diagnose()` (the full superset that includes `wire_over_pin_stub`) and needs no
change.

## 4. Full 33-fixture floor delta under the flip (before→after fix)

`OLD` = lever-OFF baseline (= the committed baseline JSON). `flip-ON` = with
`label_outward_justify=True`.

| fixture | OLD | flip-ON (HEAD, pre-fix) | flip-ON (with fix) | verdict |
|---|---|---|---|---|
| lm2662 | (0,1,0) | **(2,0,0)** | (0,1,0) | **LETHAL fixed → baseline** |
| tlv70033 | (0,1,0) | **(2,1,0)** | (0,1,0) | **LETHAL fixed → baseline** |
| tps59124 | (0,4,2) | **(2,1,2)** | (0,2,2) | **LETHAL fixed + HARD 4→2 improved** |
| max38641 | (0,1,0) | (0,3,0) | **(0,3,0)** | HARD sub-blocker (§5) |
| tps546c23 | (0,1,0) | (0,3,0) | **(0,3,0)** | HARD sub-blocker (§5) |
| tps65263 | (0,3,3) | (0,4,3) | **(0,4,3)** | HARD sub-blocker (§5) |
| adp5052 | (0,6,4) | (0,4,4) | (0,4,4) | improved |
| bus_with_third_consumer | (0,2,4) | (0,2,0) | (0,2,0) | improved |
| lt3045 | (0,1,1) | (0,0,1) | (0,0,1) | improved |
| tps546c25 | (3,7,0) | (3,7,0) | (3,7,0) | unchanged (pre-existing floor rakes) |
| (other 23) | — | unchanged | unchanged | unchanged |

**All 3 `wire_over_pin_stub` LETHAL regressions are cleared; zero LETHAL regression
corpus-wide. 4 improvements. Only the 3 HARD rises remain.**

## 5. Remaining sub-blocker — the 3 HARD `wire_through_own_power_body` rises

max38641 / tps546c23 / tps65263 stay regressed at the HARD tier. This is the §2b
label-justify placement perturbation, a distinct and larger problem than the
enrollment-critical LETHAL class:

- The pierces are **born in the upstream power placer / `glyph_pierce_refine`**, not
  the relocate — the §3 relocate fix does not reach them.
- Neither the default `glyph_pierce_refine` re-face nor the opt-in S1
  `power_glyph_avoid_pierce` lateral-fan relocate clears them (measured: partial on
  max38641, nil on tps546c23/tps65263).
- Applying the pierce guard in the placer itself is the path the SR-192 blocker-2
  analysis already flagged as collateral-prone (it lands a `crystal_rotated` overlay-
  short LETHAL and a `diff_pair_mirror` HARD for no dual_ldo gain).

Per the coordinator's directive, the enrollment-critical LETHAL class is fixed here;
the 3 HARD rises are documented as a **remaining sub-blocker** for a follow-up slice
(the "S1-gutter-scale" placement work the S0 decision doc anticipated). They are
HARD, not LETHAL, and confined to 3 dense vendor switchers.

## 6. Verification

- **Default-path byte-safety (proven):** both fixes are lever-gated. The default
  emit-golden fast gate is unchanged from HEAD — 16 committed goldens byte-identical,
  the sole mismatch is `opamp_inverter` (the PRE-EXISTING blocker-3 default change,
  unrelated). SHA-256 of the default emit for opamp_inverter / dual_ldo / lm2662 /
  four_sided_chip is **identical** with the fixes and with them stashed.
- **Held-out S0 win survives:** lever-ON with the fix — sonde_u lex `[16,9,13,44]`
  (byte-for-byte the design-doc's recorded lever-ON value; the fix touches nothing
  there, 0 rakes), esp_prog `[0,6,1,33]` (improved: soft 7→1, 0 rakes). The relocate
  fix can only reduce rakes/pierces (it prefers a non-raking exit or falls back to
  baseline), so the LoPT 250→1 result is preserved or better.
- **Unit tests** (`tests/test_sch_gd_scaffold.py`, +3):
  `test_cand_rakes_foreign_pin_detector_faithful` (rake fires on the band, exempts
  the own pin, clears beyond the tip), `test_foreign_pin_stub_obstacles_body_edge_root`
  (≥3-pin only, body-edge root), `test_s0_lever_no_pin_stub_rake_on_vendor_ldos`
  (lm2662/tlv70033 emit 0 `wire_over_pin_stub` under the lever). Plus the 3
  pre-existing SR-192 guard tests still green — 6 passed.

## 7. Whether the S0 LoPT win survives the non-raking constraint

Yes. lm2662/tlv70033 fall back to the baseline own-pierce placement (the lever gives
them no improvement but no regression — the correct "keep the pre-slide state"
behavior when every outward exit rakes). tps59124 improves below baseline. The
held-out boards are unchanged (sonde_u) or improved (esp_prog). The enrollment win is
intact; the only outstanding item is the §5 HARD sub-blocker.
