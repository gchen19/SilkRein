# silkrein-fab

Part of [SilkRein](https://github.com/gchen19/SilkRein), an MCP server that lets AI agents design, verify and
manufacture PCBs through KiCad 10. To use the server, install
[`silkrein`](https://pypi.org/project/silkrein/); it brings this package with it.

Getting a finished board made: fabrication outputs, checking them, and the mechanical and cost side.

| | |
|---|---|
| Import | `silkrein.fab` |
| Layer | L2 |
| May import | core, parts, analysis, layout |
| Imported by | authoring and the server |

## Owns

Paths are below `src/silkrein/fab/`, the same path each module had below
`kicad_mcp/kicad_mcp/` before the move.

* The fab package export: gerbers, drill, pick-and-place, BOM, PDFs, STEP, manifest (`manufacturing`).
* Fab checks and drawings: fab DRC, DNP, stackup output, interchange formats, gerber inspection (`fab_*`, `gerber_inspect`).
* Copper thieving and balance (`copper_thieving*`, `copper_balance`).
* Enclosures (`enclosure*`) and quoting from board houses (`quoting/`).
* Panels, their coupons and project files, impedance coupons, and the isolation-spacing
  evidence the bundle ships (`authoring/panelize`, `authoring/panel_coupons`,
  `authoring/panel_project`, `authoring/impedance_coupon`, `authoring/spacing_evidence`).

## Does not own

The fab stackup catalog (core, because the spec model resolves stackups from it) and the board itself (layout).
The antenna gate's verdict check is EM's: `export_fab_package` takes it as `antenna_checker`.

## Version

Its own, in `pyproject.toml`. It bumps only when this package changes; the `silkrein` bundle then bumps by at least as much and updates its `==` pin. Other packages depend on it with a compatible range (`~=`). Full rules: [`packages/VERSIONING.md`](https://github.com/gchen19/SilkRein/blob/main/packages/VERSIONING.md).

## Status

Moved by SR-3092 (step 8 of SR-3084). Every module listed above lives in `src/silkrein/fab/`;
its old `kicad_mcp` path is an alias of the moved module, importable until `kicad_mcp` is retired (#638).

The package map, the layer table and the rules for adding code are in
[`packages/README.md`](https://github.com/gchen19/SilkRein/blob/main/packages/README.md); `PACKAGE_RULES` in `.github/layer_ratchet.py` is the
authority on which module belongs here.
