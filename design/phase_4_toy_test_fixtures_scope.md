# Phase 4 — Toy-fixture test corpus for schematic-movement concerns

Status: SCOPE (drafted 2026-05-16). Cross-cutting across Phase 4d/4e/4f.

## The problem

When `build_project` produces a schematic that looks wrong, we currently
can't tell *which* schematic-movement concern misfired. Failures
compound across passes (FR placement → K-series keepout → trace solver
MST → annotation_collisions resolver → label dedup), and the existing
test suite asserts helper-function behavior in isolation rather than
end-to-end "this fixture has zero `wire×body` crossings."

Two consequences:

1. **Iteration is guess-driven** on solar_charger. The K30–K36 saga
   ([[project-phase-4c-keepout-tighten-in-progress]]) is the textbook
   case — 7+ passes, "still wrong" each session, no fixture exists that
   isolates "trace crosses MCU body" from "label clusters at connector
   pin" from "subsystem bbox overlap."
2. **Regressions are invisible.** A bbox-correctness fix
   ([[project-phase-4d-bbox-correctness]]) might silently push
   `label×pin_text` from 75 → 92 while body-overlap drops from 14 → 2.
   No test fails because no test is watching the cross-metric.

## The audit pattern

Every fixture in this corpus shares one shape:

```python
def test_<concern>_<fixture_name>():
    spec = load_spec("tests/datasets/<concern>/<fixture>.spec.json")
    with tempdir() as out:
        build_project(spec, out, "<fixture>", use_trace_solver=True)
        pool = build_pool_from_sch(out / "<fixture>.kicad_sch")
    overlaps = count_overlaps_by_pair(pool)
    assert overlaps[(Kind.WIRE_SEGMENT, Kind.BODY)] == 0
    assert overlaps[(Kind.LABEL, Kind.BODY)] == 0
    # … per-concern assertions on the metric of interest
```

The shared helpers needed (one-time work, ~50 LOC):

- `tests/util/fixture_pool.py` — `build_and_pool(spec_path) → ObstaclePool`
  (does the `build_project` + `build_pool_from_sch` dance, uses tmp dirs,
  handles `kicad-cli` skip-on-absent).
- `tests/util/pool_audit.py` — `count_overlaps_by_pair(pool) → dict[(Kind, Kind), int]`
  (iterates `pool.iter_obstacles()` × itself, applies `bbox_overlap`,
  keys by sorted `Kind` tuple).

These plug into the existing `ObstaclePool` + `build_pool_from_sch`
machinery in `kicad_mcp/authoring/sch/`; no new emission code needed.

## Fixture corpora

### A — Trace-vs-body (the keystone, highest priority)

**Why first:** Per user's explicit request — *"the especial case is
traces going over bodies."* This is the most visible failure mode in
solar_charger renders today, and `wire×body` is already a pool-tracked
metric.

**Fixture corpus** (escalating density), under
`kicad_mcp/tests/datasets/trace_vs_body/`:

| # | name | shape | failure mode targeted |
|---|---|---|---|
| 1 | `two_ics_direct.spec.json` | U1 (SOIC-8) ↔ U2 (SOIC-8), single net pin-1 to pin-1, no obstacles between | Baseline: MST should pick straight L-route, zero crossings |
| 2 | `two_ics_one_passive.spec.json` | U1 ↔ U2 with R1 (0603) directly between them on the net | Trace must detour around R1's body |
| 3 | `mcu_bus_crossing.spec.json` | TQFP MCU (left-side pins) + connector (right side); 8-wire bus laid horizontally | Bus wires must NOT route through MCU body interior |
| 4 | `decoupler_chain.spec.json` | U1 (SOIC-14) with 4 caps spread along its long side, single +3V3 rail | MST shouldn't connect distant caps via a line through the IC body |
| 5 | `three_subsystems.spec.json` | 3 clusters; one cross-cluster signal + per-cluster decouplers | Cross-cluster nets should use labels, not draw a line over the middle cluster |
| 6 | `dense_decouplers.spec.json` | 1 large IC + 6 0402 decouplers packed tight on one side | High decoupler density still produces clean orthogonal routing, no body crossings |
| 7 | `usb_c_breakout.spec.json` | USB-C connector (24 pads, some coincident in canonical KiCad symbol) + 4-stage ESD diodes downstream | Degenerate coincident-pad case from solar_charger; should not generate 0-length crossings |
| 8 | `mixed_orientations.spec.json` | Same parts as #4 but with 90° rotated MCU | Pin-outward + body bbox math holds across rotations |

