# Phase 4b-3 — hierarchical sheet synthesis (scaffold-only)

Scoped during session 2026-04-22. Kickoff for a dedicated follow-up session.

## Why scaffold-only

Four independent failure modes compound in the current flat-sheet renderer (see `design/phase_4b_render_quality.md`). Hierarchical sheets alone won't make `solar_charger` readable — you'd get 4 rat's-nests instead of 1 — but the format-level plumbing is worth landing *first* so subsequent layout iteration (4b-5 / 4b-6 / 4b-7) plugs into a working multi-sheet baseline instead of conflating format work with layout tuning.

This phase deliberately does NOT improve per-sheet layout quality. Each sheet runs through the existing placer unchanged.

## Spec shape

Minimal additive change to the existing flat spec. One optional `sheet` field per part.

```json
{
  "parts": [
    {"ref": "R1", "value": "10k", "footprint": "0603", "sheet": "stage_a"},
    {"ref": "R2", "value": "10k", "footprint": "0603", "sheet": "stage_a"},
    {"ref": "R3", "value": "10k", "footprint": "0603", "sheet": "stage_b"},
    {"ref": "C1", "value": "100n", "footprint": "0603", "sheet": "stage_b"}
  ],
  "nets": [
    {"name": "VIN",  "nodes": [["R1", "1"]]},
    {"name": "MID",  "nodes": [["R1", "2"], ["R2", "1"], ["R3", "1"]]},
    {"name": "VOUT", "nodes": [["R3", "2"], ["C1", "1"]]},
    {"name": "GND",  "nodes": [["R2", "2"], ["C1", "2"]]}
  ]
}
```

