# Sub-kickoff brief — Phase 4c-keepout-4 (Group B, annotation collision walk)

This brief is **handed to a subagent verbatim** by the
4c-keepout orchestrator. The subagent works in an isolated git
worktree (created via `Agent(isolation: "worktree")`).

You are implementing **Phase 4c-keepout-4 — annotation /
text-callout vs body collision walk**. Smallest of the three
parallel sub-phases; lowest conflict surface.

---

## Context you need

You are working on the kicad_mcp project at
`~/SilkRoute` (your worktree is a copy on a
fresh branch).

The `build_sch` function in `kicad_mcp/kicad_mcp/authoring/sch_writer.py`
emits free-text annotations from several rule sources:

- **R3 / R15 / R18** — `Annotation` entries from the spec
- **R21** — net-purpose annotations (`(text "Purpose: <net>:
  ..." …)`)
- **R22** — placement_hint property emit (covered by
  `_emit_custom_properties`, on the symbol — out of scope here)
- **R23** — `MCP_Criticality` property emit (covered by
  `_emit_custom_properties`, on the symbol — out of scope here)
- **R24** — `(text "LengthClass: <net>: ..." …)` per-net
  annotation
- **R25** — `(text "Driver: <net>: ..." …)` and
  `(text "Consumers: <net>: ..." …)` per-net annotations

All of these emit a free-floating `(text …)` or `(text_box …)`
block at coordinates derived from the part centroid (R3/R15)
or first-label-endpoint position (R21/R24/R25). When the placer
has packed parts tightly, these annotations can land on top of
a different part's body bbox.

This sub-kickoff adds a **post-emit collision walk** that
detects body/annotation overlap and shifts the annotation along
the least-occupied axis until clear.

## Read in order

1. `design/phase_4c_keepout_strategy.md` — full strategy. Pay
   attention to:
   - **§ 4c-keepout-4** — the implementation sketch.
   - **Locked decisions** — 6 invariants you must respect.
     Most relevant for this brief:
       - #1: body bbox = lib_symbol body + pin extent + 1 mm
         clearance
       - #2: pinned refs win over keepout (annotations targeting
         pinned parts can shift; the part itself doesn't)
       - #5: iterate, don't optimize (max 6 passes; warn-and-
         best-effort on non-convergence)
       - #6: **annotation collision is a warning, NOT an error**
         — don't hard-fail the build if you can't resolve an
         overlap; emit best-effort + a `warnings.warn`
2. `design/phase_4c_known_issues.md` — K25 is the row you're
   closing.
3. `kicad_mcp/kicad_mcp/authoring/sch_writer.py` — the file
   you'll edit. Skim `build_sch` (starts at line **1871**) so
   you understand the emission tail structure.

## File:line anchors in `build_sch`

| Line | What |
|---|---|
| **1871** | `def build_sch(...)` — function start |
| **2373** | `# R3 / R15 / R18: free-floating annotations from spec.annotations.` — first annotation emission block |
| **2378** | `# R21 (Phase 4c-annotate): per-net Purpose annotations.` — net-purpose emission |
| **~2440** | (R24/R25 emission for Driver/Consumers/LengthClass — search for `Driver: <net>:` if you need the exact line) |
| **2546** | `lines.extend(power_symbols)` — emission tail begins (power symbols, then symbols, then sheet_instances, then file write) |
| **2547** | `lines.extend(symbols_out)` |
| **2558** | `out.write_text("\n".join(lines) + "\n")` — file write; your collision walk runs **before** this |

## Existing helpers you can reuse

- **`_body_world_bbox(part, lib_id, catalog)`** — at line **321**.
  Returns world-coord bbox of body only (no pins). Use this for
  per-part body bboxes.
- **`_segment_crosses_bbox(a, b, bbox, margin=0.01)`** — at line
  **339**. Tests if a wire segment crosses a bbox. You can use
  it indirectly: a (text …) block has a single anchor (no
  segment), so use direct point-in-bbox + a tolerance for the
  text's rendered extent.
- **`catalog.body_bbox(lib_id)`** — library-local bbox.
- **`placed`** dict in `build_sch` (`{ref: PartSpec}`) — has
  every part's final position; iterate this to build the
  obstacle bbox set.

## Deliverables

### `_collision_shift_annotation` helper

A new helper in `sch_writer.py`, near `_body_world_bbox`. Takes:

- `text`: the annotation string (used for the rendered-extent
  estimate)
- `anchor`: `(x, y, rotation_deg)` of the proposed position
- `obstacle_bboxes`: list of `(x0, y0, x1, y1)` body bboxes
  to avoid
- `font_size_mm`: KiCad text size (default 1.27 for free-text;
  1.0 for net-purpose)

Returns `(x, y)` — the (possibly shifted) anchor that doesn't
overlap any obstacle, or the original anchor if no clear
position was found in `MAX_ANNOTATION_DETOUR_MM` (10 mm) of
shift.

**Algorithm**:
```
MAX_ANNOTATION_DETOUR_MM = 10.0
text_width_mm = len(text) * font_size_mm * 0.6  # rough KiCad mono-ish
text_height_mm = font_size_mm
ann_bbox(x, y) = (x, y, x + text_width_mm, y + text_height_mm)
                # Adjust for justify="left" — text grows rightward

if no overlap with any obstacle: return (x, y)

# Iterate: try shift in 4 cardinal directions, picking the first that clears
for shift_distance in [2, 4, 6, 8, 10]:  # mm
    for direction in [(0,-shift), (0,+shift), (+shift,0), (-shift,0)]:
        new_x = x + direction[0]; new_y = y + direction[1]
        if no overlap with any obstacle at (new_x, new_y):
            return (new_x, new_y)

warnings.warn(f"annotation '{text[:40]}...' could not detour clear of body bboxes; emitting at original position")
return (x, y)
```

