# Phase 4c phasing — testbed-driven rule rollout

Companion to `phase_4c_intent_scope.md` (commit `703b3eb`). The scope doc
defines *what* the rule engine should do (R1..R20 + spec shape +
convention grammar). This doc defines *the order in which to ship them*
and *how to know each step worked*.

The principle: **each testbed earns the next layer of rules.** No new
rules until the current testbed re-renders comparably to the author's
original. Skipping ahead means the engine accumulates technical debt
that surfaces ten phases later as a corpus-wide regression.

## Testbed inventory

Three layered boards plus the KiCad-team-maintained official demos
(canonical references; see `references/README.md`):

| Tag | Board | Sheets | Format | Why it matters |
|---|---|---|---|---|
| **simple** | MLX90640 Thermal Camera | 1 | `20230121` | single-sheet — exercises 11 rules without any cross-sheet machinery; author already uses our vocabulary by hand |
| **mid** | solar_charger | 4 | `20250114` | multi-sheet via globals only; no hierarchical ports — the partitioning question becomes real |
| **complex** | A64-OLinuXino | 4 (root + 3) | EESchema v4 (legacy) | SBC-scale, real subsystem partitioning, format-upgrade gymnastics, large pin counts |
| **canonical** | `../kicad_demos/*` | varies | `20250114` | KiCad-team-maintained model standards; specific demos pinned to specific phases (4c-3b: cm5_minima; 4c-3.5: video; 4c-4.5: multichannel + complex_hierarchy) |

`renders/` snapshots are per-phase under `renders/phase_4c_<n>/<label>/`.
Every phase drops a `baseline_<testbed>/`, an `after_<rule>/` per rule
landed, and one or more diff comparisons. Canonical demos are
read-only references — copy into the snapshot dir before consuming;
never edit `kicad_demos/` in place.

## The ladder

```
4c-1a (MLX90640) → 4c-1b → 4c-1c → 4c-2     [single-sheet rules complete]
       ↓
4c-3a (solar_charger) → 4c-3b (synthetic)   [multi-sheet rules complete]
       ↓
4c-3c (A64-OLinuXino) → 4c-3.5              [SBC scale + bus emission]
       ↓
4c-4 (all 3, annotations stripped)          [inference fallback]
       ↓
4c-4.5 (find a multi-channel board)         [edge cases]
       ↓
4c-corpus (10–15 gallery boards)            [stability validation]
```

A failed exit at any phase blocks the next. Rules can be re-scoped or
dropped, but no phase ships partially.

---

## Phase definitions

### 4c-1a — MLX90640 baby step (small)

**Testbed:** MLX90640.
**Rules earned:** R0 (net style), R1 (subsystem boundary box), R2 (block
title), R7 (custom Role/Subsystem property), R10 (title block).
**Eyeball bar:** When fed a hand-annotated MLX90640 spec, the emitted
schematic shows labeled boundary rectangles around each functional area
that match the author's hand-drawn rectangles in primitive count and
rough placement (±10 mm). Title block populates from spec metadata.
**Regression watchdog:** existing canaries (voltage_divider, rc_filter,
parallel_3, two_stage_lpf) byte-identical when un-annotated.
**Snapshot:** `renders/phase_4c_1a/`
- `source_upgraded/` — `kicad-cli sch upgrade` output of the author's `.kicad_sch`
- `author_render/Thermal_Camera.png` — `render_schematic` of the upgraded original
- `naive_emit/Thermal_Camera.png` — re-emit with no 4c rules (baseline)
- `after_R1_R2/Thermal_Camera.png` — boxes + titles
- `after_R7/Thermal_Camera.png` + `BOM.csv` — properties surface in BOM
- `after_R10/Thermal_Camera.png` — title block

**Exit criteria:**
1. Naive re-emit lands and ERCs clean.
2. After R1+R2: every subsystem with ≥2 parts has a labeled rectangle.
3. After R7: `kicad-cli sch export bom` shows a `Subsystem` column.
4. After R10: title block visible in render.
5. 4 existing canaries unchanged.
6. Round-trip: extract our emit → re-emit → byte-identical.

