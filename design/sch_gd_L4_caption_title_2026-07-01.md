# sch_gd L4 caption/title slice — Reference foreign-body escape (2026-07-01)

Successor to `sch_gd_L4_label_column_bus_2026-06-30.md` (dense_anchor slice). Drains the
**caption/title** slice of the L4 tier: `annotation_over_foreign_body` (5) +
`label_over_annotation` (4) = 9 hard defects across 6 non-golden holders. Kickoff:
`sch_gd_remaining_floor_sweep_kickoff_2026-06-29.md` §14. Tracking: SR-102.

## Phase-A diagnosis — all 9 defects localized

| # | fixture | kind | defect | class |
|---|---------|------|--------|-------|
| 1 | max38641  | ann_over_body | `[Ref] U1` over neighbour cap body (0.84) | **REF-over-body → FIXED** |
| 2 | tps546c25 | ann_over_body | `[Ref] C1` over cap body (0.60) | ref-over-body, PLACEMENT-BOUND |
| 3 | adp5052   | ann_over_body | `[Ref] R2` over cap body (0.68) | ref-over-body, PLACEMENT-BOUND |
| 4 | tps59124  | ann_over_body | `subsystem_0` **title** over Conn_01x06 (5.70) | SUBSYSTEM-TITLE |
| 5 | adp5052   | ann_over_body | `subsystem_0` **title** over Conn_01x49 (5.26) | SUBSYSTEM-TITLE |
| 6 | adp5052   | label_over_ann | wire over `subsystem_0` title (2.41) | SUBSYSTEM-TITLE |
| 7 | tps61088  | label_over_ann | label `VOUT` over `[Ref] C3` (3.46) | ref-over-LABEL, re-score-gate |
| 8 | tps65263  | label_over_ann | `GND` power over `[Value] 10uF` (3.32) | value-over-POWER, re-score-gate |
| 9 | tps59124  | label_over_ann | label `LL1` over `[Value] 1uH` (1.04) | net-label-over-value, re-score-gate |

## The lever (SHIPPED): Reference faithful-box escape, FOREIGN-BODY only

`_annotation_overrides` (serialize.py) places each part's Reference/Value with an
occupancy search, but judges "clear" with the narrow `abox` (baseline-anchored, ~0.25 mm
below the anchor). The scorer uses the wider `scorer_abox` (~0.85 mm extent), so a
Reference that reads clear in the **narrow-box early-out** can still land a ≥0.5 mm²
foreign-body HARD the scorer flags (max38641 `U1` over a cap). The existing extended-ring
escape only ran for the Value and only when the part did NOT early-out.

Fix = `ref_faithful_escape`: when a Reference (at its default OR its `pick`ed spot) lands
≥0.5 mm² on a **foreign body** (faithful box), move it to the first base/extended-ring spot
clear of every HARD glyph (body/power/label/title). Applied in both the early-out branch
(nudge only the Reference, Value keeps its clear default) and the main path.

**Result: max38641 `annotation_over_foreign_body` 1→0 (hard 2→1; corpus floor 76→75).**
17/17 committed goldens byte-identical (seed 0). tps546c25 C1 / adp5052 R2 correctly no-op
(dense clusters — no HARD-clear escape spot exists).

### Why FOREIGN-BODY only (the key constraint)

An earlier cut broadened the escape's FIRE gate to power / label / title glyphs (to also
catch #7 ref-over-label and #8 value-over-power). It **broke 2 clean goldens**
(bus_with_third_consumer R1/R2, diff_pair_mirror 49R9): the placer's `_label_glyph_bbox` /
`power_symbol_bbox` DIVERGE from the scorer's nuanced pair rules (same-net, hidden-GND-text,
per-pair 0.5 mm² quantum), so a placer-box gate reads a ≥0.5 mm² label/power overlap the
scorer does not flag → false-fire → golden churn. A pairwise-MAX (vs SUM) refinement did not
fix it — these are single-glyph over-predictions, not summed grazes. A **body** bbox is the
one HARD kind the placer models faithfully, so gating the FIRE on foreign-body-only is
provably scorer-aligned. The destination no-fly guard MAY include power/label/title (it only
rejects candidates, never manufactures a move). This mirrors the deliberate foreign-body-only
restriction the Value's own extended escape already carries.

## Deferred (loop-until-dry: no clean byte-safe drop this pass)

- **#7 #8 #9 (label/power/net-label, 3):** need a **re-score gate**, not a placer-box gate.
  ATTEMPTED 2026-07-01 as a `glue._run_once` pass (`_rescore_annotation_escapes`) mirroring
  `_slide_labels_off_annotations` — move a dirty annotation via `geometry.annotation_hints`,
  accept iff a full re-score strictly lowers the floor's legibility tier tuple. **NEGATIVE
  RESULT, reverted** — see the section below. The re-score PRINCIPLE is right; the failure is a
  FRAME mismatch, and a working version must score the FINAL emit frame.
