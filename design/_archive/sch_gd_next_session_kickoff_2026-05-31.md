# sch_gd legibility — next-session kickoff (handoff 2026-05-31)

START HERE. This consolidates where the VLM→deterministic-rules work stands and the
exact next tasks. Full rule-by-rule detail is in `design/sch_gd_layout_rules_2026-05-31.md`;
this doc is the actionable on-ramp.

## State (PR stack, all open, NOT merged)
- **PR SR-22** `sch-gd-r2-r3-power-label-orient` → `schematic-gd`: R1 orthogonal wires (merged
  earlier via SR-21), **R3 net-labels horizontal**, **R4/R5 same-part annotation de-stack**,
  + the placement-cluster measurement. Gate 289.
- **PR SR-23** `sch-gd-flow-order` → SR-22's branch (stacked): **R12 flow-ordered block_order**
  (signal_bus MCU→DAC) + the dual_ldo routing investigation. Gate 289.
- Merge order when ready: SR-22 → schematic-gd, then retarget/merge SR-23.

## What's DONE vs REFUTED (gold-validated throughout — the VLM is a noisy oracle)
- ✅ Shipped: R1 (orthogonal), R3 (net-label horizontal), R4/R5 (Ref/Value de-stack 9→6),
  R12 (flow block-order, signal_bus).
- 🛑 Refuted by gold (no code): R2 (power polarity — gold uses ~24 non-rot0), R3-refdes
  (gold rotates field text with the part), R6-rotation (side-flip is a no-op), R9
  (alignment — ours ≥ gold), R10 (near-pin — parity).
- The corpus is at **0 diagonal wires, 0 vertical net labels**; same-part annotation
  stacks 9→6; signal_bus flow matches gold.

## ⚠️ Hard-won gotchas (read before touching code)
1. **Env:** the sch-gd worktrees' `.venv` symlinks to the MAIN checkout's editable install,
   so `python scripts/x.py` imports `main`'s code. **Always prefix
   `PYTHONPATH=~/sch-gd-review/kicad_mcp`** and verify with `occ.__file__`.
2. **Cascade:** any change to the serialized artifact perturbs `run_on_spec`'s ~116
   INTERNAL score-gated `serialize()` calls (label-slide/reroute/uncross/graze/flag) — the
   greedy gates then flip a wire. For final-emit-only refinements use a flag OFF for the
   internal gates, ON only for the final emit (see `serialize(destack_annotations=…)`).
3. **Gold-validate (gold ≤ ours on the kind) BEFORE coding.** This loop refuted 5 rules.
4. **Gate:** `PYTHONPATH=… pytest tests/test_sch_gd_scaffold.py test_sch_gd_scorecard.py
   test_dense_corpus_score.py test_schematic_refine.py test_power_glyph_refine.py
   test_solar_charger_regression.py test_authoring.py test_schematic_inspect.py` (~15 min,
   run in background). Diag scripts: `scripts/diag_{r2_r3_scope,r456_scope,placement_cluster}_20260531.py`.

## NEXT TASKS (in recommended order)

