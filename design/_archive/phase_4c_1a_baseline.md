# 4c-1a baseline — MLX90640 surface report

Snapshot of the spec ↔ emit ↔ render loop on MLX90640 *before* any 4c
rule has landed. This is the "naive emit" canvas that R1/R2/R7/R10
paint over. Captured 2026-04-24.

Snapshots in `renders/phase_4c_1a/`:
- `source_upgraded/Thermal_Camera.kicad_sch` — author's source, format
  bumped from `20230121` → `20260306` via `kicad-cli sch upgrade`.
- `author_render/Thermal_Camera.png` — render of the upgraded original.
  Ground-truth eyeball reference.
- `extracted_spec.json` — `extract_spec` output.
- `naive_emit/Thermal_Camera.png` — `build_sch` re-emit (no rules).

## What worked

1. **Format upgrade clean.** `kicad-cli sch upgrade --force`
   bumped `20230121` → `20260306`; primitive counts preserved (47 rect /
   21 text / 15 nc / 40 junction / 89 label / 2 global_label / 273 wire).
   Two font-substitution warnings (`Lato` → `Verdana Bold`); non-fatal.

2. **`render_schematic` works on the upgraded original.** Author's PNG
   landed at 2481×1211 px, 150 dpi. 14 subsystem rectangles visible,
   each labeled, title block populated.

