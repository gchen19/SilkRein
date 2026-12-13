# De-crowded placement for multi-pin ICs — scope & kickoff (2026-06-05)

## Why
The crowded corpus fixtures (`four_sided_chip` QFN16, `mcu_quad_decoupling`,
`crystal_rotated`) carry residual visual-shorts that **no per-element lever can
fix** — each lever just moves the defect to another class (measured, exhaustive):

| lever (four_sided) | result |
|---|---|
| keepout `power_glyph_strict` | overlay 4→6 + net_merge HARD |
| `connection_aware_orient` | overlay 4→2 but wire_over_foreign_pin 0→1 |
| `decap_power_hop` | glyph_only 4→0 but +2 wire crossings (VCC-hop × GND-collector) |
| crossing-aware hop | glyph_only 4→0 but net_merge LETHAL (router evades into a pin-short) |

The default (`align_decaps+decap_anchor`: overlay 4, glyph_only 4) is the only
lethal/crossing/wofp-free state. **Gold gets overlay 0 / glyph_only 0 / xnet 0**
on the SAME parts — purely via a spread-out, channel-separated placement. So the
lever is PLACEMENT, not a per-symbol/per-wire fixer.

## The gold pattern (the target)
For a multi-pin IC with bypass decaps (gold `four_sided`/`mcu`):
1. **One decap per side**, placed OUTBOARD on the bypassed power pin's outward
   axis, ~10–15 mm clear of the IC edge (room for the wire + the glyph).
2. The decap is **oriented** so its supply pad faces the IC pin (inboard), GND
   pad outboard.
3. The IC's power pins **wire straight out** to that side's decap (a perpendicular
   stub, no bend) — VCC and GND in **separate channels** so they don't cross.
4. The power **glyph sits outboard at the decap** (one VCC + one GND per side),
   NOT scattered at each IC pin.

Ours violates all four: decaps near but not cleanly outboard; the IC power pins
each fall back to their own glyph (3 GND fallbacks on four_sided — no clear
escape); the hop wires cross GND collectors; glyphs cluster in the IC ring.

## Existing infrastructure (extend, don't rebuild)
- L2 `layer2_templates/decoupler.py` + `sch/placement/decoupler_snap.snap_decouplers_to_consumers`
  — already "places each bypass cap tight against its power pin, GND-down". The
  gap: "tight" is too close (no clearance for the glyph ring) and not channel-aware.
- `decap_power_hop` (`glue._rail_power_net`) — wires decap→IC pin + feeder-
  consolidation (suppress the IC-pin glyph). The gap: route-gate is collinear-only
  (not crossing-aware), and it runs BEFORE power-glyph placement so it can't see
  the GND stubs it will cross.
- `connection_aware_orient` — orients the decap supply pad toward the pin.
- `_place_power_keepout` — places glyphs clear of bodies/pins; falls back to the
  pin when crowded (the 3 GND fallbacks).

## Slices (each flag-gated, default-off byte-identical, corpus-validated no-cascade)
- **Slice 1 — decap outboard-clearance placement.** Place each decap on its
  bypassed pin's outward axis at a clearance D large enough that its glyph fits
  outboard AND a straight wire channel is free. Metric: the 3 GND fallbacks on
  four_sided resolve (keepout finds clear spots). Watch HPWL/area (don't sprawl
  past gold) + no cascade on bq/dual_ldo (their decap banks are already clean).
- **Slice 2 — channel-aware power-pin→decap wiring.** Run the hop AFTER power
  placement (or feed the planned stub channels in), assigning VCC and GND to
  separate channels per side so the hop wire never crosses the GND collector.
  Metric: four_sided/mcu glyph_only→0 with xnet stays 0.
- **Slice 3 — glyph consolidation.** One VCC + one GND glyph per side (outboard
  at the decap), suppress the per-IC-pin glyphs that are fed by the hop. Metric:
  overlay→0 (no glyph_on_body, no wire_over_glyph).
- **crystal_rotated** — its OSC-cluster GND-stub × wire crossing needs the same
  channel separation applied to the load-cap/crystal cluster (a special case of
  slice 2). gold = 0 crossings corpus-wide.