### Task A — make R4/R5 gate-visible — ✅ SHIPPED 2026-05-31
`ViolationKind.ANNOTATION_OVER_ANNOTATION` (SOFT) now scores the previously SCORER-BLIND
FREE_TEXT×FREE_TEXT overlap (two FREE_TEXT collapse to a 1-element kind set, so the generic
FREE_TEXT branch — keyed on `len(kinds)==2` — skipped them, exactly like diagonals). Counts
both flavours: SAME-part Reference/Value stacks (R4/R5 residual) and subsystem-box-TITLE ×
part-ref overlaps. **Gold = 0 corpus-wide (measured)** → honest. Production-emit counts:
bq 2, crystal_rotated 3, dual_ldo 2, four_sided 1, mcu 1, signal_bus 2 (= 11; the same-part
6 match the standalone test's ceilings).

**⚠️ Critical finding — the kind is OPT-IN (`detect_annotation_stack`, default OFF), the
`detect_net_merge` idiom — NOT default-on as this doc originally assumed.** A naive
default-on Kind is NOT scorer-only: the score-gated refine passes serialize candidates with
`destack_annotations=False` (the symbol-default Reference/Value stack the final emit splits),
so a counted transient stack makes the greedy gate chase a signal the de-stack resolves
anyway — **measured bq25622 SOFT 10→18, only 1 of +8 from annotations, +7 cascaded pin-text
grazes (a real regression).** Default-off keeps every gate byte-identical (verified via
hash-set: emit ⊆ clean-HEAD outputs). The flag is an exposed opt-in everywhere (default
**off**, including `schematic_inspect.score_schematic_report` / `describe_schematic_region` —
default-off so the `refine_region` round-trip `score_report(sch) == refine.after_lex` still
holds; agents pass `detect_annotation_stack=True` to surface it). The gate-visibility lands in
`test_annotation_over_annotation_kind_under_ceiling` (per-fixture ceilings {bq 2, crystal_rotated
3, dual_ldo 2, four_sided 1, mcu 1, signal_bus 2} + a gold==0 honesty assert). So **no ceiling
re-baseline was needed** — the kind is additive only where opted in, and the full gate stayed
**359 passed**. `scripts/diag_annotation_over_annotation_20260531.py` is the measurement; unit
tests in `test_boundary_score.py`.

**⚠️ Pre-existing nondeterminism (orthogonal, found during verification):** `opamp_inverter`
and (less often) `bq25622_charger` emit one of a small SET of layouts run-to-run — even with
`PYTHONHASHSEED` fixed (so it's `id()`-ordered iteration somewhere, not the hash seed). Byte
comparisons on those two must compare hash SETS over N runs, not single hashes. Not caused by
Task A; worth a dedicated fix (likely a set/dict ordered by object identity in the placer).

### Task B — unlock the aggressive R4/R5 de-stack — ✅ SHIPPED 2026-05-31 (same-part 6→2)
The conservative de-stack only used the stack-below-Reference slot. The aggressive 4-side
re-search now runs in `_annotation_overrides` (FINAL-EMIT-ONLY, inside the `if destack:`
branch so `destack=False` keeps `best_base` → internal gates byte-identical, no cascade):
when `best_base` self-stacks Value on its own Reference (gated on the SCORER-FAITHFUL
Value×Reference overlap `> 0.5 mm²`, not the narrow-abox boolean — that was moving
sub-threshold non-defects), re-search the 4 sides for the least-overlap spot that is
HARD-free (no `_FAT`={body,power,label}, no over-threshold wire) AND cross-free (no
subsystem-box title / foreign refdes-value), judged with `scorer_abox` (=`oriented_text_bbox`).
The faithful box rejects the opamp Cvn GND/wire-HARD trap → **HARD stays 0**; same-part
**6→2** (bq/dual_ldo/four_sided/mcu split cleanly; crystal_rotated + dual_ldo's 2nd have no
clear side). Render-eyeballed (bq C5/C4 now read "100nF" below their refdes).

**⚠️ Findings the kickoff didn't anticipate:**
- The de-stack is **default-lex-CLEAN on every deterministic fixture** (A/B vs committed Task
  A: identical lex tuples — the apparent "+SOFT regressions" were vs a STALE `_GD_FLOOR`, not
  real). So no `_GD_FLOOR`/ceiling re-baseline needed beyond tightening the annotation ceilings
  ({same-part crystal_rotated 1, dual_ldo 1}; {aoa bq 1, crystal_rotated 3, dual_ldo 1,
  signal_bus 2}).
- **Lex-monotonicity vs the opt-in kind:** because `annotation_over_annotation` is opt-in
  (default-off), a self-stack is INVISIBLE in the default lex, so moving Value onto any graze
  *looks* like a pure cosmetic regression. occ-based monotonicity gates (area- or count-based)
  over-block → only 6→5. The honest resolution: the de-stack trades a SCORER-VISIBLE merge for
  SUB-THRESHOLD cosmetic (a tier-appropriate win). The lone cosmetic shift is opamp +
  `power_avoid_wires=ON` (no clean escape side); that test now asserts serious-tier (`lex[:3]`)
  neutrality with a documented cosmetic exception.

**Remaining (future):** crystal_rotated + dual_ldo's last self-stacks have no clear escape.

### Box-title × refdes overlaps — ✅ MOSTLY CLEARED 2026-05-31 (title-lift)
The CROSS box-title × refdes overlaps (`'led'×D1`, `'dac'×R1/R2`, `'mcu_osc'×U1`) were the
title strip sitting on a TOP-ROW part's Reference (which sits above the body via default
`property_offsets`, poking up into the strip — the box top `y0` came from body+power+labels
but not the refdes). Fix in `_expanded_subsystem_boxes` (serialize, emit-only — NOT
`compute_subsystem_bboxes`/`effective_part_bbox`, which feed placement → no cascade): union
each part's default Reference bbox into its subsystem box, the same mechanism already used for
power symbols + net labels, so the box top — and the title with it — lifts clear. Cross
overlaps **5→2**, HARD 0, default-lex-safe (signal_bus cosmetic +1), render-eyeballed
(titles now in clean top strips). The 2 residuals are circular/rotated edge cases:
signal_bus R2's refdes was moved UP by `_annotation_overrides` PAST the default-position union
(box↔annotation circularity — would need an iterate-to-fixpoint or post-override union);
crystal_rotated's long VALUE on the rotated MCU spans the whole box (Reference-only union
can't lift past it — would need to also union the value, but it spans down through the box).

### After all the above: more `driver` annotations — ⚠ EXHAUSTED in this corpus
Surveyed all 8 fixtures: the only multi-block ones are signal_bus (done), dual_ldo (done), and
bq25622 (`[charger, led]` — already flow-correct since charger drives the LED via STAT_DRV and
alphabetical coincides). No remaining fixture would change an order. `NetSpec.driver`
("<ref>/<pad>") is the signal; `parse_spec` carries it; `grouping._flow_ordered_blocks`
consumes it (opt-in, undriven → alphabetical → solar-safe). To extend R12 further, add NEW
multi-block fixtures with a clear source→sink driver.

### Task C — own-body-aware net routing for dual_ldo — ✅ SHIPPED 2026-05-31
**Root cause was NOT the net router** (its initial route is clean — `BendMinRouter` picks the
body-clear VH elbow because `small_2pin` member bodies are obstacles) **NOR the downstream
reroute/orthogonalize passes** (all traced clean). It was **`_repair_floating_pins`** (the
connectivity-repair safety net): a wire-hygiene reroute DROPS C1 from VIN_5V (collapses the
3-pin net to U1↔C2), then the repair reconnects floating C1.pin1 to its nearest network point
(C2.pin1) — but the repair's obstacle list **excluded ALL member bodies** (`r not in
member_refs`), so the HV (through-C2-body) and VH (clean) elbows tied on (bends, length) and
the HV-first candidate won, drawing VIN_5V straight through C2's body. The scorer DEMOTES this
to a cosmetic `structural_pin_label` (the wire ends at C2's own pin) so the gate never saw it.

**Fix (`glue.py` `_repair_floating_pins`):** include `small_2pin` member bodies in the repair
obstacle set — exactly the main router's own-body awareness. The router then prefers the
body-clear VH elbow (approaches C2.pin1 from its outward side); connectivity still wins via the
fall-back if no clean route exists. Large multi-pin members stay excluded (their pins sit at
the body edge). Verified: dual_ldo VIN_5V-thru-C2 **1→0**; committed corpus **byte-unchanged**
(hash-set vs HEAD; bq/opamp differences are pre-existing flakiness only — the bq cascade trap
was avoided). The diagnosis method: a per-pass `_ck` checkpoint that counted VIN_5V segments
entering C2's body — bisected the flip to `_repair_floating_pins` between "after-pin-stub" and
"before-return".

### After C — dual_ldo `driver` re-added (R12 extended) — ✅ SHIPPED 2026-05-31
With the repair own-body-robust, re-added `driver:"U1/1"` to dual_ldo's committed VDD_3V3 net:
blocks flow-order **3V3-left/1V8-right** (matches gold; alphabetical put 1V8 first), SOFT
**8→7**, HARD 0, no annotation-ceiling change (same-part 1, aoa 1 hold). Tests:
`test_flow_ordered_block_order_dual_ldo`, `test_dual_ldo_vin5v_does_not_thread_cap_body`
(geometry invariant — the crossing is scorer-blind). `_GD_FLOOR` dual_ldo → (0,0,7,9).
**Next multi-block fixtures to annotate:** any with a clear source→sink driver; `NetSpec.driver`
("<ref>/<pad>") is the signal, `parse_spec` carries it, `grouping._flow_ordered_blocks` consumes
it (opt-in, undriven → alphabetical → solar-safe).
