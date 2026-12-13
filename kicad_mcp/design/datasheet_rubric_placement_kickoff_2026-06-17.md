# Kickoff — datasheet → scoring rubric → placement resolver

**Written 2026-06-17.** Scopes the next phase. The corpus work (TI + ADI gold-board
fixtures) was the *enabling data*; it is now sufficient to start the real thing:
**validate that a datasheet can produce a scoring rubric good enough to drive
component placement.** This doc frames the goal, records the current pipeline
state, lists the decisions to make, and slices the work.

## The hypothesis under test (the MCP strategy)

```
1. provide datasheet  →  2. generate scoring rubric  →  3. placement resolver
                                                          works on the rubric
```

The test is **not** "does the auto-placer match the datasheet figure" (brittle —
every board has different outline/layers/parts). The test is: **can the
datasheet's layout intent be compiled into a geometry-robust rubric that (a)
ranks a good placement above a bad one, and (b) is good enough to be the
resolver's objective** — i.e. optimizing the rubric yields a board you'd accept
by eye. Framing memory: `datasheet_equivalence_is_the_bar`,
`dont_trust_lex_tuple_alone`, **`datasheet_rubric_concept_20260617`**.

### The concept shift (don't lose this)
- **Previous approach:** resolve placement via **example layout + HPWL
  optimization** — match the datasheet *figure* and/or minimize half-perimeter
  wire length. Geometric / figure-match (what `board_placer` + the
  `grade_datasheet_placement` angle oracle still do).
- **This phase:** grade placement by **compliance with the manufacturer's written
  layout recommendations** — the numbered §-layout *guidelines* (TEXT, not just the
  figure) compiled into a **per-part scoring rubric**. The objective becomes "is the
  layout designed in accordance with what the manufacturer recommends" (minimize
  SW/PGND loop, via SW inner, return GND under the IC, I2C off SW, power traces ≥2×
  load …), NOT "does it look like Fig 11-2" and NOT "is the wire short." HPWL is a
  length proxy blind to manufacturer intent; the written guidelines are the
  transferable design contract.

## Current pipeline state (verified 2026-06-17)

| Step | State | Where |
|---|---|---|
| **1. datasheet** | ✅ | PDFs in `tests/datasets/`; the **recipe** (`authoring/recipes/library/*.json`) is the *compiled* datasheet artifact — pin_map, companions, hot_loop, wide_nets, keepout, pours, `_provenance` (verbatim §-quotes + page). |
| **2. scoring rubric** | ◑ **primitives only — not assembled** | `grader.py`: `grade_side_fidelity`:887, `grade_strategic_completeness`:721, `grade_placement_fidelity`:1055, `grade_recipe_compliance`:300, `_loop_area_mm2`:48, `_parse_vias_by_net`:247. `ground_truth_runner.grade_board` grades board-only checks (planes/layer-count/via-stitch) from a per-part rubric JSON. **The unified `score_datasheet_intent(pcb, recipe)` does NOT exist yet** — it is Slice A of `datasheet_intent_rubric_2026-06-16.md`. What ships today is `grade_datasheet_placement` (`datasheet_placement.py`) — the *brittle figure-angle oracle the design wants to DEMOTE*. |
| **3. resolver on rubric** | ❌ **optimizes a geometric proxy, not the rubric** | `board_placer.py` minimizes `board_score.score_board` (HPWL / routability_cost). The intent path (`compiler.py` `_datasheet_anchor`/`intent_anchor_offsets`) drives companions to figure-derived *poses* via constraints — it does not optimize a datasheet-intent score. |

**The gap is exactly the strategy's two seams:** assemble the rubric (step 2) and
make the resolver optimize it (step 3).

## What the corpus gives us (the ground truth)

The rubric is validated by **discrimination against hand-authored gold boards**:

- **Ready ground truth (hand-placed):** `bq25622`, `tps61235`, `tps25810` —
  `tests/datasets/hand_authored_references/<p>/good_placement.kicad_pcb`. These are
  the validated GOOD boards (and the source of the shipped `intent_ref`s). Start
  here.
