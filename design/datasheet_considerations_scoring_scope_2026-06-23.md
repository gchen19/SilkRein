# Scope: datasheet layout considerations → first-principles scoring metrics

**Date:** 2026-06-23 · **Branch:** pcb-pipeline-dev

## Why

Today the placement gate for the corpus boards is the **gold-resemblance** suite
(M1 pose, M2 tightness, M3 facing, M4 axis; M6 pin-gap) — it measures how much a
placement *looks like the hand board*, which is a Goodhart proxy (it has repeatedly
rewarded matching the datasheet *figure* over the datasheet *rules*). The
datasheet's written **layout considerations** are the real definition of a good
layout. This work derives the scoring metrics from those considerations, and flips
the gold's role from *target* to *sanity check*: a rule-compliant scorer must rank
the hand layout high — if it doesn't, the considerations or metrics are wrong.

A rule-based scorer (`grade_recipe_compliance`: loop inductance + proximity) and a
written-guideline rubric (`score_datasheet_intent`) already exist but (a) don't gate
the non-switcher golds and (b) miss two rule types. This unifies and completes them.

## Decisions (locked)

1. **Data home:** a new `layout_considerations` block **in the recipe JSON** — keeps
   all datasheet-transcribed data in one artifact alongside the `companions` /
   `hot_loop` / `electricals` it overlaps. Supersedes the free-text `_provenance` for
   scoring purposes (provenance stays as the human citation).
2. **Gate strategy:** **rule-compliance is the primary gate**; the hand gold must
   score high on every rule (validation); M1/M4 (gold-resemblance) demote to a loose
   "didn't drift wildly" guard, not the target.

## The consideration taxonomy (≈6 types) → metric per type

Each datasheet layout rule is an instance of one type applied to specific
nets/pins/parts with a budget. Across the corpus (LDO / buck / boost / charge-pump):

