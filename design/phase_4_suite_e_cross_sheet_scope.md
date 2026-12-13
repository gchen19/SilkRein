# Phase 4 — Suite E: cross-sheet / hierarchical fixtures

Status: SCOPE (drafted 2026-05-17). Builds on
`phase_4_toy_test_fixtures_scope.md` (Suites A/B/C) +
`phase_4_suite_d_placement_optimization_scope.md` (Suite D).

## The problem

The Suite A/B/C/D corpus is **single-sheet only**. Every fixture builds
one `.kicad_sch` and audits one `ObstaclePool`. But solar_charger is a
3-sheet design, and cross-sheet emission has its own failure surface:

1. **Hier-label / global_label glyph keepout.** Cross-sheet nets emit a
   `(hierarchical_label …)` or `(global_label …)` at each endpoint. The
   glyph carries a directional hex chevron (lateral 2.54 mm) — its
   bbox must clear adjacent part bodies, pin_text, and peer labels.
   No fixture today asserts this on a multi-sheet emit.
2. **PWR_FLAG election across sheets.** `build_multi_sheet_project`
   picks the first sheet alphabetically to own each net's `PWR_FLAG`.
   No fixture verifies that the elected sheet emits the flag AND
   the other sheets DON'T (duplicate `PWR_FLAG`s on the same net
   trip a UUID collision because the flag seed is keyed on net name
   alone).
3. **Same-name local nets staying independent.** `extract_multi_sheet_spec`
   keeps auto-generated `Net-(…)` names per-sheet. The emit side
   must NOT cross-bond local nets on different sheets that
   coincidentally share a name. No fixture audits this.
4. **Per-sheet wire routing after cross-sheet label arrives.** When a
   cross-sheet net comes IN to a sub-sheet via hier/global label, the
   receiving sheet's wires from that label to its consumers go through
   the same trace solver as single-sheet routes — but with the label
   as an endpoint. Audit must verify those internal wires don't cross
   bodies the same way Suite A does.
5. **Root sheet's `(sheet …)` block layout.** The root schematic
   contains visual `(sheet rectangle + pin)` boxes representing each
   sub-sheet. Their positions are determined by
   `build_multi_sheet_project`'s root layout pass. Boxes overlapping
   each other or sheet-pins landing inside boxes are visible bugs.

The existing `test_authoring_hierarchical.py` covers **structural**
correctness (ERC, file layout, label types, glyph direction, round-
trip). Suite E adds the **bbox-overlap audit layer** parallel to A/B/C/D.

## The audit pattern

Multi-sheet projects emit one `.kicad_sch` per sheet plus a root
`.kicad_sch` with sheet boxes. The audit walks every emitted sheet
file and builds a per-sheet `ObstaclePool`. Each sheet's pool is
asserted independently; cross-sheet invariants (e.g., PWR_FLAG count)
are computed at the aggregate level.

```python
def test_<concern>_<fixture_name>():
    spec = load_spec("tests/datasets/cross_sheet/<fixture>.spec.json")
    root_sch, pools_by_sheet = build_and_pool_multi(
        spec_path, ..., use_trace_solver=True,
    )
    # Per-sheet bars (same Kind × Kind set as Suite A).
    for sheet_name, pool in pools_by_sheet.items():
        overlaps = count_overlaps_by_pair(pool)
        assert overlaps[(Kind.BODY, Kind.WIRE_SEGMENT)] == 0
        assert overlaps[(Kind.HIER_LABEL, Kind.BODY)] == 0  # Suite E new bar
    # Cross-sheet invariants.
    pwr_flag_count = sum(
        sum(1 for _ in p.iter_kind(Kind.POWER_SYMBOL) if _.name == "PWR_FLAG")
        for p in pools_by_sheet.values()
    )
    assert pwr_flag_count == 1  # exactly one election
    # ERC across the whole project.
    erc = count_hard_erc_violations(root_sch)
    assert erc == []
```

## Harness changes

- **`build_and_pool_multi(spec_path, ...)`** — new helper in
  `tests/util/fixture_pool.py`. Returns `(root_sch_path,
  {sheet_name: ObstaclePool})`. Iterates
  `result["files"]["sub_sheets"]` to build per-sheet pools; the root
  sheet's pool is keyed under `"<root>"` (or omitted if its sheet
  boxes don't have audit-relevant obstacles — TBD).
- **`pool_audit` helpers** stay single-pool. Cross-sheet invariants
  are computed at the test layer over the dict.
- **No new spec format keys** — Phase 4b-3's `"sheet": "<name>"` per
  part already partitions; cross-sheet detection is automatic.

## Fixture corpus

Under `kicad_mcp/tests/datasets/cross_sheet/`:

### E1 — `two_sheet_signal_clean`

Two sheets, one cross-sheet signal. Sheet A has U1 (SOIC-8 source);
sheet B has U2 (SOIC-8 consumer). Net `SIG` connects U1.pin1 ↔ U2.pin1
across sheets. The cross-sheet detection auto-promotes `SIG` to
`global_label` (4c-3a default).