- **#2 #3 (ref-over-body, 2):** placement-bound — the multi-rail fallback packs the cluster too
  tight for any HARD-clear Reference side. Needs block relocation (SR-79 prior art).
- **#4 #5 #6 (subsystem-title, 3):** the title text_box spans ~full box width and a tall
  connector (Conn_01x49, ~124 mm) defines the box top and pokes its narrow body into the title
  strip. Fixing means changing the global `SUBSYSTEM_BOX_MARGIN` / title placement in
  `emit_subsystem_box`, which churns the many goldens carrying subsystem boxes. Needs a
  golden-safe title-relocation lever. Deferred.

LESSON (reinforces the codebase's standing rule): the placer's label/power/title boxes are
NOT scorer-faithful for the FIRE decision — only bodies are. Broadening an annotation-placer
gate beyond foreign-body needs a re-score gate, never a geometry gate.

## Re-score-gated annotation escape — NEGATIVE RESULT (2026-07-01, reverted)

Built `_rescore_annotation_escapes` in `glue._run_once` (after the label-slide, before the
hop-reroute): score the base emit, collect `annotation_over_foreign_body` /
`label_over_annotation` violations, map each annotation uuid (`{sym}/prop/{field}`) → part ref,
try body-side + extended-ring candidate positions via `geometry.annotation_hints`, re-serialize
+ re-score, accept iff the floor's legibility tier tuple strictly drops. The idea: a real
re-score can safely do what the placer-box gate can't.

Correctness needs the gate to score **exactly the frame the floor measures**. Three successive
frame/metric bugs were found and fixed, but a fourth is fatal to this pass point:

1. **Detector surface.** First used the label-slide's PRE-Phase-4 surface (`detect_glyph_pierce`
   OFF) → blind to `wire_through_own_power_body`; false-accepted tps59124 (label 1→0 but pierce
   2→3, floor-flat). Fixed: score on the floor/diagnose surface (all detectors on, `spec=circuit`).
2. **Gate metric.** First gated on the full `lex_tuple` (all kinds); the floor ratchets only the
   `LEGIBILITY_KINDS` tier tuple. Fixed: gate on `legibility_floor.tier_lex`.
3. **De-stack frame.** Scored `destack_annotations=False` (label-slide default); the final/floor
   emit is `destack=True`. four_sided_chip / crystal_load_caps show a `label_over_annotation` that
   de-stack resolves in the final emit — the pass fired on it and the hint (which overrides
   destack) churned the golden. Fixed: score `destack_annotations=True`.
4. **`relocate_crossing_stubs` / `center_on_page` frame (FATAL).** The pass runs in `_run_once`
   BEFORE `serialize_to_file` applies `relocate_crossing_stubs=True` + `center_on_page=True`. So
   the pass's base score is the PRE-relocate geometry — tps65263's intermediate frame carries
   **14 legibility lethals** the final emit resolves. Even with fixes 1-3, goldens
   crystal_load_caps / four_sided_chip / opamp_inverter still churn: they are clean on the FINAL
   frame but carry a phantom target-dirty on the intermediate frame, so the pass fires and its
   hint overrides the final placement.

**Root cause:** an annotation-escape re-score gate must score the EXACT final emit
(`serialize_to_file` semantics: destack + relocate_crossing_stubs + center), but the natural pass
point (`_run_once`, on the logical geometry) is several frame-transforms away from it. The
label-slide gets away with intermediate-frame scoring because it is far less frame-sensitive;
annotation placement is not.

**A working version needs FINAL-FRAME scoring.** Per base + per candidate: `copy.deepcopy`
the geometry (because `relocate_crossing_stubs=True` mutates in place), serialize the copy with
`destack_annotations=True, relocate_crossing_stubs=True, center_on_page=True` (i.e.
`serialize_to_file`'s configuration), score, gate on the legibility tier tuple. Byte-safety then
holds by construction: a golden clean on the FINAL frame yields 0 dirty → no move. Cost: a
deepcopy + full-pipeline serialize per trial (~12 candidates × ≤6 dirty fixtures) PLUS one
final-frame base score added to EVERY fixture emit — a real pipeline-wide cost for ≤3 defects
(two of which, tps65263/tps61088, may still be placement-bound once measured honestly). That
cost/complexity is why this is DEFERRED, not the principle.

LESSON: a score-gated geometry pass is only correct if it scores the SAME frame its target metric
is measured on. `_run_once` intermediate geometry ≠ the `serialize_to_file` final frame
(destack/relocate/center); a pass whose target is frame-sensitive (annotation placement) must
reproduce the final frame (deepcopy + full serialize) or run where the final frame already exists.
