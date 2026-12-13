# Phase 4c — `sch_writer.py` modular split

Drafted 2026-04-29. Audit pass over `kicad_mcp/authoring/sch_writer.py`
(4082 lines, ~50 top-level definitions) classifying every def by
purity / state-coupling and pinning the proposed module boundaries
*before* any code moves. Pairs with
`design/phase_4c_keepout_tighten_scope.md` — the keepout work depends
on this split landing first.

## Why split

- **4082 lines, one file, one namespace.** It's the file you `grep`,
  not the file you read.
- **Tests already reach into `_` privates.** `tests/test_keepout.py`
  imports `_keepout_half_extents`, `_place_parts`, `_SymbolCatalog`;
  `tests/test_placement_hint.py` imports `_parse_placement_hint`,
  `_pin_world_position`; `tests/test_keepout_annotation.py` imports
  `_collision_shift_annotation`. The seam is already there
  *implicitly* — every leading underscore on these is a lie.
- **Code is being copy-pasted to avoid coupling.** `_segment_crosses_bbox`
  is defined three times: once in `sch_writer.py`, once in
  `trace_solver/trace_lines_emitter.py:46`, once in
  `trace_solver/cleanup.py:71`. Both copies have a comment saying
  "kept local to avoid coupling." That's the canonical extract-to-shared
  signal.
- **Keepout tightening (next slice) needs unit-testable pieces.** Today
  the only way to test K23 push direction is to build a full sheet and
  inspect final positions. After the split, you can write
  `assert push_axis(bbox_a, bbox_b) == "x"` directly.

## Classification of every top-level def

Each def tagged with `purity` and the **proposed target module**.

### Constants (no work — move with their neighbors)

| Name | Line | Target module |
|---|---|---|
| `KICAD_SCH_FORMAT_VERSION`, `SHEET_UUID_NAMESPACE_TAG` | 55–56 | `constants.py` |
| `WIRE_GRID`, `PLACEMENT_GRID`, `MIN_SYMBOL_SPACING`, `PIN_STUB_LENGTH` | 59–62 | `constants.py` |
| `MIN_PART_CLEARANCE_MM` | 69 | `keepout.py` |
| `PROP_CLEARANCE`, `PROP_SEPARATION` | 201–207 | `text_layout.py` |
| `MAX_ANNOTATION_DETOUR_MM` | 353 | `text_layout.py` |
| `SOFT_CONSTRAINT_KINDS`, `HARD_CONSTRAINT_KINDS` | 684–685 | `placement_hint.py` |
| `SUBSYSTEM_BOX_MARGIN`, `SUBSYSTEM_TITLE_HEIGHT`, `SUBSYSTEM_PIN_ALLOWANCE` | 1832–1834 | `emit.py` |
| `LARGE_SUBSYSTEM_PARTS`, `MAX_PARTS_PER_SHARED_SHEET` | 3302–3303 | `partition.py` |
| `SHEET_INSTANCE_UUID_TAG`, `SHEET_FILE_UUID_TAG` | 3519–3520 | `hierarchy.py` |

### Pure math (zero hidden state — Stage 1)

| Def | Line | LOC | Target |
|---|---|---|---|
| `_power_symbol_for` | 88 | ~10 | `power_symbols.py` |
| `_deterministic_uuid` | 102 | ~3 | `uuids.py` |
| `_sheet_uuid_for` | 106 | ~3 | `uuids.py` |
| `_sheet_instance_uuid`, `_sheet_file_uuid` | 3523, 3528 | ~10 | `uuids.py` |
| `_rotate_2d`, `_snap` | 113, 120 | ~10 | `geometry.py` |
| `_bbox_overlap` | 356 | ~20 | `geometry.py` |
| `_annotation_text_bbox` | 377 | ~30 | `text_layout.py` |
| `_segment_crosses_bbox` | 493 | ~30 | `geometry.py` ← **dedupe target** (3 copies today) |
| `_l_wire_points` | 1746 | ~10 | `routing.py` |
| `_route_2node_wire` | 526 | ~60 | `routing.py` |
| `_collision_shift_annotation` | 408 | ~80 | `text_layout.py` |
| `_parse_placement_hint` | 726 | ~50 | `placement_hint.py` |
| `_role_zone_center`, `_role_zone_bounds` | 623, 637 | ~30 | `placement.py` (private to placer) |
| `_categorize_sheet` | 3672 | ~50 | `partition.py` |
| `_escape` | 2293 | ~15 | `emit.py` |
| `_keepout_half_extents` | 774 | ~50 | `keepout.py` |

