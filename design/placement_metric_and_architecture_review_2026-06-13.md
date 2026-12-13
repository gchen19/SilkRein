# Datasheet-placement — metric & architecture review (sprint kickoff)

**Written 2026-06-13**, opening a **dedicated 2-session sprint** (this + next) to
rethink the datasheet-placement *system and its metrics*, prompted by the user's
review of the D1 result:

> "The placement is far from where it needs to be. C2–C4 are placed properly but
> with too much spacing, and L1 is not rotated. The other components also don't
> have correct positions. Dedicate this + next session to reviewing this
> architecture and considering how to better design this system and make better
> metrics."

This is NOT an implementation doc. It diagnoses why the current metric lies,
proposes a better metric design, and reframes the reference representation.

## 1. The core problem: the metric lies

The oracle (`grade_datasheet_placement`) reports **mean_angle_err = 0.9°** on a
placement the user (correctly) calls "far from where it needs to be." A near-
perfect score on a visibly-wrong layout ⇒ **the metric is a weak, gameable proxy
for datasheet-equivalence.** This is the same "metric ≠ legibility" trap the
schematic-GD work hit repeatedly ([[sch_gd_metric_calibration_20260602]],
[[dont_trust_lex_tuple_alone]]), now in PCB placement.

## 2. Grounded diagnosis (measured 2026-06-13, tps61235_2layer)

ic_half = 1.51 mm (the datasheet radius unit). Datasheet wants companions at
~1.6–2.2× ic_half. Actual:

| ref | role | radius/ic_half | rot | datasheet wants |
|---|---|---|---|---|
| C2/C3/C4 | output | **2.6 / 4.3 / 5.9** | 180 | ~1.6, stacked tight |
| C1 | VIN decouple | **3.3** | 180 | ~1.7 |
| L1 | inductor | **4.3** | **0** | tight, SW pad abutting SW pin |
| C5 / R1 | CC | 3.0 / 3.6 | — | ~1.6–1.8 |
| R5/R6 / R7 | FB / EN | 3.6 / 4.7 / 4.1 | — | ~1.8–2.0 |

- **Radius inflation is systemic** — everything is 2–6× ic_half vs the datasheet's
  1.6–2.2×; the board is ~2–3× too spread. Cause: `base_scale=2.0` + radial
  stacking (`step≈1.06 ic_half`). The angle oracle does not see it (it's the
  *secondary, ungated* `radius_err`).
- **L1 is at rot=0, its SW pad 5.0 mm from the SW pin** — `_orient_min_trace` only
  flips 180° about the spec axis, so it can't rotate the inductor to abut the SW
  pin (needs 90/270 + a tight radius). D4's escape exists *because* L1 is 5 mm away.
- **Stacking pitch 2.5 mm** for 0805s (1.25 mm tall) — far looser than the
  datasheet's near-touching stack.

## 3. Why the angle oracle fails (root cause)

`grade_datasheet_placement` projects each part to **one number — angle from the IC
centroid** — and gates on its mean. That projection **discards**:
- **radius** (compactness) — reported but ungated ⇒ the spacing failure is invisible;
- **orientation** — not measured at all ⇒ L1's wrong rotation is invisible;
- **relative arrangement** — part-to-part structure (the cap column, the divider
  chain) is invisible; many distinct layouts share the same per-part angles;
- **feasibility** — it compares to datasheet radii our larger parts can't achieve,
  so even a *perfect* placement can't score the datasheet's tightness, and the
  metric can't tell "as tight as feasible" from "needlessly loose."

And nothing constrains the legalizer from perturbing the positions the metric
ignores. Net: a 1-DOF metric grading a 3-DOF-per-part (x, y, θ) problem.

## 4. What datasheet-equivalence actually requires

"Looks + connects like the datasheet," accounting for the fact that **our discrete
0805/1206 parts differ in size from the datasheet's**, so *exact coordinate match
is the wrong target.* The real target is:
1. **Same topology** — the same parts on the same sides, same relative arrangement
   (cap column, divider chain, inductor off the SW edge).
