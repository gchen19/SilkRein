# Phase 4f — Global bus router scope

Status: SCOPE (drafted 2026-05-16). Supersedes the thin-slice bus
recognizer landed in commit `0333ae7`. The thin slice produces the
right *intent* (4 SIGs as a parallel bus instead of 2 wires + 2
label-fallbacks) but the *visual* output is broken: all members share
the same vertical column at the bus endpoints, which causes wire-on-
wire crossings that `shift_parallel_overlaps` then bandages with ugly
Z-jogs. See `renders/phase_4_toy_fixtures/trace_vs_body/20260516-150757_suite/mcu_bus_crossing.png`
for the as-shipped output.

## Decisions taken

| # | decision | rationale |
|---|---|---|
| 1 | **Single-side parallel + staggered-columns topology** for the global router. | Cleanest visual on small-to-medium buses; matches how a human engineer hand-draws a 4-signal bus around an obstacle. Each bus member emits as a **5-segment polyline** (pin → short stub → vertical leg → horizontal across → vertical leg → short stub → other pin). No more shared columns, no more wire-on-wire crossings. |
| 2 | **Forward-compat seam for KiCad `(bus)` glyph** model. | Explicit `bus_id` field on `NetSpec` is the key — once present, a future slice can detect "all members of a bus_id share a name-stem like `SIG[0..N]`" and emit `(bus)` + `(bus_entry)` glyphs instead of plain parallel wires. No spec-shape change later. |
| 3 | **Hybrid recognizer**: structural rule (current ≥3 nets / 2 parts / same axis, broadened to vertical) PLUS opt-in `bus_id: str` field on `NetSpec`. | Structural catches the common case (mcu_bus_crossing). `bus_id` lets authors group nets the structural rule misses (e.g., bus with mixed endpoint parts) without inviting fuzzy-match false positives. |
| 4 | **Pre-pass integration**: bus router runs BEFORE the trace solver. Bus-member wires are emitted directly. Bus segments are registered as hard obstacles (with a `BUS_RESERVED` tag) so non-bus nets route around them. Trace solver skips bus-member nets entirely. | Cleanest separation. Bus output is final, not re-touched by `shift_parallel_overlaps`. Non-bus nets see bus space as committed. |
| 5 | **Default-off** behind `use_bus_recognition` flag, same as thin slice. | Preserves byte canaries. Tests + the toy-fixture helper opt in. |

## Deferred (explicit)

