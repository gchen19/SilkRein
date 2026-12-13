# SR-247 — power-glyph through-wire pierce under the S0 outward-justify flip (2026-07-13)

Branch `fix/247-glyph-pierce` off `fix/245-slide-rake @ 7616474c` (the enrollment-prep
stack: SR-192 S0 blocker fixes + the SR-245 LETHAL relocate-rake fix). Delivers the fix for
the LAST gate blocking the SR-192 S0 `label_outward_justify` default-ON enrollment: the
three dense vendor switchers whose HARD `wire_through_own_power_body` count rises under
the lever. **Does NOT flip the default, re-record goldens, or ratchet the floor
baseline** — the coordinated enrollment step is the main session's, once the floor is
clean.

All floor numbers are the `(lethal, hard, soft)` tier tuple over `LEGIBILITY_KINDS`
from `legibility_floor.tier_lex`, apples-to-apples with
`test_legibility_floor_no_regression`. The flip is reproduced (never committed) by
adding `label_outward_justify=True` to each fixture's recorded floor combo — the exact
`cached_run_once(spec, combo)` path the gate uses.

## 1. Reproduction — the 3 HARD targets (full 33-fixture floor)

Confirmed at HEAD before the fix (matching SR-245 §5 / the SR-192 addendum table exactly):

| fixture | floor OLD → flip-ON | class |
|---|---|---|
| max38641  | (0,1,0) → **(0,3,0)** | +2 HARD `wire_through_own_power_body` |
| tps546c23 | (0,1,0) → **(0,3,0)** | +1 pierce + 1 `label_over_annotation` |
| tps65263  | (0,3,3) → **(0,4,3)** | pierce 1→3 (`label_over_annotation` 1→0) |

(lm2662 / tlv70033 / tps59124 — the SR-245 LETHAL class — are already at baseline on this
branch; the SR-245 fixes hold.)

## 2. Root cause — measured, NOT the SR-245 "own-stub" hypothesis

SR-245 §2b hypothesised the pierces were "GND glyphs landing with their OWN stub piercing
their own body." **Per-wire attribution on the reparsed emit (the frame the floor
scores) refutes that for all three:** the piercing wire is a LONG FOREIGN / same-net
TRUNK wire that runs THROUGH the glyph body, not the glyph's own connection stub.

- **max38641** flip: GND glyph at emit `(140.97,106.68)` pierced by two ~40 mm-long
  horizontal wires at y=109.22 (net `VIN`); the coincident PWR_FLAG at `(135.89,118.11)`
  pierced by a horizontal wire at y=115.57. The glyphs' own stubs *terminate* at the
  anchor (graze, pen≈0) — they are not the offenders.
- **tps546c23** flip: a new pierce on the rot-270 GND glyph at `(144.78,121.92)` (a short
  through-wire) plus a flip-induced `label_over_annotation` ("GND overlaps [Value] 10uF"
  at `(144.07,121.97)`) that is independent of any pierce.
- **tps65263** flip: GND glyph at `(187.96,123.19)` pierced by a horizontal trunk at
  y=124.46, and GND glyph at `(193.04,80.01)` pierced by both a short horizontal AND a
  10 mm vertical GND trunk (pen 3.40).

**Why the existing clearers can't reach them:**
- `glyph_pierce_refine` (DEFAULT-ON, item ①) only re-faces glyphs whose conventional
  rotation ≠ the face-pin rotation, i.e. it targets OWN-stub lateral-pin pierces. A
  foreign-wire-through-glyph on an already-correctly-faced glyph is a no-op for it.
  Worse, it scores `build_pool_from_geometry` built in `glue._run_once` — a frame that
  has NOT yet run the serializer's `_relocate_crossing_stubs` + page-centering
  translate, so it **diverges** from the emitted frame and mis-targets which glyphs
  pierce (verified: the in-memory pool and the reparsed emit disagree on the pierced
  glyph identity).
- The S1 `power_glyph_avoid_pierce` relocate shares that divergent frame and its own-
  pierce objective, so it only partially helps (measured: max38641 3→2, nil on the
  other two).

The pierces are BORN in the interaction of the justify-perturbed placement + the
serializer's relocate passes + the coincident-flag emit — all only visible on the FINAL
post-translate/post-relocate frame.

## 3. The fix — `_relocate_pierced_glyphs`, a serializer LAST actor (lever-gated)

A new pass in `serialize.py`, called from `serialize()` right after
`_joint_relocate_boxed_ics` (post-translate, post-relocate-crossing, before the
annotation pass), gated on `geometry.own_stub_pierce_guard` (set from
`label_outward_justify`; default False ⇒ **the pass returns 0 before touching anything,
so the default path is byte-identical**).

