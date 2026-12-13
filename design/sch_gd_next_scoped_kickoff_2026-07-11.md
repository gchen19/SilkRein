# sch_gd — next scoped items kickoff (2026-07-11)

Written after the 2026-07-10/11 issue-triage + fix pass. Purpose: give the next
session (a) a working model of the sch_gd system and (b) a prioritized, scoped
backlog with the root cause already established for each item, so it can go
straight to a fix instead of re-discovering the mechanism.

## The #1 lesson (read before touching anything)

**Verify the mechanism against the actual geometry before writing code.** The
triage repeatedly found that greenfield-filed "bugs" were *already fixed* (SR-173,
SR-174, SR-175 — all closed by `b30c1482`/PR SR-176) and that a filed metric was
*confounded* (SR-200 measured `legibility_counts`, which hides serial lethal/HARD,
so its "worse than {}" baseline was actually a lethal short). Two habits that
paid off every time:

1. Reproduce the exact failing assertion FIRST. Many are stale/already-fixed.
2. When a scorer/selector "misses" a defect, check the FRAME and the LENS (below)
   before assuming the detector is blind.

---

## 1. System overview

### 1.1 What sch_gd is
Schematic generation: a JSON circuit spec (`parts` + `nets`) → a placed, wired
`.kicad_sch`. Two regimes:

- **Motif solver** (Layer 2 templates): recognizes known sub-circuits (decoupler,
  feedback divider, op-amp families, TL431 shunt-ref, level-shifter, filters, …)
  and draws each in a canonical pose with internal wiring. `layer2_templates/*.py`.
- **Generic fallback** (Layer 1): when no motif matches, force-directed placement
  + channel routing. The "legibility-as-fault-handling" track (SR-102) is about
  making this fallback *guaranteed legible* (L1–L6 + D1).

### 1.2 The pipeline (`glue._run_once`)
```
parse → L3 grouping (cluster by subsystem/net)
      → L2 templates (motif recognize + emit)
      → L1 place (force_directed / two_phase) + route
      → L0 validate + score
      → serialize  (relocate_crossing_stubs + centering)
```
Key modules: `authoring/sch_gd/{glue,registry,selection,scorecard,serialize}.py`,
`authoring/sch_gd/layer{0_invariants,1_geometry,2_templates,3_judgment}/`,
`authoring/sch/placement/*` (the force-directed engine). Public entry:
`glue.run_on_spec(spec)`; `pipeline.generate(spec)` is the thin face of it.

### 1.3 The lever selector
`registry.select_lever_combo_registry(spec)` is THE production selector (slice 6
deleted the old cascade). It: sweeps `_AUTO_LEVER_CANDIDATES`, picks a cheap best
(`_pick_best_lever_run`), folds the declared `LEVERS` in rank order, then runs the
absolute-floor rescue. It optimizes **(serial lethal, serial HARD, faithful
visual-short family, honest area)**. Levers (`pin_anchor`, `decap_anchor`,
`comb_planner`, `lane_arbiter`, `power_glyph_refine`, `port_labels`, …) are opt-in
and default OFF unless the selector enrolls one. `run_on_spec` → `_auto_select_levers`
→ this selector; `_run_once(spec, **combo)` bypasses it for a fixed combo.

### 1.4 Corpus + goldens
- **38 fixtures**: `tests/datasets/hand_authored_references/<fx>/{spec.json,
  hand_wired.kicad_sch}` (README documents each). `hand_wired` = the human target.
- **Goldens**: `tests/goldens/sch_gd_emit/<fx>.{canon.sch, combo.json}` — the
  emitted golden + the selector's recorded combo. Regen: `SCH_GD_UPDATE_GOLDENS=1`.
- **Held-out (scale)**: real boards in `references/KiCadRoutingTools/bench/boards/`
  (tigard, sonde_u, interf_u, esp_prog, bq25622_planes, kit) extracted to specs via
  `authoring/sch_gd/pcb_to_spec.py` (epic SR-188 / SR-190). Held-out fixtures NEVER
  tune a lever or record a golden.

### 1.5 Scoring — THREE lenses that DIVERGE (the cross-cutting theme)
1. **Production serial lex** (`boundary_score.score_pool` → `lex_tuple()`):
   `(lethal, HARD, SOFT, cosmetic)`. What the selector + goldens gate on.
2. **Honest area-weighted cost** (`area_weighted_legibility_cost`): the
   `power_glyph_refine` / `legibility_refine` descent objective.
3. **Diagnose legibility lens** (`corpus_render.diagnose` / `legibility_floor`):
   per-kind counts incl. `wire_through_own_power_body`, `label_over_pin_text`,
   `inter_net_wire_crossing`. A **SUPERSET** of the production lex.

⚠ **These lenses diverge, and that divergence is the root of a cluster of open
issues.** Two concrete divergences:
- **Lens gap**: the production lex is BLIND to several user-visible diagnose kinds
  (e.g. `wire_through_own_power_body`) — so the selector can ship a combo the
  diagnose lens rates worse (SR-126, SR-200).
