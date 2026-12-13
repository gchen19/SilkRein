# SR-596 framing 1 — per-cluster rotation, measured on the M1-M4 placement suite

**Date:** 2026-09-19 · **Branch:** `feat/596-placement-rotation-aware-packing` ·
**Scope:** the BOUNDED slice named in the 2026-08-23 triage comment on
SR-596 — *"pick ONE rotation per
cluster and re-measure the M1-M4 placement suite"*. Pure geometry: no router, no
Freerouting, no sch_gd gate train, no golden re-records.

**Verdict up front: LATERAL — it buys trace length and pays for it in gold pose,
and on one board it still breaks the column.** The knob ships **default OFF** with
its measurement; nothing about the default path changes. Framing 2 (rotation as a
genuine legalizer DOF) stays **deferred**, and the `deferred` label on SR-596 stays
correct for it.

---

## 1. What the restriction is

`_orient_min_trace` (`authoring/pcb/placer_anchor_geom.py` — moved out of
`board_placer.py` by the SR-604 split, PR SR-1614; LIMITATIONS still said
`board_placer.py`, fixed in this branch) turns each companion so its *active pad*
— the pad on the IC pin's net — faces that pin. But outside the one
`_BRIDGE_BALANCE_ROLES` case (the inductor) it evaluates only

    {base_rot, base_rot + 180}

the 180° flip of the part's **authored** rotation. A 90° turn onto the other axis
is unreachable by construction, and `recipes/datasheet_placement.py` seeds
`p.rotation_deg = 0.0` — so rotation is an *input* to the legalizer, never
something it searches.

LIMITATIONS records both the cost and why the obvious widening fails: freeing
every companion independently cuts trace length (tps61235 −20 %) but the rotated
AABBs re-flow the packer and the column collapses (tps61235 M4 1.0 → 0.5, M1 0.79
→ 1.40).

## 2. Is the recorded cost still real? (the in-place oracle)

LIMITATIONS' "measured cost" numbers are an **in-place** oracle: hold the finished
position, rotate the part through all four grid angles, take the best active-pad→pin
**edge** gap. Reproduced on today's tree (shipped recipe, `build_project` defaults):

| board | companion | gap @ shipped rot | best of 4 | avoidable | LIMITATIONS said |
|---|---|---|---|---|---|
| bq25622 | C5 | 3.150 (rot 0) | 2.136 (rot 270) | **1.014** | 1.03 (5.07 vs 4.04) |
| bq25622 | C2 | 3.150 | 2.282 (rot 90) | 0.868 | 0.73 |
| bq25622 | C7 | 1.923 | 1.700 (rot 270) | 0.223 | 0.45 |
| bq25622 | C1 / C3 / C4 | — | — | 0.425 / 0.136 / 0.225 | — |
| tps61235 | C3 | 2.830 | 0.930 (rot 0) | **1.900** | 0.77 |
| tps61235 | C2 | 4.810 | 3.960 (rot 90) | 0.850 | 0.90 |
| tps61235 | C4 | 2.810 | 1.960 (rot 90) | 0.850 | 0.86 |
| tps61235 | C1 | 2.437 | 1.625 (rot 270) | 0.812 | 0.94 |
| tps61235 | C5 | 0.825 | 0.250 (rot 270) | 0.575 | — |
| tps25810 | R1 | 0.980 | 0.500 (rot 270) | 0.480 | 0.53 |
| tps25810 | R2 | 1.850 | 1.850 | **0.000** | 0.43 |
| ams1117 | C1 / C2 | 0.750 / 0.750 | 0.000 / 0.050 | 0.750 / 0.700 | — |
| lm2662 | C1 / C2 / C3 | 0.800 / 0.750 / 0.771 | 0.430 / 0.000 / 0.000 | 0.370 / 0.750 / 0.771 | — |
| lmr33630 | all 7 | — | — | **0.000 everywhere** | — |
| max38641 | all 5 | — | — | **0.000 everywhere** | — |