For each power glyph whose glyph body OR its coincident PWR_FLAG is pierced by any wire
on the final frame (detector-faithful `_power_glyph_box` clip + run/pen test; the trigger
also includes the glyph's own current stub so a `glyph_pierce_refine`-leftover own-stub
L-bend pierce is attempted too), it re-stubs the glyph via candidates:
- **re-FACE in place** at each other rotation (anchor held → the glyph text does not move
  onto a caption, lowest collateral), then
- **RELOCATE** via the placer's own `_pwr_stub_candidates` fan (outward axis first, then
  reverse / perpendicular exits).

Each candidate passes a cheap **geometric pre-filter** — HARD-clear of bodies / pins /
other glyphs / titles (occupancy), no own-stub pierce, no foreign-pin-stub rake,
glyph+flag wire-pierce-free, AND **no foreign-net-wire cross/contact** (the exact
`_seg_pair_interior_cross` / `_seg_foreign_contact` bar `_relocate_crossing_stubs`
uses) — then a **SCORE GATE**: the trial is scored on the in-memory
`build_pool_from_geometry` → `score_pool` oracle (the same one `glyph_pierce_refine`
uses) and kept only if the `wire_through_own_power_body` count STRICTLY drops AND no
production-visible lethal/HARD/SOFT kind rises. The score gate is what makes the pass
collateral-free in the dense C-banks SR-245 flagged as the trap for placer-scoped guards
— a purely-geometric earlier version regressed tps546c23 with a new
`label_over_annotation`; the score gate rejects exactly that trade.

**Why the net-dependent lethals are guarded GEOMETRICALLY, not by the score gate:**
`build_pool_from_geometry` synthesises net-less wire obstacles, so `score_pool` cannot
fire the connectivity-dependent `inter_net_wire_crossing` / `inter_net_wire_overlap` /
`net_merge` a relocated stub could make (verified: it read a crossing-carrying frame as
clean). Those are therefore rejected in the geometric pre-filter with the same test the
serializer's other relocate passes use, so the pass can never trade a pierce for an
inter-net short. Connectivity-preserving (the stub still runs pin→glyph; the coincident
flag rides the glyph). Leaves a glyph put when no strictly-improving candidate exists.

## 4. Floor delta under the flip (before → after fix) — FULL 33-fixture run

Lever-OFF baseline → lever-ON (`label_outward_justify=True`) with the fix, all 33 floor
fixtures (`scratchpad/fullfloor.py`). Tier = `(lethal, hard, soft)`.

| fixture | baseline | flip-ON WITH FIX | verdict |
|---|---|---|---|
| **max38641**  | (0,1,0) | **(0,0,0)** | **IMPROVED** — pierce class CLEARED (both flip pierces + the baseline pierce) |
| **tps65263**  | (0,3,3) | **(0,1,3)** | **IMPROVED** — pierce class CLEARED (hard 3→1) |
| **tps546c23** | (0,1,0) | (0,2,0) | **REGRESSED** — pierce back to baseline; residual `label_over_annotation` (§5) |
| **mcu_decoupling_congestion** | (0,0,0) | (0,3,0) | **REGRESSED** — flip adds 4 pierces, pass heals to 3; 3 residual `wire_through_own_power_body` (§5.2) |
| **lt3045**    | (0,1,1) | (1,0,1) | **REGRESSED** — pre-existing `inter_net_wire_crossing` LETHAL, NOT SR-247 (§5.1) |
| tps546c25     | (3,7,0) | (3,2,0) | improved (hard 7→2; the 3 lethals are pre-existing floor rakes) |
| adp5052       | (0,6,4) | (0,4,4) | improved |
| bus_with_third_consumer | (0,2,4) | (0,1,0) | improved |
| tps59124      | (0,4,2) | (0,2,2) | improved |
| four_sided_chip | (0,4,0) | (0,0,0) | improved |
| tps61088      | (0,4,0) | (0,1,0) | improved |
| tps7h4012     | (1,4,1) | (1,0,1) | improved |
| i2c_bidir_ports | (0,2,0) | (0,0,0) | improved |
| indicator_not_anchored | (0,2,0) | (0,0,0) | improved |
| dual_ic_star_ground | (0,1,0) | (0,0,0) | improved |
| mosfet_gate_drive | (0,1,0) | (0,0,0) | improved |
| regulator_with_fb_and_indicator | (0,1,0) | (0,0,0) | improved |
| signal_chain_3block | (0,1,0) | (0,0,0) | improved |
| lm2662 · tlv70033 · dual_ldo_power_tree · signal_bus_crossing | (0,1,0) | (0,1,0) | ok (SR-245 fix holds) |
| crystal_load_caps | (0,2,0) | (0,2,0) | ok |
| lmr33630      | (0,0,1) | (0,0,1) | ok |
| crystal_rotated · diff_pair_mirror | (0,0,0) | (0,0,0) | ok — **no collateral** (the SR-245-flagged LETHAL risks) |
| ams1117 · bq25622_charger · lt8640 · lt8640s · mcu_quad_decoupling · opamp_inverter · same_net_doubled_wire | (0,0,0) | (0,0,0) | ok |