3. **`extract_spec` returns electrical structure faithfully.** 61 parts
   with `ref` / `value` / `footprint` / `symbol` / `at_mm` /
   `rotation_deg`. 59 nets with `name` + nodes. `_lib_symbols` block
   carries 28 embedded symbol definitions (including custom libs the
   global KiCad library doesn't have, e.g. `TP4056-42-ESOP8`).

4. **`build_sch` re-emits cleanly given `extra_lib_symbols`.** With
   `honor_spec_positions=True`, all 61 parts re-emit at original
   coordinates. Schematic file is 257 KB, ERCs without errors.

5. **Existing canaries presumably still pass.** No regression check
   run yet — the next slice (post-R1/R2 implementation) needs to
   verify the byte-identical claim on voltage_divider/rc_filter/etc.

## What's missing

The naive emit drops every document-layer primitive the author placed.
Side-by-side eyeball comparison:

| Feature | Author | Naive emit | Gap closed by |
|---|---|---|---|
| 14 subsystem rectangles | 47 `(rectangle …)` blocks | 0 | R1 |
| 14 block titles ("USB Input and Power Path Control" etc.) | 14 labeled headers | 0 | R2 |
| 21 inline annotations | 21 `(text …)` blocks | 0 | R3 |
| 15 explicit `(no_connect)` | 15 `(no_connect …)` blocks | 0 | R4 |
| 40 junctions at 3-way meets | 40 `(junction …)` blocks | inferred by KiCad, not emitted explicitly | R5 |
| Custom `Subsystem` symbol property | (n/a — author didn't use this) | (n/a) | R7 (additive) |
| Populated title block | "Thermal Camera MLX90640 / Jobit Joseph / Semicon Media Pvt Ltd" | empty | R10 |

The naive emit is **electrically faithful but structurally stripped.**
Reader sees the same parts at the same positions but loses every
chapter break the author placed.

## Spec-shape gaps surfaced

The current spec dict shape (per `extract_spec`) does NOT carry:

- `subsystem` per part — needs to be added before R1/R2 can fire.
- `role` per part — needed for 4c-1c (within-sheet placement grammar).
- `metadata` (title/date/rev/company/comments) at project level — needed
  for R10.
- `unconnected_pins` per part — needed for R4.
- `annotations: list[Annotation]` at project level — needed for R3.
- `properties: dict[str, str]` per part — needed for R16 (custom
  properties beyond Reference/Value).
- `style` per net (R0) — needed before R8/R9 land in 4c-3.

For 4c-1a (R1/R2/R7/R10 only), the minimal additions are: `subsystem`,
`metadata`, `properties`. `role` and the rest defer to later slices.

## Extractor gap surfaced

`extract_spec` doesn't surface:

- The 47 `(rectangle …)` blocks — even though they encode subsystem
  groupings the rule engine wants to emit. Two paths forward:
  - **A. Round-trip preservation**: extractor reads rectangles, infers
    `subsystem` membership for each part by bbox inclusion, populates
    `subsystem` on the spec. Author's intent transfers automatically.
  - **B. Hand-annotation**: author of the spec writes `subsystem` per
    part by hand. Round-trip from a real `.kicad_sch` doesn't transfer
    intent — but a hand-authored spec from scratch works.
- The 21 `(text …)` annotations.
- The 15 `(no_connect …)` marks.
- The title block.
- Custom symbol properties.

Recommendation: **path A for 4c-1a.** It makes round-trip from a real
schematic preserve intent — directly testable on MLX90640. Hand
authoring (path B) is a fallback for fresh-from-scratch design.

## Issues that surfaced beyond plan

1. **`build_project` fails on unknown footprint names.** MLX90640 uses
   `Resistor_SMD:R_0603_1608Metric` etc., which aren't in our
   `FOOTPRINT_CATALOG`. Pure-schematic work via `build_sch` directly
   sidesteps this; PCB-side work (Phase 5/6) will need either a
   broader catalog or fallback geometry.

2. **`strict_footprints=False` doesn't propagate to PCB outline
   computation.** `_compute_pad_bbox` indexes the catalog by raw
   footprint string and KeyErrors. Either fix the bbox path to return
   a default for unknowns, or make `strict_footprints=False` skip the
   PCB step entirely.

3. **Custom symbol libraries embedded in `.kicad_sch`** (TP4056, ESP32
   variants) aren't on `kicad_mcp`'s default search path. Resolved by
   passing `extra_lib_symbols=spec['_lib_symbols']` through —
   build_sch supports it, just needs explicit plumbing in the demo
   script. Worth surfacing this in `build_project` as a default-on
   behavior when `_lib_symbols` is present in the spec.

## Recommended next slice — implementation steps

Stop here, document, and proceed in the order below. Each step ends
with a snapshot under `renders/phase_4c_1a/after_<step>/`.

### Step 1 — Add spec fields

In `kicad_mcp/authoring/pcb_writer.py` (where `CircuitSpec` /
`PartSpec` live):
- `PartSpec.subsystem: Optional[str] = None`
- `PartSpec.properties: dict[str, str] = field(default_factory=dict)`
- `CircuitSpec.metadata: Optional[ProjectMetadata] = None` (new model:
  title/date/rev/company/comments[])

### Step 2 — Implement R1 + R2 in `sch_writer`

Boundary-box pass after position resolution:
- Group parts by `subsystem`. For each group with ≥2 parts, compute
  bbox from final symbol positions + symbol-bbox dimensions.
- Emit `(rectangle (start …) (end …) (stroke (width 0.15) (type solid) (color 120 120 120 180)) (fill (type none)) (uuid …))`
  framing the bbox + 1.27 mm margin.
- Emit `(text_box "<subsystem>" (at <bbox.left+1mm> <bbox.top-2mm> 0) (size <width> 5) (effects (font (size 2 2) (bold yes))) (uuid …))`.

### Step 3 — Implement R7

In the `(symbol …)` emission for each part, append
`(property "Subsystem" "<name>" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))`
when `part.subsystem` is set. Same for `properties[k]`.

Verify via `kicad-cli sch export bom --output bom.csv …` —
`Subsystem` should appear as a column.

### Step 4 — Implement R10

Read `spec.metadata`; emit `(title_block (title "...") (date "...")
(rev "...") (company "...") (comment 1 "...") …)` near the top of the
schematic file (after `paper`, before `lib_symbols`).

### Step 5 — Subsystem inference in `extract_spec`

Walk source `(rectangle …)` blocks; for each, identify which parts'
positions fall inside the bbox; populate `subsystem` on those parts
using the nearest `(text_box …)` text (or generated `block_<n>` if
no label). Also surface `metadata` from source `(title_block …)`.

### Step 6 — Re-render and compare

Snapshot per step. After step 5, re-emit MLX90640 with no manual
annotations and confirm boundary boxes appear in roughly the author's
positions.

## Reassessment

The phasing-doc estimate for 4c-1a was 1–2 days. Realistic update:

- Steps 1–4 (spec + R1/R2/R7/R10 emission): ~1–2 days as planned.
- Step 5 (extractor preserves rectangles → subsystem inference):
  +1 day. Was implicit in the plan; making it explicit.
- Step 6 (eyeball iteration): +0.5–1 day depending on how the boundary
  boxes land.

Total revised: 3–4 days. Acceptable; the extractor-preservation work
is genuinely useful and pays off in 4c-3a and beyond.

The naive baseline is the right place to pause. Next session can pick
up at Step 1 with full context from this doc.

## Open questions for the next session

1. Should boundary-box emission happen during `build_sch` (current
   plan) or as a separate post-emit pass (decoupled, cleaner test
   isolation)? Lean toward in-`build_sch` for simplicity.
2. When extractor surfaces a rectangle whose bbox encloses 0 or 1
   parts, drop it or preserve as a free-floating annotation? Lean
   toward preserve-as-annotation.
3. Title block has `${VAR}` substitution in some KiCad designs. Is
   `text_variables` resolution in scope for R10 or a follow-up?
   Lean toward "preserve verbatim, defer substitution."