- **Frame gap**: `build_pool_from_geometry` (the in-memory pool the refine descent
  scores) excludes serialize's `relocate_crossing_stubs + centering`. So an
  in-memory win can serialize to a loss (SR-177, SR-183).

**Rule of engagement**: gate any selector/geometry-move lever on the FINAL
serialized frame and the FULL diagnose lex — never a narrow-kind subset or the
mid-pipeline frame. This is the single most-repeated lesson in the memory.

### 1.6 Branches (as of 2026-07-11)
- **main** — canonical. Has the SR-183 fix (`power_glyph_refine` runs as the LAST
  geometry actor + a final-frame guard), the `avoid_pierce` lever, and the
  `ci_deselect` additions from PR SR-184.
- **greenfield-sch-motif-library** (`@08ac83c9`) — the motif library (31+ motifs).
  AHEAD of main on motifs; BEHIND main on `power_glyph_refine` (pre-SR-183) and on
  selector-fidelity/golden regens. **Not yet merged to main.** Most of the backlog
  below lives here. Recently merged: PR SR-202 (SR-178), PR SR-212 (SR-194 deselect slice).
- **feat/sch-gd-heldout-corpus** — SR-197 perf/scale work (in-memory pool, incremental
  score). **ANOTHER AGENT IS ACTIVE HERE — do not collide** (it churns `sexpr.py` /
  `legibility_refine._score` / `obstacle_pool_from_geometry`).

### 1.7 Byte-identity + gate discipline
- Goldens must stay byte-identical. Opt-in levers default OFF → no golden impact;
  that's the standard byte-safety argument.
- Editing product `.py` busts the emit cache → next build rebuilds the corpus
  (~15–20 min). Expect slow iteration.
- Gate: `kicad_mcp/scripts/sch_gd_gate_train.sh {full,fast,smoke}`; known reds live
  in `.github/ci_deselect.py` (so GREEN means green). Regenerate goldens only with
  render + measurement evidence (E2×E5 anti-Goodhart discipline).

---

## 2. Scoped backlog (prioritized)

Each item: **what / root cause (established) / scope / effort / base branch /
collision risk**. Verify the repro first.

