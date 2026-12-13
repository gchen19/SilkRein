# Phase 4b render-quality plan — iterative path to legible solar_charger

## Why this doc exists

The weak-power-rail attraction landed in `sch_writer._place_parts` (commit
TBD, after 83fabea) got isolated decoupling caps to cluster near their
consumer ICs — a real but modest improvement. Re-rendering
`charger_and_usb_pd` after that change still produces a rat's-nest: multi-pin
ICs with labels crashing into neighbor bodies, 3+-node nets firing a parallel
forest of label stubs, no subsystem partitioning, and 68 parts flattened onto
a single sheet that the human author had split across four. None of those are
going to be fixed by another placer-weight tune.

This is compounded from four independent failure modes. No single fix makes
the render readable. The work needs to be sequenced carefully — fine-touch
decisions about symbol rotation heuristics, when to emit a bus trunk vs.
labels, how to detect subsystem boundaries, and how to thread hierarchical
labels across sheets. Ship sub-phases, eyeball each render, iterate.

## What the current render gets wrong

Take `/tmp/roundtrip_charger/charger.png` (zoom on the IC cluster) and note:

1. **Pin stubs ignore symbol side.** Every pin gets a 5 mm horizontal stub
   pointing away from the symbol tip. For a SOIC-8 that means pins 1–4 stub
   left and 5–8 stub right, with the emitter drawing them all radiating
   without side-awareness. Label text collides with neighbor symbols.
2. **Value/Reference text overlaps neighbor symbols.** Placer spacing
   (`MIN_SYMBOL_SPACING = 15.24 mm`) was tuned against 2-pin passive bodies;
   a SOIC/QFN body is 10×+ the area, so `"10k"` / `"U5"` anchors land inside
   the next symbol.
3. **3+-node nets fall back to per-pin labels.** An I²C SDA that touches 8
   endpoints (MCU + 3 sensors + 4 pull-ups / stubs) emits 8 separate
   horizontal label stubs instead of one trunk wire with branches. Visually
   indistinguishable from 8 unrelated signals.
4. **No subsystem clustering.** 68 parts of heterogeneous function
   (USB-PD / charger / regulators / MCU) flattened into one blob.
   Fruchterman-Reingold settles on a minimum-energy layout that ignores
   functional boundaries.
5. **It's a 4-sheet design in the source.** `solar_charger/` has
   `charger_and_usb_pd` / `mcu_touch_display` / `eink_touch_display` +
   `solar_charger` root. Our extractor flattens to one sheet (this is the
   existing `PHASES.md §4b-3 DEFERRED` issue). Asking the placer to solve
   what the human author solved by partitioning is a lost cause.

## Proposed phase sequence

Ordered roughly by dependency and time-to-first-visible-win. Sized in days
not weeks; flag anything that blows past that as research-grade and carve
further.

### Phase 4b-5 — Symbol-aware stub routing (small, high visual win)

**Problem addressed:** (1) and partially (2) above.

- Pin-side detection: parse each pin's `(at x y rot)` in the lib_symbol to
  classify as left/right/top/bottom relative to body bbox. Stub direction
  matches pin side.
- IC rotation heuristic: when a symbol has >6 pins and a non-square body,
  rotate 90° so the long axis aligns with pin-density axis. Honor any
  explicit `rotation_deg` in the spec.
- Reference/Value anchoring: for multi-pin ICs, move anchors *above* the
  body (between ref and first top-side pin) instead of using the
  `_property_offsets` right-edge fallback.

**Exit criteria:**
- Label stubs don't cross through foreign symbol bodies on solar_charger's
  `charger_and_usb_pd` sheet.
- Canary renders (voltage_divider / rc_filter / parallel_3 / two_stage_lpf)
  unchanged by visual comparison.
- Ref/Value text lies outside every symbol body bbox, not just its own.

### Phase 4b-6 — Bus-trunk emission for 3+-node nets (medium)

**Problem addressed:** (3) above.

- For each net with 3–10 endpoints that isn't a power rail: emit a single
  horizontal or vertical trunk wire (choose axis by endpoint variance), with
  short branches off the trunk to each endpoint pin.
- Obstacle-aware placement: the trunk must clear every symbol body in the
  sheet. Build a per-render obstacle grid; route trunk between rows of
  symbols.
- Nets >10 endpoints stay on the label strategy — a trunk that long would
  span the full sheet and hurt more than it helps. Revisit the threshold
  after 4b-7 gives us cluster-local sub-sheets.
- Power nets stay on power symbols (unchanged).

**Exit criteria:**
- Phase 8's two_stage_lpf STAGE1 net (3 endpoints) renders as one trunk +
  3 branches, not 3 parallel label stubs.
- solar_charger's I²C SDA/SCL lines render as two trunks with branches.
- No wire crosses through a symbol body on the 4 canaries.

### Phase 4b-7 — Cluster-aware placement (medium–large)

**Problem addressed:** (4) above.