### Catalog-stateful (depends on `_SymbolCatalog` — Stage 2)

| Def | Line | LOC | Target |
|---|---|---|---|
| `_SymbolCatalog` (class) | 127 | ~67 | `symbol_catalog.py` |
| `_property_offsets` | 210 | ~60 | `text_layout.py` |
| `_pin_world_position` | 274 | ~15 | `geometry.py` (catalog passed in) |
| `_pin_outward_unit` | 290 | ~20 | `geometry.py` |
| `_body_world_y_extent` | 309 | ~20 | `geometry.py` |
| `_body_world_bbox` | 329 | ~20 | `geometry.py` |

### Emit-only (Stage 3)

Every `_emit_*` plus a few bbox-computing helpers used only by emit:

| Def | Line | LOC | Target |
|---|---|---|---|
| `_emit_hierarchical_label` | 1761 | ~20 | `emit.py` |
| `_emit_global_label` | 1782 | ~30 | `emit.py` |
| `_emit_wire_segment` | 1811 | ~10 | `emit.py` |
| `_emit_label` | 1821 | ~10 | `emit.py` |
| `_effective_part_bbox` | 1837 | ~45 | `emit.py` (consumed by subsystem-box emit) |
| `_emit_subsystem_box` | 1881 | ~50 | `emit.py` |
| `_compute_subsystem_bboxes` | 1933 | ~40 | `emit.py` |
| `_emit_annotation` | 1974 | ~50 | `emit.py` |
| `_emit_dnp_callout` | 2023 | ~35 | `emit.py` |
| `_emit_title_block` | 2059 | ~30 | `emit.py` |
| `_emit_custom_properties` | 2087 | ~50 | `emit.py` |
| `_emit_part_symbol` | 2136 | ~70 | `emit.py` |
| `_emit_power_symbol` | 2203 | ~65 | `power_symbols.py` |
| `_emit_no_connect` | 2266 | ~15 | `emit.py` |
| `_emit_junction` | 2282 | ~10 | `emit.py` |
| `_emit_root_sheet_block` | 3593 | ~65 | `hierarchy.py` |

### Placement (Stage 4 — high-risk)

| Def | Line | LOC | Target |
|---|---|---|---|
| `PlacementConstraint` (dataclass) | 658 | ~25 | `placement_hint.py` |
| `_place_parts` | 826 | **~917** | `placement.py` |

### Partitioner (Stage 5)

| Def | Line | LOC | Target |
|---|---|---|---|
| `partition_subsystems_to_sheets` | 3306 | ~120 | `partition.py` |
| `infer_and_partition_subsystems_to_sheets` | 3428 | ~80 | `partition.py` |
| `_partition_by_sheet` | 3540 | ~10 | `hierarchy.py` |
| `_cross_sheet_nets` | 3548 | ~25 | `hierarchy.py` |
| `_subset_circuit_for_sheet` | 3574 | ~20 | `hierarchy.py` |

### Top-level orchestrators (stay in `sch_writer.py`)

| Def | Line | LOC | Target |
|---|---|---|---|
| `build_sch` | 2310 | **~984** | `sch_writer.py` (the public entry-point) |
| `_build_root_sch` | 3719 | ~185 | `hierarchy.py` |
| `build_multi_sheet_project` | 3903 | ~180 | `hierarchy.py` (or stays in `sch_writer.py` — see open question 1) |

## Proposed module layout

Under `kicad_mcp/authoring/sch/` (new package):

