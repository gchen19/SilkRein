# 4c-1a first pass — R1/R2/R7/R10 landed

Companion to `phase_4c_1a_baseline.md`. Captures what shipped after the
baseline surface report, what worked, what surprised us, and what
remains for 4c-1b.

## Shipped

### Spec model (Step 1)

`kicad_mcp/authoring/pcb_writer.py`:
- `PartSpec.subsystem: Optional[str] = None` (R1/R2 grouping key).
- `PartSpec.properties: dict[str, str] = field(default_factory=dict)` (R7/R16).
- `ProjectMetadata` dataclass: `title`, `date`, `rev`, `company`, `comments`.
- `CircuitSpec.metadata: Optional[ProjectMetadata] = None` (R10).
- `parse_spec` accepts the new fields; rejects malformed `properties` /
  `metadata` with structured ValueErrors.

### Emitter (Steps 2-4)

`kicad_mcp/authoring/sch_writer.py`:
- `_emit_title_block(metadata)` — R10. Emits `(title_block …)` only if
  any field is non-empty (no empty pollution of files).
- `_emit_subsystem_box(name, bbox, seed)` — R1 + R2. Emits a thin
  grey-stroke `(rectangle …)` framing the bbox + 1.27 mm margin and a
  bold 2 mm `(text_box "<name>" …)` header 2 mm above the rectangle.
- `_compute_subsystem_bboxes(placed, catalog)` — groups parts by
  `subsystem`, computes world bbox via `_body_world_bbox` per part.
  Skips singleton subsystems (a box around one part is visual noise).
- `_emit_custom_properties(part)` — R7. Emits `(property "Subsystem" "<name>")`
  and one entry per `properties[k]` on each tagged symbol. Hidden by
  default — they're metadata, not visual annotations.
- `_place_parts` propagates `sheet`, `subsystem`, `properties` through
  the placer's `PartSpec` rebuild (3 sites — was previously dropping
  these fields).
- Assembly order: `(paper)` → `(title_block)` (if any) → `(lib_symbols)` →
  subsystem boxes → wires/junctions/no_connects/labels/power/symbols.

### Extractor (Step 5)

`kicad_mcp/authoring/sch_extractor.py`:
- `_extract_rectangles(tree)` — pulls top-level `(rectangle …)` bboxes
  + UUIDs. Skips rectangles inside `(symbol …)` blocks (those are
  symbol body shapes, not document layer).
- `_extract_top_level_texts(tree)` — pulls `(text …)` and `(text_box …)`
  with their anchors.
- `_label_for_rectangle(rect, texts)` — heuristic: title is at or near
  the rectangle's top edge (within ±10 mm vertically of `y0` and
  inside the horizontal span). Multi-line text first-line-only.
- `_infer_part_subsystems(parts, rects, texts)` — assigns each part
  to the smallest containing labeled rectangle (handles nested boxes:
  inner box claims its parts; outer claims only what's not in any
  inner box).
- `_extract_title_block(tree)` — pulls `(title_block …)` fields when
  the source uses them.
- `extract_spec` returns `subsystem` per part (when matched) +
  top-level `metadata` (when `(title_block …)` exists).

## What worked end-to-end on MLX90640

Re-extract `references/MLX90640-Thermal-Camera/PCB/Thermal_Camera.kicad_sch`
(after format upgrade) → re-emit via `build_sch` with all 4c-1a rules
active → render PNG.

Numbers:
- 14 source rectangles → 14 subsystems detected.
- 56 / 61 parts assigned to a subsystem via bbox containment.
- 5 unassigned parts: 4 mounting holes + 1 free-floating `H1-H4` /
  `U7` cluster — they correctly fall outside every labeled box.
- 12 / 14 subsystems have ≥2 parts → 12 boundary boxes drawn.
  - "Auto Reset Circuit" (1 part) and a misclassified "Note: …" (1 part
    — false title match) correctly skip box emission.
- BOM export via `kicad-cli sch export bom` shows the `Subsystem`
  column populated and groups-by-subsystem cleanly.

## Side-by-side comparison

`renders/phase_4c_1a/`:

| Snapshot | What it shows |
|---|---|
| `author_render/Thermal_Camera.png` | source as-rendered: 14 labeled boxes, free-text corner block |
| `naive_emit/Thermal_Camera.png` | pre-rule re-emit: parts present, *zero* boxes/titles |
| `after_R1_R2_R7_R10/Thermal_Camera.png` | post-rule re-emit: 12 labeled boxes match author's chapter breaks |

The chapter-break effect is real and visible. Compared to naive emit:
- Reader can identify "USB Input and Power Path Control" / "ESP32 SoC" /
  "Battery Charging" zones at a glance.
- Subsystem context surrounds every IC and passive cluster.
- BOM downstream tooling sees the metadata.

## Surprises / gaps surfaced

