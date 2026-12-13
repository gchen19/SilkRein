# sch_gd legibility — next-session kickoff (handoff 2026-06-01)

**START HERE.** This supersedes `sch_gd_next_session_kickoff_2026-05-31.md` (which is now the
"session-7 detail"). It consolidates what shipped, the hard-won gotchas, and the ranked next
tasks. All work is on branch **`sch-gd-flow-order`** (worktree `~/sch-gd-review`),
NOT pushed/merged. PR stack: SR-22 `sch-gd-r2-r3-power-label-orient` → `schematic-gd`, SR-23
`sch-gd-flow-order` → SR-22.

## Commit stack (session-7, all gate-green, on top of SR-23)
- `400d8a2` **Task A** — `annotation_over_annotation` scorer Kind (SOFT, **opt-in**
  `detect_annotation_stack`). The scorer-blind FREE_TEXT×FREE_TEXT overlap is now gate-visible.
- `a4cc2a2` **Task B** — aggressive R4/R5 de-stack; same-part annotation merges **6→2**.
- `a6f946a` **Task C** — own-body-aware `_repair_floating_pins` + re-added dual_ldo
  `driver:"U1/1"` (R12 flow 3V3-left, SOFT 8→7).
- `8d55d8f` **title-lift** — box-title × refdes cross overlaps **5→2** (union refdes into
  `_expanded_subsystem_boxes`).
- `a950398` **R8 measurement** (doc only — `design/sch_gd_lever_measurement_2026-05-31.md`).

Full gate after each: **361 passed** (was 359 + 2 new dual_ldo tests).

## What's SHIPPED vs DEFERRED
- ✅ R1 orthogonal, R3 net-label horizontal, R4/R5 de-stack (6→2), R12 flow-order
  (signal_bus + dual_ldo), annotation_over_annotation scorer kind, title-lift (cross 5→2).
- ⚠ R12 driver-extension **EXHAUSTED** in this corpus — only multi-block fixtures are
  signal_bus/dual_ldo (done) + bq25622 (`[charger,led]`, already flow-correct). Needs NEW
  multi-block fixtures to extend.