The claim **holds in the quantity that matters** (avoidable mm), and the absolute
gaps have tightened since the record — bq25622 C5 is 3.15 mm today, not 5.07, but
still carries ~1.0 mm of avoidable trace. Two entries have gone stale the other
way: tps25810 R2's avoidable is now 0.00 (was 0.43), and tps61235 C3's is now
1.90 (was 0.77). Two boards — **lmr33630 and max38641 — have nothing to win at
all**: every companion is already at the grid-optimal angle.

Note the shape of where the win lives: **ams1117 and lm2662 carry 0.37-0.77 mm of
avoidable gap per cap and the search below cannot reach any of it**, because those
caps are between-pins GND bridges (`pin2`) and rotating one destroys the straddle
the bridge exists to make. That exclusion is deliberate; it is also the single
biggest chunk of unreachable win in the corpus.

## 3. What was built

`BoardPlacerConfig.cluster_rotation` (opt-in, default `False`), reachable from
`build_project(..., cluster_rotation=True)` — the recipe path builds its own
placer config, so a dataclass-only knob would be unreachable exactly where it
matters (SR-1440's lesson, same wiring as SR-1404's `loop_orient_trial`).

* **The DOF is the CLUSTER**, keyed `(anchor IC, side_hint)` — the placer's own
  grouping, since the edge-ring packer packs a `side_hint` group as one row. Every
  member gets the same rotation **delta** (0/90/180/270), so members keep their
  relative orientation by construction. Companions without a hint fall into the
  IC's single `*` bucket rather than being rotated alone.
* The clusters are genuinely plural, not a per-part search in disguise:

  | board | clusters (members) |
  |---|---|
  | tps61235 | `U1/N` C2 C3 C4 · `U1/S` C5 R1 R5 R6 · `U1/SE` R7 · `U1/SW` C1 |
  | bq25622 | `U1/*` C8 R1 R2 · `U1/E` C4 C5 · `U1/N` C1 C2 · `U1/NW` C3 · `U1/S` C7 · `U1/W` C6 |
  | tps25810 | `U1/E` C3 · `U1/N` R2 · `U1/W` C1 C2 |
  | lmr33630 | `U1/E` C4 R1 · `U1/NE` C3 · `U1/S` R2 · `U1/W` C1 C2 |
  | max38641 | `U1/*` C1 C2 C3 R1 |
  | ams1117 | `U1/*` C1 · `U1/E` C2 |
  | lm2662 | `U1/*` C3 · `U1/S` C2 |
* **Excluded:** between-pins bridges (`pin2`), companions with no resolvable
  `face_pad`/`pin`, and `_BRIDGE_BALANCE_ROLES` (the inductor) — the one companion
  that already searches the full grid, on a *balance* objective the single
  active-pad gap would overwrite.
* **The `pin2` filter is not complete, and the search says so.** A cap that
  `_maybe_bridge_to_gnd` auto-bridges is rebound to a between-pins anchor *during*
  placement, which no pre-placement filter can see; it stays a candidate, and the
  between-pins branch then derives its rotation from the straddle geometry and
  ignores the force. The search detects this from the finished board
  (`rotation_not_reached` in the report) rather than letting a board look
  "measured and declined" when the lever never reached it. On the corpus that is
  **every eligible cap of ams1117 and lm2662** — see §5.
* **Judged on the finished board, never at the seed** (the SR-1404 lesson: the
  packer, the rank wrap, the legalizer and the intent refine all move a companion
  after its angle is picked). Objective = Σ active-pad→pin **edge** gap over every
  eligible companion — the same quantity §2 measures and the same edge convention
  `extract_poses` uses.
* **Acceptance is board-wide, not cluster-local.** Rotating one cluster re-flows
  the packer for its neighbours, so a cluster-local win paid for by everyone else
  is not a win. Greedy, one cluster at a time; cost `1 + 3C` placements.
* **No M1-M4 guard in the acceptance rule.** Whether per-cluster rotation
  preserves the structure is the question being measured; building the answer into
  the acceptance would beg it.

## 4. Measurement — M1-M4 (+M6/M7), per board, flag OFF vs ON

Both arms use the **shipped library recipe** and differ only in the flag.
Measured in two configurations, because the corpus has two:

