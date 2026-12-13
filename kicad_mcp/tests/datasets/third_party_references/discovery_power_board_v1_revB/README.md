# OCP Discovery rack power board v1 revB (SR-2296)

Open Compute Project, Discovery rack power board v1 revB
(`opencomputeproject/Discovery` @ `08f154af27b520dd7965c294b10c17d1b1fa53f1`,
`electrical/power_board_v1_revB/`).

The hardware files are under the OWF CLA 1.0 copyright grant, which requires
attribution. They are **not MIT**: the repo's MIT file covers software and docs only
(`licenses/README.md`). Nothing upstream is committed. `source.json` pins the 35
files and `findings.json` holds the numbers. `tests/test_discovery_reference_2296.py`
(marker `network`) re-measures them.

It's a 150 × 100 mm, 2.5 mm thick, 2-layer, 4 oz busbar-to-connector board: 6 Molex 46207
connectors, 12 fixing/cable holes, two nets (+12V, GND) on pours, 18
footprints. It's small, but it is a real released KiCad design with its own fab
package.

## What it showed

**ERC on the legacy schematic grades nothing.** kicad-cli 10 opens the KiCad 5 `.sch`
but links none of its 46 symbols. The netlist has 0 components (the 2019 netlist
has 52 nodes), the plot draws no symbol body or pin, and ERC finds 26
`wire_dangling` + 78 `unconnected_wire_endpoint` and not one pin-level violation.
All 104 are import artifacts. The cache library is intact, and neither a
`sym-lib-table` nor a `.kicad_pro` fixes the link. `verify` now reports this as
`erc_completeness.legacy_schematic` with `trustworthy: false`. Before, it said "no
schematic found" for the board, and raised on a `.sch` path.

**The design itself is consistent.** All 52 nodes of the shipped netlist match the
board's pad nets; the other 12 pads are NPTH pegs. DRC has 0 unconnected; its 38
violations are 20 `silk_over_copper` and 18 `lib_footprint_issues`. The latter
come from the project footprint library `discovery`, which upstream never put in an
fp-lib-table. The 18 ERC `footprint_link_issues` have the same cause.

**Three kicad-cli 10 / SilkRoute behaviours fixed here:**
- `pcb drc --schematic-parity` segfaults when the legacy `.sch` is beside the board.
  `run_drc` now drops parity there and says why (`parity_skipped`).
- The SR-1202 "no .kicad_pro, built-in defaults" warning was false. A KiCad 5 board
  keeps its netclasses in the `.kicad_pcb`, and kicad-cli 10 enforces them (an
  in-file 5 mm clearance yields 156 violations). `DesignRules.rules_in_board`.
- `export_fab_package` refused with `sch not found: …kicad_sch`. It now names the
  legacy sheet and the fix (re-save in the KiCad 10 GUI).

**Fab package vs the shipped `production_files/`** (`findings.json` → `fab_diff`):
- Same 15 layers. KiCad 10 adds 5 user layers, renames the X2 file functions
  (`Copper,L1,Top,Signal` → `Copper,L1,Top`, `Other,Fab` → `AssemblyDrawing`), and
  uses Protel extensions.
- Same 64 pad flashes, 64 mask openings, 150.15 × 100.15 mm outline, and drill hits
  per size (16 × 1.8, 24 × 1.85, 12 × 3.03 NPTH, 4 × 4.0, 8 × 5.7).
- **Copper differs: the pours move from 1.075 mm to 0.500 mm from the edge.**
  kicad-cli keeps the stored fill; our `--check-zones` refill redraws it → SR-2309.
- Drill: shipped PTH + NPTH files; ours is one MixedPlating file, distinguishable
  only by X2 attributes.
- Origin: shipped gerbers/drill use the aux origin. Ours plot absolute coordinates
  while our pick-and-place uses the aux origin, so they don't share an origin.
- BOM: shipped xlsx (strict OOXML) has MPN + Mouser numbers. A BOM from the legacy
  sheet is header-only.
- Stackup: copper weight (140 µm) and finish (NiAu) exist only in the xlsx; the board
  file records thickness 2.5 mm.

**Not done:** ask 4 of SR-2296 (regenerate from netlist + BOM through the authoring
layer). With 6 connectors and 2 nets there is nothing for placement or sch_gd to
decide, so it would add a data point without adding signal. The IPC-D-356 netlist
xlsx is a second parity source that isn't used yet.
