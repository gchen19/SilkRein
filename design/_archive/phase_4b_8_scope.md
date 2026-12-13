# Phase 4b-8 — extractor multi-sheet + round-trip fidelity

Scoped 2026-04-22 immediately after Phase 4b-3 closed. Kickoff for a
dedicated follow-up session.

## Why this is the right next slice

The 4b-3 scaffold landed `build_multi_sheet_project` but the extractor
(`authoring/sch_extractor.py::extract_spec`) still operates on a single
`.kicad_sch` at a time with no hierarchy awareness. Two consequences:

1. **`solar_charger` can't round-trip.** Calling `extract_spec` on the root
   returns 0 parts (root has only `(sheet …)` blocks); calling it on one of
   the three sub-sheets gives a disconnected extract that doesn't know
   about inter-sheet nets.
2. **The 2 `test_roundtrip_fidelity` xfails are unrelated to hierarchy.**
   Diagnosis shows they're position-drift: extract throws away `at_mm` +
   `rotation_deg`, rebuild runs the force-directed placer from scratch,
   parts land at different coords, label stubs land at coords that
   accidentally coincide with unrelated pins, and the extractor sees the
   result as fewer nets. charger_and_usb_pd: 66→55; mcu_touch_display:
   66→41. The lost nets all show the same pattern — some refs got pulled
   onto the wrong net because the new geometry glued them together.

Both problems benefit from the same fix: preserve geometry through the
round-trip. Add multi-sheet walking on top and solar_charger round-trips
end-to-end.

## Deliverables

### D1 — Position-preserving extract

`extract_spec()` and `extract_parts()` return `at_mm` + `rotation_deg` on
each part. The part dict gains two fields:

```python
{"ref": "R1", "value": "10k", "footprint": "0603",
 "symbol": "Device:R",
 "at_mm": [104.14, 82.55], "rotation_deg": 0.0}
```

These were already computed inside `extract_parts` (see the `_at_coords`
call); they just need to be surfaced in the output shape.

### D2 — Emitter honors pinned coords without the lock

`parse_spec` already lifts `at_mm` into `PartSpec`, and `_place_parts`
already has a `pinned_positions` parameter that honors incoming coords
verbatim. Wire the two together:

- `build_sch` gains `honor_spec_positions: bool = False` (default off to
  preserve current flat behavior).
- When `True`, every part with a non-default `at_mm` (i.e. not the
  `(100.0, 50.0)` sentinel) is seeded into `pinned_positions` before the
  placer runs. Parts with a sentinel position fall through to the placer.
- `build_project` routes this through when called with
  `honor_spec_positions=True`.

The force-directed orientation-flip heuristic also needs to be gated off
when `honor_spec_positions=True`, since it's designed for placer output.
It already gates on `pinned_positions`; verify this still works when the
pinned dict covers every ref.

### D3 — Multi-sheet extractor

New `extract_multi_sheet_spec(root_sch_path)` that:

1. Opens the root `.kicad_sch`. Walks its `(sheet …)` blocks to discover
   sub-sheet filenames via the `Sheetfile` property.
2. Recursively calls `extract_spec` on each sub-sheet file, tagging every
   extracted part with `sheet=<sheet_name>`.
3. Unifies `hierarchical_label` nets across sheets by name — a label named
   `MID` on `stage_a` and `MID` on `stage_b` become one net with the union
   of both sheets' nodes.
4. Power nets (same `power:GND` value) are already globally connected per
   KiCad semantics, but the current extractor emits one `GND` per sheet;
   merge those too.
5. Net-name collision handling: if the same name means different nets on
   different sheets (possible for auto-generated `Net-(…)` names), keep
   them separate by suffixing with sheet name. Unlikely with the scaffold
   emitter but must be defended.

The top-level API should decide per-sheet vs root-sheet based on whether
the target file has a `(sheet …)` block inside — multi-sheet if yes, fall
through to single-sheet `extract_spec` if no.

### D4 — Round-trip test expansion

`test_roundtrip_fidelity.py`:

- Remove the two xfails on charger_and_usb_pd + mcu_touch_display. With
  D1+D2 they should pass.
- Add a multi-sheet case: `kicad_mcp/examples/phase_4b_3/two_stage_divider/
  two_stage_divider.kicad_sch` extracts → rebuilds → re-extracts with
  byte-identical parts-set and nets-set.
- Add the full solar_charger multi-sheet round-trip as the flagship test.
  Assert parts-set and nets-set identity across the extract → build →
  extract cycle on the WHOLE project (not per-sheet).

## Files likely to change

- `kicad_mcp/authoring/sch_extractor.py` — include `at_mm`/`rotation_deg`
  in output; new `extract_multi_sheet_spec`; cross-sheet hier_label
  unification.