**Expected duration:** 1–2 days.

### 4c-1b — MLX90640 single-sheet vocabulary completion (medium)

**Testbed:** MLX90640.
**Rules earned:** R3 (annotations), R4 (no_connect), R5 (junctions),
R15 (notes-as-annotation), R16 (custom properties beyond Role/Subsystem),
R18 (warning-style annotations), R19 (sheet-local label precision).
**Eyeball bar:** Side-by-side with the author's render shows the same
counts of `(no_connect)` (15), `(junction)` (40), `(text)` blocks
(21 ± a few). No `global_label` emitted for sheet-local nets.
**Regression watchdog:** 4c-1a's snapshots stay legible (R3/R5 don't
push earlier primitives off-grid).
**Snapshot:** `renders/phase_4c_1b/after_<rule>/...`

**Exit criteria:**
1. Author's 15 `no_connect` marks are reproduced (within ±2 — author
   may have been inconsistent).
2. Junctions emit at every 3+ wire meet (R5).
3. Annotations placed via `near_part`/`near_net` land within 5 mm of
   their target.
4. `style="warning"` annotation has red stroke.
5. ERC clean; 4c-1a regressions stay clean.

**Expected duration:** 2–3 days.

### 4c-1c — MLX90640 role grammar (medium)

**Testbed:** MLX90640.
**Rules earned:** the within-sheet placement table from
`phase_4c_intent_scope.md` (VIN top, GND bottom, decoupling near pin,
MCU center, etc.). Plus the 12-value `role` enum on `PartSpec`.
**Eyeball bar:** Hand-annotate every part's role in the MLX90640 spec.
Re-emit. Resulting layout has VIN at top, GND at bottom, the MLX90640
sensor IC center, decoupling caps adjacent to their consumer's power
pin. Differences from the author's layout are coordinate-level, not
structural.
**Regression watchdog:** 4c-1a + 4c-1b snapshots; un-roled parts still
fall back to force-directed placer.
**Snapshot:** `renders/phase_4c_1c/`

**Exit criteria:**
1. For roled parts, post-placement coordinates match expected
   role-grammar zones (±2.54 mm).
2. Author's render and our render are visually equivalent at
   chapter-level (same subsystems, same rough zones).
3. Role taxonomy reviewed: are 12 roles right? Drop unused, split
   over-loaded ones. **Update `phase_4c_intent_scope.md`** with the
   refined taxonomy.

**Expected duration:** 3–5 days. Most of the time is iterating the
placement table on a real board.

### 4c-2 — MLX90640 cosmetic polish (medium)

**Testbed:** MLX90640.
**Rules earned:** pin-side stubs, IC rotation heuristic, ref/value
anchor (the old 4b-5 content, applied after role placement).
**Eyeball bar:** A reasonable reviewer can't tell our render from the
author's at a casual glance. Pin stubs face outward correctly; multi-pin
ICs aren't rotated sideways; ref/value text doesn't overlap any body.
**Regression watchdog:** all of 4c-1a/b/c snapshots.
**Snapshot:** `renders/phase_4c_2/`

**Exit criteria:**
1. Zero label stubs cross any symbol body bbox.
2. Zero ref/value text inside any other symbol's bbox.
3. ICs with ≥6 pins on a non-square body are rotated to align long
   axis with pin density.
4. MLX90640 closes as "the engine can re-emit faithfully."

**Expected duration:** 3–4 days.

### 4c-3a — solar_charger multi-sheet via globals (medium-large)

**Testbed:** solar_charger.
**Rules earned:** R9 (global labels), R11 (DNP visibility), R17
(root-sheet `(sheet …)` block layout), R19 strict enforcement (no
false hierarchical), packing-threshold partitioner.
**Eyeball bar:** Re-emit produces 4 sub-sheets matching the author's
partition. Globals on each sheet name the same nets the author's
globals do. Root sheet has `(sheet …)` blocks laid out per the 2D
grammar (power top-left, MCU center, peripherals, connectors).
Boundary boxes within each sheet make the within-sheet sub-blocks
visible.
**Regression watchdog:** MLX90640 (single-sheet) re-renders identical;
4 canaries unchanged.
**Snapshot:** `renders/phase_4c_3a/`
- `author_render/<sheet>.png` for each of solar_charger's 4 sheets
- `naive_emit/...` (4c-1+2 rules only, no R9/R17)
- `after_R9_R17/...`

