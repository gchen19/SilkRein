# solar_charger fabrication outputs

The Gerber, drill, job and placement files here (`*.g*`, `*.drl`, `*-drl_map.gbr`, `*.gbrjob`, `*.pos`, `solar_charger-all-pos.csv`) were exported from the current `solar_charger.kicad_pcb` with KiCad 10.0.9, using the board's own plot settings (#393).

`solar_charger-all-pos.xlsx` is from an **older revision** of the board, exported with KiCad 9.0.2. It does not match the current board: R37, for one, is at y = −107.75 mm there instead of −108.95 mm. kicad-cli cannot write this format. Use `solar_charger-all-pos.csv` for the current placement.

`BOM.csv` agrees with the current schematic.
