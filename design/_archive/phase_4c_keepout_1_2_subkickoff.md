# Sub-kickoff brief — Phase 4c-keepout-1 + 4c-keepout-2 (Group A, sequential pair)

This brief is **handed to a subagent verbatim** by the
4c-keepout orchestrator. The subagent works in an isolated git
worktree (created via `Agent(isolation: "worktree")`).

You are implementing **two adjacent sub-phases of Phase
4c-keepout**, in sequence within the same worktree:

1. **4c-keepout-1**: body-aware repulsion in the FR loop.
2. **4c-keepout-2**: intra-subsystem part-separation post-pass.

Both edits live in `_place_parts` (`kicad_mcp/kicad_mcp/authoring/sch_writer.py`)
which is why they go in one worktree — they share territory.

---

## Context you need

You are working on the kicad_mcp project at
`~/SilkRoute` (your worktree is a copy on a
fresh branch).

Recent shipped work:
- Phase 4c-1c — placer with K11 (decoupler-following), K13
  (subsystem-bbox separation), K14 (lane-X zones), K15 (intra-
  subsystem cohesion edges).
- Phase 4c-text-1 — `placement_hint` regex parser with hard-
  clamp post-pass.
- Phase 4c-text-2 — `criticality` field; `criticality="high"`
  pins `at_mm`; `criticality="medium"` boosts FR weights 1.5×.
- Phase 4c-text-3 — Louvain-based subsystem inference (in
  `subsystem_inference.py`).

The cramped 57-part subsystem render from the 4c-text-3
solar_charger round-trip exposed two missing keepout layers:

- **K22** — FR repulsion treats every part as a point;
  12-pin SOIC vs 0603 cap repel equally though their bbox
  sizes differ 30×.
- **K23** — K13 separates subsystems; nothing separates parts
  *within* a subsystem.

This sub-kickoff closes both.

## Read in order

1. `design/phase_4c_keepout_strategy.md` — full strategy.
   Pay attention to:
   - **§ 4c-keepout-1** — the implementation sketch you'll
     follow for the FR-loop change.
   - **§ 4c-keepout-2** — the implementation sketch you'll
     follow for the post-pass.
   - **Locked decisions** — 6 invariants you must respect.
     Most relevant for this brief:
       - #1: body bbox = lib_symbol body + pin extent + 1 mm
         clearance
       - #2: pinned refs (lock / honor_spec_positions /
         criticality=high) win over keepout
       - #3: hard `placement_hint` constraints (R22) win over
         keepout
       - #5: iterate, don't optimize (max 6 passes; warn-and-
         best-effort on non-convergence)
       - #6: body collision is an error; label/annotation
         collision (out of scope here) is a warning
2. `design/phase_4c_known_issues.md` — K22 + K23 are the rows
   you're closing.
3. `kicad_mcp/kicad_mcp/authoring/sch_writer.py` — the file
   you'll edit. Skim the whole `_place_parts` function (starts
   at line **621**) so you understand the staged-passes
   structure.

## File:line anchors in `_place_parts`

