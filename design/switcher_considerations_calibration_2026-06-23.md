# Switcher layout_considerations — per-part calibration + applicability (corpus 3 → 6)

**Date:** 2026-06-23 · **Branch:** pcb-pipeline-dev · **Status:** SHIPPED
**Scope:** `design/switcher_considerations_calibration_scope_2026-06-23.md`

## What shipped

The 3 switcher golds (bq25622 / tps25810 / tps61235) now ship validated, **per-part
calibrated** `layout_considerations` and join the datasheet → guidelines → placement
gate (`tests/test_corpus_pipeline.py`, all 6 golds, stages 1-3 green). Each gold's
hand layout scores `placement_mean ≥ 0.95` with every placement rule ≥ 0.85; the
placer build is held to the same rules (Phase-D gate):

| gold | archetype | STAGE-2 hand placement_mean | per-rule (min) |
|---|---|---|---|
| bq25622  | buck-boost charger | **0.988** | loop 0.96, rest 1.0 |
| tps25810 | USB-C load switch   | **1.000** | all 1.0 |
| tps61235 | boost               | **0.970** | loop 0.93, node 0.97, rest 1.0 |

(Non-switchers unchanged: ams1117 / lm2662 / lmr33630.)

## The core question the user posed

> "We based the rules off the datasheet instead of gold positions — now we want to
> see if that applies for these layouts."

Answer: **the 7-type taxonomy is sound, but a single generic budget per type is NOT
universal.** Transcribing with the non-switcher budgets ranked these figure-faithful
golds 0.67–1.0 (the calibration finding). The rules apply — but each archetype needs
the budget set from *its own* datasheet + gold, and some rule types are genuinely N/A
on some archetypes. The deliverable is the applicability matrix below.

## Applicability matrix — which of the 7 rule types fire per archetype

`✓` = scored rule · `—` = N/A (with reason) · `≈` = covered by another rule

| rule type   | ams1117 (LDO) | lm2662 (chg-pump) | lmr33630 (buck) | bq25622 (charger) | tps25810 (load-sw) | tps61235 (boost) |
|-------------|:---:|:---:|:---:|:---:|:---:|:---:|
| loop_min    | —¹  | ✓ (flying-cap) | ✓ (input) | ✓ (input)  | ✓ (input, area) | ✓ (**output**) |
| decouple    | ✓   | ✓  | ✓ (input) | ✓ (**PMID hot only**) | ≈ loop² | —³ |
| isolation   | —   | —  | ✓ (FB↔SW) | ✓ (I2C↔SW) | —⁴ | ✓ (FB,CC↔SW) |
| path_short  | ✓   | ✓  | ✓ | ✓ | ✓ | ✓ |
| node_min    | —   | —  | ✓ (SW) | —⁵ (inner-dropped SW) | — (no SW) | ✓ (SW on top) |
| plane       | ✓   | ✓  | ✓ | ✓ | ✓ | ✓ |
| thermal     | —   | —  | ✓ (EP) | (copper f/u) | (copper f/u) | — |

1. LDO has no high-di/dt commutation loop.
2. The IN1 bypass cap **is** the loop_min loop — a separate decouple rule is N/A
   (both IN1 caps bind as bulk; no distinct decouple-role cap).
3. **Boost: the input cap is OUT of the hot loop** (input current is smoothed by the
   inductor; the hot caps are the OUTPUT caps, graded by `loop_min`). CIN/CC are soft
   secondary bypasses the gold places loosely (4.79 / 2.21 mm → 0.47 / 0.76 under the
   hot-decoupler metric) — placed companions, **not scored**.
4. The load switch has **no switching node**, so §10.1's "REF away from switching
   signals" has no aggressor.
5. **bq's SW is via'd to an inner layer** (§11.1 pt5) — the top-surface pad span
   (6.07 mm) is not the node, so the top-layer `node_min` metric does not apply.

### The unifying applicability rule that emerged

**`decouple` is scored only for the HOT-loop input bypass cap.** The decouple metric
(proximity slack good 0.75 / bad 3.0 mm + the mounting-loop inductance) is calibrated
to high-di/dt caps. Applying it to a *soft* bypass — a boost input cap, a charger BAT
or REGN gate-driver bypass, a control-pin (CC) cap — is a category error the golds
confirm: the designer places the hot caps tight and the soft caps wherever they fit.
So the soft caps remain `companions` (placed, with datasheet provenance) but are not
SCORED considerations. This is the cross-archetype generality the taxonomy needed.

## The per-part calibration levers used (and why each is first-principles-honest)