- **Scaffolds awaiting hand-placement (your step):** `tps61088`, `ams1117` (TI);
  `lt8640`, `lt8640s`, `lt3045`, `ltm4644` (ADI) — real footprint + neutral
  palette, ready to drag into the datasheet-faithful arrangement. Each becomes
  ground truth once placed; the ADI set adds archetypes the original 3 lack
  (exposed pad, split-symmetric hot loop, precision LDO, quad µModule BGA).
- The corpus deliberately spans archetypes so the rubric is tested where it
  can't currently see (`datasheet_corpus_expansion_2026-06-16.md`).

## Decisions to make first (each changes the plan)

1. **Rubric source — recipe vs raw PDF.** Step 2 says "datasheet → rubric." Two
   readings: (a) assemble the rubric from the **recipe** (already the hand-compiled
   datasheet artifact w/ provenance) — cheap, available now; (b) extract the rubric
   from the **PDF text+figures** directly — the research-grade auto-extraction
   (scoping Slice 6 / rubric Slice "auto-extraction"). **Recommendation:** (a) for
   the validation phase — the recipe IS the datasheet, compiled; prove the rubric
   *concept* works before automating its authoring. The hand-bound rubric is the
   oracle/seed corpus the PDF extractor would later learn to reproduce.
2. **Success criterion.** (a) *Discrimination* — the rubric ranks gold > auto >
   scrambled (cheap, objective, the Slice-A bar); or (b) *resolver quality* — the
   rubric used as the objective yields a board you accept by eye (the real bar,
   needs step 3). **Recommendation:** gate on (a) first; (b) is the step-3 payoff.
3. **Replace vs augment the recipe/intent machinery.** Make the resolver a pure
   rubric-score optimizer, or keep recipe-driven placement (side_hints/intent_ref)
   and add the rubric as the **objective/grader** on top? **Recommendation:**
   augment — the rubric becomes `board_placer`'s objective (alongside/replacing
   HPWL), the recipe still seeds the search. Avoids throwing away working machinery.
4. **Scope of parts.** One part end-to-end (bq25622) vs the 3-board corpus.
   **Recommendation:** bq25622 first (richest §11 provenance), then generalize to
   tps61235 + tps25810 (Slice B of the rubric doc — also surfaces the tps61235
   SW-inner over-reach mechanically).

## Slices (proposed)

- **R1 — `score_datasheet_intent(pcb, recipe)` + schema (SHIP, tractable).**
  Formalize the 8 check archetypes + per-item rubric schema (archetype, net(s),
  threshold, weight, provenance quote) from `datasheet_intent_rubric_2026-06-16.md`
  §3-4. Hand-bind bq25622 from its `_provenance`. Score the gold board; report
  **per-item** (margin + datasheet quote + aggregate), pose-insensitive. Mostly
  wiring existing primitives.
- **R2 — discrimination harness (SHIP).** Score gold vs auto-placement vs the
  `test_placement_suite` synthetic-bad set (loose/misorient/scramble). Assert
  `gold > auto > bad` per the rubric. This is the **direct test of the hypothesis**
  and reuses the placement-suite fixtures.
- **R3 — bind tps61235 (2L+4L) + tps25810 (SHIP-ish).** Generalize; the 4-layer
  tps61235 SW-inner item scores "no text source" → the rubric *surfaces the
  over-reach* (closes scoping Slice 5).
- **R4 — resolver optimizes the rubric (step 3, RESEARCH).** Wire
  `score_datasheet_intent` as a `board_placer` objective (`refine_objective`
  already pluggable: `"hpwl"|"routability"` → add `"intent"`). Show the resolved
  placement scores well + eyeballs datasheet-faithful. The real payoff; the hard
  parts (thresholds, differentiability) live here.
- **R5 — threshold calibration (DEFER, research).** The τ problem (§6.1 of the
  rubric doc): "small loop / wide enough / enough vias / far enough." Honest-floor
  calibration from the gold boards (the gold proves an *achievable* value; rubric
  asks "≥ as good"), or electrical-target derivation. Most likely research-grade.