- Cluster detection on the non-power net graph. Options, pick one:
  - Louvain modularity (needs `python-louvain` or `networkx.community`) —
    gives natural "functional groups."
  - Connected components after removing power rails + high-cardinality nets
    — simpler but blurs the USB/charger boundary if they share a signal.
  - Manual hint via spec `"cluster"` field on parts — escape hatch, always
    worth supporting.
- Two-pass placement: run force-directed within each cluster independently,
  then arrange cluster bounding boxes with a simple 2D bin-pack. Preserve
  GND-at-bottom convention per cluster.
- Per-cluster bbox gets a thin labeled rectangle (cosmetic) so a reviewer
  sees "USB-PD block / MCU block / regulator block" on the page.

**Exit criteria:**
- solar_charger's USB-PD decoupling caps visually group with the USB-PD
  ICs; charger caps group with BQ25622; MCU caps group with the MCU.
- Cluster count matches the sheet count in the source design (rough proxy
  for "we found the subsystems the author found").
- Canary renders unchanged (small circuits hit the 1-cluster path and skip
  the bbox arrangement).

### Phase 4b-3 — Hierarchical sheet synthesis (large, biggest structural win)

**Un-defer from `PHASES.md`.** This is the real fix for (5).

- Spec grows an optional `"sheets"` array of `{name, parts, nets}`; legacy
  flat specs still work (treated as a single-sheet project).
- Inter-sheet nets (net with endpoints on parts that live in different
  sheets) get promoted to hierarchical labels. Emit the hierarchical label
  on each participating sheet and a matching `(hierarchical_label ...)` pin
  on the root sheet's `(sheet ...)` block.
- Root sheet emits one `(sheet ...)` block per sub-sheet + hierarchical
  labels for the root-level interface.
- `build_project` writes N `.kicad_sch` + 1 `.kicad_pro`, all cross-linked
  via shared sheet UUIDs.

**Exit criteria:**
- A 3-sheet voltage_divider + rc_filter + two_stage_lpf synthetic project
  renders as three legible pages, cross-linked via hierarchical labels on
  the root sheet.
- ERC passes across all sheets with only the expected isolated_pin_label
  warnings on external interface pins.

### Phase 4b-8 — Extractor: hierarchical-label unification + multi-sheet read

**Closes the two `test_roundtrip_fidelity` xfails as a side-effect.**

- Walk every sheet in a `.kicad_pro`. Unify same-named hierarchical labels
  across sheets. Unify same-named global labels project-wide.
- Multi-unit symbol handling: aggregate pin lists across A/B/C unit
  instances when they share a reference.
- Bus entry parsing (may punt — solar_charger doesn't exercise bus
  entries; only add if a real workload surfaces them).

**Exit criteria:**
- `charger_and_usb_pd.kicad_sch` and `mcu_touch_display.kicad_sch` pass
  `test_roundtrip_fidelity` without xfail.
- Full solar_charger round-trip: extract 4 sheets → build 4 sheets → extract
  4 sheets → parts and nets match as sets.

## Ordering rationale and trade-offs

**Recommended order:** 4b-5 → 4b-6 → 4b-3 + 4b-8 (paired) → 4b-7.

- 4b-5 and 4b-6 are each days of work and give visibly better renders on
  the flat layout. They de-risk the harder phases by surfacing edge cases
  (rotation-aware placement, obstacle-aware routing) before the
  architectural work lands.
- 4b-3 and 4b-8 are paired: multi-sheet writer on one end, multi-sheet
  reader on the other. Doing them together avoids two rounds of format
  spec-wrangling. This is the biggest single structural fix.
- 4b-7 last: its value depends on whether multi-sheet partitioning already
  segments the design enough. If it does, 4b-7 becomes optional polish.

**Alternative:** start with 4b-3/4b-8 if the "multi-sheet round-trip"
milestone is more important than intermediate eyeball wins. Tradeoff is
longer time-to-first-visible-improvement.

**Rule-of-engagement reminder (`CLAUDE.md`):** every phase ships a
re-rendered canary set. voltage_divider / rc_filter / parallel_3 /
two_stage_lpf are the regression watchdogs; if their PNG gets worse the
phase doesn't close.

## Open questions

- Should cluster-aware placement (4b-7) share infrastructure with the
  Phase 12a annotation pipeline (power tree / net classification)? The
  functional-block boundaries it infers might be the same boundaries the
  enhanced-ERC layer wants. Worth a design pass before implementing.
- Bus-trunk routing (4b-6) needs a real obstacle grid. Reuse the one
  from Freerouting's DSN pipeline? Probably overkill — hand-roll a 2D
  grid sized to the sheet.
- Spec-level cluster hints vs. auto-detected clusters: support both, with
  hints overriding? Default probably "auto with optional override."
- Hierarchical sheet spec shape: nested JSON (one object per sheet) vs.
  flat parts list with a `"sheet"` field per part. Nested is more
  explicit; flat is closer to the current shape and easier to migrate.
  Settle this before 4b-3 work starts.