- `sheet: None` (or missing) = root-level / flat behavior. Back-compat for every existing spec.
- Nets stay flat. Cross-sheet membership is derived structurally at emit time (compute which sheets each net's nodes span).
- No sheet-nesting syntax. One level of hierarchy only.
- No bus labels in the spec. Plain hierarchical labels only.

## Emitter behavior

In `kicad_mcp/authoring/__init__.py::build_project` + `sch_writer.py::build_sch`:

1. **Partition parts by `sheet`.** If all parts have `sheet: None` or all share the same sheet name → single-sheet emission, identical to current behavior (no format change for existing specs).
2. **Multi-sheet path.** For each distinct sheet name:
   - Call `build_sch` on the subset of parts plus the subset of nets that touch this sheet.
   - Emit `{project}/{sheet_name}.kicad_sch` with a per-sheet UUID derived from `(project_name, sheet_name)`.
3. **Root sheet** — emit `{project}/{project_name}.kicad_sch` containing one `(sheet …)` block per sub-sheet, each with:
   - Unique sheet-instance UUID.
   - `(property "Sheetname" "stage_a")` / `(property "Sheetfile" "stage_a.kicad_sch")`.
   - `(pin "NET_NAME" side (at x y rot))` entries for every cross-sheet hierarchical label (see step 4).
4. **Cross-sheet net detection.** For each net, compute the set of sheets its nodes span. If >1 sheet:
   - Emit `(hierarchical_label "NET_NAME" (shape input) (at x y rot))` on each participating sub-sheet (use the existing 4b-2 label-placement logic, just with the `hierarchical_label` tag instead of `label`).
   - Add a matching `(pin "NET_NAME" …)` to each root-sheet `(sheet)` block for that sub-sheet.
5. **Power nets (GND / +3V3 / +5V / etc.)** stay as `power:*` symbols on each sheet. KiCad treats power symbols as globally-connected across hierarchy, so no hierarchical-label plumbing is needed for them.
6. **PCB emission** is unchanged — `build_pcb` still emits a single flat `.kicad_pcb` from the full parts list.
7. **`.kicad_pro`** gains the hierarchical `sheets` array listing every sub-sheet's UUID. Root UUID leads the list.

## KiCad format reference

`solar_charger/` is a real hierarchical design. Read-first checklist for the next session:

- `solar_charger/solar_charger.kicad_pro` — the root `.kicad_pro`. Look at the `sheets` array structure.
- `solar_charger/solar_charger.kicad_sch` — the root `.kicad_sch`. Has 0 parts and 3 `(sheet …)` blocks referencing the sub-sheets. Study the hierarchical label pin declarations on each `(sheet)` block.
- `solar_charger/charger_and_usb_pd.kicad_sch` — a sub-sheet. Look at the top-level `(hierarchical_label …)` entries that cross to other sheets.
- `KICAD_SCH_FORMAT_VERSION = 20250114` (already defined in `sch_writer.py`).

## Files likely to change

- `kicad_mcp/authoring/pcb_writer.py::PartSpec` — add `sheet: Optional[str] = None` field.
- `kicad_mcp/authoring/pcb_writer.py::parse_spec` — pass `sheet` through.
- `kicad_mcp/authoring/sch_writer.py` — new `_emit_hierarchical_label`, partition logic in `build_sch` or a new `build_multi_sheet` helper, cross-sheet net derivation.
- `kicad_mcp/authoring/__init__.py::build_project` — partition + orchestrate root + sub-sheet emission.
- `kicad_mcp/authoring/project_writer.py` — `build_pro` gains a sheets list so the .kicad_pro lists every sub-sheet UUID.

## Exit criteria

- **Synthetic example** `kicad_mcp/examples/phase_4b_3/two_stage_divider/` committed: 2 named sheets + 1 cross-sheet net (via hierarchical label) + 1 shared GND (via power symbols).
- Files emitted: `two_stage_divider.kicad_pro`, `two_stage_divider.kicad_sch` (root), `stage_a.kicad_sch`, `stage_b.kicad_sch`, `two_stage_divider.kicad_pcb`.
- `kicad-cli sch erc two_stage_divider.kicad_pro` returns 0 errors (only the expected `isolated_pin_label` warning on the external VIN pin).
- `kicad-cli pcb drc` returns 0 errors.
- Manual eyeball: open in KiCad, verify the root sheet shows 2 boxes with the right hierarchical-label pins, double-click each into the sub-sheet.
- Pre-existing flat-spec examples (`phase_4b_2/*`, `phase_8/two_stage_lpf`) emit byte-identical output (regression guard).
- `test_roundtrip_fidelity` existing xfails are not regressed (they stay xfail — this phase does not touch the extractor; that's Phase 4b-8).

## Out of scope

- **No extractor work.** Phase 4b-8 handles multi-sheet read. Round-trip of a multi-sheet spec → fail cleanly (or xfail) for now; the emitter-only scaffold can still ship.
- **No per-sheet layout quality.** Each sheet uses the current placer as-is. Fine for tiny demos, ugly on real designs.
- **No nested hierarchies.** One level only (root → leaves). Nested is a follow-up.
- **No bus hierarchical labels.** Plain labels only. Bus entries need separate format work.
- **No automatic sheet partition.** Caller supplies `sheet` per part. Inferring partitions is Phase 4b-7 territory.
- **No `solar_charger` render improvement.** That requires 4b-5 + 4b-6 + 4b-8 landing on top of this scaffold.

## Known risks

- **Hierarchical-label coordinate placement.** Each hierarchical label needs to land on a net's existing pin/wire endpoint to be connected. Reuse 4b-2's `_route_2node_wire` / `_pin_world_position` machinery. Expect first-pass ERC failures from labels floating off-net.
- **Shared sheet UUID linkage.** A root sheet references sub-sheets via instance UUIDs. Mismatches show up as "sheet not found" on open. Use deterministic UUIDv5 seeded from `(project_name, sheet_name)` for stability.
- **`.kicad_pro` `sheets` array schema.** Read solar_charger's version to match exactly. Getting this wrong fails silently (KiCad opens the project but treats sub-sheets as stray files).
- **Power symbols are global.** Emitting a power:GND on stage_a and stage_b should Just Work — don't over-engineer this into a hierarchical label.
- **Order of hierarchical label pins on a sheet block matters for KiCad's netlist walk.** Sort deterministically.

## Testing plan

Drop in `kicad_mcp/tests/test_authoring_hierarchical.py` (new module):

- `test_flat_spec_unchanged` — every existing flat spec emits byte-identical output pre-and-post-change. Use the committed phase_4b_2 examples.
- `test_two_sheet_project_erc` — build the synthetic two_stage_divider, run `kicad-cli sch erc`, assert 0 errors + expected warnings only.
- `test_two_sheet_project_file_layout` — `{project}.kicad_sch` exists at root, `{sheet}.kicad_sch` exists per sheet, all referenced in `{project}.kicad_pro`.
- `test_cross_sheet_net_has_hierarchical_labels` — parse emitted sub-sheets, assert `hierarchical_label` entries for the cross-sheet net exist on both.
- `test_power_net_stays_as_power_symbols` — GND shows up as `power:GND` on each sheet, NOT as a hierarchical label (regression guard).
- `test_determinism` — two back-to-back builds produce byte-identical output across all emitted files.

## Follow-up phases unlocked

- **4b-8 (extractor multi-sheet + hierarchical-label unification)** becomes tractable against this scaffold. Closes the 2 `test_roundtrip_fidelity` xfails and enables full solar_charger round-trip.
- **4b-5 / 4b-6 / 4b-7 (render quality)** operate per-sheet after this lands. Each sheet is smaller → each layout improvement shows quick results.
- **Agent partition workflow** — once the scaffold exists, an agent could call `build_project` with a `"sheet"` field per part to draft a multi-sheet design by hand, iterate, and learn the format before auto-partition is ready.