### A. SR-126 — production `lex_vector` blind to a `wire_through_own_power_body` HARD  ·  HIGH value
- **What**: `golden.lex_vector` under the production combo misses a HARD that
  `corpus_render.diagnose` catches (surfaced by SR-124's rc_highpass tightening).
- **Root cause**: the §1.5 **lens gap** — the production serial lex excludes
  `wire_through_own_power_body`; only the diagnose lens counts it.
- **Why it matters**: this is the *root* of SR-200's confound and a systemic blind
  spot — the selector optimizes a lex that can't see this defect class.
- **Scope**: decide whether `wire_through_own_power_body` (and siblings) should
  enter the production HARD tier, or whether the selector/floor should consult
  `tier_lex(legibility_counts)` as a secondary gate. Careful: the production lex
  excludes some kinds *by design* (faithful scoring, own-body exemption). Read
  `boundary_score._classify_pair` + `legibility_floor.KIND_TIER` first.
- **Effort**: medium. **Base**: greenfield (or main — the scorer is shared).
- **Collision**: low (scorer, not the refine perf path SR-197 touches).

### B. SR-177 — port SR-183 "refine is the LAST actor" + final-frame guard to greenfield  ·  medium
- **What**: `test_power_glyph_refine.py` — `power_glyph_refine=True` RAISES emitted
  cost (bq25622 45→58, mcu 71.99→72.10) instead of lowering it. Currently
  quarantined in greenfield `ci_deselect`.
- **Root cause (established, see issue SR-177)**: greenfield runs `power_glyph_refine`
  EARLY (`glue.py:~1974`), but PWR_FLAG de-stack + `glyph_pierce_refine` run AFTER
  it and mutate the same glyphs; the descent's in-memory win (72→29) serializes to
  a loss (45→58) once those actors + centering apply. bq25622 only trips this now
  because the motif library cleaned its base (old `bq 81→24` win is gone).
- **Fix**: port main's SR-183 change — move the `power_glyph_refine` block to run as
  the genuine LAST geometry actor (after `glyph_pierce_refine`/flag de-stack) + a
  wholesale final-frame guard (snapshot glyph/label fields → descent → re-emit →
  revert unless serialized cost holds/drops with no lethal/HARD/SOFT rise). A
  prototype guard exists in the session history but is INEFFECTIVE from the early
  position — the reorder is the prerequisite. Then move bq25622 to the
  no-regression test set (its base is now clean) and keep dual_ldo/four_sided as
  the win fixtures (measured −24 / −58).
- **Effort**: medium (actor reorder + interaction with `glyph_pierce_refine`;
  2–3 slow verification runs). **Base**: greenfield.
- **Collision**: LOW with SR-197 (this is a cost/ordering fix, not the perf pool),
  but both touch `power_glyph_refine` — sequence after SR-197's pool work if both run.
- **Opt-in → no shipped output affected**; purely un-quarantines two contract tests.

### C. SR-194 (second half) — unify stale GOLDEN BASELINES across branches  ·  medium, needs builds
- **What**: PR SR-212 synced the *deselects*. The remaining half is unifying the
  *golden baselines* (vendor `.canon.sch`/`.combo.json`) that differ across
  greenfield / detector-gaps / main, so the three branches' gates agree.
- **Root cause**: divergent selector state + partial golden regens (e.g. main
  regenerated regulator's combo; greenfield did not — only `diff_pair_mirror`
  drifts on greenfield vs main's three).
- **Scope**: per fixture, decide regen (with render+measure) vs deselect vs
  restore-pick. This is the selector-fidelity pass the deselect comments defer to.
- **Effort**: medium–high (builds per fixture). **Base**: greenfield → main.

### D. SR-151 — legacy emitter draws a visual short on terminated LC band-pass  ·  medium
- **What**: `synthesize_filter` → band-pass → `build_project` emits a wire merging
  internal ladder node `M2_1` with `OUT` → ERC `multiple_net_names`. PCB netlist +
  sch/pcb parity are correct; **schematic-drawing defect only**.
- **Scope**: needs a filter-synthesis repro (not a unit test) — see
  `authoring/filter_fixtures.py` on PR SR-150's branch for the construction. Then fix
  the legacy schematic emitter's ladder-node routing.
- **Effort**: medium. **Base**: wherever the filter-synthesis path lives (PR SR-150 lineage).

### E. SR-200 / SR-192 / SR-193 — placement-bound legibility (SR-79-class research)  ·  LARGE / research
- **SR-200** (reframed → `sch_gd/placement`): short-clearing levers (`pin_anchor`,
  `connection_aware_orient`) route a power stub through their OWN glyph
  (`wire_through_own_power_body`). The existing `power_glyph_avoid_pierce` lever
  clears only the rotation/relocate-tractable subset (tlv70033 3→2, +1 cosmetic);
  the residual is **placement-bound** (needs part relocation — SR-79-class).
- **SR-192**: the 69% `label_over_pin_text` floor bulk on dense ICs (big-IC unique-net
  crowding) — the real research leverage, placement-bound.
- **SR-193**: enforce on-grid placeholder-IC anchoring in the generic placer
  (generalize the tlv70033 fix; anti-overfit).
- **Effort**: large / research-grade. Gated on the placer gaining a part-relocation
  DOF (and, for measuring at scale, on SR-197's perf work).

### F. SR-197 — per-pass runtime + auto-select sweep don't scale  ·  ANOTHER AGENT
- In-memory pool (eliminate serialize→parse round-trip) + incremental score.
  **Do not take** — an agent is active on `feat/sch-gd-heldout-corpus`. If you must
  touch `power_glyph_refine`/`legibility_refine`, coordinate/sequence around it.

### G. SR-180 — `diagnose` `wire_through_body` undercount (adp5052)  ·  deferred detector
- The legibility floor undercounts true legibility (a thin-connector artifact,
  subsumed by SR-181's work). Deferred; a §1.5 diagnose-lens completeness item.

### Already resolved (do not re-open without re-verifying)
- **SR-173, SR-174, SR-175** — fixed by `b30c1482`/PR SR-176 (rot90+mirror floating pins +
  lane-arbiter fingerprint tightening). Closed with evidence.
- **SR-178** — fixed (PR SR-202, greenfield). Stale dirty-fixture → cleaners-off exemplar.
- **SR-111** — sallen_key suite passes; effectively clean.

---

## 3. Working conventions / gotchas (this box, this repo)

- **One worktree per task**, own venv: `python3 -m venv .venv && .venv/bin/pip
  install -e ".[dev]"`. Editable install points at the worktree dir, so switching
  the git branch within the same worktree reuses the venv.
- **Verify the repro FIRST** — many greenfield issues are already fixed (check
  `git log <issue-base>..HEAD -- <file>` and run the exact failing nodeid).
- **The box is shared + bursty** — builds are slow (~4–5 min/fixture cold), and
  background tasks get SIGTERM'd (144) under load; re-launch. Don't wrap the gate
  train in `timeout`.
- **`/tmp` gets swept** — write probes via heredoc (`python - <<'PY'`), not temp
  `.py` files; use the session scratchpad for anything that must persist.
- **Gate on the FINAL serialized frame + the FULL diagnose lex**, never a narrow
  subset or the mid-pipeline frame (§1.5).
- **Byte-identity** is the golden gate; opt-in levers default OFF is the standard
  safety argument. Regen goldens only with render + measurement evidence.
- **greenfield issues auto-close nothing** — PRs merge into a feature branch, not
  the default branch, so close referenced issues manually.
