# silkrein-authoring

Part of [SilkRein](https://github.com/gchen19/SilkRein), an MCP server that lets AI agents design, verify and
manufacture PCBs through KiCad 10. To use the server, install
[`silkrein`](https://pypi.org/project/silkrein/); it brings this package with it.

Turning a circuit spec into a whole project: `build_project` and the stages it runs, plus design synthesis and review.

| | |
|---|---|
| Import | `silkrein.authoring` |
| Layer | L3 |
| May import | core, parts, analysis, route, schematic, layout, em, firmware, fab |
| Imported by | the server |

## Owns

Paths are below `src/silkrein/authoring/`, the same path each module had below
`kicad_mcp/kicad_mcp/` before the move.

* `build_project` and its stages (`authoring.project_builder` and the rest of `authoring/` that no lower package claims): emission order, the lock file, build warnings, net taxonomy, pour gates.
* Design synthesis: circuit to spec, the design architect and orchestrator, filter synthesis, distributed elements, templates.
* The board toys and the recipe searches that run whole builds (`authoring/pcb/toys`,
  `authoring/recipes/place_best`, `place_nuisance`, `recipe_extractor`) and turning a
  board back into a spec (`authoring/sch_gd/pcb_to_spec`).
* MCU pin swaps scored on the placed board (`authoring/pin_swaps`): firmware's pin rules against layout's ratsnest.
* Design review (`review/`) and making a detached board's `.kicad_pro` from a fab profile (`project_file`).

## Does not own

Any single domain's engine: those are the L2 packages it calls.

## Version

Its own, in `pyproject.toml`. It bumps only when this package changes; the `silkrein` bundle then bumps by at least as much and updates its `==` pin. Other packages depend on it with a compatible range (`~=`). Full rules: [`packages/VERSIONING.md`](https://github.com/gchen19/SilkRein/blob/main/packages/VERSIONING.md).

## Status

Moved by SR-3092 (step 8 of SR-3084). Every module listed above lives in
`src/silkrein/authoring/`; its old `kicad_mcp` path is an alias of the moved module,
importable until `kicad_mcp` is retired (#638). `kicad_mcp.authoring`, `kicad_mcp.authoring.templates` and
`kicad_mcp.review` stay real packages that re-export the moved ones, and a name set on
them (a monkeypatch) is set on the moved package too.
Run them as `python -m silkrein.authoring.review` and `python -m silkrein.authoring.review.calibration_run`.

The package map, the layer table and the rules for adding code are in
[`packages/README.md`](https://github.com/gchen19/SilkRein/blob/main/packages/README.md); `PACKAGE_RULES` in `.github/layer_ratchet.py` is the
authority on which module belongs here.