* **A — `build_project` defaults** (`place_intent=True`, the intent-objective
  refine): what a user actually gets today.
* **B — `place_intent=False`**: the `intent_ref` anchoring in isolation. This is
  the arm the placement suite's `test_intent_realizer_beats_default_on_pose` uses
  and the arm LIMITATIONS' *M4 = 1.0* column claim lives on.

M1 pose mm ↓ · M2 tightness ↓ · M3 orient ↑ · M4 arrange ↑ · M6 pin-gap mm ↓ ·
M7 loop mm ↓ · Σgap = board-wide active-pad→pin sum (the objective) ↓.

### A — `place_intent=True` (shipped default)

| board | M1 | M2 | M3 | M4 | M6 | M7 | Σgap mm | board changed? |
|---|---|---|---|---|---|---|---|---|
| tps61235 | 2.102 → **2.313** | 3.378 → 2.885 | 0.90 → 1.00 | 0.50 → 0.50 | 1.219 → 1.056 | 6.652 → 6.209 | 28.383 → **21.964** (−22.6 %) | yes |
| tps25810 | 1.498 → 1.462 | 3.933 → 3.359 | 1.00 → 1.00 | 1.00 → 1.00 | 0.246 → 0.246 | 5.969 → 5.616 | 5.751 → 5.601 (−2.6 %) | yes |
| bq25622 | 1.299 → **1.411** | 2.230 → 2.179 | 1.00 → 1.00 | 1.00 → 1.00 | 0.411 → 0.298 | 6.799 → 6.441 | 25.252 → **20.261** (−19.8 %) | yes |
| lmr33630 | 2.437 → 2.382 | 4.916 → 4.916 | 1.00 → 1.00 | 1.00 → 1.00 | 0.110 → 0.110 | 5.303 → **5.313** | 5.358 → 5.345 (−0.2 %) | yes |
| ams1117 | 3.244 → 3.244 | 1.504 → 1.504 | 1.00 → 1.00 | 1.00 → 1.00 | 0.000 → 0.000 | 4.665 → 4.665 | 1.500 → 1.500 | **byte-identical** |
| lm2662 | 0.722 → 0.722 | 4.143 → 4.143 | 1.00 → 1.00 | 1.00 → 1.00 | 0.116 → 0.116 | 3.279 → 3.279 | 2.321 → 2.321 | **byte-identical** |
| max38641 | 2.533 → 2.533 | 4.514 → 4.514 | 1.00 → 1.00 | 0.00 → 0.00 | 0.222 → 0.222 | 5.583 → 5.583 | 4.352 → 4.352 | **byte-identical** |

### B — `place_intent=False` (intent_ref anchoring alone)

| board | M1 | M2 | M3 | M4 | M6 | M7 | Σgap mm | board changed? |
|---|---|---|---|---|---|---|---|---|
| tps61235 | 1.490 → **2.024** | 3.310 → 2.885 | 1.00 → 1.00 | **1.00 → 0.50** | 1.167 → 1.130 | 6.108 → 5.876 | 27.733 → **22.160** (−20.1 %) | yes |
| tps25810 | 1.519 → 1.459 | 4.088 → 3.136 | 1.00 → 1.00 | 1.00 → 1.00 | 0.246 → 0.242 | 6.299 → 5.890 | 6.251 → 6.081 (−2.7 %) | yes |
| bq25622 | 1.227 → **1.290** | 2.062 → **2.120** | 1.00 → 1.00 | 1.00 → 1.00 | 0.314 → 0.267 | 6.530 → **6.696** | 24.182 → 22.393 (−7.4 %) | yes |
| lmr33630 | 2.437 → 2.382 | 4.916 → 4.916 | 1.00 → 1.00 | 1.00 → 1.00 | 0.110 → 0.110 | 5.303 → **5.313** | 5.358 → 5.345 (−0.2 %) | yes |
| ams1117 | 3.244 → 3.244 | 1.504 → 1.504 | 1.00 → 1.00 | 1.00 → 1.00 | 0.000 → 0.000 | 4.665 → 4.665 | 1.500 → 1.500 | **byte-identical** |
| lm2662 | 0.722 → 0.722 | 4.143 → 4.143 | 1.00 → 1.00 | 1.00 → 1.00 | 0.116 → 0.116 | 3.279 → 3.279 | 2.321 → 2.321 | **byte-identical** |
| max38641 | 2.720 → 2.720 | 5.002 → 5.002 | 1.00 → 1.00 | 0.00 → 0.00 | 0.322 → 0.322 | 5.833 → 5.833 | 5.352 → 5.352 | **byte-identical** |