2. **Correct orientation** — each part's pads facing the right pins (power pad →
   source, SW pad → SW pin, GND pad → plane).
3. **As tight as feasible** — minimal compact spread given our part sizes (not the
   datasheet's absolute radii, but the same *intent* of tightness).
4. **Connectivity/physics** — short critical nets + small hot loops (the reason the
   datasheet is tight in the first place).

## 5. Proposed metric design — a validated *suite*, not one scalar

Decompose the objective into orthogonal, eyeball-aligned components, each catching
a failure mode from §2. None is the single headline; the suite + ground truth is.

- **M1 Pose registration** — per part, the (position, orientation) error vs the
  reference, in IC-courtyard-normalized coords. Puts **radius and rotation in the
  headline**, not just angle. (Fixes "0.9° but 2× too far / L1 unrotated".)
- **M2 Feasible-tightness** — actual cluster span ÷ the *no-overlap-floor* span for
  these exact footprints. Measures looseness independent of the datasheet's part
  sizes. (Directly catches "too much spacing"; base_scale=2.0 fails this.)
- **M3 Orientation correctness** — per part, does its net pad face its IC pin
  (power→source, SW→SW, GND→plane)? Full 0/90/180/270, per part type. (Catches L1.)
- **M4 Relative arrangement** — the part-to-part constellation / adjacency graph
  (caps stacked in a column; divider in series; siblings grouped). (Catches
  "right angle, scrambled arrangement".)
- **M5 Connectivity / SI** — critical-net length + hot-loop area (`grade_recipe_
  compliance`). Ties placement to the electrical objective + S1's finding.

## 6. Anti-Goodhart: ground the suite or it lies too

The current oracle lies because nothing validated it against the truth. **Before
trusting any new metric, build a small ground-truth corpus** and require each
metric to rank it correctly:
- a few datasheet references (tps61235 Fig 39, tps25810, bq) with a **human-judged
  GOOD placement** (the hand-authored references / EVM) **and deliberately-BAD
  ones** (the current loose D1, a scrambled one, a mis-oriented one);
- a metric is admissible only if good > bad on it (the current angle oracle would
  FAIL — 0.9° on the loose layout). Calibrate weights so the suite tracks the
  eyeball + the SI ground truth (S4/openEMS).

This is the discipline the schematic work converged on: corpus + eyeball, not a
trusted scalar ([[toy_problems_for_schematic]], [[render_and_eyeball]]).

## 7. Architecture reconsideration — reference = *intent*, not coordinates

The deeper fix: `(angle, radius)` per part is too coarse a *reference
representation*. The datasheet really specifies **layout intent**:
- **abutments** — the SW pad abuts the SW pin; the output cap straddles VOUT↔PGND;
- **cluster/column structure** — the output caps form a tight column on one side;
- **ordering** — the FB divider is a series chain VOUT→R→FB→R→GND;
- **"as close as possible"** — tightness, not a fixed radius.

A reference that encodes *intent* (an adjacency/abutment + cluster spec) lets the
placer realize it **as tightly as our parts allow**, and lets the metric score
*intent satisfaction* (abutments achieved? column formed? tight?) + physics —
which is size-robust in a way polar coordinates are not. The VLM extractor (D2)
would then extract intent (what abuts what, what clusters) rather than angles.

Reframe: **from "match the figure's coordinates" → "satisfy the datasheet's layout
intent, as tight as feasible, validated against eyeball + SI ground truth."**

## 8. Decisions (user, 2026-06-13)

1. **Reference = intent model** (§7) — abutments / clusters / ordering / tightness,
   not polar `(angle, radius)`. The deeper, size-robust fix.
2. **Ground truth = hand-authored in KiCad** — the user places the GOOD references
   by hand (their eyeball IS the bar); matches the `hand_authored_references`
   corpus convention.
3. **Placer target = the suite as GATES + an eyeball loop** — M1–M5 as separate
   corpus-validated gates, NO single trusted scalar (maximally anti-Goodhart).

## 8a. Intent-model schema (sketch, to validate next session)

A reference becomes a list of **intent constraints** an eyeball can author and a
metric can check, each size-robust (no absolute coordinates):

```
IntentRef(part="TPS61235", source="SLVSCK4A Fig 39", constraints=[
  Abut(comp="inductor",  comp_pad=SW,  ic_pin=SW),     # SW pad touches the SW pad/pin
  Straddle(comp="output",pads=(VOUT,GND), ic_pins=(VOUT,PGND)),  # cap bridges the pin pair
  Cluster(role="output", shape="column", side="N", tight=True),  # C2/C3/C4 stacked, touching
  Chain(net="FB", order=["Rtop","Rbot"]),              # divider series order
  Side(role="VIN/decouple", edge="SW"),                # coarse fallback (today's side_hint)
  Tight(scope="all"),                                  # minimize radius to the no-overlap floor
])
```

The metric scores **constraint satisfaction**: Abut → pad-to-pin gap ≤ tol;
Straddle → both pads face their pins + small loop; Cluster → members adjacent +
aligned + tight; Chain → ordering preserved; Tight → M2 feasible-tightness. The
placer realizes the constraints as tightly as the *actual* footprints allow. The
VLM extractor (D2) is repointed to extract *intent* (what abuts/clusters) rather
than angles.

## 8b. What the user hand-authors (the gate — needed before the build)

For each reference (start with **tps61235 Fig 39**; then tps25810, bq):
- **One GOOD placement** — place the IC + companions by hand in KiCad to match the
  datasheet figure as the user judges correct (tight, oriented, arranged). Save
  the `.kicad_pcb` under `kicad_mcp/tests/datasets/hand_authored_references/
  <part>/good_placement.kicad_pcb`.
- The **BAD** placements the metric must rank below GOOD are generated
  programmatically (the current loose D1 output; a scrambled-angle variant; a
  mis-oriented variant) — no hand work needed.

The GOOD board is the bar every metric is validated against (must score GOOD >
all BAD). This is the anti-Goodhart harness; it gates the rest.

## 8c. Next-session build order (gated by 8b)
1. **Corpus + harness** — load the hand-authored GOOD + generate the BADs; the
   ranking test (`good > bad` on each metric) is the first thing that must pass.
2. **Metric suite M1–M5** — implement; keep only those that rank the corpus right;
   calibrate tolerances to the GOOD board.
3. **Intent reference** — encode tps61235 Fig 39 as an `IntentRef` (8a); extend the
   oracle to score intent-satisfaction; cross-check it ranks the corpus.
4. **Placer** — drive placement from the intent (abut + tight + orient + cluster),
   not the angle proxy. Re-render; user eyeballs against the GOOD board.

## Open questions for the user
1. Reference representation: keep polar `(angle,radius)` but add tightness +
   orientation + arrangement terms, OR move to the richer **intent** model (§7)?
   → **RESOLVED: intent model.**
2. Ground-truth GOOD placements: hand-author in KiCad, or EVM gerbers?
   → **RESOLVED: hand-author in KiCad.**
3. Composite score vs suite-of-gates? → **RESOLVED: suite as gates + eyeball loop.**

## 9. GOOD board landed (2026-06-14) — the metric inversion, PROVEN

The user hand-authored `tests/datasets/hand_authored_references/tps61235/
good_placement.kicad_pcb` — and it's a **complete** datasheet-faithful layout, not
just placement: VOUT caps in a tight vertical column (N, ~1.85 mm pitch), inductor
**rotated 90°** and pulled in (SW pad→pin **2.96 mm**, was 5.0), compact control
cluster, B.Cu GND plane + via stitching. **Electrically complete: 0 unconnected,
0 DRC errors, 7 zones / 46 tracks / 45 vias.** So it doubles as SI ground truth.

**The smoking gun.** The angle oracle on this GOOD board = **8.8°**, *worse* than
the loose auto-placement's **0.9°**. The current metric **ranks the bad layout
above the good one** — not merely insufficient, *inverted*. It would reject the
correct board. Definitive anti-Goodhart evidence.

| | auto (user: "far off") | hand GOOD | which is better? |
|---|---|---|---|
| angle_err (headline) | **0.9°** | 8.8° | metric says AUTO ✗ (inverted) |
| radius_err | 2.26 | **0.96** | radius says GOOD ✓ |

Two consequences, both confirming the sprint plan:
1. **Tightness/radius is the high-value signal** the headline throws away — a metric
   weighting it already ranks GOOD > auto. M1(pose incl. radius) + M2(tightness)
   are the core; angle alone is actively misleading.
2. **The hand-encoded reference was wrong.** `TPS61235_FIG39`'s guessed angles
   (VIN 225°, EN 345°, L1 180°) disagree with the user's authoritative board
   (VIN 251°, EN 2°, L1 197°). ⇒ **derive the reference/IntentRef FROM the GOOD
   board**, don't hand-guess it. The "8.8° error" is the *reference* being wrong,
   not the placement.

Next-session build (8c) is now fully unblocked: the GOOD gate exists. Step 0 of
the harness = re-derive the reference from this board; then every metric must rank
GOOD > the programmatic BADs (the auto-placement is the first BAD, and it must
score WORSE — the current oracle fails that test today).

## 10. Suite landed (2026-06-14) — the oracle, corpus-validated

Built the metric **suite** and its anti-Goodhart gate (the build order 8c steps
1–3; the placer, step 4, is next):

- **Reference derived FROM the GOOD board** (step 0) — `placement_suite.derive_gold`
  measures every part's pose and the structural intent (VOUT output caps =
  vertical `column`; FB divider = series `chain`; the three 22 µF caps =
  `interchangeable`). Frozen to `tests/datasets/hand_authored_references/tps61235/
  derived_reference.json`. The hand-guessed `TPS61235_FIG39` angles are NOT used.
