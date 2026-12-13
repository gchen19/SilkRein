# Phase 4 schematic emission pipeline — architecture overview

This is the reading-order map of how a `CircuitSpec` becomes a
`.kicad_sch` file. Use it as your starting point when you need to
modify any part of the pipeline or trace a rendered artifact back to
the code that produced it.

The pipeline is **opt-in** layered: the legacy default-off path stays
byte-identical to pre-Phase-4d output (byte-canary fixtures pin this).
Each layer is gated by a flag (`use_trace_solver`,
`use_trace_optimizer`, `direction_aware_labels`, `honor_spec_positions`,
…) so feature work doesn't perturb canaries.

## Entry points

```
spec (dict | CircuitSpec)
  │
  ▼
authoring/sch_writer.py
  build_sch(spec, out_path, **flags) ────► .kicad_sch on disk
```

Phase-b "two-sheet" renders go through
`authoring/project_writer.py::build_multi_sheet_project`, which calls
`build_sch` once per sub-sheet plus emits the root sheet linking them.

## Pipeline (inside `build_sch`)

```
                  ┌──────────────────────────────────┐
                  │  1. Parse + normalize spec       │ pcb_writer.parse_spec
                  └──────────────────────────────────┘
                                  │
                                  ▼
                  ┌──────────────────────────────────┐
                  │  2. Build SymbolCatalog          │ sch/symbol_catalog.py
                  │     (lib_symbols + inline)       │
                  └──────────────────────────────────┘
                                  │
                                  ▼
                  ┌──────────────────────────────────┐
                  │  3. Resolve placement            │ sch/placement/*
                  │     ‣ honor_spec_positions OR    │
                  │     ‣ rule-engine                │
                  │     ‣ keepout / two_phase / pmars│
                  └──────────────────────────────────┘
                                  │
                                  ▼
                  ┌──────────────────────────────────┐
                  │  4. Decide per-net STRATEGY      │ sch_writer.py:887
                  │     global / hier / power /      │
                  │     wire / drawn / label         │
                  └──────────────────────────────────┘
                                  │
              ┌───────────────────┼───────────────────┐
              ▼                                       ▼
  ┌───────────────────────────┐         ┌─────────────────────────────┐
  │  5a. Trace solver         │         │  5b. Optimizer              │
  │  (use_trace_solver=True)  │         │  (use_trace_optimizer=True) │
  │  ────────────────────────  │         │  ──────────────────────────  │
  │  trace_solver/             │         │  trace_solver/              │
  │    mst_pair_solver         │         │    cluster_optimizer        │
  │    label_placement         │         │  Hill-climb part positions  │
  │    overlap_shift           │         │  to minimize trace length + │
  │    trace_lines_emitter     │         │  body crossings.            │
  │  ────────────────────────  │         │  Reports unroutable_nets.   │
  │  Returns mst_solution +   │         └─────────────────────────────┘
  │  solver_segments.         │
  └───────────────────────────┘
                                  │
                                  ▼
                  ┌──────────────────────────────────┐
                  │  6. Per-net emit loop            │ sch_writer.py:~1550
                  │  ────────────────────────────    │
                  │  Each NetSpec → wires + labels   │
                  │  per its strategy:               │
                  │    "drawn"  → MST segments       │
                  │    "label"  → per-pin label+stub │
                  │    "global" → per-pin global_lbl │
                  │    "hier"   → per-pin hier_lbl   │
                  │    "power"  → power_symbol+stub  │
                  │    "wire"   → 2-pin direct draw  │
                  │                                  │
                  │  Per-pin stubs use:              │
                  │    _resolve_label_dir (1042-)    │
                  │      → sch/label_direction.py    │
                  │    _label_clear_endpoint (184-)  │
                  └──────────────────────────────────┘
                                  │
                                  ▼
                  ┌──────────────────────────────────┐
                  │  7. Post-emit cleanup pipeline   │ sch_writer.py
                  │  (use_trace_solver=True only)    │ _post_emit_cleanup_pipeline
                  │  ────────────────────────────    │
                  │  A. drop body-crossing wires →   │
                  │     emit repair labels at pins,  │
                  │     remove orphan labels         │
                  │  B. annotation_collisions —      │ sch/annotation_collisions.py
                  │     rotate/shift labels to       │
                  │     escape collisions (rewrites  │
                  │     wire endpoints to follow)    │
                  │  C. re-run A (catches resolver-  │
                  │     created crossings)           │
                  └──────────────────────────────────┘
                                  │
                                  ▼
                  ┌──────────────────────────────────┐
                  │  8. Write file + lock            │
                  └──────────────────────────────────┘
```

