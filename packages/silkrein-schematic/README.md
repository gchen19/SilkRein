# silkrein-schematic

Part of [SilkRein](https://github.com/gchen19/SilkRein), an MCP server that lets AI agents design, verify and
manufacture PCBs through KiCad 10. To use the server, install
[`silkrein`](https://pypi.org/project/silkrein/); it brings this package with it.

The schematic engine: laying a circuit out as a legible KiCad schematic, and editing existing schematics.

| | |
|---|---|
| Import | `silkrein.schematic` |
| Layer | L2 |
| May import | core, parts |
| Imported by | authoring and the server (the layer table also allows firmware, which no longer uses it) |

## Owns

Everything below lives in `src/silkrein/schematic/`, at the path it had below
`kicad_mcp/kicad_mcp/`.

* Schematic generation: `authoring.sch` and the sch_gd placement and legibility engine (`authoring.sch_gd`), the trace solver, the schematic writer and extractor.
* The schematic edit tools: edit, rename (net, power, project), splice, refine, inspect, hierarchical edits (`schematic_*`).
* The part-position lock that keeps hand edits across rebuilds (`authoring.lockfile`), and the subsystem and role inference the sheet partitioner runs (`authoring.subsystem_inference`, `authoring.role_inference`).

## Does not own

Reading a schematic file (core), part symbols themselves (parts), and the board (layout).

## Version

Its own, in `pyproject.toml`. It bumps only when this package changes; the `silkrein` bundle then bumps by at least as much and updates its `==` pin. Other packages depend on it with a compatible range (`~=`). Full rules: [`packages/VERSIONING.md`](https://github.com/gchen19/SilkRein/blob/main/packages/VERSIONING.md).

## Status

Moved by SR-3090 (step 6 of SR-3084): `authoring.sch`, `authoring.sch_gd`, `authoring.trace_solver`, the schematic writer and extractor, the lock file, subsystem and role inference, and the `schematic_*` edit tools, 313 modules in all. The part modules the engine reads went to parts first (SR-3198), and the engine's last imports of other packages were cut before the move (SR-3205). The old `kicad_mcp.*` names are aliases of the moved modules; the nine package `__init__` files stay real packages that re-export the same names, so the Layer-2 motifs register once and in the same order. `authoring.sch_gd.pcb_to_spec` stays in authoring: it reads a routed board back into a spec through the router's KRT parser. The golden and corpus readers find the repo's `kicad_mcp/tests/` by walking up from the module, since a fixed `parents[N]` no longer lands there.

The package map, the layer table and the rules for adding code are in
[`packages/README.md`](https://github.com/gchen19/SilkRein/blob/main/packages/README.md); `PACKAGE_RULES` in `.github/layer_ratchet.py` is the
authority on which module belongs here.