1. **MLX90640 author uses `(text …)` for the corner title block, not
   `(title_block …)`.** R10's emitter works as designed but the round-
   trip extracts no metadata — the source has none in the format-
   recognized location. This isn't a bug; it's a stylistic choice the
   author made. A 4c-1b enhancement should round-trip free-text
   annotations (R3) so the corner block survives extract-emit.

2. **Subsystem-title heuristic fired once on a non-subsystem note.**
   "Note: Charging Current (mA) = 1100(V) / Rprog (kΩ)" is a free-text
   annotation that happens to live near a rectangle's top edge,
   matching the heuristic. Result: that single note's text became a
   subsystem name and 1 part got assigned to it. Singleton-skip
   correctly suppressed the box, but the part lost its subsystem
   assignment. Acceptable for first pass; a stricter heuristic (only
   `text_box`, or only first text in vertical-anchor order) would fix
   it but reject some valid `text` headers like MLX90640's.

3. **Extractor now skipped a real subsystem.** "On/Off Switch"
   matched correctly; "Internal/External I2C" matched but with the
   author's typo ("Ecternal I2C") preserved. Round-trip preserves
   author intent including typos — correct behavior.

4. **`_place_parts` was silently dropping the new fields.** Three
   call sites rebuilt `PartSpec` instances and didn't copy `sheet`,
   `subsystem`, `properties` through. First R1/R2 emit pass produced
   zero boxes despite valid spec input. Took one debug iteration to
   find — the symptom (file emitted, no rectangles) was clear. Worth
   adding a regression test that round-trips `subsystem` survival
   through the placer.

5. **R7 `Footprint` column appears blank in BOM export.** Custom
   properties (`Subsystem`) round-trip cleanly, but the symbol's
   `Footprint` property is missing from the round-tripped emission.
   The extractor surfaces footprint correctly into the spec; the
   emitter just doesn't propagate it back as a `(property …)` on
   the symbol. Pre-existing gap, not introduced by 4c-1a, but worth
   fixing in 4c-1b alongside R3.

## Test status

All 71 existing authoring + round-trip tests still green (no
regressions). No new tests added in this slice; that's
deliberate — these are exploratory rule additions whose tests need
their own canary specs (deferred to 4c-1b alongside R3/R4/R5).

Recommended new tests for 4c-1b:
- `test_subsystem_box_emits_for_paired_parts` — minimal 4-part
  spec with two subsystems, asserts 2 rectangles + 2 text_boxes.
- `test_subsystem_singleton_skips_box` — single-part subsystem
  produces no rectangle.
- `test_subsystem_field_survives_place_parts` — regression for the
  bug surfaced above.
- `test_extract_spec_infers_subsystems_from_rectangles` — synthetic
  schematic with 2 labeled boxes + 4 parts; assert correct mapping.
- `test_title_block_round_trips` — spec with metadata → emit →
  re-extract → metadata recovered.

## Reassessment

Phasing-doc estimate for 4c-1a: 1-2 days original → 3-4 days revised
in the baseline doc → **actually landed in ~1 working session**, but
that's measured as "time-with-context-loaded" not "wall time."

The exit criteria from the phasing doc:
1. ✓ Naive re-emit lands and ERCs clean.
2. ✓ After R1+R2: every subsystem with ≥2 parts has a labeled rectangle.
3. ✓ After R7: `kicad-cli sch export bom` shows a `Subsystem` column.
4. ⚠ After R10: title block visible in render — implementation works,
     but MLX90640's source doesn't use `(title_block …)` so no
     visible change. Need a synthetic canary with metadata to prove R10.
5. ✓ 4 existing canaries unchanged (71 tests still passing).
6. ⚠ Round-trip: extract → re-emit → extract — not yet verified;
     defer to 4c-1b's test suite.

Move forward to 4c-1b. The boundary-box machinery works; the next
rule cluster (R3 annotations, R4 no_connects, R5 junctions, R19 label
precision) is what closes the rest of MLX90640's document layer.

## What's next (4c-1b)

Per the phasing doc:
- R3 (annotations) — round-trip the source `(text …)` blocks as
  `Annotation` entries on the spec. Closes the "Note: Charging
  Current" gap and makes MLX90640's free-text corner block survive.
- R4 (no_connect) — round-trip the source's 15 explicit `(no_connect)`
  marks via a `PartSpec.unconnected_pins` field.
- R5 (junctions) — emit explicit `(junction …)` at every 3+ wire
  meet (currently relies on KiCad's auto-bond inference).
- R15 (notes-as-annotation) — `PartSpec.notes` → inline `text_box`
  near the part.
- R16 (custom properties) — already shipped via R7 plumbing; just
  add tests.
- R18 (warning style) — red-stroke `text_box` for `style="warning"`
  annotations. Test with a synthetic canary.
- R19 (label precision) — sheet-local labels stay `(label …)`, never
  promoted to `global_label` or `hierarchical_label`. Validation on
  the existing canaries.

After 4c-1b: 4c-1c (within-sheet role grammar) starts demanding
*placement* rather than just *annotation* preservation. That's the
phase where the layout placer earns its rewrite.
