# silkrein-layout

Part of [SilkRein](https://github.com/gchen19/SilkRein), an MCP server that lets AI agents design, verify and
manufacture PCBs through KiCad 10. To use the server, install
[`silkrein`](https://pypi.org/project/silkrein/); it brings this package with it.

The board: emitting a `.kicad_pcb` from a spec, placing parts, and the board-craft passes around routing.

| | |
|---|---|
| Import | `silkrein.layout` |
| Layer | L2 |
| May import | core, parts, analysis, route |
| Imported by | fab, authoring and the server |

## Owns

Moved modules keep their old path below `kicad_mcp/kicad_mcp/`, now below
`src/silkrein/layout/`.

* Board emission (`authoring.pcb.board_emit`, `sexpr_emit`, outline, fab layer, silk labels) and the legacy `authoring.pcb_writer` facade.
* Placement: the board placer and its stages, decoupling-cap and crystal seating, BGA escape, placement checks (`authoring.pcb.placer_*`, `placement_*`, `decap_*`, `bga_escape*`).
* Board craft: stitching, copper, clearance rules, courtyards, pad clashes, DFT, schematic-to-board sync and parity.
* Layout recipes and their bundled library (`authoring.recipes/`, data in `authoring/recipes/library/`), and the datasheet layout-considerations grade (`authoring.recipes.considerations_report`).
* The net classes and clearances the board carries (`authoring.net_settings`, `netclass_fit`, `isolation_rules`, `_net_taxonomy`).

## Does not own

The PCB spec model and its parser (core and parts), routing (route) and fab outputs (fab).

## Version

Its own, in `pyproject.toml`. It bumps only when this package changes; the `silkrein` bundle then bumps by at least as much and updates its `==` pin. Other packages depend on it with a compatible range (`~=`). Full rules: [`packages/VERSIONING.md`](https://github.com/gchen19/SilkRein/blob/main/packages/VERSIONING.md).

## Status

Moved by SR-3091 (step 7 of SR-3084): `authoring/pcb/`, `authoring/recipes/` (with the recipe library), `authoring/pcb_writer` and the net-settings modules, 108 modules. Each old name under `kicad_mcp/kicad_mcp/` is an alias of the moved module, and the two packages re-export their names.

Not here: the best-of-N placement sweeps, the recipe extractor and the toy boards (`authoring.recipes.place_best`, `place_nuisance`, `recipe_extractor`, `authoring.pcb.toys`). They drive the whole `build_project`, so step 8 (SR-3092) moved them to `silkrein-authoring`.

The package map, the layer table and the rules for adding code are in
[`packages/README.md`](https://github.com/gchen19/SilkRein/blob/main/packages/README.md); `PACKAGE_RULES` in `.github/layer_ratchet.py` is the
authority on which module belongs here.