| Line | What |
|---|---|
| **621** | `def _place_parts(...)` — function start |
| **750** | n<=1 early-return path (preserve `placement_hint` / `criticality` etc. — already done in prior slices, just don't break it) |
| **875** | `# Simple Fruchterman-Reingold simulation` — the FR loop you're modifying |
| **889** | `# Repulsive pairs` — the point-repulsion you're replacing |
| **906** | `# Attractive edges` — leave untouched |
| **1019** | `# K11: decoupling-cap consumer-following.` — runs after FR; preserve |
| **1088** | `# K13: subsystem-bbox separation pass.` — runs after K11; preserve |
| **1106** | `def _subsys_bbox(sub_refs)` — existing nested helper that uses `catalog.body_bbox(lib)` + `SUBSYSTEM_PIN_ALLOWANCE`; reuse the bbox-computation logic for your per-part variant |
| **1176** | `# Phase 4c-text-1 R22 (hard): apply hard placement_hint constraints` — runs after K13; preserve |
| **1266** | `# Snap + offset only applies to unpinned refs.` — final pre-output stage |
| **1286** | `out: dict[str, PartSpec] = {}` — output dict construction |

## Existing helpers you can reuse

- **`catalog.body_bbox(lib_id)`** — returns `(min_x, min_y, max_x, max_y)` library-local bbox in Y-up coords.
- **`_body_world_bbox(part, lib_id, catalog)`** — at line **321**. Returns world-coord bbox of body only (no pins). Used by the wire router.
- **`_pin_world_position(part, pad_num, catalog)`** — at line **265**. Returns world-coord pin tip.
- **`default_symbol_for(ref, footprint)`** — fallback when `part.symbol` is None.
- **`SUBSYSTEM_PIN_ALLOWANCE`** — current value used by `_subsys_bbox`. Check `K1` in known-issues for tuning notes; for your per-part bbox use `MIN_PART_CLEARANCE_MM` (defined as a new constant — see Decision #1 default).

## Deliverables

### 4c-keepout-1 — body-aware FR repulsion

- **New constant** in `sch_writer.py`:
  ```python
  MIN_PART_CLEARANCE_MM = 3.0  # Decision #1 default
  ```
- **New helper** `_effective_part_bbox(part, catalog)` →
  `(x0, y0, x1, y1)`. Same shape as `_subsys_bbox`'s inner
  bbox computation: `catalog.body_bbox(lib_id)` + pin extent
  (use the part's pin positions via `_pin_world_position` or
  reuse `_body_world_y_extent`'s logic) + `MIN_PART_CLEARANCE_MM`
  margin. World coords (apply rotation + translation).
- **Replace the `# Repulsive pairs` block (line 889)** with
  bbox-edge repulsion:
  ```
  for each pair (a, b):
    bbox_a = effective_part_bbox at positions[a]
    bbox_b = effective_part_bbox at positions[b]
    overlap_x = max(0, min(a.x1, b.x1) - max(a.x0, b.x0))
    overlap_y = max(0, min(a.y1, b.y1) - max(a.y0, b.y0))
    if overlap_x > 0 and overlap_y > 0:
      # Bodies overlap — push apart along smaller-overlap axis
      push = min(overlap_x, overlap_y) + clearance_pad
      apply force in that direction
    else:
      # Bodies don't overlap — soft repel via bbox-edge distance
      compute edge-to-edge distance; apply k²/dist as before
  ```
- **Pinned refs still contribute force but don't absorb it** —
  preserve the existing pinned-positions check inside the FR
  loop. Decision #2.
- **Hard placement_hint refs** are not yet pinned at this stage
  (the R22 hard-clamp pass runs *after* FR — line 1176). So
  don't try to short-circuit them here; they'll get clamped
  later regardless.

### 4c-keepout-2 — intra-subsystem part-separation post-pass

Lands as a **new pass between K13 (line 1088) and the R22 hard-
constraint pass (line 1176)**. K13 separates subsystems; this
new pass separates parts *within* each subsystem.

- **New helper** `_intra_subsystem_separate(positions,
  parts_by_ref, subsys_to_refs, catalog, pinned_positions)`.
  Returns `None` (mutates `positions` in place, like K13).
- **Algorithm**:
  ```
  MAX_INTRA_SEPARATE_ITERS = 6
  for _ in range(MAX_INTRA_SEPARATE_ITERS):
    moved = False
    for sub, members in subsys_to_refs.items():
      if len(members) < 2: continue
      # Compute centroid of subsystem members
      compute centroid (mean of positions)
      # For each pair within the subsystem, check overlap
      for each (a, b) pair within members:
        bbox_a = effective_part_bbox at positions[a]
        bbox_b = effective_part_bbox at positions[b]
        if bodies overlap:
          # Push the part further from the subsystem centroid
          # (so cluster tightens around its center)
          push the further-from-centroid part outward by overlap amount
          moved = True
    if not moved: break
  ```
- **Skip parts in `pinned_positions`** (Decision #2). Skip parts
  with `criticality == "high"` (already in `pinned_positions` by
  this stage, but defensive check is fine).
- **On non-convergence** after 6 iters, emit a Python `warnings.warn`
  with the subsystem name + count of remaining overlaps. Decision #5.

## Tests

Add to a **new test file** `kicad_mcp/tests/test_keepout.py`. Use
the existing test patterns (see
`kicad_mcp/tests/test_placement_hint.py` for the placer-direct
test pattern using `_SymbolCatalog()` + `_place_parts` directly).

- `test_two_socs_separate_by_clearance` — two SOIC-8 parts with
  zero net edges. Assert their effective bboxes don't overlap
  after `_place_parts`.
- `test_dense_30_parts_no_body_overlap` — 30 parts (mix of
  SOIC and 0603), no roles, no nets. Assert no two part bboxes
  overlap in the output (pairwise check).
- `test_intra_subsystem_spreads_within_one_subsystem` — 8 ICs
  all in one subsystem. Assert no body overlaps within the
  subsystem after `_place_parts`.
- `test_pinned_part_overrides_keepout` — two SOIC-8 parts, one
  with explicit `at_mm` and `criticality="high"`. Pin
  intentionally puts them at overlapping coords. Assert the
  pinned part lands at its requested coords (warning emitted is
  fine; overlap not enforced).
- `test_existing_canaries_byte_identical` — re-emit
  `voltage_divider`, `rc_filter`, `parallel_3`, `two_stage_lpf`,
  `role_grammar_minimal`. Compare emitted `.kicad_sch` text to
  the previous snapshot. Document any diffs as expected (with a
  comment explaining why the keepout pass moved a part) or
  unexpected (regression).

## Exit criteria

For sub-phase 1 (FR body-aware):
- For an N-part dense fixture (N≥30), placer either finds a
  no-body-overlap arrangement OR emits a `warnings.warn`
  ("could not satisfy keepout for N parts on sheet X — consider
  splitting") and falls back to best-effort.
- The 4c-text-3 solar_charger round-trip render shows fewer
  body collisions than the current baseline at
  `renders/phase_4c_text_3/round_trip_solar_charger/`.

For sub-phase 2 (intra-subsystem spread):
- Within-subsystem part bodies don't overlap (pin-extent
  clearance ≥ `MIN_PART_CLEARANCE_MM`) on any test canary.
- Subsystem boundary box from R1 still wraps all members
  correctly (use the existing R1 visual; spot-check on
  `role_grammar_minimal`).

For both:
- All existing tests pass (`pytest tests/
  --ignore=tests/test_phase_10b_corpus.py
  --ignore=tests/test_phase_10b_scorer.py`). Currently 344
  pass; you should land at 344 + (your new tests).
- No regressions on canary byte-identical re-emit unless
  documented + justified in your summary.

## Don't touch

- The K11/K13/K14/K15 passes themselves — they run before/after
  your edits and must keep working.
- The R22 hard-constraint pass at line 1176 — it runs after
  your new intra-subsystem pass and must keep working.
- The snap+offset block at line 1266 — final stage; preserve.
- Pre-existing helpers (`_pin_world_position`,
  `_body_world_bbox`, etc.) — read them; don't rename them.
- Any test in `test_placement_hint.py`, `test_subsystem_inference.py`,
  `test_phase_4c_text_2.py`, `test_authoring_hierarchical.py`,
  `test_authoring.py`, `test_roundtrip_fidelity.py`. They MUST
  continue to pass.
- `kicad_mcp/authoring/subsystem_inference.py` — Group C
  subagent works there; don't touch.
- `build_sch`'s emission tail (lines 2373-2547) — Group B
  subagent works there.

## What to return

Your final summary should include:

1. **What landed** — brief list of changes per sub-phase
2. **Test results** — pytest output (one line: `N passed, M
   skipped`)
3. **Canary diff summary** — for each of the 5 existing canaries,
   say "byte-identical" or "diff: <one-line explanation>"
4. **Solar_charger round-trip render delta** — re-run
   `scripts/roundtrip_solar_charger_inference.py`; report ERC
   pass/fail and your eyeball impression of the 57-part subsystem
   compared to the baseline. Don't worry about the inference
   accuracy number — that's owned by 4c-text-3, not this slice.
5. **Worktree path + branch name** — so the orchestrator can
   merge.
6. **Any Decision conflicts** — if you had to make a call the
   strategy doc didn't pre-resolve, surface it explicitly with
   a one-line rationale.

## Final sanity check before returning

- All 344+ existing tests pass.
- Your new tests in `tests/test_keepout.py` pass.
- The solar_charger round-trip script runs to completion with
  ERC clean.
- `git status` in the worktree shows only your intended changes.
- `git diff main` is reviewable in under 200 lines (preferable
  for the orchestrator's merge step).

---

## Companion files referenced

- `design/phase_4c_keepout_strategy.md` — strategy doc + locked
  decisions
- `design/phase_4c_known_issues.md` — K22, K23 rows
- `kicad_mcp/kicad_mcp/authoring/sch_writer.py` — the file
  you're editing
- `kicad_mcp/tests/test_placement_hint.py` — placer-direct test
  pattern reference
- `scripts/roundtrip_solar_charger_inference.py` — integration
  test harness
- `renders/phase_4c_text_3/round_trip_solar_charger/` — baseline
  render
