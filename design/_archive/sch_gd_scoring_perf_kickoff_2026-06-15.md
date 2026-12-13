# sch_gd scoring/build performance — kickoff (2026-06-15)

**Why:** the gate train takes hours (today 2–2.7 h/suite; even an unloaded box is
~55 min). Profiling (`/tmp/r2_profile.py`, `cProfile` on a dense fixture) localized
the cost. Two fixes were **prototyped + measured this session, then reverted** from
the working tree (a parallel `emit.py` edit reset it). Their results are below; this
doc has the exact changes so they can be re-applied cleanly and gated.

## Where the build time goes (measured, `run_on_spec(mcu_quad_decoupling)` = 11.3 s CPU)

- **`refine_glyph_pierce` = 9.25 s (82%)** — the default-ON item-① pierce pass re-scores
  the whole schematic on **every trial glyph re-face** (`_counts` → 73× `score_schematic`).
- Each `score_schematic` = **serialize → sexpdata re-parse (3.2 s)** + `score_pool`.
- **`score_pool` pairwise overlap is O(N²)** — `_overlap_area`/`_overlap_rect` called
  **1.83 M times** (3.4 s); the scan compares every obstacle pair.
- The **selector** runs `_run_once` ~9 distinct builds/fixture **plus** uncached
  serialize+score in each lever's improvement/guard predicate; ×17 fixtures × 5 suites.

## #1 — score the pierce gate's trials IN MEMORY (skip serialize→reparse)

`refine_glyph_pierce._counts` serializes to text then re-parses it (`score_schematic`)
just to score. Replace with the in-memory pool — `build_pool_from_geometry` is
documented byte-identical to `serialize→build_pool_from_sch` (`test_pool_from_geometry`)
and the `do_score` block already uses it. **MEASURED:** run_on_spec(mcu) 11.3 → **8.9 s
(~21%)**, refine_glyph_pierce 9.25 → **5.53 s (~40%)**; **fast emit golden 17/17 byte-
identical** (the pierce gate's accept/reject decisions unchanged).

Exact change (`power_glyph_refine.py`):
- `refine_glyph_pierce(...)` gains `driven_power_nets=frozenset()`; glue passes
  `driven_power_nets=driven_power_nets` at the call (`glue.py:1978`).
- imports: `from ...sch.boundary_score import (score_pool, derive_critical_attachments,
  pin_xy_from_pool, _pin_nets_from_spec, _spec_get)` + `build_pool_from_geometry`.
- `_counts` body: snapshot syms → `pool = build_pool_from_geometry(geometry, parts,
  catalog, driven_power_nets=...)` → restore syms → derive `ca`/`pn` exactly as
  `score_schematic` does → **two `score_pool` calls**. ⚠ CRITICAL: `score_pool` defaults
  `detect_net_merge`/`detect_wire_over_pin_stub`/`detect_wire_body_lethal` **OFF** while
  `score_schematic` defaults them **ON** — pass them True explicitly in BOTH calls or the
  score (and the goldens) drift. `sc_safe`: +overlay_short +annotation_stack (no pierce);
  `sc_pierce`: +glyph_pierce.
- After this, `serialize_fn` is unused in `refine_glyph_pierce` → remove the param + the
  glue lambda as cleanup.

## #2 — spatially index `score_pool`'s O(N²) pairwise scan

`score_pool` (boundary_score.py ~L2492) compares all obstacle pairs. Bucket each
obstacle into the uniform grid cells its bbox spans; candidate pairs = same-cell pairs,
deduped, processed in ascending `(i,j)` order (so the `(a,b)` assignment, the appended
violation list, and `_escalate_dense_wire_clusters` are byte-identical — only
non-overlapping `area()` calls are pruned). **PROVEN score-identical:** the grid
candidate-set == brute-force overlapping-pair set on **all 17 fixtures** (`ALLOK`,
`/tmp/r2_opt2_check.py`). Pruning is large: mcu 24,753 all-pairs → **576** overlapping;
four_sided 12,880 → 413. Correctness is independent of cell size (overlapping bboxes
always share a cell); `_CELL = 5.08 mm` is a perf knob only. (Was not re-profiled in
isolation — the tree reset before that run; expect it to cut most of the 3.4 s overlap
scan, which after #1 is the dominant remaining cost.)

Exact change (`boundary_score.py`, replace the `for i,a in enumerate(obs): for b in
obs[i+1:]:` header): build `_grid: {(cx,cy): [idx,...]}` over `int(min/max(bx)//CELL)`
ranges, `_cand = set()` of in-cell pairs (idx-ascending → i<j), then
`for i,j in sorted(_cand): a,b = obs[i],obs[j]; area = _overlap_area(...); if area<=0: continue`
and keep the existing body (wrap in `if True:` to avoid re-indenting, or dedent it).

## Productionization (the "more work" — this is the next session's task)

1. **Re-apply #1 + #2** (reverted from the working tree this session). The exact edits
   are above; `/tmp/r2_profile.py`, `/tmp/r2_opt2_check.py` are the measure/proof scripts.
2. **Gate it byte-identical corpus-wide**: fast emit golden (17/17) + the SLOW selection
   golden + registry selection-lock + scorecard + scaffold — confirm NO golden/lex change
   (these are pure perf changes; any diff is a bug). Coordinate with the in-flight
   `emit.py` work (it regenerated 13 goldens — re-apply AFTER that lands so the goldens
   are stable, else the two changes' golden diffs tangle).
3. **Re-profile** after #1+#2 to find the next hot spot (likely `build_pool_from_geometry`
   itself + the selector's uncached predicate scores).

### Deeper follow-ups (bigger wins, more work)
- **Memoize the selector's predicate scores.** `_serialized_lex` / `_serialized_visual`
  / `_orient_override_metrics` serialize+score per candidate, uncached (the build RESULT
  is cached, the predicate scores are not). Cache per (spec, combo) like the builds.
- **The determinism helper** (`tests/_sch_gd_subprocess.py`) fingerprints the WHOLE
  corpus + the densest fixture's lever probes in one ~18-min run, ×3 seeds → blows past
  the 2700 s/seed cap on a slow box. Split per-fixture (parallel) or cache the lever
  probes; or raise the cap. This is why the scaffold suite is the gate's tall pole.
- After #1, consider whether `refine_glyph_pierce` needs to re-score on EVERY trial, or
  can pre-filter glyphs (it's a diag-only metric — pierce isn't in the production lex —
  yet 82% of every build).

## Captured artifacts
- Profiles: `/tmp/r2_profile.out` (baseline 11.3 s), `/tmp/r2_opt1.out` (#1 → 8.9 s,
  17/17 goldens), `/tmp/r2_opt2.out` (#2 proof ALLOK + per-fixture pruning numbers).
- Scripts: `/tmp/r2_profile.py` (profiler), `/tmp/r2_opt2_check.py` (grid==brute proof).
  These are in `/tmp` (ephemeral) — copy into `scripts/` if kept.