**Per-fixture assertion:** `wire×body == 0` (hard). For dense cases
(#6, #7), a soft target `wire×body ≤ 2` may be reasonable initially
with the floor lowered as the algorithm improves — keep the assertion
strict on simple cases.

**Secondary assertions:**
- `wire_segment×wire_segment` interior crossings (not just endpoint
  joins) ≤ documented per-fixture floor.
- Net-label fallback count (how many nets dropped to per-pin labels
  because trace solver gave up) ≤ documented floor.

### B — Label placement (netlabel ⟂ pin-text ⟂ label)

**Why second:** This is where most of the regressions sit today — the
post-Phase-4e renders still show label×pin_text crowding at the STM32
left side and Conn_01x24 column on solar_charger
([[project-phase-4d-bbox-correctness]] § "What's still broken").

**Fixture corpus** (rotation × justify × adjacency matrix), under
`kicad_mcp/tests/datasets/label_placement/`:

| # | name | shape | failure mode targeted |
|---|---|---|---|
| 1 | `single_pin_label_4rot.spec.json` | One R, one net label on each pin, 4 part rotations | Label `outward` resolves correctly at 0°/90°/180°/270° |
| 2 | `cluster_at_connector.spec.json` | Conn_01x08 with 8 distinct named nets, no other parts | Same-X stacked labels should spread along Y, not pile up |
| 3 | `mcu_left_side_bus.spec.json` | TQFP-32 with 8 distinct net labels on left-side pins | Labels clear pin-name text and don't merge with body |
| 4 | `label_vs_global_label.spec.json` | Mix of plain `label` + hex-tagged `global_label` on adjacent pins | Hex chevron extent (2.54 mm lateral, GLOBAL_LABEL_LATERAL_MM) respected |
| 5 | `power_symbol_dense.spec.json` | 4 parts, each with a +3V3 and GND power symbol close together | Power symbols don't co-locate at one anchor; rail vs GND outward direction correct |
| 6 | `label_at_wire_interior.spec.json` | Long vertical wire bus with 4 labels landing at INTERIORS, not endpoints | Wire-interior detection from [[project-phase-4d-slices-1-3-shipped]] Slice 3 fires |
| 7 | `dangling_label_in_body.spec.json` | Label coord falls inside a TestPoint body, no wire bonded | Free-shift dangling rescue fires |

**Per-fixture assertion:**
- `label×body == 0` (hard).
- `label×pin_text == 0` for fixtures #1, #2, #4, #6.
- `label×label == 0` for fixture #2 (the cluster spread case).
- `label×pin_text ≤ documented_floor` for #3, #5 (dense cases).

### C — Boundary-box correctness (committed sandbox)

**Why third:** Currently lives in `/tmp/label_sandbox/` and dies between
sessions. Promoting to a committed corpus turns the 12 bbox bugs caught
during [[project-phase-4d-bbox-correctness]] into a regression suite.

**Fixture corpus,** under `kicad_mcp/tests/datasets/bbox/`:

| # | name | shape |
|---|---|---|
| 1 | `glabel_4rot_2justify.spec.json` | 8 global_labels — 4 rotations × 2 justify settings — at known coords |
| 2 | `pin_text_all_pin_types.spec.json` | Symbols using all KiCad pin types (`~`, named, multi-word, very long) |
| 3 | `power_symbols_rail_vs_gnd.spec.json` | Rail (+3V3) and GND symbols at each of 4 rotations |
| 4 | `body_geometries.spec.json` | One of each body geometry: rectangle, polyline (diode), arc (inductor), circle (TestPoint), `(extends parent)` (transistor) |
| 5 | `free_text_rotations.spec.json` | Free-text annotations at 4 rotations with measured font sizes |

**Per-fixture assertion:** For each obstacle in the parsed pool, its
bbox must contain the rendered glyph's pixel-bounds (within tolerance).

**Implementation:** Helper `assert_bbox_contains_glyph(pool, png_path,
dpi=200)` — runs `kicad-cli sch export svg`, rasterizes via `pdftoppm`,
finds non-white pixel cluster per obstacle anchor, verifies cluster ⊆
bbox + tolerance. This is the most expensive concern (requires
`kicad-cli` + Pillow) — gate behind a marker `@pytest.mark.bbox` that's
skipped in default runs, like `freerouting`.

## Implementation order

1. **Shared audit helpers** (~50 LOC, half-day).
2. **Suite A fixtures 1–4** (the simplest trace-vs-body cases). These
   should pass on the current Phase 4e codebase or surface real bugs.
3. **Suite B fixtures 1–3** (label single-pin + connector cluster + MCU
   bus). Some are expected to fail today — that's the point.
4. **Suite A fixtures 5–8** (denser trace cases).
5. **Suite B fixtures 4–7** (rest of label corpus).
6. **Suite C** (bbox sandbox promotion + assertion helper). Lower
   priority because [[project-phase-4d-bbox-correctness]] already
   audited these once; the value here is catching *regressions*.

Land each fixture file + its test in the same commit. When a fixture
exposes a real bug, fix the bug in a follow-up commit — don't bundle.

## Conventions

- **Fixture spec format:** Same `CircuitSpec` JSON as
  `kicad_mcp/tests/datasets/keepout/*.spec.json`. No extensions to the
  spec schema for this work; if a fixture needs something the spec
  doesn't express, choose a different fixture.
- **Target metrics:** No sidecar metric file. Targets live in the test
  function as named constants — easy to grep, easy to bump as the
  algorithm improves.
- **Spec file naming:** `<concern>/<fixture>.spec.json`. Test naming:
  `tests/test_audit_<concern>.py::test_<fixture>`.
- **Fixture comments:** Every `.spec.json` has a top-level `_comment`
  describing what failure mode it targets (matches existing
  `keepout/*.spec.json` style).
- **build_pool_from_sch options:** Always pass `use_trace_solver=True`
  to `build_project` — the test corpus exercises the full pipeline, not
  the default-off legacy path.

## What this supersedes

- The ad-hoc `/tmp/render_all_fixtures.py` referenced in
  [[project-phase-4c-keepout-tighten-in-progress]] § "Render outputs."
- The `/tmp/label_sandbox/` sandbox that died between sessions
  ([[project-phase-4d-bbox-correctness]] § "Sandbox tooling").
- Future K-series passes against solar_charger without a fixture that
  demonstrates the new pass closes the failure mode it targets — per
  [[feedback-toy-problems-for-schematic]].

## Out of scope

- **Solar_charger benchmark.** The existing
  `scripts/benchmark_solar_charger_tighten.py` stays as the
  full-system smoke test; this corpus is the unit-isolation layer
  beneath it.
- **Visual regression PNGs.** Suite C compares glyph bounds against
  bboxes (numeric); pixel-diff golden PNGs are a separate effort.
- **Cross-fixture metrics.** Each fixture asserts its own bar; aggregate
  metrics (e.g., "total wire×body across corpus ≤ N") are out of scope.
- **Spec-schema evolution.** This corpus uses the existing `CircuitSpec`
  shape unchanged. If a movement concern can't be expressed in the
  current schema, that's a Phase 4c-text follow-up, not part of this
  work.

## Open questions for the implementer

1. Should the suite-A trace-vs-body fixtures assert against
   `use_trace_solver=True` only, or also against the default-off legacy
   path? Argues for: default-off should never *worsen*. Argues against:
   default-off intentionally uses labels-only, no traces — `wire×body`
   metric is trivially zero. **Recommendation:** solver-on only.
2. For suite B fixtures #2 (cluster spread), is `label×label == 0` the
   right bar, or should it be "vertical separation ≥ 2.54 mm"? The pool
   only tracks bbox overlap, not gap. **Recommendation:** `==0` for now;
   tighten later if needed.
3. Should suite C's bbox-vs-glyph tolerance be expressed in pixels or
   millimeters? **Recommendation:** millimeters at the test-helper
   boundary, converted to pixels via `dpi`.