| type | datasheet intent (LMR33630 rule #) | metric | status |
|---|---|---|---|
| `loop_min` | minimize the high-di/dt loop (1) | mounting loop inductance (nH) vs overshoot budget | ✅ `grade_recipe_compliance` |
| `decouple` | bypass cap close to its pin (2,3) | decoupling loop to **device pins** (M7) + proximity vs `max_dist_mm` | ✅ M7 + grader |
| `isolation` | sensitive net away from noisy node (4) | min clearance: sensitive net ↔ noisy node | ⚠ exists as a *constraint* (keepout), not a *score* |
| `path_short` | power path wide + **direct** (7) | net source→load path length (MST) | ❌ build |
| `node_min` | switching node area small (9) | switch-node copper span / area | ❌ build |
| `plane` / `thermal` | inner GND plane, thermal vias (5,6,8) | plane present; thermal-via count/coverage | ✅ recipe-emit (binary/count) |

Direction is never scored (rule 7's VOUT is "direct," not "leftward") — `path_short`
measures length toward wherever the load sits, not a cardinal.

## `layout_considerations` schema (sketch)

```jsonc
"layout_considerations": [
  {"rule": 1, "type": "loop_min",   "nets": ["VIN","PGND"], "via_role": "decouple",
   "cite": "§10.1 p33"},                         // budget from electricals
  {"rule": 2, "type": "decouple",   "net_role": "VCC", "role": "decouple",
   "max_dist_mm": 1.0, "cite": "§10.1 pt2"},
  {"rule": 4, "type": "isolation",  "sensitive": "FB", "noisy": "SW",
   "min_clearance_mm": 2.0, "cite": "pt4"},
  {"rule": 7, "type": "path_short", "nets": ["VOUT","VIN","GND"], "cite": "pt7"},
  {"rule": 9, "type": "node_min",   "net": "SW", "cite": "pt9"},
  {"rule": 5, "type": "plane",      "net": "GND", "cite": "pt5"},
  {"rule": 6, "type": "thermal",    "pad": "EP",  "cite": "pt6/8"}
]
```

Most fields are already derivable from the recipe (net roles, `max_dist`, `hot_loop`,
`electricals`); the block makes the **per-rule mapping explicit and complete** so the
scorer enumerates rules, not heuristics.

## Scorer architecture

`score_layout_considerations(board, bound, circuit, considerations) -> {rule: 0..1, mean}`:
dispatch per `type`, each returns a normalized compliance in [0,1] (1 = meets the
budget/physics). Reuse `grade_recipe_compliance` for `loop_min`/`decouple`, `m7_loop`
for the decoupling loop, recipe pours/vias for `plane`/`thermal`; **build** the three
gaps below. Combine = weighted mean (datasheet "most critical" language → `loop_min`
weighted highest; thresholds documented + overridable, mirroring `IntentThresholds`).

## Phases

- **A — taxonomy + schema:** lock the types; add `layout_considerations` to
  `recipes/schema.py` (+ `from_dict`); default empty ⇒ byte-identical.
- **B — the scorer + the 3 missing metrics:**
  - `path_short`: net MST length, scored vs the achievable floor (sum of nearest-
    neighbour pad gaps) — short+direct.
  - `node_min`: switch-node copper span (bbox of the SW net's pads) vs an inductor-
    +pin-span floor — small.
  - `isolation`: lift keepout to a score = min clearance(sensitive parts, noisy node)
    vs `min_clearance_mm`.
  - Wire `loop_min`/`decouple`/`plane`/`thermal` from the existing graders.
- **C — corpus data + validation:** transcribe `layout_considerations` for the
  trustworthy golds (lmr33630, bq25622 first). **Sanity gate:** each gold scores ≥
  threshold on every rule; if a rule scores the hand low, fix the metric/budget, not
  the gold.
- **D — gate swap:** rule-compliance becomes the primary placement gate for those
  boards; M1/M4 demote to a wide drift guard. Re-baseline the gate-train.

## Status — SHIPPED (2026-06-23)

All four phases landed on `pcb-pipeline-dev`. **A-C** = `12e9bc8`, **D** =
`<this commit>`.

- **A** — `LayoutConsideration` + the 7-type `CONSIDERATION_TYPES` taxonomy on
  `LayoutRecipe` (`recipes/schema.py`); default empty ⇒ byte-identical, `build_project`
  doesn't read it.
- **B** — `recipes/considerations_grader.py` `score_layout_considerations`,
  dispatch-per-type. Built `path_short` (part-centroid MST vs courtyard-touch floor;
  direction never scored), `node_min` (switch-node pad span from the IC pin vs the
  inductor's FULL courtyard span — "the node can't be smaller than the inductor in
  it"), `isolation` (keepout lifted to a min-clearance score). Wired `loop_min`
  (device-pin loop, with a flying-cap BRIDGE-span fallback for the charge pump's
  ground-less loop), `decouple` (proximity SLACK above the package floor — a cap
  at-floor is compliant), `plane`/`thermal` (copper tier, N/A on placement golds).
- **C** — transcribed `layout_considerations` into lmr33630 (the buck 9-rule) /
  ams1117 (LDO) / lm2662 (charge-pump). Each hand gold scores `placement_mean ≥
  0.999`, every placement rule ≥ 0.987, 0-unresolved. Taxonomy validated across
  archetypes (LDO has no loop_min/node_min; charge-pump loop = flying-cap bridge).
- **D** — the gate swap. PRIMARY gate = `test_layout_considerations.py`
  (`test_gold_scores_high_on_every_placement_rule` + `test_placer_output_is_rule_compliant`
  — the placer build, not just the gold, must realise every rule; placer scores
  0.987-1.0). Gold-resemblance (M1 pose / M4 arrangement) DEMOTED to a wide
  "didn't-drift-wildly" guard in `test_placement_suite.py` for the considerations
  golds (`test_auto_placement_ranked_below_good` → M1 < 8 mm drift bound); the
  switcher golds keep the angle-oracle-inversion gate. Gate-train re-baselined green
  (66 passed / 1 skip / 2 freerouting-deselected across the two files). The
  scoring-lenses render (`scripts/render_scoring_lenses.py`) shows the swap: the algo
  board reads as M1≈2.4-2.9 mm "off the figure" yet 99-100% rule-compliant.

## Post-ship refinement — decouple GND leg (the device-GND-pin Goodhart hole)

`decouple` originally scored only the POWER leg (cap → power pin), so a cap that
hugs its power pin while its GND pad flies far from the device GND pin scored a
perfect 1.0 — the exact Goodhart hole the M7 work warns about (the decoupling loop
closes THROUGH the device's own GND pin). Made `decouple` **layer-gated**: on a board
with NO inner ground plane (≤2-layer, ams1117/lm2662) the GND leg (cap GND pad →
nearest device GND pin) is scored too — full credit within `pin_sep + 1 mm`, the loop
score is the mean of the two legs. On a board WITH an inner GND plane (lmr33630) the
return is the via-to-plane (short, vertical), so only the power leg is scored
(unchanged). Result: the algo's ams1117 C1 (GND leg 8.5 mm vs gold 4.5 mm) drops
1.00 → 0.83; lm2662 C3 1.00 → 0.76; lmr33630 unchanged (plane). Golds still validate
(worst placement rule 0.90). Regression-guarded by
`test_decouple_scores_the_gnd_leg_on_plane_less_board`. The routed-wiring render
(`scripts/render_routed_wiring.py`) shows WHY: the auto-router reaches dist=0 on
ams1117 by flooding a GND plane, so routing can't see the long HF loop — the metric
now can.

## Post-ship — the placer fix (not just detection)

The GND-leg metric flagged the ams1117 C1 placement (8.5 mm device-pin GND leg);
the placer was then fixed to match. Root cause: ams1117 has a SINGLE GND pin, so the
VIN (C1) and VOUT (C2) decouplers both bridge to it and converge at the midpoint; the
old placer REJECTED the second (C1) bridge on collision → C1 fell to a single-pin VIN
tuck with its GND pad flung at the plane. Fix (`board_placer.py`): keep BOTH bridges
and add `_separate_along_axis` — slide the converging cap along the pin-pair axis
(away from the already-placed one, toward its own power pin) so both stay balanced,
short-loop bridges. Result: ams1117 C1 GND leg 8.5 → 5.2 mm (decouple 0.83 → 1.0, M7
loop 6.7 → 5.7 mm vs gold 5.3), lm2662 C3 6.1 → 2.85 mm, all DRC-clean and
deterministic; bq25622 byte-unchanged (its `between` caps don't converge). The
per-layer routed render (`render_routed_wiring.py`, rows=gold/algo × cols=copper
layers) shows the fix and the via-to-plane return per layer.

## Out of scope (upstream research)

PDF auto-extraction of the considerations (datasheet → `layout_considerations`). The
hand-transcribed block built here is the **oracle** for that future work.

## Open risks

- **Budget calibration:** physics budgets (loop overshoot) need the per-part
  `electricals`; absolute thresholds (clearance, path floor) need corpus calibration
  — hence Phase C validates against the golds before D gates.
- **Weighting:** combining 6 rule scores into one gate value — start unweighted +
  the "most critical" emphasis, tune against the golds.
- **Generality:** the taxonomy must cover non-switchers (LDO has no `loop_min`/
  `node_min`; charge-pump's loop is the flying-cap path) — validate the type set on
  ams1117 (LDO) and lm2662 (charge-pump), not just the buck.
