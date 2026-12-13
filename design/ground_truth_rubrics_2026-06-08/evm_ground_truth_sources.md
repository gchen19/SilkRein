# TI EVM reference designs — ground-truth calibration sources

The "EVM-calibrated" thresholds in the rubrics come from TI's own reference layouts
for each part. **Found, with exact lit numbers.** Caveat first, then the table.

## Caveat: TI does not publicly post Gerber/CAD for these EVMs

None of the three tool pages expose a downloadable Gerber/Altium/CAD zip (the
"Order & start development" section has only the board + the User's Guide). This is
normal for these older power EVMs — full design files are obtained by **requesting
them on the TI E2E forum** for the specific EVM (multiple precedents in the search:
TPSM84209EVM, TPS54622EVM-012, INA3221EVM all got Gerbers via E2E request).

The **public** ground truth is the EVM **User's Guide PDF**, which contains the
per-layer copper artwork, the schematic, the stackup, and the BOM — enough to
measure via-field counts, stitch pitch, plane coverage, and loop geometry off the
rendered layer figures (same render-and-measure we did on the datasheet snips).

## The three reference designs

| part (rubric) | EVM | board | User's Guide | layers | direct link |
|---|---|---|---|---|---|
| BQ25622 | **BQ25622EVM** | BMS050 | **SLUUCK2** (Rev A) | **4** (Top / Internal 1 / Internal 2 / Bottom) | https://www.ti.com/lit/pdf/SLUUCK2 |
| TPS25810 | **TPS25810EVM-745** | PWR745 | **SLVUAI0** (Rev A) | **2** | https://www.ti.com/lit/pdf/SLVUAI0 |
| TPS61235P | **TPS61236EVM-676** (evaluates TPS61235 w/ FB tied to VOUT) | PWR676 | **SLVUAD0** (Rev A) | (boost ref) | https://www.ti.com/lit/pdf/SLVUAD0 |

Tool pages: [BQ25622EVM](https://www.ti.com/tool/BQ25622EVM) ·
[TPS25810EVM-745](https://www.ti.com/tool/TPS25810EVM-745) ·
[TPS61236EVM-676](https://www.ti.com/tool/TPS61236EVM-676). Full design files (if
needed beyond the UG artwork): request on
[TI E2E](https://e2e.ti.com/) for the named EVM.

Note: BQ25622EVM (BMS050) is a **4-layer** board with explicit Top / Internal 1 /
Internal 2 / Bottom artwork — directly confirms the plan's §3.1 "BQ25622 is a
4-layer design" and is the calibration source for the under-IC via field and PGND
stitch thresholds.

## To populate the rubric thresholds

These three PDFs are TI public documents but must be **downloaded by the user** (the
fetch path here can't save the binary). Once any of them is in the folder, the
render-and-measure pass is mechanical:

1. `pdftoppm` the layer-artwork pages to PNG (as done for the datasheet snips).
2. Measure, per layer: under-IC via-field count + pitch, plane↔plane stitch-via
   spacing, hot-loop cap-to-pin geometry, power-trace widths, copper coverage.
3. Write the measured values into the `"EVM-calibrated"` fields in
   `bq25622.json` / `tps25810.json` / `tps61235p.json`, tagged `threshold_source: evm`.

The BOM in each UG also pins the real component sizes (cap case sizes, inductor
footprint) that the recipe `companions` should match.