- 🛑 R2 / R3-refdes / R6-rotation / R9-alignment / R10 / R11 — REFUTED or at-parity by gold
  measurement (don't rebuild). R8 — measured MIXED (see Task 1). Placement cluster is largely
  measured-as-dead-end.

## ⚠️ Hard-won gotchas (READ before touching code)
1. **Env:** the sch-gd worktrees' `.venv` symlinks to MAIN's editable install. **Always prefix
   `PYTHONPATH=~/sch-gd-review/kicad_mcp`** for every test/script.
2. **Cascade (artifact):** any change to the serialized artifact perturbs `run_on_spec`'s ~116
   INTERNAL score-gated `serialize()` calls → the greedy gates flip a wire. For final-emit-only
   refinements gate behind a flag OFF for internal gates, ON for the final emit (e.g.
   `serialize(destack_annotations=…)`; the Task B de-stack lives inside `if destack:`).
3. **Cascade (scorer):** a new SCORER kind is NOT scorer-only — the score-gated refine passes
   serialize candidates and would chase it. Make new kinds **opt-in** (the `detect_net_merge`
   idiom; see `detect_annotation_stack`). Default-off = byte-identical gates.
4. **Scorer-BLIND own-body crossings:** a wire through its OWN small part's body, ending at that
   part's pin, is DEMOTED to cosmetic `structural_pin_label` — the gate can't see it. **Assert
   geometry directly** (see `test_dual_ldo_vin5v_does_not_thread_cap_body`).
5. **Pre-existing NONDETERMINISM:** `opamp_inverter` (and sometimes `bq25622`) emit one of a
   small SET of layouts run-to-run, even with `PYTHONHASHSEED` fixed (`id()`-ordered iteration
   in the placer). **Byte checks on those two must compare hash-SETS over N runs.** Worth a
   dedicated fix someday (find the set/dict ordered by object identity).
6. **STASH POLLUTION:** concurrent `git stash push/pop` (for A/B emit compares) leaves the
   pre-existing phase-11 `temp` stash half-applied → conflict markers in
   `analysis/__init__.py` + `openems/__init__.py` (a SyntaxError that breaks
   `test_server_registers_inspection_tools`). **AVOID `git stash` — use temp files / `git
   show HEAD:path` for before/after.** If it recurs: `git checkout HEAD -- analysis/__init__.py`;
   `git rm openems/__init__.py` (neither belongs on this branch).
7. **`_expanded_subsystem_boxes` ≠ `compute_subsystem_bboxes`/`effective_part_bbox`** — the
   latter two FEED PLACEMENT (separation.py + glue); touching them cascades. The expanded one is
   emit-only (safe).
8. **Gate (~16 min, run in background):** `PYTHONPATH=… pytest tests/test_boundary_score.py
   test_incremental_score.py test_sch_gd_scaffold.py test_sch_gd_scorecard.py
   test_dense_corpus_score.py test_schematic_refine.py test_power_glyph_refine.py
   test_solar_charger_regression.py test_authoring.py test_schematic_inspect.py`.

## NEXT TASKS (ranked)

### Task 1 (highest value) — size-gated default lever selector (R8 win)
`select_best_levers` (glue.py) already builds each lever combo (incl. `align_decaps`), scores
on the HONEST in-memory pool (`build_pool_from_geometry`), gates lethal/HARD, minimises area —
and correctly picks the wins while rejecting cascades. **Measured wins** (see
`design/sch_gd_lever_measurement_2026-05-31.md`): **four_sided honest area 112→54 (halved!)**,
opamp SOFT 8→6, dual_ldo 7→6. It is opt-in ONLY for cost (one `run_on_spec` per candidate).
**Task:** make a DEFAULT-on selector for SMALL designs (< ~30 parts), 2 candidates ({} vs
{align_decaps}) to bound cost, skipped for large (solar — cost). ⚠ This changes what
`run_on_spec` emits for the affected fixtures → a corpus-wide REBASELINE: scorecard `_GD_FLOOR`
+ `_HAND_GOLD` (no — gold is static), annotation ceilings (`_SAME_PART_ANNOT_OVERLAP_CEIL`,
`_ANNOTATION_STACK_CEIL`), dense corpus ceilings, solar regression. Validate per-fixture that
HARD stays 0 and the honest area drops; render-eyeball four_sided. NOT bounded — budget a full
session. Cascade trap: the selector picks a DIFFERENT geometry, so EVERYTHING downstream of it
re-baselines.

### Task 2 (clean, additive) — new multi-block R12 fixture(s)
The corpus has only 2 multi-IC fixtures (both done). Add a NEW hand_authored fixture with ≥2
subsystem blocks and a clear source→sink driver (`NetSpec.driver "<ref>/<pad>"`), to exercise
R12 flow-order + the Task C own-body-aware repair + title-lift on a fresh topology. Additive =
low regression risk (doesn't perturb existing fixtures). Effort is in hand-authoring the gold
`hand_wired.kicad_sch` (the corpus convention) — or ship a lighter spec-only fixture that
asserts flow-order + no HARD + no wire-through-cap-body (no gold compare).

### Task 3 (deep, measure-first) — placement-bound rules R6/R10/R13
R6 (net-label off pin-text), R10 (support parts near pin), R13 (crowding) are the remaining
VLM defect classes but are PLACEMENT-bound and prior attempts were killed by measurement (R9
refuted, R11 tiny). GOLD-VALIDATE (gold ≤ ours on the kind) BEFORE coding. Lower expected value.

### Residuals (genuinely hard, low priority)
- 2 box-title × refdes overlaps: signal_bus R2 (refdes moved by `_annotation_overrides` past the
  box union — box↔annotation circularity; a post-`_annotation_overrides` re-emit was TRIED and
  REGRESSED via the `_joint_relocate_boxed_ics` mutation confound — see R8 doc) + crystal_rotated's
  long rotated VALUE. Don't re-attempt the naive post-emit re-union.
- crystal_rotated + dual_ldo's last same-part self-stacks (no fully-clear escape side).

## Validation loop (keep the rubric honest)
The VLM-vs-gold audit (`design/sch_gd_vlm_audit_2026-05-31.{md,json}`) is the offline oracle.
Promote a deterministic rule only if (a) gold ≤ ours on it across the corpus, AND (b) it
correlates with the VLM defects. This loop has refuted ~6 proposed rules — trust it.