- `kicad_mcp/authoring/sch_writer.py::build_sch` — new
  `honor_spec_positions` knob. The `_place_parts` machinery is already in
  place; just needs to pipe spec `at_mm` into `pinned_positions` when
  asked.
- `kicad_mcp/authoring/__init__.py::build_project` — pass
  `honor_spec_positions` through for hierarchical multi-sheet specs.
- `kicad_mcp/tests/test_roundtrip_fidelity.py` — remove xfails, add
  multi-sheet cases.

## Exit criteria

- 2 existing `test_roundtrip_fidelity` xfails become passes (no xfail
  marker). Parts AND nets round-trip byte-identically on
  charger_and_usb_pd + mcu_touch_display.
- New test: `two_stage_divider` multi-sheet round-trip.
- New test: full `solar_charger` project multi-sheet round-trip.
- ERC still clean on every round-tripped project.
- Every pre-existing test stays green.

## Out of scope

- **Bus entries / bus wires.** Solar_charger's sub-sheets currently use
  plain wires + labels; no bus syntax. If round-trip fails on a
  bus-using sheet, add an xfail with a specific reason and punt to a
  follow-up slice.
- **Multi-unit symbols** (op-amps with unit A/B/C rendered as separate
  body blocks). Current extractor flattens by reference; if round-trip
  fails because of unit-count drift, xfail with a reason and move on.
- **PCB round-trip.** The `.kicad_pcb` extract pipeline is a separate
  surface (see `sch_extractor` has no PCB analogue yet). Phase 4b-8 is
  schematic-only.
- **Lock file behavior across multi-sheet.** The scaffold already writes
  one lock per sub-sheet; that's fine. Don't try to unify into a single
  project-wide lock until there's a concrete need.

## Known risks

- **Position preservation + emitter geometry changes.** If you restore
  original `at_mm` but the emitter's wire/label placement logic has moved
  since the source schematic was authored, the re-emitted sheet won't be
  byte-identical even though parts are pinned. That's fine — the
  round-trip test cares about the circuit graph (parts-set + nets-set),
  not the emitted bytes.
- **Hier_label position matching.** Two sheets' hier_labels for the same
  net land at different pin-stub endpoints after rebuild. The extractor
  unifies by name so that's OK. But if two DIFFERENT nets happen to share
  a name on different sheets (shouldn't happen with clean sources, but
  possible), they'd collapse. Defend by surfacing a warning in the
  multi-sheet extractor output.
- **Power-flag collision in extract.** The 4b-3 emitter elects one sheet
  per power net to own the `PWR_FLAG`. The extractor already skips
  `#FLG*` refs, so no change needed, but verify on round-trip that the
  re-emitted project keeps exactly one flag per net.
- **Part-ref collision across sheets.** Spec model requires globally
  unique refs; solar_charger has them. If a future hierarchical project
  tries to re-use `R1` on two sheets, round-trip will fail. Surface a
  clear error from `extract_multi_sheet_spec` rather than silently
  colliding.

## Testing plan

- `test_roundtrip_fidelity.py::test_roundtrip_preserves_parts_and_nets`
  — remove both xfails; they should pass after D1+D2.
- New `test_multi_sheet_roundtrip` in the same file — run on
  `two_stage_divider` (scaffold) and `solar_charger` (real).
- New unit tests in a new module or in `test_authoring_hierarchical.py`:
  - `test_extract_reports_positions` — round-trip a 4b-2 flat example;
    assert extracted parts carry `at_mm` matching the source.
  - `test_multi_sheet_extract_partitions_by_sheet` — extract
    two_stage_divider; assert R1/R2 carry `sheet=stage_a` and R3/C1
    carry `sheet=stage_b`.
  - `test_multi_sheet_extract_unifies_hier_label` — extract
    two_stage_divider; assert MID is a single net with all 3 nodes
    spanning both sheets.
  - `test_honor_spec_positions` — build_sch with `honor_spec_positions=
    True` and an explicit `at_mm` on every part; assert emitted coords
    match spec coords byte-for-byte (no placer jitter).
- Canary PNG check: regenerate the four pre-existing canary renders
  after landing; they must stay byte-identical (this phase doesn't
  touch the flat emitter path).

## Follow-up phases unlocked

- **4b-5/6/7 (render quality).** Per-sheet layout iteration now has a
  full round-trip loop to validate against — "did my placer change
  break connectivity?" is answerable.
- **Phase 11 (datasheet → schematic).** Once the authoring loop is a
  verified round-trip, agent-drafted circuits can iterate against
  `extract_spec` as the canonical "what does my spec actually produce?"
  check.
- **Extractor for solar_charger's global_label case.** The current
  global_label handling in sub-sheets is tag-merge based; once
  multi-sheet walks are solid, consider whether to auto-promote
  cross-sheet global_labels to hierarchical_labels on re-emit (purely
  cosmetic — KiCad treats both as global, but hier_labels are the
  "newer" style).