- **Expected:** ERC clean on both sheets; each sheet emits one
  `global_label "SIG"` adjacent to its part; the glyph's hex chevron
  bbox clears the part body, pin_text, and free space.
- **Hard bars:** per-sheet `body × global_label == 0`, `body × wire == 0`,
  `label × pin_text == 0`.

### E2 — `multi_sheet_power_rail`

Three sheets, each with one consumer of +3V3 + GND. Power rail (`+3V3`)
spans all three; GND spans all three.

- **Expected:** exactly ONE `PWR_FLAG` for `+3V3` total (elected on
  the alphabetically-first sheet); exactly ONE `PWR_FLAG` for `GND`
  total; per-sheet power-symbol bodies clear part bodies.
- **Hard bars:** per-sheet `body × power_symbol == 0`, aggregate
  `PWR_FLAG` count == 2 (one per power net). ERC clean.

### E3 — `same_name_local_nets`

Two sheets. Each sheet has a local 2-pad net coincidentally named
`VOUT` — `sheet_a.VOUT` connects sheet_a's parts only; `sheet_b.VOUT`
connects sheet_b's parts only. Per the existing per-sheet extractor
convention, these are independent nets.

- **Expected:** ERC clean (no cross-sheet bonding warning); two
  separate `(label "VOUT" …)` blocks, one in each sub-sheet file;
  zero `global_label "VOUT"`.
- **Hard bars:** count of `global_label "VOUT"` across all sheets
  == 0; per-sheet label count > 0.

NOTE: this fixture stresses the **emitter's** cross-sheet detection.
The auto-classifier checks node refs across the spec — if both sheets'
nets happen to share a name, are they auto-promoted? They shouldn't
be (different node-ref sets = different nets in the spec model). If
the emit promotes them anyway, ERC would fire `bonded-to-different-pin`
or KiCad's connect-by-name would merge them visually. E3 catches this.

### E4 — `cross_sheet_with_local_routing`

Two sheets, one cross-sheet net + each sheet has internal wires from
the cross-sheet label to 2-3 consumers. Sheet A: U1 source + R1, R2
consumers of the cross-sheet net (one drawn wire from U1 to R1 and a
label-stub from R2 to the cross-sheet label). Sheet B: similar with
R3, R4 consumers.

- **Expected:** the cross-sheet label on each sheet is positioned
  clear of the local routing; wires from the label to local
  consumers don't cross part bodies.
- **Hard bars:** per-sheet `body × wire == 0`, `global_label × wire == 0`
  (the label glyph's bbox shouldn't sit on a local wire).

### E5 — `hier_label_glyph_keepout_4rot` (deferred — needs hier_labels)

A single sheet with 4 explicit `hierarchical_label` glyphs at 4
rotations bonded to local wires near a chip body. Verifies the hex-
chevron extent across all 4 rotations matches the bbox parser.

DEFERRED: hier_labels are 4c-3a opt-in (`_hierarchical_nets` field).
Land E5 once we have a stable single-sheet multi-rotation case from
E1-E4's learnings.

## Implementation order

1. Scope + harness wiring (`build_and_pool_multi`, dataset directory)
   — one commit.
2. E1 simplest happy-path — separate commit. Shake out the multi-
   sheet pool builder + the per-sheet assertion shape.
3. E2 power rail across 3 sheets — separate commit.
4. E3 same-name independence — separate commit. May surface a real
   cross-sheet auto-promote bug; fix in follow-up if so.
5. E4 cross-sheet with internal routing — separate commit.
6. E5 deferred.

Each fixture's `.spec.json` carries a `_comment` field per the
existing convention.

## Conventions

- **Spec format**: unchanged — Phase 4b-3's `"sheet": "<name>"` per
  part field already exists. Cross-sheet nets detected automatically.
- **Render**: per-sheet PNG under
  `renders/phase_4_toy_fixtures/cross_sheet/<datetimed_label>/
  <fixture>/<sheet>.png`.
- **Target metrics**: same Kind × Kind overlap audit pattern.
  Multi-sheet specifics (PWR_FLAG count, global_label count) live in
  the test function as named constants.

## Out of scope

- **Nested hierarchies.** Phase 4b-3 doesn't support nested
  sub-sheets; Suite E doesn't test them.
- **Bus hierarchical labels.** Plain labels only (per 4b-3 scope).
- **Cross-sheet PCB layout.** PCB is single-file regardless of sheet
  count; PCB-layer audit is a separate phase.
- **Multi-rotation hier_labels.** Deferred to E5.
- **Auto sheet partition.** Caller supplies `sheet` per part.

## What this surfaces

After Suite E lands, the next session knows:
- Cross-sheet glyph keepout (hier_label / global_label bbox vs body /
  pin_text) is asserted, not assumed.
- PWR_FLAG election works across sheets without duplicates.
- Same-name local nets stay independent under the emitter's auto-
  classifier (or the suite catches the regression).
- The same-sheet trace solver works correctly when a cross-sheet
  label is one of the chain endpoints.

Closes the gap between "multi-sheet emission works structurally"
(Phase 4b-3's tests) and "multi-sheet emission produces a clean
visual schematic" (Suite E).
