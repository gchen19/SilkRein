# Multi-rail buck PLACEMENT frontier — diagnosis + scoping

**Branch:** pcb-pipeline-dev · **Date:** 2026-06-27 · Item #3 of
`design/placer_next_session_kickoff_2026-06-27.md`. Pairs with
`design/multirail_buck_frontier_2026-06-25.md` (the ROUTING side).

## Scope of this doc
A tight diagnosis of WHY the multi-rail buck parts place poorly, so the structural
fix can be scoped before any rewrite. Parts: tps59124 (dual-rail, external FETs),
tps65263 (triple-rail), adp5052 (quad buck + LDO), tps546c23 (40-pin sync buck).

## Findings

1. **These parts have NO `layout_considerations`** — they're scored by the INTENT
   rubric (`score_datasheet_intent`), not the considerations grader. So none of the
   considerations-objective / re-side / annealing work applies; the placer runs the
   `place_intent` path.

2. **tps59124 scores 0.677.** The misses (the dominant terms):
   - `proximity` (w2, margin 0.768) — companions too far: L2 3.8 mm > 3.0 floor, C5 4.3 mm.
   - `compactness` (w1.5, margin 0.682) — L2/C5/C6/R6 loose vs courtyard floor.
   - `side` (w2, margin 0.636) — C5 want W got SW; C7 want S got SE; L1 want W got NW.
   - `isolation` (w1, 0.571) — low but satisfied. No loop term (no electricals).

3. **The FET half-bridge machinery WORKS.** `recognize_half_bridges` finds both
   rails (Q1/Q2/L1 on LL1, Q3/Q4/L2 on LL2); `_place_half_bridges` clusters + FREEZES
   the FET pair + input cap at each SW pin. The 0.677 misses are NOT the FETs.

4. **The misses are the RECIPE COMPANIONS columned by the cascade.** On a multi-rail
   part the companions belong on OPPOSITE IC edges (recipe side_hints: SW1/VBST1 W,
   SW2/VBST2 E, VFB1 NW, VFB2 NE, …). The cascade/legalizer scatters them — L2 lands
   SE @6.7 mm (wants E), L1 NW (wants W) — instead of two tight per-rail clusters.

5. **It's STRUCTURAL, not seed variance.** Best-of-N intent (n=6) lifts tps59124
   0.677→0.687, tps65263 0.741→0.753 — only +0.01. Selection won't close it.