- **`placement_suite.py`** — `M1` pose (mm off the IC vs gold; interchangeable
  caps matched by optimal assignment), `M2` feasible-tightness (companion bbox ÷
  Σ courtyard — **gold-free**, a true second opinion), `M3` orientation (active
  pad faces its pin, 0.5 mm broadside tolerance so the GOOD board's broadside VIN
  decoupler passes — a calibration the corpus *forced*), `M4` arrangement (column
  collinearity + chain order). No single headline; each metric carries its
  better-direction.
- **`tests/test_placement_suite.py`** — the gate: GOOD must never score worse than
  a BAD and must strictly win the BAD's failure mode. Adversaries: the REAL
  auto-placement (built fresh, so the gate tracks the live placer) + synthetic
  perturbations of the GOOD board (loose / mis-oriented / scrambled).

**Result — the inversion is fixed, and located.** Against the real auto-placement:

| metric | GOOD | auto | direction | verdict |
|---|---|---|---|---|
| M1 pose (mm) | **0.00** | 2.66 | lower better | GOOD ✓ |
| M2 tightness | **2.39** | 5.15 | lower better | GOOD ✓ |
| M3 orientation | 1.00 | 1.00 | higher better | tie |
| M4 arrangement | 1.00 | 1.00 | higher better | tie |
| *old angle oracle* | *8.8°* | *0.9°* | *lower better* | *auto (inverted)* |

The auto board's **only** failure is looseness (M1/M2) — its orientation and
column/chain structure are already correct (the D1+ orientation work). The old
angle metric was blind to looseness because pushing parts radially outward
preserves their angle. The synthetic BADs confirm the metrics are orthogonal:
mis-orient drops **only** M3 (1.0→0.5, M1/M2/M4 unchanged); loose moves only
M1/M2; scramble hits M1/M3/M4.

## Status
Review written; sprint scoped; GOOD ground-truth board authored (complete,
floor-0, DRC-clean); **metric suite + corpus gate LANDED and green (8c steps
1–3).** The oracle now ranks GOOD ≻ the auto-placement — the bar a placer can be
driven toward. NEXT (step 4): drive the placer from `derived_reference.json`
(tight + column + abut + orient), re-render, eyeball vs the GOOD board. All on
`phase19-krt-closure-kickoff`.