## ✅ Status — completed 2026-06-17 (branch `phase19-krt-closure-kickoff`)

The R1–R5 arc shipped this session. Full detail + numbers:
`design/datasheet_intent_rubric_R1_status_2026-06-17.md`. Code:
`authoring/recipes/datasheet_intent.py`, `authoring/pcb/intent_objective.py`;
tests: `tests/test_datasheet_intent.py` (11). Commits `d069f4a`…(this).

- **R1 — DONE.** `score_datasheet_intent(pcb, bound, circuit)` + `IntentCheck`/
  `DatasheetIntentScore`/`IntentThresholds`. **Two-tier** rubric (the key
  refinement — gold boards are placement-only/0-via): a **placement tier** (loop
  area, proximity, side-of-IC, isolation, opposite-side, conditional) scored from
  poses, and a **copper tier** (layer/via-stitch) marked N/A without vias/zones.
  Pose-insensitive to 16 digits (outline + translation). Assembled from the bound
  recipe (no per-part code); per-item margin + datasheet quote + aggregate.
- **R2 — DONE.** Deterministic discrimination test: gold (0.84) > scrambled
  (0.42), fixed scatter (no PYTHONHASHSEED dep) + pose-insensitivity asserts.
- **R3 — DONE.** Copper tier activates on a `build_project` poured board. New
  `WideNet.text_source` provenance: a figure-only inner-layer claim is flagged
  `[OVR]` over-reach and excluded — **tps61235 4-layer SW-inner is surfaced as the
  over-reach**, bq25622's (§11.1 pt5) is graded, `tps61235_2layer` is the control.
- **R4 — DONE (was "research").** `board_placer refine_objective="intent"` +
  `intent_plan` (in-memory `intent_cost = 1 − placement_score`, under the same HARD
  lex tiers → courtyard tier enforces the proximity floor for free). bq: intent
  0.78 beats hpwl 0.66, winning on side-of-IC (the axis HPWL is blind to).
  `intent_w_route` adds an optional routability term — on a purpose-built
  congestion board (`mcu_decoupling_congestion` recipe) it deterministically cuts
  real unconnected nets 3→2 at `w_route≥0.2`.