```
sch/
  __init__.py            re-exports public surface (build_sch, build_multi_sheet_project, etc.)
  constants.py           grid sizes, format version, namespace tags
  uuids.py               deterministic UUIDv5 helpers
  geometry.py            _rotate_2d, _snap, _bbox_overlap, _segment_crosses_bbox,
                         _pin_world_position, _pin_outward_unit, _body_world_*
  symbol_catalog.py      _SymbolCatalog (catalog protocol + KiCad-disk impl)
  text_layout.py         _annotation_text_bbox, _collision_shift_annotation,
                         _property_offsets
  power_symbols.py       _power_symbol_for, _emit_power_symbol (with detour search)
  keepout.py             MIN_PART_CLEARANCE_MM, _keepout_half_extents,
                         (extracted) audit walk, push-axis selection
  placement_hint.py      PlacementConstraint, _parse_placement_hint, kind sets
  routing.py             _l_wire_points, _route_2node_wire
  emit.py                every _emit_* string-producing helper + _escape
  placement.py           _place_parts (whole, plus _role_zone_*)
  partition.py           partition_subsystems_to_sheets,
                         infer_and_partition_subsystems_to_sheets, _categorize_sheet
  hierarchy.py           build_multi_sheet_project, _build_root_sch,
                         _partition_by_sheet, _cross_sheet_nets,
                         _subset_circuit_for_sheet, sheet UUID helpers
sch_writer.py            shrinks to ~150 lines: build_sch + module-level constants
                         that survive for backwards-compat re-exports
```

`sch/__init__.py` re-exports the same public names `__init__.py` does
today, so external callers don't break. A single-cycle import-rewrite
PR retires `from .sch_writer import …` in favor of `from .sch import
…` after the split lands.

## Caller-impact summary

External imports of `sch_writer` symbols (from the audit grep):

- `authoring/__init__.py` — imports public surface (`build_sch`,
  `build_multi_sheet_project`, the partition fns). Trivial rewrite.
- `tests/test_keepout.py`, `tests/test_keepout_annotation.py`,
  `tests/test_placement_hint.py`, `tests/test_phase_4c_text_2.py`,
  `tests/test_roundtrip_fidelity.py`, `tests/test_authoring.py`,
  `tests/test_trace_solver_emit.py`, `tests/test_trace_solver_labels.py`
  — eight test modules touching private symbols. Each becomes a
  one-line import path change once the corresponding source module
  lands.
- `trace_solver/trace_lines_emitter.py`, `trace_solver/cleanup.py` —
  both ship a private *copy* of `_segment_crosses_bbox` with a comment
  saying "kept local to avoid coupling." After Stage 1, both delete
  the copy and `from kicad_mcp.authoring.sch.geometry import
  segment_crosses_bbox`.
- `pcb_writer.py` — only references `_parse_placement_hint` in a
  docstring. No code change needed.
- `simulation.py` — its own `_emit_control_block`. Unrelated.

## Migration order + risk

| Stage | Modules | Risk | Watchdog |
|---|---|---|---|
| **1 — pure helpers** | `constants.py`, `uuids.py`, `geometry.py`, `text_layout.py`, `placement_hint.py`, `keepout.py` (math half), `routing.py`, `power_symbols.py` (helpers half) | low — no hidden state | full test suite byte-identical; trace_solver duplicate dedup verified |
| **2 — catalog** | `symbol_catalog.py` (move `_SymbolCatalog`) | low–medium — class that everyone uses but stable surface | full test suite byte-identical |
| **3 — emit** | `emit.py` (all `_emit_*` blocks except power) | medium — lots of strings; golden-snapshot tests are the safety net | byte-identical `.kicad_sch` outputs on every example |
| **4 — placement** | `placement.py` (move `_place_parts` whole, plus role-zone helpers) | **high** — 917-line function with closure captures, role-driven seeds, criticality, pinned positions, K11/K13/K23 passes | full integration suite byte-identical; render PNG diffs ≤ 1% |
| **5 — partition + hierarchy** | `partition.py`, `hierarchy.py`, finalize `sch_writer.py` shrink | medium — mostly mechanical | full suite byte-identical |

