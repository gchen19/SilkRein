# Sub-kickoff brief — Phase 4d-trace-1 + 4d-trace-2 (Round 1, sequential pair)

This brief is **handed to a subagent verbatim** by the
4d-trace-solver orchestrator. The subagent works in an isolated
git worktree (created via `Agent(isolation: "worktree")`).

You are implementing **two adjacent sub-phases of Phase
4d-trace-solver**, in sequence within the same worktree:

1. **4d-trace-1**: MST connection-pair grouping (decide which
   pin pairs to draw as wires for each net).
2. **4d-trace-2**: drawn trace-line emission (turn MST edges
   into `(wire …)` blocks in the emitted .kicad_sch).

Both pieces live in a new module
`kicad_mcp/kicad_mcp/authoring/trace_solver/`. They go in one
worktree because 4d-trace-2 consumes 4d-trace-1's output and
they share territory.

---

## Permission preflight

Your worktree is at `~/SilkRoute/.claude/worktrees/agent-<id>/`.
The project's `.claude/settings.local.json` allow-lists
`Edit(...)` and `Write(...)` for that path. If you hit any
Edit/Write denial in the worktree, **stop and report explicitly**.

## Context

You are working on the kicad_mcp project at
`~/SilkRoute` (your worktree is a copy on a
fresh branch).

The 4c-text-3 + 4c-keepout solar_charger round-trip rendered
its 57-part subsystem with zero body overlaps but with a forest
of horizontal label runs across the right edge — every pin on
each power rail (`+3V0`, `+5V`, `+VSYS`) gets its own copy of
the label. That's the "label every pin" KiCad convention; this
sub-phase replaces it with drawn wires for nets that connect
multiple pins on the same sheet.

The reference architecture is `tscircuit/schematic-trace-solver`
(MIT). You can port helpers from there with attribution.

## Read in order

1. `design/phase_4d_trace_solver_strategy.md` — full strategy.
   Especially:
   - **§ 4d-trace-1** — MST sketch
   - **§ 4d-trace-2** — drawn-segment sketch
   - **Locked decisions** — 7 invariants. Most relevant:
     - #1: MST built per net using Manhattan distance
     - #2: power symbols are Steiner points for power-net MST
     - #3: cross-sheet nets DO NOT use MST
     - #5: iterate, don't optimize (cap at 6 passes)
     - #6: solver pipeline is staged + each solver is pure
     - #7: routes can cross other routes, not part bodies
2. `design/phase_4c_known_issues.md` — K24 + K26 close as side
   effects.
3. `kicad_mcp/kicad_mcp/authoring/sch_writer.py` — the file
   you'll be threading into. Skim:
   - The `build_sch` function (starts line ~1871) — emission tail
     is where wires are emitted today.
   - The `_pin_world_position` helper (line ~265) — gives pin
     tip world coords.
   - The `_pin_outward_unit` helper (search; emits stub
     direction) — needed for elbow generation.
   - Existing `(wire …)` emission lines (search for
     `(wire (pts`).

## Reference: tscircuit/schematic-trace-solver

The MIT-licensed reference at
https://github.com/tscircuit/schematic-trace-solver. Most
relevant files (read via `gh api repos/tscircuit/schematic-trace-solver/contents/<path>`):

- `lib/solvers/MspConnectionPairSolver/` — MSP = Minimum Spanning
  Pairs. Their MST equivalent. `getMspConnectionPairsFromPins.ts`
  is the algorithm core; `getConnectivityMapFromInputProblem.ts`
  builds the input graph.
- `lib/solvers/SchematicTraceLinesSolver/SchematicTraceSingleLineSolver/` —
  per-pair wire drawing. `generateElbowVariants.ts` is the
  elbow chooser.
- `lib/solvers/SchematicTraceLinesSolver/SchematicTraceSingleLineSolver/getPinDirection.ts` —
  pin outward direction (compare to our `_pin_outward_unit`).

You may port their algorithms with attribution per the
strategy doc § Source-attribution. Add a comment block at the
top of each ported helper:

```python
# Ported from tscircuit/schematic-trace-solver (MIT — see THIRD_PARTY_NOTICES.md)
# Original: lib/solvers/<path>/<file>.ts
```

Create `THIRD_PARTY_NOTICES.md` at repo root listing the
upstream project + license + commit-pinned URL if not present.

## Deliverables

### New module structure

```
kicad_mcp/kicad_mcp/authoring/trace_solver/
├── __init__.py             # public API exports
├── mst_pair_solver.py      # 4d-trace-1
├── trace_lines_emitter.py  # 4d-trace-2
└── types.py                # shared dataclasses
```

### 4d-trace-1 — MST connection-pair grouping

