# two_stage_lpf fab bundle

Generated at **2026-04-22T19:53:22+00:00** by 10.0.1 via `kicad_mcp.manufacturing.export_fab_package`.

## Source files

- Schematic: `~/SilkRoute/kicad_mcp/examples/phase_8/two_stage_lpf.kicad_sch`
- PCB: `~/SilkRoute/kicad_mcp/examples/phase_8/two_stage_lpf.kicad_pcb`

## Contents

### `gerbers` — 13 files

Copper / soldermask / silkscreen / fab / edge-cut layers in Gerber RS-274X format. Every layer the board carries, one file per layer.

- `gerbers/two_stage_lpf-B_Courtyard.gbr` (0.4 KB)
- `gerbers/two_stage_lpf-B_Cu.gbl` (0.5 KB)
- `gerbers/two_stage_lpf-B_Fab.gbr` (0.4 KB)
- `gerbers/two_stage_lpf-B_Mask.gbs` (0.5 KB)
- `gerbers/two_stage_lpf-B_Silkscreen.gbo` (0.4 KB)
- `gerbers/two_stage_lpf-Edge_Cuts.gm1` (0.6 KB)
- `gerbers/two_stage_lpf-F_Courtyard.gbr` (0.4 KB)
- `gerbers/two_stage_lpf-F_Cu.gtl` (2.1 KB)
- `gerbers/two_stage_lpf-F_Fab.gbr` (8.2 KB)
- `gerbers/two_stage_lpf-F_Mask.gts` (1.4 KB)
- `gerbers/two_stage_lpf-F_Silkscreen.gto` (4.5 KB)
- `gerbers/two_stage_lpf-Margin.gbr` (0.4 KB)
- `gerbers/two_stage_lpf-job.gbrjob` (2.5 KB)

### `drill` — 1 file

Excellon-format drill files for plated and non-plated holes, plus a human-readable drill map if emitted.

- `drill/two_stage_lpf.drl` (0.3 KB)

### `pos` — 1 file

Pick-and-place CSV with X/Y/rotation/layer per component. mm units, drill-file origin, DNP parts excluded.

- `pick_and_place.csv` (0.3 KB)

### `bom` — 1 file

Bill of materials. Vendor variants (jlcpcb.csv / lcsc.csv) match each vendor's upload column layout; raw.csv is the KiCad default.

- `bom.jlcpcb.csv` (0.1 KB)

### `pdf` — 2 files

Schematic + PCB drawing PDFs for human review. PCB pages include Edge.Cuts on every layer for context.

- `pcb.pdf` (24.1 KB)
- `schematic.pdf` (28.4 KB)

### `meta` — 1 file

Bundle metadata: manifest.json carries a per-file SHA-256 so reruns can be byte-diffed (modulo KiCad's embedded timestamps). README.md is this file.

- `manifest.json` (3.8 KB)

_See `manifest.json` for machine-readable per-file SHA-256 hashes._