### What the search actually decided

`result["placement"]["cluster_rotation_trial"]`, both configurations:

| board / config | clusters | placements | rotations taken | `rotation_not_reached` | Σgap before → after |
|---|---|---|---|---|---|
| tps61235 / A | 4 | 13 | `U1/N+270°`, `U1/S+270°` | — | 28.383 → 21.965 |
| tps61235 / B | 4 | 13 | `U1/N+270°`, `U1/S+270°`, `U1/SW+270°` | — | 27.733 → 22.160 |
| bq25622 / A | 6 | 19 | `U1/E+270°`, `U1/N+90°` | C7, C8 | 25.253 → 20.261 |
| bq25622 / B | 6 | 19 | `U1/E+270°`, `U1/N+90°`, `U1/NW+270°`, `U1/S+90°` | — | 24.183 → 22.392 |
| tps25810 / A | 3 | 10 | `U1/E+90°` | — | 5.751 → 5.601 |
| tps25810 / B | 3 | 10 | `U1/E+90°`, `U1/N+270°` | — | 6.251 → 6.081 |
| lmr33630 / A,B | 4 | 13 | `U1/NE+90°` | — | 5.358 → 5.345 |
| ams1117 / A,B | 2 | 7 | *(none — lever never landed)* | **C1, C2 (all)** | 1.500 → 1.500 |
| lm2662 / A,B | 2 | 7 | *(none — lever never landed)* | **C2, C3 (all)** | 2.321 → 2.321 |
| max38641 / A,B | 1 | 4 | *(none — genuinely declined)* | — | 4.352 → 4.352 |

Re-run twice; byte-for-byte identical decisions both times (the search is a
discrete grid with fixed iteration order).

Note that every accepted rotation is a **90° or 270°** delta — never 180°. That
is the point of the issue confirmed empirically: the win the shipped orienter
cannot see is the *other axis*, and the 180° flip it can already reach never wins.

## 5. Reading the result honestly

**It fires on 4 of 7 boards and is byte-identical on the other 3 — but the three
are inert for two different reasons, and only one of them is "declined".**

* **max38641 genuinely declined**: §2's oracle says zero avoidable gap on every
  companion, so there is nothing to win, and the search agrees.
* **lmr33630** is nearly the same story (zero avoidable everywhere; it still
  accepts a 0.013 mm `U1/NE+90°` improvement).
* **ams1117 and lm2662 are a DROPPED LEVER, not a decline.** §2 says they carry
  0.37-0.77 mm of avoidable gap per cap — the highest per-cap fraction in the
  corpus — and the search reports `rotation_not_reached` on *every* candidate:
  `_maybe_bridge_to_gnd` rebinds those caps to between-pins bridges during
  placement and that branch never consults the force. Their byte-identity is
  therefore **not evidence that per-cluster rotation doesn't help there**; it is
  evidence the experiment could not be run on them. This is exactly the failure
  shape the repo's own `feedback_a_committed_probe_may_never_have_run` note
  describes, caught here only because the search checks the finished board
  against what it forced.

**The objective moves a lot.** Σ active-pad→pin gap falls 22.6 % / 19.8 % on the
two big intent boards. That is the trace length SR-596 is about, and per-cluster
rotation does reach it.

**But it is not free, and the price lands on the gold pose.** M1 regresses on
exactly the two boards where the win is largest — tps61235 +0.21 (A) / +0.53 (B),
bq25622 +0.11 (A) / +0.06 (B) — and improves only where the win is small
(tps25810, lmr33630). That is the shape of a Goodhart trade, not a free lunch:
the search is optimising a quantity the M-suite does not grade, and the metric that
grades *datasheet faithfulness* pays.