**Each stage = its own PR.** Don't bundle. Don't combine the test-add and the move into one commit — write the unit tests on the original location *first* (so they pin behavior), then move, then update import paths. That gives a clean diff if the move regresses.

## Test surface gained

Per module, the unit tests that become possible:

| Module | New unit tests possible |
|---|---|
| `geometry.py` | `_rotate_2d` quadrant cases; `_snap` boundary; `_bbox_overlap` margin semantics; `_segment_crosses_bbox` corner-clip cases (today only tested via full-sheet emit) |
| `text_layout.py` | `_annotation_text_bbox` per font size + multi-line; `_collision_shift_annotation` cardinal-step convergence on a synthetic obstacle grid; `_property_offsets` rotation table (0°/90°/180°/270°) |
| `keepout.py` | `_keepout_half_extents` per package family without spinning up `_place_parts`; push-axis selection on 2-pair fixtures; audit walk on synthetic positions |
| `power_symbols.py` | name → lib_id mapping table; `_emit_power_symbol` detour search on synthetic obstacle grids |
| `placement_hint.py` | grammar coverage table (every soft + hard cue) without building a circuit |
| `routing.py` | `_l_wire_points` cardinal/diagonal pair table; `_route_2node_wire` obstacle-avoidance |
| `partition.py` | partition outputs on synthetic part lists without any KiCad I/O |
| `emit.py` | golden snippet per `_emit_*` (today many are exercised only end-to-end) |

## Open questions

1. **`build_multi_sheet_project` location.** Stays in `sch_writer.py`
   (one orchestrator file) vs. moves to `hierarchy.py` (collocated
   with `_build_root_sch`). I'd lean **`hierarchy.py`** — it's
   structurally a sibling of `_build_root_sch`. `sch_writer.py` then
   becomes "single-sheet entry point only." Confirm before Stage 5.
2. **`sch/` subpackage vs flat under `authoring/`.** Subpackage is
   cleaner (matches `authoring/trace_solver/`); flat keeps imports
   shorter. Lean **subpackage**.
3. **Underscore prefix retention.** Today's `_foo` becomes `foo` in
   the new module (still importable, but no leading underscore — they
   *are* part of the module's public surface within the package). Keep
   `_foo` only for symbols that should remain module-private after the
   split (e.g. local helpers inside `_place_parts` that don't need to
   leak to other modules).
4. **Sequencing vs `keepout-tighten`.** Current proposal: do
   **Stage 1 + Stage 2** before `keepout-tighten-1`, then run the
   tighten sub-phases against the new `keepout.py` and `placement.py`
   surfaces, defer Stages 3–5 to after tighten ships. Net: ~1–2 days
   of refactor before the next visible-improvement work.

## Watchdog set

Same as the keepout-tighten doc — every stage re-renders these and
expects byte-identical (or pixel-diff < 1%):

- `kicad_mcp/examples/phase_4b_2/voltage_divider.png`
- `kicad_mcp/examples/phase_4b_2/rc_filter.png`
- `kicad_mcp/examples/phase_4b_2/parallel_3.png`
- `kicad_mcp/examples/phase_8/two_stage_lpf.png`
- `solar_charger` round-trip via the existing `test_roundtrip_fidelity.py`

Plus the full `pytest` suite passes byte-identically on every staged
PR (no `xfail` flips, no skip count changes).

## Out of scope

- API redesign of `_place_parts` (pulling out FR-loop / role-seed /
  K-pass as separate functions). Stage 4 keeps `_place_parts` whole;
  re-architecting it is a separate slice that depends on the
  keepout-tighten work having stable test coverage first.
- Renaming public symbols. Every name today stays; only locations
  change.
- Type-hint pass. Worth doing eventually but couples to the move
  awkwardly — defer.
- Doc-comment cleanup. The `# Phase 4c-keepout-1 (K22)` style markers
  embedded in the source survive the move verbatim — they're load-
  bearing for the `phase_4c_known_issues.md` cross-references.