**Tally: 13 improved, 17 unchanged, 3 regressed** (tps546c23, mcu_decoupling_congestion,
lt3045). The pass is score-gated to only reduce pierces without raising any tier, and
geometrically rejects inter-net crossings — the two SR-245-flagged collateral fixtures
(crystal_rotated, diff_pair_mirror) stay byte-clean and no fixture regresses *because of*
the pass. Of the 3 regressions: lt3045's is present with the pass DISABLED too (§5.1,
pre-existing); tps546c23's is a `label_over_annotation` the pass cannot own (§5);
mcu's 3 residual pierces are ones with no pierce-reducing relocation that survives the
score+geometric gate (§5.2). The pass strictly *helps* every regressing fixture it
touches (mcu 4→3, tps546c23 pierce 2→1) or leaves it unchanged.

## 5.1. lt3045 — a PRE-EXISTING flip regression, NOT SR-247

lt3045 flips `(0,1,1) → (1,0,1)` (a new `inter_net_wire_crossing` LETHAL at
`(133.35,105.41)`). **Ablation proves this is not SR-247's doing**: with
`_relocate_pierced_glyphs` monkeypatched to a no-op, the emitted lt3045-flip lex is
IDENTICAL — `[1,1,3,10]` with the same crossing at the same coordinate. So the pass is a
byte-identical no-op on lt3045; the crossing is a branch-base flip artifact of the
label-slide (an inter-net-crossing class, distinct from the SR-245 pin-stub-rake LETHAL
that branch fixed). (NB the SR-245 §4 table records lt3045-flip as `(0,0,1)` — that
measurement is inconsistent with the current branch base; the crossing is present at
HEAD regardless of SR-247.) This is a SEPARATE enrollment blocker to be triaged on its own.

## 5. Residual — tps546c23's flip-induced `label_over_annotation` (enrollment sub-blocker)

tps546c23 clears its through-wire pierce ((0,3,0)→(0,2,0)) but stays ONE HARD above
baseline. The residual is NOT a pierce: the outward-justify flip lands a GND glyph on a
`10uF` cap's Value caption (`label_over_annotation`, present in the flip frame with the
pass dormant too — it is a flip PLACEMENT artifact, not caused by this pass). On the
22-GND-glyph saturated bank the caption-blocking glyph has no relocation/re-face that
clears the caption without raising another kind (verified: the score-gated relocate —
tried with a pierce objective, an own-stub-inclusive trigger, and a combined
`(pierce, HARD)` best-selection over the candidate fan — could not clear it in any
variant; and the baseline own-stub pierce it could alternatively trade for is likewise
unclearable). This is a distinct annotation-PLACEMENT defect, the "S1-gutter-scale
placement" follow-up the S0 decision doc and SR-245 §5 anticipated — NOT the glyph-pierce
class SR-247 addresses. **Enrollment stays blocked on tps546c23 until this
`label_over_annotation` is cleared by annotation-placement work (e.g. extending
`cap_caption_decrowd` / the annotation placer to this saturated-bank case).** The other
two targets are clean.

## 5.2. mcu_decoupling_congestion — a 4th pierce-class blocker the full floor surfaced

Not in the original 3-target brief; the full 33-fixture run exposed it. Baseline `(0,0,0)`
→ flip `(0,3,0)`, all three HARD are `wire_through_own_power_body`. **Ablation isolates the
pass's effect**: with `_relocate_pierced_glyphs` monkeypatched to a no-op the flip frame is
`(0,4,0)` (4 pierces); with the pass active it is `(0,3,0)` — i.e. the flip itself induces
4 pierces on this congested MCU-decap bank and **the pass genuinely heals one** (4→3). The
3 survivors are pierces for which no candidate re-face/re-stub both reduces the pierce count
AND survives the score-gate + geometric inter-net-crossing bar (the bank is too crowded for
a safe move). This is the *same* class SR-247 owns, only partially clearable here — a residual
pierce blocker, distinct from the lt3045 lethal (§5.1) and the tps546c23 label (§5). Fully
clearing it needs either a de-crowding placement change on the decap bank or a richer
candidate set (e.g. small glyph-anchor nudges, not just the 4 outward re-stub dirs).