**`types.py`** — shared dataclasses:

```python
@dataclass(frozen=True)
class PinAnchor:
    """A pin's world position + outward direction."""
    ref: str                # part ref ("U1", "C3", ...)
    pin_number: str         # pad number ("1", "A4", ...)
    pos: tuple[float, float]
    outward: tuple[float, float]  # unit vector pointing away from body

@dataclass(frozen=True)
class TraceEdge:
    """One MST edge — the connection to draw between two pins."""
    a: PinAnchor
    b: PinAnchor
    net_name: str

@dataclass(frozen=True)
class MstSolution:
    edges_per_net: dict[str, list[TraceEdge]]
    skipped_nets: list[str]   # cross-sheet nets, single-pin nets, etc.
```

**`mst_pair_solver.py`** — pure function:

```python
def solve_mst_pairs(
    parts: list[PartSpec],
    nets: list[NetSpec],
    pin_anchors: dict[tuple[str, str], PinAnchor],
    cross_sheet_nets: set[str] = frozenset(),
) -> MstSolution: ...
```

Algorithm:
1. For each net in `nets`:
   - If net is cross-sheet (in `cross_sheet_nets`) → add to
     `skipped_nets`. (R8 hierarchical_label handles it.)
   - If net has < 2 endpoints → add to `skipped_nets` (no edge to
     draw).
   - For power nets (matches `^\+` or `VCC|VDD|VSYS|VBUS|VBAT|GND`):
     - Build the candidate node set as `(pins ∪ power_symbol_anchors)`
       where power_symbol_anchors are the world positions of the
       per-pin power symbols. (See `_emit_power_symbol` for how
       these are computed today; expose the position computation
       as a helper.)
   - For non-power nets: candidate nodes = pins.
   - Compute MST via `networkx.minimum_spanning_tree` on a
     complete graph weighted by Manhattan distance.
   - Tie-break: lower-y-first, then lower-x-first (Decision #1
     stable-sort note in strategy doc Open questions).
   - Emit one `TraceEdge` per MST edge.
2. Return `MstSolution` with `edges_per_net` keyed by net name.

**Tests** (new file `kicad_mcp/tests/test_trace_solver_mst.py`):

- `test_3_pin_signal_net_mst` — 3 pins at corners of a triangle,
  one net. Expected: 2 edges (the MST).
- `test_5_pin_power_net_with_steiner` — 5 caps on `+3V3` + 1
  power symbol anchor. Expected: 5 edges; power symbol acts as
  a node; total length < without-Steiner version.
- `test_cross_sheet_net_skipped` — 2 pins on different sheets
  with the net in `cross_sheet_nets`. Expected: net in
  `skipped_nets`; no edges.
- `test_single_pin_net_skipped` — 1 pin, 1 net. Expected: net
  in `skipped_nets`.
- `test_deterministic_output` — same input, same output across
  runs. (Sort-tied edge selection must be stable.)

### 4d-trace-2 — drawn trace-line emission

**`trace_lines_emitter.py`** — turns MST edges into wire segments:

```python
@dataclass(frozen=True)
class WireSegment:
    a: tuple[float, float]
    b: tuple[float, float]
    net_name: str
    is_crossing: bool = False  # set by 4d-trace-3 later

def emit_wire_segments(
    mst: MstSolution,
    body_bboxes: list[tuple[float, float, float, float]],
    bend_penalty_mm: float = 1.0,
) -> list[WireSegment]: ...
```