## Validation contract (every slice)
- Flag default-off ⇒ byte-identical (the established contract).
- Gold ≤ ours per metric; the 6 already-clean fixtures must not regress
  (lethal/HARD (0,0), overlay/xnet/glyph ratchets held).
- Target end-state: four_sided/mcu/crystal_rotated reach gold parity
  (overlay 0, glyph_only 0, xnet 0); then tighten `_OVERLAY_SHORT_CEIL` /
  `_DECAP_GLYPH_ONLY_CEIL` / `_WIRE_CROSS_CEIL` → 0 and enable the build_project
  emit-block (the WIRE_OVER_PIN_STUB rollout pattern).

## Slice 1 — STARTED (clearance experiment, 2026-06-05) ✅ promising
Monkeypatched `DECOUPLER_PROXIMITY_MM` 6→10→14 (the decap outboard offset in
`decoupler_snap._snap_pin_aware`), measured four_sided (align_decaps+decap_anchor):
| prox | overlay | glyph_only | GND fallbacks | net_merge lex |
| 6 (base) | 4 | 4 | 3 | (0,0,7,5) |
| **10** | **0** | 4 | **0** | (0,2,11,5) |
| 14 | 6 | 4 | 0 | (0,2,12,5) |
**prox 10 clears four_sided's overlay (4→0) and the 3 GND fallbacks → 0** — the
clearance lets the glyphs escape (de-crowding WORKS). Cost: 2 `label_over_annotation`
HARDs — the top decap pushed +10mm lands its VCC glyph on the subsystem TITLE 'mcu4'
+ U1's refdes (over-extension PAST the title). Both FIXABLE: bound the clearance to
stay clear of the title/refdes (or make the keepout title/refdes-aware before the
fallback). prox 14 over-spreads (overlay back to 6). So prox ≈ 10 is the knee.
⭐ NO CASCADE: bq (0,0,11,10), dual_ldo (0,0,6,9), crystal_load (0,0,8,3) all hold
lethal/HARD (0,0) at prox 10 — clearance is safe for the already-clean banks (they
have room; only the crowded QFN benefits). glyph_only stays 4 (decaps still glyph-only;
that's slice 2 — the channel-aware hop).

### Slice 1 LANDING attempts (2026-06-05) — ⛔ no clean single-lever landing
Tried THREE mechanisms to land the clearance cleanly (overlay 0 + HARD 0). All shuffle
the defect (four_sided, mirroring the lever investigation):
| mechanism | four_sided |
| snap-level `DECOUPLER_PROXIMITY_MM` 6→10 (in `_snap_pin_aware`) | overlay 4→**0** but +2 `label_over_annotation` HARDs (top decap VCC glyph on the 'mcu4' title + U1 refdes) |
| post-SOLVE push (line ~1483, BEFORE the decoupler template) | overlay 4→5 — the template snap (`apply_templates`, step 5, runs AFTER solve) RE-PLACES the decaps, overriding the push |
| post-SNAP push (after de-collide/evict, line ~1644) | overlay 4 (unchanged) + `body_over_foreign_pin` HARD (pushed cap body re-lands on a pin column) |
- prox sweep: overlay non-monotonic (6→4, 7-8→6, 9-10→0) — only ≥9 clears it, and only the
  SNAP-level bump (changes per-pin assignment + outward fan + de-collision), not a direct push.
- ADAPTIVE skip-top (don't push a cap whose outward is +up toward the title): tested on the
  post-snap push → still overlay 4 + body_over_pin (direct push is the wrong mechanism).
- mcu does NOT benefit from clearance at all (overlay stays 6, +HARD) — its bank-along-connector
  crowding is a different shape.
⇒ The ONLY overlay-clearing mechanism (snap-level prox bump) inherently puts the top decap's
glyph on the title, and the direct-push alternatives add body_over_pin. four_sided is
over-constrained: clearance alone CANNOT land it clean — it needs the snap-level prox bump
COORDINATED with (a) title/refdes-aware glyph placement for the top decap and (b) channel-aware
wiring — i.e. slices 1+2+3 TOGETHER at the snap, not a standalone clearance lever. All
experiments reverted (tree at 5bde03a).

NEXT (the real slice 1, multi-step): thread an ADAPTIVE per-decap clearance INTO
`_snap_pin_aware` (bump reach for non-title-ward decaps on a crowded multi-pin IC) AND make
the power-glyph keepout/box title-aware so the top decap's glyph clears the title — then the
snap bump's overlay-0 lands without the HARD. Then slice 2 (channel-aware hop) + slice 3.

## ⭐ ROOT CAUSE FOUND (2026-06-05, session 2) — it's the RAIL CLUSTERING, not clearance
Re-ran slice 1 as a real (committed-then-reverted) flag `decrowd_decaps` threading an
adaptive `extra_clearance_mm` into `_snap_pin_aware` (skip the title-ward top decap).
**Confirmed dead end** — full sweep, all crowded fixtures:

| fixture | base overlay | decrowd overlay | cost |
| four_sided | 4 | **0** (extra 3–4mm) | +1 `label_over_annotation` HARD |
| mcu | 7 | 6 | +2 soft (worse) |
| crystal_rotated | 1 | 1 | +1 `critical_attach_far` HARD |
| dual_ldo | 1 | 0 | +3 soft |
| bq25622 | 0 | 0 | neutral |

Sweep on four_sided: overlay is non-monotonic (0mm→4, 1.5–2.5mm→**6**, 3–4mm→0+HARD,
5mm→3) — **no clearance value reaches overlay-0 with HARD-0.** Reverted (tree clean).

**The actual mechanism (verified by reading `_rail_power_net` + `_cluster_local`):**
- Power glyphs are allocated in `glue._rail_power_net`. It rails a power net only when a
  *local group is exactly a 2-pin cap↔IC pair*; **any group of ≥3 pins falls back to a
  per-pin glyph at every pin** (to avoid pin-column raking / GND-VCC bridging).
- The grouping is `_cluster_local(power_pins, _RAIL_MERGE_MM=18.0)` — **single-linkage**
  distance clustering. On a small QFN16 (~5 mm body) the 4 VCC pins (3/6/10/15, one per
  side) + their 4 snapped decaps are all within 18 mm, so single-linkage **transitively
  chains all ~10 VCC-net pins into ONE group**. 10 pins ≠ a clean 2-pin pair ⇒ a per-pin
  glyph is stamped at **every** chip power pin (4 VCC arrows + 4 GND triangles jammed at
  the chip edge), PLUS the decaps' glyphs.
- The decap-connection wires then **cross those chip-edge glyphs** → the persistent
  `4× wire_over_power_glyph` that NO lever (snap-spread, hop, orient) removes. Render
  proof: `renders/decrowd-diagnose-20260605/` (gold vs base vs hop_orient, cropped).
- **Gold** (`hand_wired.kicad_sch`) instead pairs **each chip power pin with its side's
  one decap** into a 2-pin rail, and puts the single VCC/GND glyph at the decap's
  OUTBOARD end — so no wire ever crosses a glyph. four_sided's topology is perfectly
  symmetric for this (1 VCC + 1 GND pin + 1 decap per side).

## REVISED PLAN (supersedes the clearance-centric slices above)
The lever is **glyph allocation via decap-anchored pairing**, not decap spacing:
- **Slice A — decap-anchored rail grouping** (`_rail_power_net` grouping step). For a
  multi-pin IC with K power pins on a net and ≥1 decap on that net, pair each IC power
  pin with its NEAREST unused same-net decap into a **2-pin rail group** (overriding the
  single-linkage merge that lumps the IC pins). Glyph lands at the decap (lowest pin
  count → already the `anchor = min(pin_count)` rule). Remaining unpaired pins fall back
  to distance clustering. Expected: four_sided VCC/GND each become 4 clean 2-pin rails →
  one outboard glyph per side, chip-edge glyph cluster GONE.
- **Slice B — outboard glyph + inboard wire approach.** Ensure the rail glyph sits
  outboard of the decap and the IC-pin→decap wire approaches from the inboard side, so
  the wire can't cross the glyph (gold invariant). Likely falls out of Slice A but verify.
- **Slice C — channel separation** for the VCC vs GND rails on the same side (don't let
  the side's VCC rail cross its GND rail). Covers crystal_rotated's OSC-cluster crossing.
- Validation: flag-gated default-off byte-identical; gold ≤ ours; the 6 clean fixtures
  hold (0,0); target four_sided/mcu overlay→0 glyph_only→0 xnet→0 then ratchet to 0 +
  emit-block. ⚠ `_rail_power_net` grouping is cascade-prone (bq GND-rail rake guard,
  opamp cap↔passive rail) — gate every fixture each step.

## ⭐⭐ MEASURED (2026-06-05, session 2) — decap-anchored grouping IS the lever (uncommitted experiment)
Implemented + measured Slice A (decap-anchored rail grouping) and Slice B (outboard
glyph) as a module toggle `_DECAP_ANCHORED_RAILS` in `glue._rail_power_net`. lex =
`score_schematic(detect_overlay_short=True)` so lethal includes overlay shorts.

**Slice A alone** (pair each multi-pin IC power pin with nearest same-net decap → 2-pin
rail; single-linkage merge no longer lumps the IC pins):
| fixture | OFF lex | A lex | verdict |
| crystal_rotated | (1,0,7,3) | **(0,0,9,1)** | ✅ overlay→0 |
| dual_ldo | (1,0,6,7) | **(0,0,6,4)** | ✅ overlay→0 |
| crystal_load | (0,1,8,3) | **(0,0,7,1)** | ✅ HARD cleared |
| mcu | (7,0,13,4) | (3,0,21,10) | partial (overlay 7→3) |
| bq | (0,0,11,10) | (1,0,12,10) | ✗ regress 0→1 |
| four_sided | (4,0,7,4) | (5,0,12,2) | ✗ worse |
| opamp / signal_bus | — | byte-identical / neutral | — |

**Slice B** = the rail glyph on a decap↔IC pair points OUTBOARD (IC pin→decap),
CARDINAL-snapped (diagonal = 45° broken glyph), CONDITIONAL on the decap's native
outward facing inboard (`native·outboard < 0`):
| fixture | A+cond-B lex | vs A |
| mcu | **(0,0,21,10)** | ✅✅ overlay 7→0 (was 7→3) |
| bq | **(0,0,12,9)** | ✅ regress FIXED (0→0) |
| dual_ldo | (0,0,6,4) | ✅ held |
| crystal_rotated | (2,0,9,2) | ✗ B mis-fires (A-alone was 0) |
| crystal_load | (1,1,8,10) | ✗ B mis-fires (A-alone was 0) |
| four_sided | (5,0,12,2) | ✗ holdout |

Tried excluding oscillator load-caps (`detect_oscillator_motifs`) from the pairing —
did NOT recover crystal_rotated/crystal_load (their offending caps aren't osc-detected).

**Findings (the real shape of the lever):**
1. Decap-anchored grouping is unambiguously the RIGHT lever — it fixes the user's mcu
   complaint (7→0) and crystal_rotated complaint (1→0), the things no prior lever touched.
2. The two regimes are COMPLEMENTARY, not orderable: dense linear banks (mcu, bq) want
   Slice B (outboard glyph); oscillator/crystal clusters (crystal_rotated, crystal_load)
   want A-alone (native glyph). No single global setting wins all six.
3. ⟹ Landing path = a PER-BOARD SELECTOR (emit-and-score A vs A+B, keep the better),
   exactly like the existing `connection_aware_orient` override gate. Slice A + a bq
   distance guard + selector-chosen B = mcu/bq/dual_ldo/crystal_rotated/crystal_load all
   clean. NOT a single global flag.
4. **four_sided is the irreducible holdout** (4→5 in every config). With 4 decaps but 8 IC
   power pins (4 VCC + 4 GND, one per side), each side's VCC-rail and GND-rail to the SAME
   decap cross ⇒ needs Slice C (channel separation / per-side cap orientation), the hardest
   piece. Render proof of WHY: `renders/decrowd-diagnose-20260605/` (gold vs base vs hop).

NEXT (session 3): (a) wrap Slice A+B in a per-board selector (emit-score, keep better)
+ bq distance-cap guard → land mcu/bq/dual_ldo/crystal wins as ONE opt-in lever,
default-off byte-identical, full gate. (b) Slice C channel-separation for four_sided.
(c) thread the flag through `_run_once`/build_project + ratchet `_OVERLAY_SHORT_CEIL`→0
on the cleared fixtures + emit-block.

## ⛔ SESSION 3 (2026-06-06) — decap-anchored rails IMPLEMENTED + per-board selector, but NO-GO (faithful gate)
Implemented the full lever (committed-then-reverted): Slice A `_decap_anchored_groups`
(pair each multi-pin IC power pin with its nearest same-net decap → 2-pin rail, overriding
single-linkage), Slice B conditional outboard cardinal glyph, Slice C foreign-wire route
obstacles (so a later net's rails route AROUND an earlier net's), and a per-board selector
override in `_select_lever_combo` (lazy, after orient; offers `align+decap+decrowd` ±
outboard; accepts only a clean overlay win). Also made `_orient_override_metrics` serialize
WITH `driven_power_nets` (gate on the SHIPPED artifact; behaviorally neutral on the corpus).

**Result: mcu overlay 6→2, everything else byte-identical** (selector correctly rejects
decrowd on four_sided/crystal_rotated/dual_ldo/crystal_load — they'd trade overlay for a
crossing/wofp; bq with 0 overlay never enters). Boundary+scorecard gate GREEN (121✓) with
`_OVERLAY_SHORT_CEIL[mcu]` tightened 6→2.

**BUT the scaffold faithful gate FAILED: `test_exp_d_wire_cross_no_regression[mcu]`
wire×segment cross 1→3.** That test measures the FULL emitted segment set (wires **+
power-symbol stubs**); my selector's xnet guard used `geometry.wires` only (Slice C drove
THAT to 0) and was BLIND to wire×STUB crossings. mcu's decap-anchored rails CROSS the
power-glyph stubs → the "6→2 overlay win" actually TRADES 4 overlay shorts for 2 wire×stub
crossings. A defect shuffle, not a clean win — and the user flagged crossings as lethal too.

**Why it can't be fixed at this layer:** the glyph STUBS are generated at SERIALIZE time,
AFTER `_rail_power_net` routes the rails. So the rail router cannot avoid stubs that don't
exist yet (Slice C can only avoid already-emitted foreign WIRES, not future stubs). A
faithfully-clean landing needs a channel-aware router that CO-PLANS the rails and their
glyph stubs together — a routing rework beyond this lever. Three walls now mapped, all the
same shape: overlay→label (snap clearance), overlay→wire×wire (rails, fixed by Slice C),
overlay→wire×stub (rails × serialized glyph stubs, UNAVOIDABLE here).

**REVERTED** (glue.py + scorecard ceiling → baseline `b229fbe`; tree clean). The faithful
gate did its job. NEXT (real fix): a channel-aware power-rail router that plans rail paths
AND glyph-stub directions jointly so neither crosses — then the decap-anchored grouping
(proven to dissolve the chip-edge glyph cluster) lands cleanly. That is the genuine Slice C.

## Status
Built on `sch-gd-overlay-lethal` HEAD `5bde03a` (overlay-short LETHAL family +
orient synergy, gated green). Slice-1 clearance approach CONFIRMED DEAD (session 2,
reverted). Decap-anchored grouping (Slice A) + conditional outboard glyph (Slice B)
MEASURED as the real lever (mcu 7→0, crystal_rotated/dual_ldo/crystal_load wins) — the
experiment is UNCOMMITTED/REVERTED (not a single-flag clean landing; needs the per-board
selector). Root cause = single-linkage rail clustering in `glue._rail_power_net`,
precisely located. The lever investigation that motivated it is in
`memory/project_sch_gd_overlay_short_lethal_20260605.md`.