**Exit criteria:**
1. Sheet count matches author's (4).
2. Per-sheet net membership matches (set comparison; ≥95% match).
3. Globals emit on every participating sheet — `kicad-cli sch erc`
   on the root project is clean across all sheets.
4. Boundary boxes are visible per subsystem within each sheet.
5. Earlier testbed regressions stay clean.

**Expected duration:** 4–6 days. Format-version-bump risk; `(sheet …)`
block layout has aesthetic decisions.

### 4c-3b — hierarchical multi-sheet (small)

**Testbed:** `kicad_demos/cm5_minima/` — 8-sheet SBC carrier with 67
`hierarchical_label` entries spanning all four shapes (input, output,
bidirectional, tri_state). Pinned 4c-3b at start of slice after
auditing the originally-pinned `complex_hierarchy/` and discovering it
contains zero `hierarchical_label` entries — that demo exercises R13
(multi-instance via `(sheet_instances …)` referencing the same
`.kicad_sch` file under different Sheetnames), not R8. complex_hierarchy
moves to **4c-4.5** (multi-instance + multi-unit) where it belongs.
**Rules earned:** R8 (hierarchical_label with directional shape
encoded by driver/consumer detection).
**Eyeball bar:** Re-emit of `cm5_minima/` matches the original in port
count, port direction, and root-sheet `(sheet …)` block contents. A
driver pin on a sub-sheet renders with `output` arrow; the consumer
pin on the parent renders with `input` arrow. Bidirectional and
tri_state shapes round-trip from the source.
**Regression watchdog:** solar_charger (which uses globals, not
hierarchical) re-renders identical — no false hierarchical_label
promotions.
**Reference reading:** `kicad_demos/cm5_minima/CM5.kicad_sch` is the
canonical R8 source for this slice — 24 input + 12 output + 3
bidirectional shapes on the root sheet alone.
**Snapshot:** `renders/phase_4c_3b/`

**Exit criteria:**
1. For 5 hand-authored cross-sheet nets with explicit
   `direction: "out" | "in" | "bidir"` in the spec, the emitted
   shape matches.
2. ERC clean; root-sheet `(sheet …)` pins reverse direction
   correctly relative to child labels.
3. R8 doesn't fire on solar_charger globals.
4. K16 (extractor round-trip of `net_style="hierarchical"` + direction)
   closes — extracted cm5_minima spec re-emits with the same shape
   distribution.

**Expected duration:** 2–3 days.

### 4c-3c — A64-OLinuXino baseline (large)

**Testbed:** A64-OLinuXino.
**Rules earned:** none new. This phase is **format upgrade + extract
+ naive re-emit at SBC scale**.
**Eyeball bar:** Lowered. The bar is "structurally legible" — root
sheet shows 3 sub-sheets matching the author's partition (storage+audio
/ power+display / connectivity); each sub-sheet is recognizable as
the author's intent even if coordinates drift; ERC clean.
**Regression watchdog:** all prior testbeds.
**Snapshot:** `renders/phase_4c_3c/`
- `source_upgraded/` — `kicad-cli sch upgrade` output of all 4 sheets
- `author_render/...`
- `extracted_spec.json`
- `naive_emit/...`

**Exit criteria:**
1. Format upgrade succeeds; all 4 sheets read into our spec without
   data loss.
2. Naive re-emit ERCs clean.
3. Sheet partition matches author's (3 sub-sheets + root).
4. Subsystem boundary boxes visible on each sub-sheet.
5. **Surface report**: a list of all rule failures or
   spec-shape gaps observed. Used as the input to phase 4c-3.5 and
   any follow-up rule taxonomy revisions.

**Expected duration:** 5–8 days. Most of the time is in the surface
report — A64-OLinuXino will break things, and writing down what broke
is the deliverable.

