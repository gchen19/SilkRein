# PROGRESS — SR-337 placement intent (density + edge connectors)

Issue: user-facing placement intent — density (compact vs spaced), silk room,
edge connectors, keep_together. Placement is currently decided silently.

## ⚠ ISOLATION NOTE (iteration 1)
The main working tree `~/SilkRoute` is being thrashed by several
OTHER concurrent ralph loops (SR-319, SR-320, …) editing the SAME files — HEAD moved
under me and pcb_writer.py got SR-319 edits between a Read and an Edit. To avoid
corrupting/colliding, ALL SR-337 work is done in an isolated git worktree:
`.claude/worktrees/337-placement-intent` on branch `worktree-337-placement-intent`,
based on a clean `origin/main` (120e7f58). At PR time push HEAD to
`origin/feat/337-placement-intent` and `gh pr create --head feat/337-placement-intent`.
Do NOT touch the main tree.

## STATUS: COMPLETE — all milestones M1-M8 done. PR SR-353 open, tests green.

### M7 render + eyeball (2026-07-18) — 555 PWM breakout
Fixture: `examples/placement_intent_555_breakout.py`. Renders under
`kicad_mcp/renders/pcb/2026-07-18/337-placement-intent-555-breakout/`
(renders/ is gitignored — not committed; regenerate via the example).
Observations:
- **compact**: parts packed tight on the left; refdes/value silk crowds
  ("R2"/"47k", "10nF" overlap visually). J1 (CONN_6) pinned to the RIGHT edge,
  rotated 90 (long axis vertical = parallel to edge, pads-outward). ✔
- **spaced**: same parts spread out — each gets clear room for its refdes+value
  silk (no visual crowding). J1 still on the right edge. ✔ Exactly the
  compact-vs-silkscreen-room tradeoff the issue asks for.
- **DRC**: both boards `silk_overlap = 0`. The only DRC items are 7
  `lib_footprint_issues` (the known cosmetic minimal-emitter warnings the full
  project path suppresses via rule_severities) — not actionable.
- **autoroute** (pure Freerouting): compact board `unconnected_items 16 -> 0`
  (fully routed), violations unchanged (7 cosmetic), J1 stayed pinned on the
  edge with a trace reaching it. Routed render saved. ✔

### Test env note
Run tests as: `cd <worktree>/kicad_mcp && PYTHONPATH="$PWD:$PYTHONPATH" python3 -m pytest ...`
(`python` is 2.7; must use `python3` + PYTHONPATH so the worktree source wins
over any editable install pointing at the main tree.)

### Done so far
- M1: PlacementPrefs dataclass, DENSITY_ENUM/EDGE_ENUM, PartSpec.edge,
  ROLE_ENUM+="edge_connector", CircuitSpec.placement_prefs, `_parse_placement_prefs`
  with full ref/enum validation. Smoke test green.
- M2: build_pcb collects `warnings_out`; emits silent-density-default warning
  when place_board on & no density; `result["warnings"]` only when non-empty;
  build_project bubbles `warnings` in both single+multi-sheet returns.
- Regression: test_board_placer_api/constraints/spec/connectors/pcb_to_spec +
  authoring/board_placer/build_project_multiunit ALL PASS (209 passed).

---

## ONE-PAGE PLAN (where each pref hooks in)

All paths under `kicad_mcp/kicad_mcp/`.

### Spec model — `authoring/pcb_writer.py`
- **`PlacementPrefs` dataclass** (new): `density: Optional[str]` (compact|spaced|None),
  `silk_room: bool`, `edge_connectors: list[str]`, `keep_together: list[list[str]]`.
- New enums: `DENSITY_ENUM={compact,spaced}`, `EDGE_ENUM={left,right,top,bottom}`.
- `PartSpec.edge: Optional[str]` (new field) — per-part edge hint.
- `ROLE_ENUM` — add `"edge_connector"`.
- `CircuitSpec.placement_prefs: Optional[PlacementPrefs]` (new field).
  Top-level (NOT on BoardSpec) because validation needs the parts list, which
  `parse_spec` has but `parse_board_spec` doesn't.

### Parse + validate — `parse_spec`
- Per-part: lift `edge`, validate against `EDGE_ENUM` (copy `role` pattern).
- `placement_prefs`: validate `density` in `DENSITY_ENUM`; every ref in
  `edge_connectors` + `keep_together` must be a known part; `keep_together`
  entries must be lists of ≥2 refs.
- Default absent ⇒ `placement_prefs=None` ⇒ current behavior (byte-identical).

### M2 warning — `build_pcb` result + `build_project`
- Collect a `warnings: list[str]`. When `place_board` on and no density pref →
  "placement density not specified; using compact — set placement_prefs.density".
  Add `result["warnings"]` when non-empty; propagate through `build_project`.

### M3 density / silk_room — `place_board` (the `channel`/`half` seam)
- When `density=="spaced"` OR `silk_room` → add `_SILK_ROOM_MM` per-side to
  `channel`. Constant from silk ref-text box `_REF_TEXT_SIZE_MM(1.0)+2*
  _REF_TEXT_THICK_MM(0.15)≈1.3mm`, documented. Scorer stays honest.

### M4 edge connectors — `place_board` (before `_resolve_constraints`)
- Synthesize `Constraint(edge=..., lock=True, rotation_deg=<pads-outward>)` for
  each edge connector (part.edge set, OR in `edge_connectors`, OR role==
  "edge_connector"). Edge = explicit `part.edge` else default `"left"`. Merge
  UNDER on-disk sidecar (user wins). Existing `_resolve_edge_anchor` pins it.
- Pads-outward: pick rotation ∈ {0,90,180,270} putting pad centroid toward the
  edge. New `_orient_pads_outward(part, edge)` via `geom.pad_world_positions`.

### M5 keep_together — reuse affinity
- Assign a shared synthetic `subsystem` to members lacking one so the existing
  `_group_clusters`/`_pack_cluster` packer keeps them adjacent.

### M6 tests — `tests/test_placement_intent.py`
- compact-vs-spaced area/clearance; edge on-boundary + pads-outward;
  keep_together max-distance; no-prefs behavior-stability; solar_charger regr.

### M7 render — `review_board.py` breakout fixture compact vs spaced,
under `kicad_mcp/renders/pcb/<date>/<label>/`.

### M8 PR — gh pr create to main, Closes SR-337, no Claude trailer, no gate train.

---

## MILESTONE LOG
- [x] M1 spec plumbing
- [x] M2 silent-default warning
- [x] M3 density / silk_room
- [x] M4 edge connectors
- [x] M5 keep_together
- [x] M6 tests
- [x] M7 render + eyeball
- [x] M8 PR — SR-353