### Wire into `build_sch`'s emission tail

For each annotation emission block (R3/R15/R18 at line 2373,
R21 at line 2378, R24/R25 at ~2440):

1. **Build the obstacle list once** before any annotation emit:
   ```python
   obstacle_bboxes = []
   for ref, part_spec in placed.items():
       lib_id = part_spec.symbol or default_symbol_for(part_spec.ref, part_spec.footprint)
       obstacle_bboxes.append(_body_world_bbox(part_spec, lib_id, catalog))
   ```
2. **For each annotation**, run the anchor through
   `_collision_shift_annotation` before emitting the (text …)
   or (text_box …) block:
   ```python
   shifted_anchor = _collision_shift_annotation(
       body_text, anchor, obstacle_bboxes, font_size_mm=1.0,
   )
   # Use shifted_anchor[0], shifted_anchor[1] in the emitted (at ...) clause
   ```

### Decision constraints

- Annotations targeting `pinned` / `criticality="high"` parts
  CAN still shift the annotation (Decision #2 says the *part*
  is pinned, not the annotation about it).
- The R3 `near_part` / `near_net` anchor logic doesn't change
  — keep the original anchor computation; only shift if a
  collision is detected.
- `text_box` blocks have an explicit `(size w h)` clause; use
  that for the rendered extent instead of the heuristic
  text-width estimate above when emitting `text_box` (R3
  callout style, R11 DNP callout, etc.).

## Tests

Add to a **new test file** `kicad_mcp/tests/test_keepout_annotation.py`.

- `test_annotation_clear_position_unchanged` — annotation
  proposed at (100, 50) with no obstacles around. Expect it
  emits at (100, 50) verbatim.
- `test_annotation_shifts_off_part_body` — annotation proposed
  at the centroid of a SOIC-8 part. Expect it shifts to a clear
  position, no overlap with the SOIC's body bbox.
- `test_dense_annotations_all_clear` — 4 parts with R3
  `near_part` annotations targeting each. After build_sch, none
  of the 4 emitted (text …) anchors fall inside any other
  part's body bbox.
- `test_annotation_warning_on_no_clear_position` — construct a
  fixture where every cardinal shift collides (e.g. a 5×5
  grid of parts with an annotation in the middle). Capture
  warnings; expect at least one with "could not detour".
  Annotation still emits at the original position
  (best-effort).
- `test_existing_canaries_byte_identical_for_no_collision_cases`
  — voltage_divider, rc_filter etc. don't have annotations
  that collide; their re-emit must stay byte-identical.

## Exit criteria

- For every emitted free-text / text-box block in
  `_collision_shift_annotation`'s detection range, no overlap
  with any part body bbox (verified by post-build walk in the
  density-canary test).
- Solar_charger round-trip re-emit: free-text annotations
  (purpose/driver/consumers) all land in clear space, not on
  top of any IC body. Eyeball check at
  `renders/phase_4c_keepout_4/`.
- All existing tests pass (`pytest tests/
  --ignore=tests/test_phase_10b_corpus.py
  --ignore=tests/test_phase_10b_scorer.py`). Currently 344
  pass; you should land at 344 + (your new tests).
- `_collision_shift_annotation` is a pure function — given the
  same inputs returns the same output (deterministic;
  reproducible across runs).

## Don't touch

- `_place_parts` — Group A subagent works there; you must not
  touch it.
- `kicad_mcp/authoring/subsystem_inference.py` — Group C
  subagent works there.
- `kicad_mcp/authoring/role_inference.py` — Group C creates
  this; doesn't exist yet in your worktree.
- The `_emit_custom_properties` function — properties on
  symbols (`Purpose`, `MCP_Criticality`, etc.) are NOT
  free-text annotations; they sit at the symbol anchor and
  are handled by KiCad's symbol-property layout. Out of scope.
- Annotation text content — only the `at` coordinates change;
  the body, font, justify, hide flags stay as they are today.
- The `(text …)` blocks for net-purpose / Driver / Consumers /
  LengthClass — only their `(at x y rot)` clause; everything
  else (effects, hide, uuid) preserved.

## What to return

Your final summary should include:

1. **What landed** — `_collision_shift_annotation` helper +
   wire-in points in `build_sch`
2. **Test results** — pytest output (one line)
3. **Canary diff summary** — byte-identical or one-line
   diff explanation per existing canary
4. **Solar_charger round-trip render delta** — eyeball
   confirmation that net-purpose / Driver / Consumers
   annotations no longer overlap part bodies
5. **Worktree path + branch name** — for the orchestrator's
   merge step
6. **Any Decision conflicts** — surface explicitly

## Final sanity check before returning

- All 344+ existing tests pass.
- Your new tests in `tests/test_keepout_annotation.py` pass.
- `git status` in the worktree shows only your intended
  changes (in `sch_writer.py` and the new test file).
- `git diff main` is reviewable in under 150 lines.

---

## Companion files referenced

- `design/phase_4c_keepout_strategy.md` — strategy doc + locked
  decisions
- `design/phase_4c_known_issues.md` — K25 row
- `kicad_mcp/kicad_mcp/authoring/sch_writer.py` — the file
  you're editing
- `scripts/roundtrip_solar_charger_inference.py` — integration
  test harness
- `renders/phase_4c_text_3/round_trip_solar_charger/` — baseline
  render