* **bq loop budget — `loop_ring_fraction = 0.40`** ⚠ **SUPERSEDED 2026-08-23 → 0.52,
  see the addendum at the bottom of this file (SR-1076).** (a CONSIDERATIONS-LOCAL field on the
  loop_min rule, NOT the recipe `electricals`). The generic `L_max = ring·VIN·t_edge/I`
  = 1.95 nH (ring 0.25) is unreachable by the 4-layer hand (ΣL 3.36 nH), yet that loop's
  AREA (12.3 mm²) is *inside* the gold-calibrated good band (15 mm²). The inductance
  budget and the area band only reconcile at ring ≈ 0.40 — the integrated-FET charger's
  PMID/SW Vds abs-max sits well above 5 V VBUS, so a 40 % overshoot is its real budget.
  Kept off `electricals` so `score_datasheet_intent` (and the intent gate) is byte-
  unchanged — the scorer rescales the budget locally (`considerations_grader._grade_loop_min`).
* **isolation clearances from the gold** — both datasheets are QUALITATIVE on I2C/FB↔SW
  ("route away from SW"; tps61235 gives no number at all). The trustworthy gold figure
  is the only ground truth, so `min_clearance_mm` = the gold-faithful value (bq 1.3 mm;
  tps61235 1.0 mm) vs the generic 2.0 that ranked the golds 0.27–0.63. (This is exactly
  the corpus's purpose: the gold sets the budget the datasheet leaves unquantified.)
* **drop / omit by applicability** — bq node_min (inner-dropped SW), bq decouple
  VBUS/BAT/REGN, boost/load-switch decouple (footnotes 2-5).

## Files

* `kicad_mcp/.../library/{bq25622,tps25810,tps61235_2layer}.json` — `layout_considerations`
  blocks + `_layout_considerations_note` (per-part calibration + applicability findings).
* `kicad_mcp/.../recipes/schema.py` — `LayoutConsideration.loop_ring_fraction`.
* `kicad_mcp/.../recipes/considerations_grader.py` — `_grade_loop_min` rescales L_max
  by the considerations-local ring (intent path untouched).
* `kicad_mcp/tests/test_corpus_pipeline.py` — GOLDS `types` for the 3 switchers,
  coverage 6/6, per-gold `min_orient` (tps61235 0.9: placer leaves one boost output
  cap broadside — a placer limitation, build-neutral to the considerations).
* `scripts/render_scoring_lenses.py` — `all` renders all 6 (switcher registration);
  output `kicad_mcp/renders/pcb/2026-06-23/scoring-lenses/`.

## Gold-free gate (the gold is an ORACLE, not a dependency)

The hand reference is a development oracle for *devising* the rules — it is **never a
runtime dependency or an answer key.** Verified + enforced:

* **Runtime is gold-free.** Neither the placer (`build_project`) nor the scorer
  (`score_layout_considerations`) reads any gold file — grep-confirmed (the only
  "gold" mentions are docstring comments). The algorithm wires from the datasheet
  recipe; the scorer grades on datasheet budgets + physics.
* **The gate is gold-free.** `test_corpus_pipeline` STAGE 2 was changed from "rank the
  hand gold high" (an answer-key gate, circular when budgets are gold-calibrated) to
  a DISCRIMINATION test: build FROM THE DATASHEET RECIPE ONLY, scramble that same
  placement, and require the scorer to rank the real board ≥ 0.2 above the scramble.
  No assertion reads the gold; the hand-gold score is a labelled `-s` oracle print.
* **The scorer discriminates without the gold** — measured placer-output vs scrambled:
  bq +0.65 (0.967 vs 0.316), tps25810 +0.49 (1.0 vs 0.511), tps61235 +0.55 (0.882 vs
  0.333). The first-principles rules are meaningful on their own merits.

### Robustness across RNG reseeds (the placer is stochastic, not force-fixed)

Building from the datasheet across `refine_seed` 0-5 gives genuinely different boards
(part drift up to 7.7 mm), so the placer does NOT pin positions. Compliance per seed:

* **tps25810** — seed-invariant, 1.000 every seed.
* **tps61235** — stable 0.86-0.88, all rules satisfied every seed (but `node_min` sits
  at ~0.42 across all seeds — the placer never tightens the SW node).
* **bq25622** — **seed-FRAGILE**: 0.967 (seed 0-1) → 0.928 (2-3) → 0.824 (4) → 0.591
  with rules FAILING (5). The stage-3 default-seed pass (0.967) is a *favourable*
  sample, not robust. ⚠ OPEN: the placer should reliably hit bq's loop/decouple rules
  across seeds (best-of-N at build, or a more reliable refine) — not seed-luck.

### Where the gold still influences (oracle-derived budget constants — not a runtime dep)

Two budget VALUES were read off the gold because the datasheets give no number; they
are constants in the recipe (runtime never reads the gold), but they encode gold
knowledge and may not generalise to a no-gold part — flagged for first-principles
re-derivation: `isolation min_clearance_mm` (1.3 / 1.0) and `loop_ring_fraction` (0.40).

## Verified

* `tests/test_corpus_pipeline.py` — 20 passed (all 6 golds; STAGE 2 = gold-free
  discrimination, STAGE 3 = placer-output rule-compliance).
* `tests/test_layout_considerations.py`, `test_placement_suite.py` — green.
* `test_bq25622_genuine.py` / `test_tps25810_genuine.py` / `test_sw_inner_layer.py`
  — green EXCEPT one **pre-existing** failure on HEAD (`test_intent_default_lifts_
  score_without_hurting_loop`: intent 0.732 < hpwl 0.738, identical with all my
  changes stashed — a prior placer-output drift, unrelated to this work).

---

## Addendum 2026-08-23 — `loop_ring_fraction` re-derived under a HARD verdict (SR-1076)

`loop_ring_fraction = 0.40` above was fitted under the **soft** `loop_min` verdict, where
`satisfied` held up to `loop_inductance_bad_factor` (3×) the budget. "Reconcile the
inductance budget with the area band" was executed against the **ramp score** — 0.40 makes
the gold read `margin 0.96`, "good-but-not-perfect, as it should".

**SR-1052 (`27c7a255`, 2026-08-22) changed the semantics**: `satisfied = measured <= threshold`,
hard at the budget. It re-validated that against the four golds in
`test_layout_considerations.GOLDS` — the four graded on the *generic* area/span band, all
comfortably inside. It never scored the three **switcher** golds, which live in
`test_corpus_pipeline.py`. Both switcher golds with a per-part budget were over it:

| gold | loop_min measured | budget τ | verdict on `bcfd8692` |
|---|---|---|---|
| bq25622  | **3.36 nH**   | 3.12 nH (ring 0.40) | **MISS** (margin 0.96) |
| lmr33630 | 7.51 mm²      | 15 mm²   | ok |
| lm2662   | 4.84 mm       | 6.34 mm  | ok |
| tps25810 | 10.24 mm²     | 15 mm²   | ok |
| tps61235 | **18.31 mm²** | 15 mm²   | **MISS** (margin 0.93) → SR-1118 |

A budget the trustworthy hand reference cannot meet is **unsatisfiable in principle** — no
datasheet-faithful placement can pass it. That is what turned
`test_stage3_placement_realises_guidelines[bq25622]` into an undeclared red on `main`:
the placer measures **3.65 nH vs τ 3.12 nH**. Bisected to `27c7a255`; its parent `1b245b2b`
is green **with the identical 3.65 nH** — a verdict change, not a placement regression.

**Re-derivation.** Same reconciliation principle as the original, now applied to the two
estimators' **verdicts** rather than to the ramp score. The gold's loop occupies
`12.30 / 15.0 = 82.0 %` of the generic area band; set `L_max` so it occupies the same
fraction of the inductance budget:

    L_max = 3.36 / 0.820 = 4.098 nH
    ring  = 0.25 × 4.098 / 1.953 = 0.5245   →  **0.52**  (L_max = 4.06 nH)

The gold then sits at 82.7 % of the inductance budget against 82.0 % of the area band — the
two estimators agree on the reference board under both the score *and* the verdict. The
placer's 3.65 nH / 11.8 mm² is inside both, consistently. A gross violation (≥ 2× budget —
the toy-T2 case SR-1052 was written for) still reads MISS.

