# Ground-truth rubrics: did the agent actually follow the layout guidelines?

**Status: methodology + per-part machine-readable rubrics.** Answers "what ground-
truth data tells us the agent followed §11/§10, not just produced a connected
board." Companion to the two review docs (`strategic_layout_plan_review_2026-06-08*.md`)
and the datasheet snips (`../datasheet_layout_snips_2026-06-08/`).

Three JSON rubrics: `bq25622.json`, `tps25810.json`, `tps61235p.json`. Each is a
list of **checks** — one per datasheet guideline clause — that a grader can run on
the emitted/routed `.kicad_pcb`.

---

## 1. The core idea: ground truth is *invariants*, not a golden image

A datasheet layout figure is not the ground truth — copying its pixels is the
Goodhart trap the existing graders deliberately avoid. The ground truth is the set
of **measurable electrical/geometric invariants the figure embodies**: a minimized
commutation loop, a stitched return plane, current-sized power copper, an isolated
analog reference. Each invariant becomes a check with four parts:

1. **assertion** — the datasheet clause, stated as a pass/fail predicate.
2. **oracle** — what computes it on the board (`kicad-cli`, an existing grader, or a
   new measurement). Never a hand-rolled object count (the session-9 lesson:
   connectivity ⇒ `kicad-cli pcb drc unconnected_items`, never pcbnew
   `GetUnconnectedCount` or a `(segment` regex).
3. **threshold** — the pass bar (see §3 for where the number comes from).
4. **baseline** — the anti-Goodhart reference: the *same board built with the recipe
   disabled*. Most checks must **beat the unconstrained baseline**, not just clear an
   absolute number — that's what proves the recipe did the work, not luck.

---

## 2. "Via stitching" as ground truth — the part the user asked about

A via only *stitches* if it electrically ties same-net copper on both layers. The
ground-truth check is therefore **connection-verified**, not object-count:

- **Stamp + connectivity, not count.** A via passes only if `kicad-cli pcb drc`
  shows it landing in both pours on the same net with 0 unconnected. Counting `(via`
  occurrences proves nothing (a floating via counts the same as a stitched one).
- **Three distinct stitch structures, three distinct checks** (today the grader
  measures none of them directly — it uses the single *nearest* via for the
  inductance term):
  1. **Under-IC return/thermal via field** — a grid under the IC GND/thermal pad
     tying it to the inner/bottom PGND pour. Ground truth = (a) ≥ N vias land in the
     pad ∩ both PGND layers on the GND net; (b) **DC return resistance** pad→plane ≤
     R_target; (c) **θ proxy** (via-array conduction) ≤ target. Count is a
     *diagnostic*; resistance/θ is the gate (count is Goodhart-able on a tiny pad).
  2. **Plane stitching vias** — between two same-net plane layers (TPS61235P "bottom
     GND plane connected by vias", BQ In2↔B.Cu PGND). Ground truth = max stitch
     spacing ≤ p across the shared plane area + at every return point; reported as
     stitch-via density (vias / cm² of overlapping plane).
  3. **Per-cap return vias** — each `gnd_stitch` cap's ground pad has ≥ k vias within
     d mm. Ground truth = count ≥ k **and** mounting-loop inductance ≤ baseline
     (`grader` already gives the inductance; the count is new).

These three are the highest-value new ground truth — the strategic copper the plan's
E2/E4 generate and nothing currently grades end-to-end.

---

## 3. Where the threshold numbers come from (three sources, in priority order)

1. **The datasheet's own quantitative budgets.** Some clauses are numeric:
   TPS25810's VBUS example gives an explicit ampacity target (≥2× full-load current,
   with a worked 0.046 Ω / 0.14 V drop at 3 A); CC "1–2 inches or less" → a length
   bound. Use these verbatim.
2. **The TI reference design (EVM) files — calibrate, don't guess.** TI publishes
   layout/Gerbers for the reference boards (BQ25601EVM family, **TPS25810EVM-745**,
   the TPS6123x EVM). Extract the *achieved* metric values from the real reference
   layout (loop area, via-field count, stitch pitch, plane coverage) and set our
   thresholds at "≥ as good as the EVM." This turns a guessed number into a measured
   one. The three reference designs are **located** — see
   `evm_ground_truth_sources.md`: BQ25622EVM (UG SLUUCK2, 4-layer), TPS25810EVM-745
   (SLVUAI0, 2-layer), TPS61236EVM-676 (SLVUAD0, covers TPS61235). TI doesn't post
   Gerbers publicly; the UG PDFs carry the per-layer artwork to measure off.
3. **The unconstrained baseline (relative gate).** For "minimize" clauses with no
   absolute number (loop area, continuity, coupling), the bar is "strictly better
   than the recipe-disabled build of the same circuit." This is what `compare_grades`
   / `compare_coupling` / `beats_unconstrained` already do.

Every check in the JSON tags its `threshold_source` as `datasheet`, `evm`, or
`baseline` so it's clear which numbers are real vs. placeholder-pending-EVM.

---

## 4. What's already graded vs. what's new (per-oracle map)

| ground-truth invariant | existing grader | gap |
|---|---|---|
| hot-loop mounting inductance, enclosed area | `grader.grade_recipe_compliance` + `compare_grades` | ✅ |
| cap ordering, inductor↔output adjacency, proximity floor | `grader` | ✅ |
| pour presence (net on layer) | `grader` | ✅ |
| output island DC spreading over a reference plane | `pour_grader` | ✅ |
| reference-plane continuity under hi-di/dt nets | `route_grader` | ✅ (routed-tier) |
| SW↔I²C (victim) clearance | `route_grader` | ✅ |
| AGND/PGND isolation (Z_t) | `coupling_grader` | ✅ (proven on TPS61235P) |
| **under-IC via field: count + DC return R + θ** | — | **new** |
| **plane stitch-via density / max spacing** | — | **new** |
| **per-cap return-via count (≥k)** | — | **new** (inductance proxy exists) |
| **ampacity: width vs 2× full-load current** | — | **new** (schema gap A) |
| **CC short-net length / via-count / no-stub** | — | **new** (schema gap C) |
| **REF_RTN not merged into GND pour** | — | **new** (cheap net-overlap check) |
| connectivity (the gate) | `kicad-cli pcb drc unconnected_items` | ✅ |

The five "new" rows are exactly the ground-truth data we're missing. The JSON
rubrics enumerate them per part with the datasheet clause each comes from.

---

## 5. How to use the rubrics

Each rubric drives a `grade_against_ground_truth(pcb, rubric)` gate: run every
check's oracle, compare to threshold (and baseline where relative), emit a
pass/fail table + the measured values. A board is "datasheet-routed" only when
every `gate: true` check passes; `gate: false` checks are reported as diagnostics.
Drop a rubric in `tests/datasets/<part>/ground_truth.json` and it becomes a
regression contract — the strategic copper stops being an emergent router property
and becomes a tested invariant.