- **R5 — PARTIAL.** ✅ **net-structural proximity calibration** (per-net package
  floor + chaining + isolation relax — the user's DRC/spacing point) and ✅ the
  **conditional-guideline predicate engine** (bq §11.1 pt7 "separate analog-GND
  not required if placed away" — evaluates the antecedent; N/A-by-exemption on the
  gold). The honest-floor framing replaced the recipe's aspirational budgets.

Adjacent fixes this session: the C5/C4 refine overlap-growth bug (courtyard-area
acceptance ceiling); KRT backend now defaults to the in-repo modified submodule;
silkscreen-overlap deferred to GitHub SR-67.

### ⏭ Remaining (next session)
- **R5 first-principles τ (research).** Loop-area floor from electricals + via
  count from R/L target; replace the calibrated-from-gold floors where a physical
  number exists. The conditional engine handles only the *placement-separation*
  antecedent — other antecedent kinds (e.g. "if part type is …") are unmodelled.
  *(2026-06-17 PM: the **conductor-sizing** τ is now done first-principles — see
  below; loop-area τ + via-count-from-R/L still want electricals.)*
- ✅ **Conductor-sizing archetype — DONE (2026-06-17 PM).** The 8th/last archetype:
  copper-tier check, width ≥ `trace_min_width_mm(I)` (IPC-2221 first-principles τ),
  `WideNet.current_a` bound from datasheet TEXT (bq25622 VBUS/PMID 3.2 A, SW/BAT
  3.5 A; SYS under-claimed). N/A on placement-only boards. 5 tests. Detail in
  `datasheet_intent_rubric_R1_status_2026-06-17.md` §"Session cont." (Length/pair
  match remains the only unimplemented archetype.)
- ✅ **SW-drop-via stamping gap — FIXED (2026-06-17 PM).** WQFN-HR build now stamps
  the SW `min_vias` array (at the inductor/boot pads, not the via-hostile IC pad):
  bq25622 **0 → 2 SW vias**, R3's via-stitch check flips MISS → ok, DRC-clean,
  `@freerouting` capstones re-verified. `hot_loop.py` + `authoring/__init__.py`.
- ✅ **Copper tier on a fully-routed gold — DONE (2026-06-17 PM).** Was blocked by
  a parser bug, not a data gap: `grader._zones`/`_parse_vias_by_net` only read the
  emitter's `(net N)` form, so the gold's canonical `(net "GND")` pours+vias read as
  zero → it scored as placement-only. Made both format-robust → the gold now scores
  its real copper tier (**copper_score 1.0, aggregate 0.933**, GND 35 / SW 7 vias,
  every power net credited as poured). Also made the conductor check **pour-aware**
  (the datasheet realises high-current pins as copper islands, not wide tracks) +
  body-width (length-weighted, neck-robust). The placed+poured build hits
  copper_score 1.0 too (0.333→1.0). See status doc §"Conductor sizing made faithful".
- **Simulation-backed checks (R-research).** Loop *inductance* / IR-drop via the
  EMS/PDN solver, replacing the geometric proxies where they matter.
- **Auto-extraction (research).** PDF text+figure → rubric; the hand-bound recipe
  rubric here is its oracle/seed corpus.

## The honest hard parts (from the rubric doc §6)

- **Thresholds (τ).** Some derive cleanly (width from load current; via count from
  R/L target); loop-area floor + SW↔I2C clearance have no first-principles number →
  calibrate from gold as a FLOOR, or report the raw quantity. (R5.)
- **Conditional guidelines** ("not required if …") need a mini predicate engine.
- **Proxy ≠ physics.** Loop *area* / trace *width* are geometric proxies for loop
  *inductance* / IR-drop; the faithful check is the EMS/PDN solver. Don't overclaim.
- **Auto-extraction** (PDF → rubric) is the upstream research problem; the
  hand-bound rubric here is its oracle.

## Definition of done (the first shippable unit = R1+R2)

`score_datasheet_intent(pcb, recipe)` returns bq25622's per-guideline rubric
(loop area, SW-inner layer+vias+width, under-IC GND return count, BTST side, I2C
isolation, power-trace width — each with margin + datasheet quote + aggregate),
**insensitive to board outline/pose** (perturb the outline → same intent score),
and the discrimination harness proves **gold > auto > scrambled** by that score.
The bar becomes "did the layout realize the datasheet's intent," not "does it look
like Figure 11-2."

## Pointers
- **Design lineage:** `datasheet_intent_rubric_2026-06-16.md` (the rubric design —
  archetypes §3, per-datasheet assembly §4, slices §7, hard parts §6),
  `strategic_via_stamping_scoping_2026-06-16.md` (§0.5 provenance discipline),
  `datasheet_corpus_expansion_2026-06-16.md` (the corpus + archetype gaps),
  `ti_corpus_kickoff_2026-06-16.md` (corpus-build method).
- **Code:** `authoring/recipes/grader.py` (intent primitives — line refs above),
  `authoring/recipes/ground_truth_runner.py` (board-only rubric runner),
  `authoring/recipes/datasheet_placement.py` (`grade_datasheet_placement` = the
  oracle to demote; `intent_anchor_offsets`), `authoring/pcb/board_placer.py`
  (`refine_objective` pluggable seam for R4), `authoring/recipes/compiler.py`
  (`_datasheet_anchor` / intent path).
- **Ground truth:** `tests/datasets/hand_authored_references/{bq25622,tps61235,
  tps25810}/good_placement.kicad_pcb` (hand-placed); the rest are scaffolds.
  `tests/test_placement_suite.py` (synthetic-bad generators for R2);
  `tests/test_side_fidelity.py` (the per-part golden side maps).
- **Recipe provenance (the rubric's source):** `authoring/recipes/library/
  bq25622.json` `_provenance` (§11 quotes, p75), `tps61235.json`, `tps25810.json`.