| # | item | reason |
|---|---|---|
| D1 | **Two-side split topology** (top-half above + bottom-half below an obstacle for large buses). | Useful for 6+ signal buses but adds bidirectional allocator + per-half column logic. Land single-side first; revisit after solar_charger has been re-rendered with single-side and we can see what bus sizes appear. |
| D2 | **KiCad `(bus)` + `(bus_entry)` glyph emission.** | Requires bus-name convention (`SIG[0..3]`), new emit paths, bus-entry positional layout. The `bus_id` seam (Decision #3) is the only forward-compat work needed now. |
| D3 | **Fuzzy recognizer** (`MCU → multiple peripheral parts` treated as one bus). | Too many false-positive risks without explicit author intent. Use `bus_id` for those today; revisit after corpus data. |
| D4 | **Bus-vs-bus conflict resolution** (two buses both want the above-MCU space). | Doesn't occur in current corpus. Add when a fixture demands it. |
| D5 | **Cross-sheet buses.** | Cross-sheet nets are excluded from the trace solver already; same exclusion applies here. |

## Module layout

```text
kicad_mcp/authoring/trace_solver/
├── bus_recognition.py    # KEEP (thin slice). Recognizer + BusGroup + PreferredRoute.
│                         #   - Extend find_bus_groups to:
│                         #     · support vertical-axis buses
│                         #     · honor NetSpec.bus_id tag
│                         #   - Drop assign_bus_routes (replaced by bus_router.plan_routes)
├── bus_router.py         # NEW. Plans + emits bus member wires.
│                         #   - plan_routes(bus, body_bboxes, sheet_bounds) → list[WireSegment]
│                         #   - chooses side (above/below for horizontal bus)
│                         #   - assigns rows (top pin → furthest row for ABOVE detour;
│                         #     symmetric for BELOW)
│                         #   - staggers columns (inward toward bus center)
│                         #   - emits 5-segment polyline per member
└── trace_lines_emitter.py # MODIFY. Remove preferred_routes kwarg from emit_wire_segments
                          #   (no longer needed — bus segments come in as hard obstacles).
                          #   New kwarg: skip_nets: set[str] for the trace solver to
                          #   skip already-emitted bus members.
```

In `sch_writer.py`:

```python
if use_bus_recognition:
    bus_groups = find_bus_groups(nets_for_solver, pin_anchors_xy, bus_id_tags)
    bus_wire_segments: list[WireSegment] = []
    bus_member_nets: set[str] = set()
    for bus in bus_groups:
        segs = plan_routes(bus, body_bbox_list, sheet_bounds)
        bus_wire_segments.extend(segs)
        bus_member_nets.update(bus.nets)
    # Add bus segments as hard obstacles so the trace solver routes around them.
    body_bbox_list_for_trace = body_bbox_list + [
        _segment_to_obstacle_bbox(s.a, s.b) for s in bus_wire_segments
    ]
else:
    bus_wire_segments = []
    bus_member_nets = set()
    body_bbox_list_for_trace = body_bbox_list

solver_segments = _emit_wire_segments(
    mst_solution, body_bbox_list_for_trace,
    ...,
    skip_nets=bus_member_nets,
)
# Merge: total emitted wire list is bus + trace-solver output.
all_wire_segments = bus_wire_segments + solver_segments
```

## Algorithm — single-side parallel + staggered columns

### Side selection

For horizontal bus members between part A (left) and part B (right), with
obstacles in the bus's x-path:

1. Compute union-y of in-path obstacles: `(y_obs_top, y_obs_bot)`.
2. `above_first = y_obs_top - CLEARANCE_MM`
3. `below_first = y_obs_bot + CLEARANCE_MM`
4. Score each side by `Σ |y_pin_i - y_row_i|` across all members, using the
   row allocator below. Pick the side with smaller score.

### Row allocator

For chosen side (above or below), with N members and `dy = ROW_SPACING_MM`:

- **Above side**: rows at `above_first - k * dy` for `k = 0..N-1`. Closest row
  is `above_first` (largest y).
- **Below side**: rows at `below_first + k * dy` for `k = 0..N-1`. Closest row
  is `below_first` (smallest y).

Assignment (above case):
- Pins sorted by y (top-most first): `[SIG_0, SIG_1, ..., SIG_{N-1}]`.
- Rows sorted by distance from body (closest first): `[R_0=above_first, R_1, ..., R_{N-1}]`.
- Top-pin SIG_0 → FURTHEST row (R_{N-1}). Bottom-pin → CLOSEST row (R_0).

**Why this order?** Equal vertical-leg lengths across members. With pin
spacing == row spacing (both = `PLACEMENT_GRID = 2.54 mm`), every member's
vertical leg has identical length, e.g. `26.67 mm` on the mcu_bus_crossing
fixture. Visually: the bus looks like a flat rainbow with uniform-height
arches.

### Column staggerer

Each member needs its own column at J1 and J2 to avoid wire-on-wire collisions.

For member with index `i` (0 = top pin):
- `col_i = J1.x + (i + 1) * COLUMN_SPACING_MM` (inward toward bus center)
- `col_other_i = J2.x - (i + 1) * COLUMN_SPACING_MM` (symmetric on J2 side)
- `COLUMN_SPACING_MM = PLACEMENT_GRID = 2.54 mm`

Polyline per member:

```text
(J1.x, y_pin_i)            ← pin
  → (col_i, y_pin_i)        ← short horizontal stub
  → (col_i, y_row_i)        ← vertical leg
  → (col_other_i, y_row_i)  ← horizontal across (the bus track)
  → (col_other_i, y_pin_i)  ← vertical leg
  → (J2.x, y_pin_i)         ← short horizontal stub
```

### Crossing-freeness invariant

Proven for the assignment above:

1. Two members' horizontals never overlap (different `y_row`).
2. Two members' vertical legs never overlap (different `col_i` and different `col_other_i`).
3. Member `j`'s vertical never crosses member `i`'s horizontal (where `i < j`):
   - `i < j` ⟹ `col_i < col_j` (staggering) ⟹ `col_j` is in member `i`'s horizontal x-range, BUT
   - `y_row_i > y_row_j` (top pin gets furthest row in above-case) ⟹ `y_row_i` not in member `j`'s vertical y-range `[y_row_j, y_pin_j]`.
4. Stubs never collide (different y, different x ranges that don't overlap with sibling verticals).

## Recognizer extensions

`find_bus_groups` (in bus_recognition.py) adds:

- **Vertical-axis support**: same logic but with x/y swapped. Bus members
  have same x on both sides (vertical pins arrangement).
- **`bus_id` honoring**: a new optional `bus_id: Optional[str] = None` field on
  `NetSpec`. When set, find_bus_groups groups by `(bus_id, endpoint_part_pair, axis)`
  first; structural matching becomes a fallback. Members of an explicit bus_id
  bypass the `min_nets` threshold (you can opt-in to a 2-net "bus").
- **Forward-compat seam**: `BusGroup` gains `bus_id_tag: Optional[str]` (None
  for structurally-recognized buses). Future `(bus)` glyph emitter dispatches
  on this field.

## Fixture corpus

Adds to `tests/datasets/trace_vs_body/`:

| name | purpose |
|---|---|
| `mcu_bus_crossing.spec.json` (existing) | 4-net bus around SOIC-16. Already in suite. |
| `mcu_bus_8_signals.spec.json` | 8-net bus around the same MCU. Tests row stacking when N>4. |
| `vertical_bus.spec.json` | 4 nets connecting top connector to bottom connector vertically; tests vertical-axis recognizer. |
| `bus_with_bus_id_tag.spec.json` | 3 nets between mixed endpoint parts; only recognized via explicit `bus_id` field. |
| `two_buses_competing.spec.json` | Two buses both wanting the above-obstacle side. Expected: each gets its own side OR they share (deferred to D4 if needed). |

New audit assertions in `test_audit_trace_vs_body.py` (or a sibling file):
- `wire_segment × wire_segment` == 0 for bus-only fixtures (sibling-aware predicate, excludes endpoint-junctions).
- For mcu_bus_crossing: every bus member is emitted as a 5-segment polyline (no degenerate 3-segment due to staggering failure).
- Vertical-leg lengths across members are within `±1 grid step` (uniformity check).

## Implementation order

1. **bus_router.py with `plan_routes`** (~250 LOC, ~half day):
   - Side selection
   - Row allocator
   - Column staggerer
   - 5-segment polyline emission
   - Returns `list[WireSegment]`
2. **bus_recognition.py extensions** (~100 LOC, ~2 hours):
   - vertical-axis support
   - `bus_id` tag honoring
   - Drop `assign_bus_routes`
3. **NetSpec.bus_id field** (~50 LOC including spec round-trip, ~1 hour):
   - Add to dataclass + parse_spec
   - Round-trip via .kicad_sch property
4. **sch_writer.py integration** (~100 LOC, ~2 hours):
   - Move bus emission to pre-pass
   - Register bus segments as hard obstacles
   - Pass `skip_nets` to trace solver
5. **trace_lines_emitter.py changes** (~50 LOC, ~1 hour):
   - Add `skip_nets` kwarg
   - Remove `preferred_routes` (no longer needed)
   - Strip the preset-scoring branch (cleanup)
6. **New fixtures + tests** (~150 LOC, ~3 hours):
   - 4 new spec files
   - 4 new audit tests
   - Adjust `mcu_bus_crossing` assertions to expect 5-segment polylines

Total: ~700 LOC, ~1.5–2 days of focused work. Lower than the original "5-day"
estimate because the thin slice already proved out the recognizer + flag-
plumbing path; this slice replaces the route assignment + tightens
integration.

## Forward-extension seams (for the `(bus)` glyph slice, D2)

- `BusGroup.bus_id_tag`: when set AND member names match a `<stem>[<index>]` pattern, a future slice can dispatch to `emit_bus_glyph(bus)` instead of `plan_routes(bus)`.
- `bus_router.plan_routes` returns `list[WireSegment]`; the bus-glyph emitter would return a richer record (`{bus_block, bus_entries_per_net, label_per_net}`) at the same point in `sch_writer.py`.
- Both code paths register the same kind of obstacle (segment bboxes for plain wires; bus-trunk bbox for glyph), so trace-solver-coordination logic doesn't change.

## Out of scope

- **Solar_charger re-render comparison.** The `use_bus_recognition` flag is
  default-off so solar_charger is byte-identical. Optional follow-up: enable
  the flag on the solar_charger benchmark and compare PNGs.
- **PCB-side bus routing.** This is schematic-only.
- **Differential pair pairing.** Differential pairs share a bus_id naturally
  but need a separate `is_diff_pair` flag for KiCad emission. Out of scope.
- **Re-routing non-bus nets** after bus reservation produces a clearer
  detour map. Trace solver already supports the body-as-obstacle path;
  adding bus segments to that list is sufficient.

## Open questions for the implementer

1. **`COLUMN_SPACING_MM = PLACEMENT_GRID (2.54)` vs `WIRE_GRID (1.27)`?**
   2.54 keeps everything on the part-placement grid (cleaner with KiCad
   snap). 1.27 gives twice the column density (lets larger buses still
   fit). **Recommendation:** 2.54 to start; switch to 1.27 only if
   `mcu_bus_8_signals` fixture needs more density than the bus-pin span permits.
2. **What if `(i+1)*COLUMN_SPACING_MM > J2.x - J1.x / 2` for large N?**
   The stagger consumes the horizontal corridor. **Recommendation:**
   detect this case, fall back to the thin-slice's shared-column logic + accept
   that `shift_parallel_overlaps` will bandage it. Warn once. Then revisit with
   D1 (two-side split) which buys you 2× capacity.
3. **Should `bus_id` round-trip through .kicad_sch as a per-label property?**
   The annotate-shipped path (`R21`) round-trips `purpose` via a property; same
   pattern would work for bus_id. **Recommendation:** yes, key it as `MCP_BusId`
   on each label/wire-bonded annotation so the extractor preserves author intent.