6. **A scoring-MODEL mismatch on the inductor.** `_place_half_bridges` deliberately
   leaves the inductor to the binder (it anchors L to the CONTROLLER's SW/sense pin)
   — but on an EXTERNAL-FET controller the inductor physically belongs at the FET
   pair's SW NODE (placed at standoff, beyond the companion ring), not at the
   controller pin. So "inductor proximity to the controller SW pin" (what intent
   scores) is the wrong target for this part class — the inductor is correctly far
   from the controller pin and near the (far) FET SW node. Grading it at the
   controller pin double-penalises a layout that may be physically right.

7. **adp5052 / tps546c23 have NO corpus `spec.json`** (only tps59124, tps65263 do).
   Building them needs the gallery-script registration (see
   `scripts/render_nogold_*.py`). Add specs before iterating on those two.

## The crux (added after a hint-correction probe)

The `side` misses are NOT a hint typo. The recipe hints (SW1/VBST1 W, SW2/VBST2 E)
disagree with the synthetic QFN-24 pin octants (SW1/VBST1 pins land N, SW2/VBST2 S),
**but correcting every hint to its true pin octant makes the score WORSE: 0.677 →
0.587.** Why: `_place_half_bridges` parks the frozen FET cluster on the SW pin's edge
(N/S). Hinting the INDUCTOR to that same N/S pin then drops it ON the FET cluster →
the legalizer scatters it. With the original W/E hint the inductor dodges the FETs
but sits far from its SW pin (the proximity miss). **The inductor is trapped: its SW
pin is occupied by the FET cluster.** `_place_half_bridges` *deliberately* leaves the
inductor to the binder (lines ~1787-1794) — that exclusion is the bug. Its own
docstring says the inductor should "sit on the SW node just past the pair toward the
output"; the code never does it.

## Levers (scoped, in recommended order)

### A. Unified per-rail POWER-STAGE cluster (proof-of-value — START HERE)
Make `_place_half_bridges` ALSO place the rail's inductor (and ideally its boot cap)
as part of the frozen power-stage group — on the SW node just past the FET pair
toward the output, as its docstring already promises. This both (a) removes the
inductor↔FET collision (the cause of the scatter) and (b) completes the commutation
loop. Then re-grade: the inductor's intent proximity is currently measured to the
CONTROLLER SW pin (see B) — pairs with this. Gate on "≥2 recognized half-bridges"
(or any recognized external half-bridge) so the single-rail / integrated golds stay
byte-identical. Medium effort, no representation change. Proof-of-value: tps59124
0.677 → measurably higher, no gold regression.

### B. Fix the inductor anchoring model for external-FET controllers
Anchor the inductor (and grade its proximity) at the FET pair's SW NODE, not the
controller's sense pin, when the rail is an external half-bridge. Corrects finding
#6 so a physically-right layout isn't penalised. Touches the intent plan/grader —
keep integrated-converter parts (the gold corpus) byte-identical.

> **⚠ A and B are COUPLED — neither works alone (measured).** Prototyping A alone
> (cluster the inductor with the FETs, on the SW node past the pair) made tps59124
> WORSE: 0.677 → 0.589, with the inductor proximity collapsing (L1 11.3 mm). Reason:
> the FET cluster sits at STANDOFF (far from the controller), and intent grades the
> inductor's proximity to the CONTROLLER SW pin — so the physically-correct
> placement (inductor at the far FET SW node) is penalised. So A must land WITH B:
> cluster the inductor at the FET SW node AND re-anchor its proximity grade there.
> Do them as one change, measured together. Likewise the earlier hint-correction
> probe (0.677→0.587) failed for the same model reason. **The multi-rail external-FET
> placement gap is as much a SCORING-MODEL problem as a placement one.**

### C. Floorplan representation (sequence-pair / B*-tree) — highest ceiling, big rewrite
Makes "which IC edge each companion sits on" a native, always-legal move (directly
fixes the `side` misses across all multi-edge parts). The research's top structural
idea, but a real rewrite — defer until A (and B) plateau; gate behind a
proof-of-value on tps59124 first.

## Validation
- Intent score: `score_datasheet_intent(...).placement_score` (no considerations).
- The single-rail golds (max38641/bq25622/lmr33630/…) MUST stay byte-identical — any
  multi-rail cluster lever has to be gated on the multi-rail signal (≥2 recognized
  half-bridges, or companions hinted to ≥2 opposite edges).
- Renders: `python kicad_mcp/scripts/review_board.py` (per the render-outputs skill).

## Recommendation
Implement **A+B as ONE coupled change** on tps59124 (cluster the external-FET rail's
power stage incl. the inductor at the FET SW node, AND re-anchor the inductor's
intent proximity grade to that node), gated on "≥2 recognized external half-bridges"
so the single-rail / integrated golds stay byte-identical. That's the proof-of-value
— two prototypes that touched only ONE side (place inductor with FETs / correct the
hints) each made it WORSE, so the next attempt must move placement AND scoring
together. Hold **C** (floorplan rewrite) until A+B show the ceiling. Add corpus
`spec.json` for adp5052/tps546c23 before iterating those.

## Status — A+B SHIPPED (`acec257`)
Coupled A+B implemented and validated: **tps59124 0.677 → 0.696** (proximity
0.768→0.80, side 0.636→0.67) — the first lever to move the multi-rail score
POSITIVELY (vs the two throwaway one-sided prototypes that went negative). Gated on a
recognized external half-bridge ⇒ single-rail/integrated golds byte-identical (147
tests pass; tps65263 unchanged — integrated, no external FETs). Files: new
`half_bridge.inductor_sw_anchors`; `_place_half_bridges` seats+freezes the inductor at
the FET SW node; `recipes.datasheet_intent` + `intent_objective` re-anchor the
inductor's proximity/compactness to the FET SW pad and exclude it from the side check.

**Boot caps EXTENDED (`2b7b265`): tps59124 0.696 → 0.722** (proximity 0.80→0.94,
compactness 0.68→0.82). The boot caps (VBSTx↔SWx) were trapped like the inductor
(boot pin on the SW edge, shoved off by the FET cluster); fix = tuck them at the
controller boot pin + freeze (graded at the boot pin, so no re-anchor) + exclude from
the side check (same N/S-pin-vs-W/E-hint mismatch). Gated on a recognized external
half-bridge ⇒ golds byte-identical (125 tests).

**Remaining residual = the FB/TRIP RESISTOR DIVIDER PAIRS are SPLIT** (the side term,
now 0.50). Measured on tps59124: the VFB2 divider R6/R4 should sit together at NE, but
R4 lands at SW (opposite side); TRIP2 R3 scatters to NW. Proximity/compactness are now
fine (0.94/0.82) — it's purely that the cascade/legalizer SPLITS each 2-resistor
divider across the board.

## Status — FB/TRIP DIVIDER COHESION SHIPPED (pcb-pipeline-dev, this session)
**tps59124 0.722 → 0.755** (side **0.50→0.71**), golds byte-identical. New
`_place_fb_trip_dividers` (`board_placer.py`): groups the FB/TRIP resistor anchors by
their controller pin, re-seats each group as a cohesive 1-D stack along the IC edge,
and FREEZES it before the legalizer (which is what scattered the second leg). The
stack centre is the edge-ring packer's seed centroid leaned toward the hinted octant
by `_FB_HINT_BIAS_MM` (1.0 mm ≈ one resistor pitch) so both legs land in the hint
octant rather than straddling it. Gated on a recognized external half-bridge ⇒
integrated/single-rail golds untouched (no bridge ⇒ no-op). Eyeball-confirmed
octants: R4 **SW→N** (was opposite NE, now beside R6), R3 (TRIP2) **NW→S** (exact), R1
(TRIP1) **SE→S** (exact); cost: R6 NE(exact)→N(adjacent) — the lean shifts the
well-placed leg one octant to keep the pair whole, net side +0.21.

**Three approaches tried, in order (lessons):**
1. *From-scratch re-place at pin + hinted-escape-normal* → 0.722→0.374 WORSE. The
   recipe pins sit on the W/E package edges but the hints want N/NE/NW/S corners; the
   edge-ring packer already swings the FIRST leg to the reachable corner. Recomputing
   the escape geometry ignores that and lands the group on the raw pin edge (West),
   far from where the side metric wants it. **Trust the packer's seed, don't recompute.**
2. *Freeze the raw seed verbatim* → 0.644, **isolation 0.0** — the seed relies on the
   legalizer to push it off the switch node; freezing keeps that collision. So the
   group must be re-packed (spread) for clearance, not frozen as-is.
3. *Post-legalize re-cohesion* (let the legalizer run, then pull the scattered leg back
   beside its partner) → 0.703, and the scattered leg can't find a free corner spot
   (the input cap occupies it), so it gains nothing. **Pre-legalize freeze, not
   post-legalize repair** — the space is available before the legalizer compacts.

**Bias is DRC-validated, not score-maximised** (the standing lesson): a 2.0 mm lean
scores `side` 0.71 but over-compacts (proximity/compactness fall) and pulls a feedback
node to **1.15 mm** from the switch node; 1.0 mm is the knee — `side` 0.71 with
isolation a comfortable **1.27 mm** (baseline 1.56). Never trade real switch-node
isolation for octant credit.

## Status — adp5052 / tps546c23 corpus specs ADDED
Both multi-rail parts are now first-class corpus entries: promoted their authoring
fixtures (`tests/test_adp5052_genuine._spec`, `tests/tps546c23_build.spec`) to canonical
`tests/datasets/hand_authored_references/{adp5052,tps546c23}/spec.json` (verified
byte-identical builds; stock catalog parts, no lib symbols), and the no-gold gallery
(`scripts/render_nogold_placements.py PARTS`) loads them via `module=None` like
tps59124/tps65263. A drift guard in each test file asserts the published JSON stays
equal to the fixture construction. Current intent scores: **adp5052 0.710** (integrated
quad buck — no external half-bridges, so the FB/TRIP lever no-ops here), **tps546c23
0.532** (40-pin single buck). These are now ready to iterate (next two parts after the
tps59124 thread).

**Next:** lever C (floorplan rep) for the residual side misses (R6/R4 stuck at
N-adjacent, R2 at W-adjacent — the W/E-pin-vs-corner-hint mismatch is the structural
ceiling a sequence-pair/B*-tree rep removes by making "which IC edge" a native legal
move). tps546c23 at 0.532 is the new low-water multi-rail board to study.