### 4c-3.5 — Bus emission (medium)

**Testbed:** primary: `kicad_demos/video/` (`bus_pci.kicad_sch` is the
canonical bus + bus_entry reference). Secondary: A64-OLinuXino LCD
parallel bus once 4c-3c has loaded it.
**Rules earned:** R6 (bus + bus_entry), R20 (per-pin UUIDs).
**Eyeball bar:** Re-emit of `bus_pci.kicad_sch` reproduces the
original's bus topology in primitive count and rough placement. A64's
LCD parallel data lines render as one `(bus …)` trunk + entries
instead of 24 per-bit `(label …)` stubs.
**Regression watchdog:** all prior. R6 must not fire on small canaries
(MLX90640 has no buses); R20 must not break round-trip.
**Snapshot:** `renders/phase_4c_3.5/`

**Exit criteria:**
1. Bus emission detects ≥3 same-prefix nets and consolidates.
2. Skipped for groups <3 or >12 (clutter threshold).
3. ERC clean — KiCad understands bus_entry → label → wire.
4. A64-OLinuXino LCD bus visible as one trunk in render.

**Expected duration:** 3–4 days.

### 4c-4 — Inference fallback (medium)

**Testbed:** all 3 with annotations stripped.
**Rules earned:** Louvain modularity for subsystem inference; rules-
based role inference. Inferred output is shown to the agent before
commit (low-confidence flag when modularity score is below threshold).
**Eyeball bar:** Each board emits something legibly multi-sheet from
an un-annotated spec. Acceptance is qualitative: "obviously better
than a flat blob," not "as good as a hand-annotated spec."
**Regression watchdog:** annotated specs still work — inference is the
fallback when role/subsystem are absent, not a replacement for them.
**Snapshot:** `renders/phase_4c_4/<testbed>_inferred/...`

**Exit criteria:**
1. solar_charger inferred-partition matches author's ≥2 of 4 sheets.
2. Inferred role coverage ≥80% across all 3 testbeds.
3. Low-confidence cases flag themselves to the agent.
4. Annotated emit on all 3 boards stays identical.

**Expected duration:** 4–6 days.

### 4c-4.5 — Multi-instance + multi-unit (medium, lower priority)

**Testbeds:** primary: `kicad_demos/multichannel/` —
`multichannel_mixer.kicad_sch` references `channel_strip.kicad_sch` N
times via `(sheet_instances …)`. Secondary: `kicad_demos/complex_hierarchy/`
— same pattern with two `(sheet …)` blocks pointing to one
`ampli_ht.kicad_sch` under different Sheetnames; reassigned here from
4c-3b after surfacing that the demo doesn't actually use
hierarchical_label. Plus a synthetic 2-instance canary covering edge
cases the demos don't.
**Rules earned:** R13 (sheet_instances), R14 (`(unit N)` + correct
symbol_instances paths).
**Eyeball bar:** Re-emit of `multichannel_mixer` produces one
`channel_strip.kicad_sch` + N `(sheet_instances …)` entries with
matching `(symbol_instances …)` per-channel reference paths. A
multi-unit op-amp on `channel_strip` correctly resolves to one IC
across all N instances in the netlist.
**Regression watchdog:** all prior testbeds.
**Reference reading:** `kicad_demos/multichannel/` and
`kicad_demos/complex_hierarchy/` source files — read before implementing.

**Expected duration:** 4–5 days. Lower priority — only triggers on
specific design shapes.

### 4c-corpus — Stability validation across the gallery (large, ongoing)

**Testbed:** 10–15 boards from kicad.org/made-with-kicad. Sample for
domain diversity (audio, RF, robotics, power, instruments, USB-C
gadgets, IoT). Each board added to `references/RULE_DESIGN_INSPIRATION.md`
with the pattern it tested.
**Rules earned:** none new — but rule taxonomy gets locked, edge cases
documented, escape hatches added.
**Eyeball bar:** No board produces an unreadable render. One failure
is stop-the-line.
**Regression watchdog:** all of 4c-1a..4c-4.5.
**Snapshot:** `renders/phase_4c_corpus/<board_slug>/...`