**The objective anchor is NOT the verdict boundary (the second half of the fix).**
`considerations_objective` (the placer surrogate) was overriding its loop anchor with the
consideration's per-part `loop_ring_fraction`, contradicting the schema's own contract
("Local to `score_layout_considerations`: the recipe `electricals.ring_fraction` — hence
`score_datasheet_intent` **+ the placer** — is left untouched"). Raising the verdict budget
therefore also loosened the optimiser, and that measurably shipped a WORSE board. Sweeping
the anchor with everything else fixed (`place_best_by_rules`, `n_seeds=4`):

| placer anchor | loop_min | m3_orient |
|---|---|---|
| 0.25 / 0.30 / 0.36 / 0.40 / 0.44 / 0.46 | **3.65 nH** | **1.000** |
| 0.48 / 0.52 / 0.56 | 3.76 nH | 0.818 |

Identical placement for every anchor that leaves the ramp **unsaturated**; once the budget
saturates the loop term (≥ 0.48) it stops ranking candidates and the winner flips to a
bigger loop *and* two broadside caps. The two constants have genuinely different jobs — an
objective anchor wants to stay unsaturated so it keeps discriminating, a verdict boundary
must admit the datasheet-faithful reference — so the objective now anchors on the generic
`electricals.ring_fraction` (0.25) as the schema always said it did. On the only recipe that
carries `loop_ring_fraction` (bq25622) this is **placement-neutral vs `main`**: the 0.25 row
and the 0.40 row are the same board.

**New gate.** `test_corpus_pipeline.py::test_loop_budgets_admit_the_trustworthy_golds`
asserts every corpus gold satisfies its own `loop_min` budget, with `tps61235` declared in
`_LOOP_BUDGET_KNOWN_UNMET` naming SR-1118. The dict is asserted **both ways**, so the
declaration expires the moment the underlying budget is fixed.

**Still open** (unchanged from "Where the gold still influences" above): both
`loop_ring_fraction` and the `isolation min_clearance_mm` values remain oracle-derived
constants. 0.52 is a better-posed number than 0.40 — it is a verdict boundary rather than a
ramp anchor — but it is still read off the gold, not off a datasheet abs-max. SR-1118 tracks
the same gap for tps61235, where no per-part lever exists at all.

---

## Addendum 2026-08-23 — the loop AREA band is now GEOMETRY-DERIVED (SR-1118)

The addendum above left `tps61235` declared unmet: **18.31 mm² vs τ 15 mm²**, with no
per-part lever, because that part ships no `electricals` and grades on the *generic*
`IntentThresholds.loop_area_good_mm2` band. The three candidate fixes it listed were (1) a
per-part `loop_area_good_mm2` mirroring `loop_ring_fraction`, (2) inventing `electricals`
for the boost, (3) deciding the flat band is simply wrong. **(3) is the answer**, and the
reason is dimensional rather than stack-up.

### Why a flat mm² total cannot be a verdict

The measurement is a **sum over the hot-loop companions** of the quad
`[IC power pin → cap power pad → cap gnd pad → IC gnd pin]`. To first order that quad is

    A ≈ ½ · (IC power↔gnd pin separation + cap pad span) · (pin → cap distance)

— a **package/footprint constant** times the one distance a placer actually controls.
Measured on the corpus (`A / d` recovered per companion, hand golds):

| gold | pkg pin sep `d(pwr,gnd)` | hot-loop caps | Σ area |
|---|---|---|---|
| max38641 | 1.90 mm | 1 | 2.21 mm² |
| lmr33630 | 1.27 mm | 2 | 7.51 mm² |
| tps25810 | 1.59 mm | 2 | 10.24 mm² |
| bq25622  | 0.80 mm | 3 | 12.29 mm² |
| tps61235 | 1.62 mm | 3 | **18.31 mm²** |

A flat total therefore charges a part twice for geometry no placement can buy back: the
TPS61235's VQFN-HR puts VOUT 1.62 mm from PGND against the BQ25622 QFN's 0.80 mm, **and**
its third chained output cap costs ~3× the first because caps cannot stack. That is exactly
what `IntentThresholds`' own introducing docstring predicted — "``good`` is the honest
*floor* the gold board proves achievable, **not a first-principles target** (R5 calibrates
these properly; for now they are documented and overridable)". R5 then geometry-derived
proximity, `node_min`, `path_short`, compactness and the flying-cap `loop_min` branch, and
left this one constant behind. SR-1052 promoted the leftover to a hard **verdict**, at which
point one number had to be ACHIEVABLE on every package. It is not.

### The repair: the floor may RAISE the band, never lower it

`considerations_grader._loop_area_floor_mm2` computes what the *same cap set* would
enclose at its **irreducible** distance instead of its actual one:

    floor = Σ_r  A_r · (d_floor_r + r·body_r) / d_r

`d_floor_r` is `_proximity_floor` (the courtyard ESCAPE floor — the closest this cap can
sit to this pin on this package), `r` its rank on the same net nearest-first, and `body_r`
one full cap body — **verbatim the R5 proximity/compactness chain**. `A_r / d_r` is the
placement-INVARIANT package constant, so the floor does not follow the board. No gold
measurement enters. The verdict budget becomes `τ = max(flat band, floor)`.

| gold | Σ area | flat band | geometric floor | τ = max | verdict |
|---|---|---|---|---|---|
| max38641 | 2.21 mm² | 15 mm² | 3.03 mm² | 15 mm² | ok (unchanged) |
| lmr33630 | 7.51 mm² | 15 mm² | 10.42 mm² | 15 mm² | ok (unchanged) |
| tps25810 | 10.24 mm² | 15 mm² | 11.75 mm² | 15 mm² | ok (unchanged) |
| tps61235 | 18.31 mm² | 15 mm² | **28.97 mm²** | **28.97 mm²** | **ok (FIXED)** |

`bq25622` (inductance regime) and `lm2662` (flying-cap bridge span) never reach this path.
Exactly one budget moves, on exactly the part whose package demanded it.

### Why "raise only", and why `margin` is untouched — both measured

The first cut of this change let the floor **replace** the flat band and re-anchored the
ramp on it. Both halves were wrong, and the corpus said so:

* **Replacing it fails boards for being tight.** The floor is a *relative* measure. The
  max38641 PLACER board encloses **0.54 mm²** — 4× tighter than its own hand gold — but
  sits at 1.46× its own escape floor, so a purely relative budget read `[MISS] 0.54 mm²
  (τ 0.37 mm²)` and `test_placer_output_is_rule_compliant[max38641]` went red. Absolute
  tightness has to keep passing on its own merits.
* **Re-anchoring `margin` moves the PLACER.** `place_best` selects candidates on
  `placement_mean`, so a floor-anchored ramp saturates the loop term and stops it ranking
  — the SR-1076 failure mode exactly. Measured: `test_stage3_placement_realises_guidelines
  [tps61235]` flipped its winner to a board with two broadside caps, `m3_orient`
  1.000 → 0.800.

So `margin` stays on the flat soft ramp — SR-1052's own split, "margin stays soft (it is the
score); satisfied is the verdict" — and only `satisfied`/`threshold` see the raised budget.
Every gold's margin is byte-identical to `main`, hence **the placer is byte-unchanged**.

