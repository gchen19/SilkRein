# Phase 4d-trace-solver — Drawn-trace + smart-label routing layer

Drafted 2026-04-26 after reviewing the tscircuit open-source schematic
pipeline (`circuit-json`, `circuit-to-svg`, `schematic-trace-solver`,
`schematic-match-adapt`, `schematic-corpus`). Companion to the in-flight
`phase_4d_pmars_strategy.md`. This doc is **strategy only** — no code
shipped yet.

This phase replaces SilkRoute's "label every pin, no drawn wires"
convention with a proper trace-routing layer that:

- decides which pin pairs to draw as wires vs label
- emits drawn orthogonal trace segments
- shifts parallel overlapping traces orthogonally
- places labels only where they're needed (power nets, cross-sheet,
  long-run signals)

It is **independent of placement source** — runs on whatever the
upstream pipeline produced (4c K-series generative path today, PMARS
tomorrow). That property is the reason this phase ships first.

## Why this exists

The 4c-text-3 + 4c-keepout solar_charger render exposed a fundamental
limitation: the placer was solving the wrong problem. Even with role
inference engaged and zero residual body overlaps, `subsystem_1`
renders as a forest of horizontal label runs across the right edge of
the sheet (nets like `+3V0`, `+5V`, `+VSYS` repeated 8-12 times each
from each cap to its own copy of the rail label).

The root cause is conventions, not algorithms:

| Convention | KiCad-default (where SilkRoute lives) | tscircuit |
|---|---|---|
| Pin-to-pin connection on same sheet | both pins get the same `(label …)`; KiCad infers connection | `(wire …)` segments drawn between pins; label is the exception |
| Power net (GND, +3V3) | per-pin power symbol + label | drawn trace to the nearest power-symbol/label anchor |
| Net spanning >1 sheet | `(hierarchical_label …)` on each sheet | same |
| Many pins on one net | label-per-pin (visual repetition) | MST routes pin pairs; label only on the last hop |

The "label every pin" convention is technically valid and ERC-clean,
but it produces visually noisy schematics that no human author would
draw. Switching to drawn traces requires a routing solver — which is
what `schematic-trace-solver` does in tscircuit and what this phase
brings to SilkRoute.

## Current state inventory

### What's shipped

| Mechanism | Phase | What it does |
|---|---|---|
| Per-pin label-and-stub emission | 4b-3, 4c-1c | Every pin gets `(label …)` at `pin_x ± PIN_STUB_LENGTH` |
| Power symbol per power-net pin | 4b | `(symbol "power:GND" …)` etc. at pin tip |
| `(global_label …)` for cross-sheet nets | 4c-3a | Multi-sheet routing via global labels |
| `(hierarchical_label …)` with directional shape | 4c-3b R8 | input/output/bidirectional |
| Annotation collision walk | 4c-keepout-4 | Free-text doesn't overlap part bodies |

### What's missing

| Gap | Symptom | What the trace solver provides |
|---|---|---|
| Drawn trace segments | Long pin-to-pin nets render as label repetition | `(wire …)` segments emitted as `SchematicTrace.edges` |
| Shared-waypoint MST | 5 caps on one rail get 5 separate label tags | MST decides which pairs to route directly; the rail becomes one connected wire chain |
| Parallel-trace shift | Two parallel wires on the same Y can stack | `TraceOverlapShiftSolver` shifts one orthogonally |
| Label-direction selection | All labels point right (KiCad pin-side default) | `availableFacingDirections` — pick the side with clear space |
| Smart label placement | Labels appear at every pin even when the trace already routes there | `NetLabelPlacementSolver` only labels nets that aren't drawn (power, cross-sheet, long-run) |
| Label-stub vs body collision | K24 still open — stubs cross neighbor bodies | Drawn traces route around bodies via elbow variants (closes K24 as a side effect) |

K24 + K26 (deferred from 4c-keepout) are subsumed by this phase.

## The closed loop, in one diagram