**Exit criteria:**
1. Each board re-emits and ERCs clean.
2. Each board's render is "structurally legible" by eyeball.
3. Surface report: which rules broke, which were never triggered,
   which need spec-level escape hatches.
4. Update `phase_4c_intent_scope.md` with the locked taxonomy.

**Expected duration:** 1–2 weeks. Depends heavily on what surfaces.

---

## Forcing functions

### Render diff is the unit of progress

No "I'll regenerate the snapshot later." Every phase commits at minimum
a `before/` and `after/` snapshot per rule under
`renders/phase_4c_<n>/`. The diff is the artifact reviewers see.

### Regression rendering is mandatory

Every phase re-renders the prior testbed. 4c-3a re-renders MLX90640;
4c-3c re-renders solar_charger; 4c-corpus re-renders all three. A new
rule that breaks an old testbed is wrong, not the testbed.

### Rule taxonomy review at each phase boundary

At the close of each phase, audit the rule list:
- Did any rule split (R8 might become R8a/R8b/R8c)?
- Did a rule turn out to be impossible / always wrong?
- Did the spec need a new escape hatch?

If yes to any, **update `phase_4c_intent_scope.md`** before starting
the next phase. The doc is provisional through 4c-corpus; lock the
final taxonomy at corpus close, not earlier.

### Surface reports are deliverables

4c-3c and 4c-corpus explicitly produce surface reports listing what
broke and what needs adjustment. These reports are checked into the
repo (`design/phase_4c_<n>_surface.md`) so the next session can pick
up from a known state.

## Pivot triggers

Things that should change the plan, not just the timeline:

- **4c-1a fails on MLX90640.** Spec ↔ emit ↔ render loop is
  architecturally broken. Stop, fix the loop, before piling rules on
  top.
- **4c-3a globals-vs-hierarchical question is harder than expected.**
  R0 might need new flags (per-sheet override, auto-promote thresholds).
  Pause, rev the doc, then continue.
- **A64-OLinuXino scale breaks the placer.** Slot in a placer-only
  phase before continuing — don't fix placement and partitioning in
  the same slice.
- **Inference (4c-4) lands worse than expected.** Lower the bar to
  "ERC-validates"; downgrade 4c-4 to research-grade. Don't sink phases
  trying to make inference comparable to hand-annotation.
- **Corpus surfaces a class of design we can't handle (RF
  microstrip, mixed analog-digital ground splits, etc.).** Add a
  4c-5 (or higher) for that class; do not retrofit into existing
  phases.

## Recommended next concrete action

Start 4c-1a:

1. `cd renders/phase_4c_1a/source_upgraded/` and run
   `kicad-cli sch upgrade` on `references/MLX90640-Thermal-Camera/PCB/Thermal_Camera.kicad_sch`.
2. `render_schematic` the upgraded original →
   `renders/phase_4c_1a/author_render/Thermal_Camera.png`.
3. Run `extract_spec` → produce `extracted.json`.
4. Add `R0` (`net_style`), `subsystem`, `metadata`, custom-property
   fields to the spec models per `phase_4c_intent_scope.md`.
5. Naive re-emit (no rules yet) → `renders/phase_4c_1a/naive_emit/`.
6. Eyeball diff: how far off is naive? That's the canvas R1/R2/R7/R10
   paint over.
7. Land R1 + R2 → snapshot `after_R1_R2/`.
8. Land R7 → snapshot + run `kicad-cli sch export bom` → confirm
   `Subsystem` column.
9. Land R10 → snapshot.
10. Eyeball comparison vs author render. Iterate until exit criteria
    met.

Hand-annotate the spec inline (not via a separate tool) for 4c-1a;
inference comes in 4c-4, not earlier.

## Out of scope for the phasing doc

- Specific rule implementation choices (those live in the scope doc).
- Coordinate-system math (lives in the emitter source).
- BOM / PCB-side downstream consumers (Phase 5/6 / 7).
- 3D models (Phase 10c).