**Framing 1's structural premise does not hold on tps61235.** The whole point of
"one rotation per cluster" is that it *"preserves alignment by construction"*. It
does not: in arm B, tps61235's M4 collapses **1.0 → 0.5** — the identical column
break LIMITATIONS attributes to freeing every companion. One rotation per cluster
preserves relative **orientation**, not relative **position**: the members' AABBs
change together, the legalizer re-packs the row, and the column's perpendicular
spread grows past the M4 band. On the other three firing boards M4 is preserved,
so the premise is *board-dependent* rather than false — which is exactly the
coupling LIMITATIONS describes, surviving the bounding.

**Nothing here is a routability claim.** M1-M4 are pure geometry; the standing bar
in this repo is that a placement-score win alone proves nothing (PR SR-297 was a
+0.22 score lever that cost FR unrouted 7→8 and 8→14). A shorter active-pad run is
a *plausible* routability input, not a measured one. The honest next step for
anyone who wants this on by default is an FR ×3 controlled-interleaved arm on the
4 boards that move, or M5 (`m5_routability`) on them — deliberately out of this
slice's scope.

### Verdict

Lateral. Shipped as an **opt-in flag plus this measurement**; the default path is
untouched (proved byte-identical on 3 boards and by
`tests/test_596_cluster_rotation.py::test_default_off_and_inert` +
`test_search_is_not_entered_when_the_flag_is_off`). **Framing 1 does not retire
the limitation**, so the LIMITATIONS entry stays, amended with this result, and
SR-596 stays open for framing 2.

## 6. What would have to be true for this to ship ON

1. **A packing constraint, not just a rotation constraint.** The tps61235 break is
   a *position* failure downstream of a rotation change. Framing 1 would need the
   legalizer to hold the cluster's members collinear on the gold axis while their
   extents change — which is framing 2's collinearity constraint arriving by the
   back door. That is the honest read: **the two framings are not independent; the
   cheap one needs the expensive one's constraint to be safe.**
2. **An M1-aware or routability-aware acceptance.** Accepting on Σgap alone is
   what lets M1 regress. A conjunctive rule (Σgap strictly down, M1 not up, M4 not
   down), in the shape of SR-1404's area/perimeter/run conjunction, is the obvious
   next experiment — and cheap, since the machinery now exists.
3. **The bridge exclusion revisited.** The largest unreachable win in the corpus
   (ams1117/lm2662, `rotation_not_reached` on every candidate) is behind it.
   Rotating a bridged cap needs the straddle re-solved, not just the angle
   changed — and until it is, those two boards are simply not part of the
   evidence either way.

## 7. Reproducing

```
# A/B over the 7 refs, shipped recipe, flag off vs on
build_project(spec, out, place_board=True, layout_recipes=[lib],
              cluster_rotation=True)         # arm B; omit for arm A
# score: authoring.recipes.placement_suite.score_suite(pcb, bound, spec, gold)
# objective + per-cluster decisions: result["placement"]["cluster_rotation_trial"]
```

Unit coverage: `kicad_mcp/tests/test_596_cluster_rotation.py` (8 tests) — default
off and inert, the search is not entered with the flag off, the forced angle
reaches **both** orientation branches (the `side_hint` one *and* the offset/intent
one `_orient_min_trace` owns), the clusters are the side-hint groups, the
board-wide gap never rises on an accepted rotation, a dropped force is reported
rather than silently read as a decline (pinned on ams1117), and `build_project`
forwards the flag to the recipe-built placer.

Regression: `tests/test_placement_suite.py` (74 passed, 1 skipped) and the placer
lane `test_board_placer{,_api}` / `test_relative_anchor` / `test_between_pins` /
`test_1326_placement_report` / `test_orthogonal_passives` /
`test_placer_outline_keepin` / `test_layout_recipe_compiler` / the SR-1404 + SR-1511
orient-trial suites (82 passed) — all green with the flag off.