## File map (which file owns which stage)

### `authoring/` — top level

| file | role |
|------|------|
| `sch_writer.py` | The entry-point + the orchestration mass. `build_sch` is ~1700 lines because of all the closures it composes — the rest of the file is helpers. The cleanup pipeline `_post_emit_cleanup_pipeline` is here. |
| `project_writer.py` | Multi-sheet builder that calls `build_sch` per sub-sheet + emits the root linker. |
| `pcb_writer.py` | `CircuitSpec` / `PartSpec` / `NetSpec` dataclasses + the parallel PCB emit (Phase 4a). Lives here for historical reasons; both writers share the dataclasses. |
| `sch_extractor.py` | Inverse of `build_sch` — reads a `.kicad_sch` back into a spec dict. Used for round-trip fidelity tests and the phase_b "extract → partition → re-emit" benchmark. |
| `role_inference.py` / `subsystem_inference.py` | Phase 4c rules that auto-derive `role` / `subsystem` annotations when the spec doesn't supply them. |
| `lockfile.py` | The `<name>.kicad_mcp.lock.json` sidecar that remembers last-emitted part positions so re-runs preserve hand-edited positions (Phase 4b-4 edit-preservation contract). |

### `authoring/sch/` — emit primitives + per-pin geometry

| file | role |
|------|------|
| `constants.py` | Grid sizes (`PLACEMENT_GRID = 1.27`, `WIRE_GRID`, etc) + sheet UUID namespace tags. |
| `symbol_catalog.py` | `SymbolCatalog` — lazy loader for `lib_symbols` blocks. Handles stock library + inline / preloaded sources. |
| `emit.py` | Low-level S-expression emitters: `emit_label`, `emit_global_label`, `emit_wire_segment`, `emit_symbol`, etc. The "what one tag looks like" layer. |
| `geometry.py` | Pure-geometry helpers: `body_world_bbox`, `pin_world_position`, `pin_outward_unit`, `segment_crosses_bbox`, `bbox_overlap`. |
| `text_layout.py` | Text-bbox estimation (`annotation_text_bbox`) + property offset table (where Reference/Value go relative to a part's anchor). |
| `label_direction.py` | **Extracted from `sch_writer.py` in sub-slice 10.** Decides per-pin label outward direction (strong-left rule, body-overlap gate, pin-coincidence guard). Direct unit tests at `tests/test_label_direction.py`. |
| `annotation_collisions.py` | The post-emit resolver. Parses every text-bearing block back into `AnnotationItem`s, iterates per-item collision-aware shift/rotate, rewrites blocks in place. Includes the `_try_outward_shifts` shift stage with the wire-vs-body score augmentation (sub-slice 6) and the `_MAX_STUB_LENGTH_MM = 50.8` cap. |
| `obstacle_pool.py` / `obstacle_pool_parser.py` / `obstacle_pool_debug.py` | Phase 4d-2 unified obstacle model — one `ObstaclePool` carrying body / pin_text / labels / wires for downstream scoring + rendering. |
| `keepout.py` | The K-rule keepout enforcer (K11–K36+). Per-part keepout halos + body-edge avoidance. |
| `routing.py` | MST + chain helpers shared between trace solver and drawn-net emit. |
| `power_symbols.py` | Power-net detection (`POWER_SYMBOLS` dict) + `emit_power_symbol`. The `power_symbol_for(net_name)` function decides whether a net qualifies as a "power" rail (mapped lib_id) or falls through to plain global_label. |
| `placement_hint.py` | R22 placement-hint parser (`MCP_PlacementHint` text annotations from the spec). |
| `hierarchy.py` | Hier-label emit + parent-sheet (pin …) wiring. |
| `partition.py` | Pack-threshold partitioner that splits a CircuitSpec into per-subsystem CircuitSpecs (drives phase_b). |
| `placement/` | The 13-file placement subpackage (split out of an earlier monolithic file). Coordinates FR (force-directed initial placement), K-rule keepout, two-phase BSP, subsystem regions, etc. |

### `authoring/trace_solver/` — drawn-trace + smart-label routing

| file | role |
|------|------|
| `types.py` | `PinAnchor`, `WireSegment`, `LabelDecision`, `MstSolution` dataclasses. |
| `mst_pair_solver.py` | `solve_mst_pairs` — given net pin positions, emit a sequence of `WireSegment`s. |
| `label_placement.py` | `decide_labels` — per-net policy decider (NO_LABEL / SINGLE_LABEL / POWER_SYMBOLS_ONLY / PER_PIN_LABEL). |
| `trace_lines_emitter.py` | `emit_wire_segments` — turns the solver's segment list into actual `(wire …)` S-expressions, handles failure (`failed_drawn_nets`). |
| `overlap_shift.py` | `shift_parallel_overlaps` — separates visually stacked parallel wires so they don't read as one. |
| `cleanup.py` | `cleanup_segments`, `count_turns` — segment-list housekeeping. |
| `astar_router.py` | (legacy / opt-in) A* router for difficult nets. Currently unused on the default path. |
| `cluster_optimizer.py` | **Phase 4e**. `_ScoreState` incremental scorer + `optimize_cluster_placements` hill-climber + `unroutable_nets` detector. Runs BEFORE the MST solver. |

## Flags reference

| flag | default | what it gates |
|------|---------|---------------|
| `use_trace_solver` | `False` | The MST-based drawn-trace path. Off = legacy per-pin label everywhere (byte-canary mode). |
| `use_trace_optimizer` | `False` | Phase 4e cluster optimizer. Requires `use_trace_solver=True`. |
| `direction_aware_labels` | `False` | The label-direction resolver (`sch/label_direction.py`). Off = always legacy +X. |
| `honor_spec_positions` | `False` | When True, use the part positions from the spec verbatim instead of running the placement engine. |
| `preserve_edits` | `True` | Read+write the `.kicad_mcp.lock.json` sidecar so re-runs preserve hand edits. |
| `strict_footprints` | `True` | Fail emit if a referenced footprint isn't in the catalog. |
| `review_strictness` | spec-level | Drives Phase 4c-text-4 self-review tier (Tier 1 / Tier 2). |

## Where the contract tests live

The "contract" test set is what every refactor must keep green:

- `tests/test_obstacle_pool.py` — obstacle-pool parser + scoring invariants.
- `tests/test_trace_tighten_annotation_dedup.py` — resolver behavior (`_try_outward_shifts`, rotation rescue, etc).
- `tests/test_keepout_annotation.py` — annotation-vs-body interactions.
- `tests/test_authoring.py` — `build_sch` end-to-end on canonical fixtures.
- `tests/test_roundtrip_fidelity.py` — extract → re-emit → byte-equality.
- `tests/test_keepout.py` — K-rule placement enforcement.
- `tests/test_cluster_optimizer.py` — Phase 4e `_ScoreState` delta-vs-full fuzz.
- `tests/test_left_side_pin_label.py` — Phase 4e sub-slice 7 sandbox (left-side pin label direction).
- `tests/test_label_direction.py` — Phase 4e sub-slice 10 unit tests for the extracted resolver.

Run: `pytest -m "" tests/test_obstacle_pool.py tests/test_trace_tighten_annotation_dedup.py tests/test_keepout_annotation.py tests/test_authoring.py tests/test_roundtrip_fidelity.py tests/test_keepout.py tests/test_cluster_optimizer.py tests/test_left_side_pin_label.py tests/test_label_direction.py`.

## Where the visual benchmark lives

`scripts/two_phase_render.py` is the integration bench. It:

1. Extracts solar_charger's source schematics into a CircuitSpec.
2. Partitions into N subsystem CircuitSpecs.
3. Calls `build_multi_sheet_project` (which calls `build_sch` per sub-sheet).
4. Runs `kicad-cli sch erc` + renders PNGs.
5. Stamps the output dir with `YYYYMMDD-HHMMSS_<label>` so historical comparisons survive re-runs.

Output goes to `renders/phase_4d_two_phase/`. The `--debug-overlay` flag adds bbox overlays. The `--label` flag names the run; **always include a date in the label** or runs will silently overwrite each other.

## Known-rough areas (refactor candidates)

- `build_sch` is ~1700 lines with deeply nested closures. The per-net emit loop (lines ~1550-2100) is the densest section — 6 strategy branches × shared label/wire emit logic. Pulling each strategy branch into a named function with a context dataclass would help but is risky (byte-canary breakage).
- `annotation_collisions.py` is 1961 lines with 37 functions. The parser (`collect_items_from_lines`) is a single ~500-line scan; could split per kind.
- `cluster_optimizer.py` `_ScoreState` class is ~400 lines. Could split into separate "geometry cache" and "delta scorer" classes.

See `phase_4c_keepout_strategy.md`, `phase_4d_trace_tighten_strategy.md`,
`phase_4e_next_session_kickoff.md` for the strategy / status docs that drove
each subsystem.