```
       ┌──────────────────────┐
       │ placer assigns       │  ← unchanged
       │  at_mm + rotation    │
       └──────────┬───────────┘
                  │
                  ▼
       ┌──────────────────────┐
       │ keepout passes       │  ← unchanged
       └──────────┬───────────┘
                  │
                  ▼
       ┌──────────────────────┐
       │ trace solver         │  ◀── this phase
       │  • MST pair grouping │
       │  • drawn segments    │
       │  • parallel shift    │
       │  • smart label place │
       │  • cleanup           │
       └──────────┬───────────┘
                  │
                  ▼
       ┌──────────────────────┐
       │ render PNG +         │  ← unchanged
       │  ERC + visual review │
       └──────────────────────┘
```

The novel piece is the post-placement, pre-emit trace solver. It
takes `(positions, nets)` + `(parts_with_lib_ids)` and returns
`(wires_to_emit, labels_to_emit)`. The emit code in `build_sch`
becomes thinner — it no longer emits a label per pin; it emits the
solver's wires + the solver's labels.

## Phasing

Each sub-phase ships independently. The trace-solver pipeline is
naturally staged — each solver in tscircuit's `SchematicTracePipelineSolver`
is its own class (their `BaseSolver` pattern). We mirror that.

### 4d-trace-1 — MST connection-pair grouping (**shipped**)

**Scope:** decide for each net which pin pairs to draw as direct
edges. For a net with N pins, the naive choice is N-1 pairs forming
a tree; the MST minimizes total trace length while connecting all
pins.

**Implementation:**

- New module `kicad_mcp/authoring/trace_solver/mst_pair_solver.py`.
- Input: `{net_name: [pin_world_positions]}` from the placer output.
- For each net, build a complete graph weighted by Manhattan
  distance between pin positions (we're routing orthogonally, so
  Manhattan beats Euclidean).
- Compute MST via `networkx.minimum_spanning_tree` (already a hard
  dep from 4c-text-3). Output: list of `(pin_a, pin_b)` pairs per
  net.
- Special case for power nets (`GND`, `+V*`): instead of MST among
  pins, MST among `(pins ∪ power_symbol_anchors)`. Power symbols
  act as "free" Steiner points the tree can route through.
- Special case for cross-sheet nets: emit hierarchical_label at
  each member sheet instead of MST routing. (Keeps R8 directional
  hier_label intact.)

**Tests:**

- 3-pin canary: 3 pins on one net at corners of a triangle. Expected:
  2 edges forming a path (the MST).
- Power-net canary: 5 caps on `+3V3` + 1 power symbol. Expected:
  power symbol is a leaf or interior of the tree, depending on
  position.
- Cross-sheet canary: a 2-pin net spanning 2 sheets. Expected: no
  MST routing; hierarchical_label on each sheet.

**Exit criteria:**
- Pure function: `(positions, nets) → list[(net_name, edges)]`.
  Deterministic. No I/O.
- For solar_charger: total wire length emitted on subsystem_1 is
  < (label-and-stub baseline length × 0.6).

### 4d-trace-2 — drawn trace-line emission (**shipped**)

**Scope:** turn each MST edge into actual `(wire …)` blocks in the
emitted .kicad_sch. KiCad wires are orthogonal segments — each
edge becomes 1-3 segments forming an L-shape or Z-shape between
two pin tips.

**Implementation:**