Algorithm:
- For each `TraceEdge` in the MST:
  - Generate elbow variants (port from `generateElbowVariants.ts`):
    - Straight (only if pins on the same axis)
    - L-shape clockwise (one bend at `(a.x, b.y)` or `(b.x, a.y)`)
    - L-shape counterclockwise (the other choice)
    - Z-shape via midpoint-X
    - Z-shape via midpoint-Y
  - Score each variant: `total_length_mm + bend_penalty_mm * bend_count + body_collision_penalty`.
    - body_collision_penalty: ∞ if any segment crosses a non-self
      body bbox; 0 otherwise. Use existing
      `_segment_crosses_bbox` helper.
  - Pick the lowest-scoring variant. If all collide, emit best-
    effort + a `warnings.warn` ("trace from <a> to <b> couldn't
    avoid all bodies; emitting straight").
  - Emit 1-3 `WireSegment`s per edge.

**Wire into `build_sch`**:

- Add a parameter `use_trace_solver: bool = False` to `build_sch`.
- When True (and the source spec has no wires from extraction):
  - Run `solve_mst_pairs` on the spec's nets after placement.
  - Run `emit_wire_segments` on the MST.
  - Emit `(wire (pts (xy <a>) (xy <b>)) (stroke (width 0) (type default)) (uuid ...))` per segment.
  - Suppress per-pin `(label …)` emission for nets that got
    drawn (i.e., for nets in `mst.edges_per_net.keys()`). Keep
    labels for `mst.skipped_nets`.
- When False (default): existing emission path unchanged. **All
  current canaries must stay byte-identical** in this mode.

**Tests** (new file `kicad_mcp/tests/test_trace_solver_emit.py`):

- `test_2_pin_straight_horizontal` — pins at (0,0)+(10,0).
  Expected: single horizontal segment.
- `test_2_pin_l_shape` — pins at (0,0)+(10,5). Expected: 2
  segments (L).
- `test_body_avoidance` — 2-pin connection with a 3rd part's
  body in the natural straight path. Expected: route picks
  elbow that avoids the body bbox.
- `test_solver_off_byte_identical_voltage_divider` — emit
  voltage_divider with `use_trace_solver=False`. Output must
  be byte-identical to the existing canary fixture.
- `test_solver_on_voltage_divider_renders_clean` — same
  fixture with `use_trace_solver=True`. Output must be
  ERC-clean (run kicad-cli sch erc); per-pin labels suppressed
  for drawn nets.

### Public API

`__init__.py` exports:

```python
from .types import PinAnchor, TraceEdge, MstSolution, WireSegment
from .mst_pair_solver import solve_mst_pairs
from .trace_lines_emitter import emit_wire_segments

__all__ = [
    "PinAnchor", "TraceEdge", "MstSolution", "WireSegment",
    "solve_mst_pairs", "emit_wire_segments",
]
```

Add to `kicad_mcp/kicad_mcp/authoring/__init__.py`:

```python
from .trace_solver import (
    PinAnchor, TraceEdge, MstSolution, WireSegment,
    solve_mst_pairs, emit_wire_segments,
)
```

(plus `__all__` extension).

## Exit criteria

- All existing tests pass (`pytest tests/
  --ignore=tests/test_phase_10b_corpus.py
  --ignore=tests/test_phase_10b_scorer.py -q`). Currently 397
  pass; you should land at 397 + your new tests.
- Default-off byte-identical: `build_sch(...)` without
  `use_trace_solver=True` produces byte-identical output to
  current main on every existing canary. (The flag-default-off
  contract is non-negotiable; this is what lets us ship without
  breaking 4c-keepout testbeds.)
- Solver-on solar_charger:
  - ERC clean (0 errors, 0 warnings)
  - Total wire length emitted on subsystem_1 < 0.6 × the
    label-and-stub baseline
  - Total bends per net ≤ 2 × number of pins on the net
- THIRD_PARTY_NOTICES.md present at repo root if any code
  ported.

## Don't touch

- `_place_parts` — placer is upstream.
- `_emit_custom_properties` — symbol property layout, unrelated.
- The `extract_spec` round-trip path — preserve wire fidelity.
- Existing power-symbol emission helpers — only consume their
  position output as MST node candidates; don't change their
  emission.
- Cross-sheet `(global_label …)` / `(hierarchical_label …)`
  emission — Decision #3.
- Non-trace-solver tests — must stay green.

## What to return

1. **What landed** — modules created, key thresholds chosen.
2. **Test results** — pytest output (one line: `N passed, M
   skipped`).
3. **Canary diff summary** — for each existing canary
   (voltage_divider, rc_filter, parallel_3, two_stage_lpf,
   role_grammar_minimal): byte-identical with solver off?
4. **Solar_charger trace-solver-on metrics**:
   - Total wire length (mm) on subsystem_1
   - Total bend count
   - Label count before vs after
5. **Worktree path + branch name** — for the orchestrator's
   merge.
6. **Any Decision conflicts** — surface explicitly.

## Final sanity check before returning

- All 397+ existing tests pass.
- New tests in `test_trace_solver_mst.py` +
  `test_trace_solver_emit.py` pass.
- `git status` shows only intended changes (new module + 2 new
  test files + `__init__.py` edit + `build_sch` edit + optional
  `THIRD_PARTY_NOTICES.md`).
- `git diff main` is reviewable in under 600 lines.

---

## Companion files referenced

- `design/phase_4d_trace_solver_strategy.md` — strategy + decisions
- `design/phase_4c_known_issues.md` — K24, K26 (closed as side effects)
- `kicad_mcp/kicad_mcp/authoring/sch_writer.py` — `build_sch` integration
- `scripts/roundtrip_solar_charger_inference.py` — integration test
- `renders/phase_4c_keepout/integration_final/` — baseline render
- https://github.com/tscircuit/schematic-trace-solver — MIT reference