## 6. Default-path byte-safety

The pass returns 0 before touching anything unless `geometry.own_stub_pierce_guard` is
set (only from `label_outward_justify`), and NO baseline floor combo enables the lever
(verified over all 33 recorded combos) — so `test_legibility_floor_no_regression` never
activates it and the default emit is byte-identical BY CONSTRUCTION
(`test_relocate_pierced_glyphs_lever_gated_noop` locks the function-level no-op).
**Empirical A/B** (`scratchpad/bytesafe_ab.py`): for each of 8 fixtures — max38641,
tps546c23, tps65263, mcu_decoupling_congestion, lt3045, opamp_inverter, four_sided_chip,
crystal_rotated — the DEFAULT-combo emit is SHA-256 byte-identical with the pass present
vs. ablated to a no-op (`DEFAULT-PATH BYTE-SAFE: True`), including the four fixtures where
the pass *does* act under the flip. (The repo emit-golden fast gate does not carry
`.canon.sch` goldens for these large vendor fixtures, so the A/B is the operative
byte-safety proof for them.)

## 7. Enrollment status

**SR-247's pierce-clear pass works** — on the two clean targets (max38641, tps65263) the
glyph-pierce class returns fully to ≤ baseline, and on tps546c23 the flip-added pierce is
cleared (pierce count back to its baseline 1). But the **full 33-fixture floor under the
flip is NOT zero-regression** — three fixtures still regress, so **S0 enrollment (the
all-or-nothing floor gate) is NOT met by this fix alone**:

1. **mcu_decoupling_congestion** `(0,0,0)→(0,3,0)` — 3 residual `wire_through_own_power_body`
   (§5.2). This IS the pierce class; the pass heals 4→3 but the congested decap bank has no
   safe move for the last three. Needs de-crowding placement or a richer candidate set.
2. **tps546c23** `(0,1,0)→(0,2,0)` — a flip-induced `label_over_annotation` (§5), an
   annotation-PLACEMENT defect outside the glyph-pierce class; needs annotation-placer work.
3. **lt3045** `(0,1,1)→(1,0,1)` — a PRE-EXISTING flip `inter_net_wire_crossing` LETHAL
   (§5.1), ablation-proven independent of SR-247; a wire-routing artifact of the label slide.

Net: SR-247 removes the pierce blockers it can reach and improves 13 fixtures with zero
collateral, but enrollment requires two further slices (annotation placement for tps546c23,
inter-net-crossing triage for lt3045) plus decap-bank de-crowding for mcu's residual.

## 8. Performance note

Under the lever, each candidate is scored on the in-memory
`build_pool_from_geometry` + two `score_pool`, capped at 40 scores/glyph. On the dense
22-glyph vendor banks this adds noticeable per-build latency (seconds under normal load).
It is lever-gated so the default path pays nothing; the enrollment session (which flips
the default) should weigh an incremental-scoring optimization as follow-up.

## 9. Verification

- **Unit** (`tests/test_sch_gd_scaffold.py`, +2): `test_relocate_pierced_glyphs_lever_
  gated_noop` (guard-off ⇒ no-op, no mutation — the byte-safety lock);
  `test_s0_lever_no_glyph_pierce_regression_on_vendor_switchers` (the
  `wire_through_own_power_body` count does not rise under the lever on all 3 targets).
- **Floor under flip**: §4 table — FULL 33-fixture run complete (`scratchpad/fullfloor.py`):
  13 improved, 17 unchanged, 3 regressed (tps546c23 label / mcu 3 residual pierces / lt3045
  pre-existing lethal). Each regression is ablation-characterized (§5, §5.1, §5.2): lt3045 is
  independent of the pass; mcu is partially healed (4→3) by it; tps546c23's pierce is cleared
  and only the label remains.
- **Byte-safety A/B**: `scratchpad/bytesafe_ab.py` — 8 fixtures, DEFAULT emit SHA-256
  byte-identical pass-present vs. ablated (`DEFAULT-PATH BYTE-SAFE: True`).
- **Held-out win intact**: the pass only relocates a glyph that is ALREADY pierced, to a
  strictly-pierce-reducing, no-tier-rise spot (else no-op), so it can only preserve or
  improve the sonde_u / esp_prog LoPT — it never moves a clean glyph.