### It does not become vacuous

`test_loop_area_geometric_floor_never_lowers_the_budget` pins both directions: on
lmr33630/max38641 the flat band must still stand at 15 mm² for the gold *and* for a board
with its input cap dragged 6 mm out — a budget that followed the measurement would have
moved. SR-1052's `test_loop_min_verdict_is_hard_at_the_budget` is **untouched** (lmr33630 at
+6 mm: 16.97 mm² > τ 15 mm², margin 0.956, MISS).

### Contained to the verdict

The change lives in `considerations_grader._grade_loop_min`, exactly where
`loop_ring_fraction` lives, so `score_datasheet_intent` (the intent gate) and
`intent_objective` (the placer surrogate) keep the flat band and stay byte-unchanged —
the same containment SR-1076 argued for on the inductance side. The flat band alone stands
when the courtyard geometry is unavailable, or when it covers only SOME of the summed
quads (a companion with no `max_dist_mm` has no proximity floor; budgeting a subset against
a full sum would manufacture a MISS), mirroring `prox_chain_step_mm`'s fallback doctrine.

`_LOOP_BUDGET_KNOWN_UNMET` is now **empty**.

### Accepted, not fixed

* SR-1076's `ring = 0.52` was derived by reconciling bq25622's loop against *the flat 15 mm²
  band* (`12.30/15.0 = 82.0 %`). bq25622's own verdict is unmoved — it grades on the
  INDUCTANCE path, so the area band is never its budget — but the *reconciliation anchor*
  now reads against a different number: its geometric floor is 16.27 mm², so the same
  principle would give `12.30/16.27 = 75.5 %` ⇒ ring ≈ 0.57. **Nothing was re-derived
  here** — 0.52 still admits the gold (3.36 nH vs L_max 4.06 nH), still rejects SR-1052's
  gross-violation case, and re-fitting it would re-open a decision SR-1076 just made. Filed
  as **SR-1145**.
* `mounting_loop_inductance(..., plane_depth_mm=0.2)` is hard-coded, which is right for a
  4-layer stack-up and wrong for the 2-layer golds (the return closes through B.Cu at
  ~1.6 mm, understating ΣL ~8×). Only bq25622 (4-layer) reaches the inductance regime
  today, so this is latent — but it is why option (2) above, "give the boost `electricals`",
  was rejected: measured, the only (VIN, t_edge, I) triples that let the tps61235 gold pass
  at the generic ring 0.25 were ones chosen to make it pass. Filed as **SR-1144**.