- New module `kicad_mcp/authoring/trace_solver/trace_lines_emitter.py`.
- For each MST edge `(pin_a, pin_b)`:
  - Compute pin outward directions (from existing `_pin_outward_unit`
    helper).
  - Generate elbow variants (mirror tscircuit's `generateElbowVariants`):
    L-shape clockwise, L-shape counterclockwise, Z-shape via
    midpoint, S-shape. Pick the shortest that doesn't cross another
    part's body.
  - Emit `(wire (pts (xy …) (xy …)) …)` per segment.
- New constant: `TRACE_BEND_PENALTY_MM = 1.0` — added to the
  effective length per bend, biases the chooser toward fewer bends.

**Tests:**

- 2-pin straight horizontal: pins at (0,0) and (10,0), same Y.
  Expected: single horizontal wire segment.
- 2-pin L-shape: pins at (0,0) and (10,5). Expected: two segments
  forming an L.
- Body-avoidance: 2-pin connection with a third part's body in the
  natural straight path. Expected: route picks an elbow variant
  that avoids the body bbox.

**Exit criteria:**
- For every emitted wire segment, `_segment_crosses_bbox` returns
  false against every other part's body bbox (closes K24).
- Total bends per net ≤ 2 × (number of pins on the net) on
  solar_charger.

### 4d-trace-3 — parallel-trace overlap shift (**shipped**)

**Scope:** when two horizontal (or vertical) traces happen to land
on the same Y (or X), they visually merge. Shift one orthogonally
by a small constant.

**Implementation:**

- New helper in `trace_solver/overlap_shift.py`.
- Build a per-axis index of all emitted segments.
- For each pair on the same Y (within tolerance) that share an
  X-range overlap: shift the lower-priority segment by
  `PARALLEL_SHIFT_MM = 1.27` (one grid step).
- Priority: shorter segments shift; ties broken by net name
  alphabetic.
- Iterate up to 6 passes per Decision #5 of the keepout strategy
  ("iterate, don't optimize").

**Tests:**

- 2-segment overlap canary: same Y, overlapping X-range. Expected:
  one shifts, neither overlaps.
- 5-segment stack: 5 segments on the same Y. Expected: spread
  across 5 distinct Y coords after shift.

**Exit criteria:**
- For every pair of emitted segments, no parallel overlap (same
  axis, same coord ± `PARALLEL_SHIFT_TOLERANCE_MM`).

### 4d-trace-4 — smart net-label placement (**shipped**)

**Scope:** decide which nets get labels emitted at all, and where.
Replaces the current "every pin gets a label" emission.

**Rules (in order, first match wins):**

| Net type | Treatment |
|---|---|
| Power nets (`GND`, `+V*`, `VCC`, etc.) | Power symbol per pin (existing). Emit a label only if the trace solver couldn't route to a power symbol. |
| Cross-sheet nets | hierarchical_label on each member sheet (existing). No per-pin label. |
| Single-sheet nets, ≤ 3 pins, MST drew all edges | No label needed — the wire is the connectivity. |
| Single-sheet nets, > 3 pins OR MST couldn't draw all edges | Label at the wire endpoint farthest from the cluster centroid (one label per net, not per pin). |
| Net with explicit `purpose` / `criticality` annotation | Always label, even if covered by case 3, so the agent's intent is visible. |

**Implementation:**

- New module `trace_solver/label_placement.py`.
- Mirror tscircuit's `NetLabelPlacementSolver` + `availableFacingDirections`:
  for each label, try the 4 cardinal directions starting from the
  pin's outward direction; pick the first that lands in clear space.
- Walk along the connected trace if the pin tip is crowded
  (matches their "look for an available spot along the trace"
  behavior).

**Tests:**

- 3-pin signal net canary: pins routed via MST. Expected: zero
  labels emitted.
- 7-pin GND net canary: power symbols + drawn wire chain. Expected:
  power symbols emitted at each pin; zero `(label "GND")` blocks.
- Cross-sheet net canary: 2 pins on different sheets. Expected:
  hierarchical_label on each sheet; no label_dangling ERC errors.

**Exit criteria:**
- Solar_charger re-emit: total `(label …)` count drops by ≥ 80%
  vs current baseline.
- ERC stays clean (no new label_dangling or pin_not_driven errors).

### 4d-trace-5 — cleanup (**shipped**)

**Scope:** smooth out artifacts the per-pair solver introduces:
needless bends, asymmetric Z-shapes, duplicate segments after
parallel shift.

**Implementation:**

- Mirror tscircuit's `TraceCleanupSolver`:
  - `balanceZShapes`: a Z-shape with mid-segment off-center looks
    worse than one centered. Recenter when both ends are free.
  - `countTurns`: post-emit metric for QA. Log per-net.
- Merge co-linear adjacent segments (the elbow variant chooser
  can produce two segments where one is sufficient).
- Drop duplicate segments (same endpoints emitted twice from
  different MST edges that share a segment).

**Tests:**

- Z-shape balance: a 3-pin net forming an asymmetric Z. Expected:
  centered after cleanup.
- Co-linear merge: two segments with the same direction ending +
  starting at the same point. Expected: merged into one.

**Exit criteria:**
- Total segment count after cleanup ≤ MST emit count + 10%.
- No duplicate (same endpoints) segments.

## Testing strategy

Each sub-phase ships:

1. **Per-solver canary** — 5-12 part fixture tuned to exercise the
   specific solver. Solver-direct tests (don't go through
   `build_sch`) for fast iteration.
2. **Pipeline integration test** — runs the full trace pipeline
   on a canary, asserts emitted .kicad_sch is ERC-clean.
3. **Solar_charger re-render** at every sub-phase close. Track:
   - Total wire length (should drop monotonically)
   - Total label count (should drop)
   - Total bend count
   - ERC pass/fail
4. **Visual regression**: pin a "good" reference render at each
   sub-phase close. Future renders diffed against pinned reference;
   diffs reviewed manually.

## Locked decisions

| # | Decision |
|---|---|
| 1 | **MST is built per net using Manhattan distance.** Routing is orthogonal so Manhattan reflects actual wire length, not Euclidean. |
| 2 | **Power symbols are Steiner points for power-net MST.** Trees can route through them at zero extra cost; matches the visual convention that GND symbols are drop-points, not endpoints. |
| 3 | **Cross-sheet nets DO NOT use MST.** They emit hierarchical_label per sheet. R8's directional shape (input/output/bidirectional) is preserved. |
| 4 | **Drawn-vs-labeled is decided per-net, not per-pin.** A net is either "drawn out via MST + segments" or "labeled at endpoints" — not mixed. Exception: `purpose` / `criticality` annotations always label. |
| 5 | **Iterate, don't optimize.** Each post-pass (parallel shift, cleanup) is iterative refinement, capped at 6 passes per the keepout strategy's Decision #5. Beats hanging on global optimization. |
| 6 | **Solver pipeline is staged + each solver is pure.** Mirror tscircuit's `BaseSolver` pattern: each sub-phase's solver takes its input, returns its output, no shared mutable state. Simplifies testing + reproducibility. |
| 7 | **Routes can cross other routes (with X-marker), but not part bodies.** KiCad supports the `is_crossing` flag on segments for visualizing crossings. Body collision is hard-error, route-cross is cosmetic. |

## Open questions

- **What's the right MST tie-breaker?** When 2 edges have equal
  weight (common on grid-aligned pins), Kruskal's picks
  arbitrarily. Recommended: tie-break by lower-y-first, then
  lower-x-first, for stable output.
- **How long is "too long" before a drawn trace becomes a label?**
  Today's labels are unlimited length. Drawn traces past ~100 mm
  visually clutter the sheet. Pull into `layout_options` per-spec
  override; default `MAX_DRAWN_TRACE_LENGTH_MM = 80`.
- **Should the solver respect existing wires from the source
  schematic on round-trip?** When extracting an existing
  .kicad_sch, the wires are part of the spec via R7. Re-emit
  should preserve them byte-identical when nothing else changed.
  Recommended: round-trip path bypasses the solver; solver only
  runs on fresh emit.
- **Power-symbol-vs-body collision (K26)** — same family of
  problem as label-vs-body but for power symbols. The trace solver
  can fix it as a side effect by choosing a different MST edge
  that doesn't put the power symbol on a neighbor's body.
  Recommended: make sure 4d-trace-2's elbow chooser scores power
  symbol position too.

## Out of scope for this phase

- Schematic *placement* — that's 4d-pmars territory. The trace
  solver consumes whatever positions the placer produced.
- Bus styling (the multi-line `(bus …)` block in KiCad). MST gives
  us shared waypoints which is most of the bus value. Real bus
  emission is a follow-up if a real testbed needs it.
- 3D / mechanical considerations — this is schematic-side only.
- Auto-resizing the sheet. If trace routing can't fit, the answer
  is partition / split / use a bigger sheet, not magic.
- Schematic *style* (font, colors, line weight). Emission preserves
  KiCad defaults.

## Recommended ordering

4d-trace-1 (MST) → 4d-trace-2 (drawn segments) → 4d-trace-3
(parallel shift) → 4d-trace-4 (smart labels) → 4d-trace-5
(cleanup)

Rationale:

- **4d-trace-1** is the foundation — every later sub-phase consumes
  its output. Standalone testable.
- **4d-trace-2** turns MST edges into real wires. By itself it
  fixes the most visible problem (drawn vs label everywhere).
  Could ship 1+2 together as one PR.
- **4d-trace-3** is a small post-pass; runs after 2.
- **4d-trace-4** changes the label emission policy. Depends on
  2 (need to know which nets are drawn).
- **4d-trace-5** is the cleanup tail; ships last.

## Relationship to other phases

| Other phase | Relationship to 4d-trace-solver |
|---|---|
| 4c-1c (placer K-series) | Consumed by trace solver as positions input. No changes needed in placer. |
| 4c-keepout-1/2/4/6 | Body keepout pre-trace ensures positions are non-overlapping; trace solver routes between non-overlapping bodies. Composes cleanly. |
| 4c-keepout-3 (label-stub) | **SUBSUMED** — drawn traces route around bodies; the stub-vs-body problem disappears. K24 closes here. |
| 4c-keepout-5 (power-symbol) | **SUBSUMED** if 4d-trace-2's elbow chooser scores power-symbol position. K26 closes here. |
| 4c-text-1/2/3 (placement_hint, criticality, subsystem inference) | All pre-trace. Trace solver respects criticality for label-or-not decisions (Rule 4d-trace-4). |
| 4d-pmars (corpus + match-adapt) | Sibling, not coupled. PMARS provides positions; trace solver routes them. Either generative or PMARS-driven placement feeds the same trace solver. |
| Phase 6b (PCB autoroute) | Independent — that's PCB copper traces, not schematic wires. |

## Source-attribution for ports from `schematic-trace-solver`

The tscircuit project is **MIT-licensed at the project level**
per the FAQ on https://tscircuit.com/ ("tscircuit is under the
same permissive MIT license as Node.js, React, and thousands of
other popular projects"). At the per-repo level, declarations
vary — `schematic-trace-solver` has an explicit `LICENSE` file
(MIT), some sister repos declare ISC in `package.json` only.
We treat the project-level MIT statement as authoritative for
intent and act accordingly.

Recommended attribution pattern: a comment at the top of each ported
helper:

```python
# Ported from tscircuit/schematic-trace-solver (MIT — see THIRD_PARTY_NOTICES.md)
# Original: lib/solvers/MspConnectionPairSolver/...
```

Plus a `THIRD_PARTY_NOTICES.md` at repo root listing the upstream
project + license + commit-pinned URL.

## Recommended next concrete action

Open the kickoff prompt for **4d-trace-1** mirroring the
4c-keepout-1+2 kickoff style. The implementation slice is small
enough to fit in one session — MST per net, networkx-driven, 3
canaries (3-pin signal, power-net with Steiner points, cross-sheet
exclusion), pure function with deterministic output.

Before kickoff, confirm:
- `MAX_DRAWN_TRACE_LENGTH_MM` default (80 mm proposed)
- `TRACE_BEND_PENALTY_MM` default (1.0 mm proposed)
- Whether round-trip extraction preserves wires (recommended: yes,
  bypass solver on round-trip)
