# silkrein-parts

Part of [SilkRein](https://github.com/gchen19/SilkRein), an MCP server that lets AI agents design, verify and
manufacture PCBs through KiCad 10. To use the server, install
[`silkrein`](https://pypi.org/project/silkrein/); it brings this package with it.

Everything about a single part: its footprint, symbol, 3D model and datasheet, and finding or generating them.

| | |
|---|---|
| Import | `silkrein.parts` |
| Layer | L1 |
| May import | core |
| Imported by | schematic, layout, em, firmware, fab, authoring and the server |

## Owns

Paths are below `src/silkrein/parts/`, the same path each module had below
`kicad_mcp/kicad_mcp/` before the move.

* Footprint and symbol generation and libraries (`footprints/`, `symbols/`, `connectors/`, `library_server/`).
* Part generation from datasheets and the part corpus (`extraction/`, `datasheets/`, `corpus/`).
* 3D models (`threed/`, apart from the model scan and strip core owns).
* Resolving a spec's parts: footprint, symbol and MPN resolvers, Mouser sourcing, symbol libraries, pin roles, the symbol catalog (`authoring.*_resolver`, `authoring.mouser_sourcing`, `authoring.sch.pin_roles`, `authoring.sch.symbol_catalog`).
* The footprint catalog and registry, static bodies, and the spec parser that checks parts against them (`authoring.pcb.footprint_*`, `authoring.pcb.spec_parse`).

## Does not own

Where a part goes on a board (layout) or in a schematic (schematic), and BOM and fab outputs (fab).

## Version

Its own, in `pyproject.toml`. It bumps only when this package changes; the `silkrein` bundle then bumps by at least as much and updates its `==` pin. Other packages depend on it with a compatible range (`~=`). Full rules: [`packages/VERSIONING.md`](https://github.com/gchen19/SilkRein/blob/main/packages/VERSIONING.md).

## Status

Started early by SR-3088 (step 4 of SR-3084), which moved the chip-antenna catalog (`footprints.antenna_catalog`) and its data because the openEMS package reads it.

SR-3090 (step 6) moved the 30 modules the schematic engine imports, so that `silkrein-schematic` can depend on them:

* `authoring.library_footprint`, `authoring.symbol_lib`, `authoring.symbol_text`, `authoring.sch.pin_roles`;
* `authoring.pcb.footprint_catalog`, `footprint_registry`, `spec_parse`, `static_bodies`;
* `footprints.*`: the backends (`backends`, `digikey`, `digikey_parametric`, `kicad_builtin`, `mouser`), `adopted`, `library`, `parse`, `supply_cassette`, `vendor_aliases` and the `triage*` modules;
* `symbols.banking`, `derived`, `generators`, `layout`, `library_text`;
* `authoring.pcb.pin_pad_map`, a footprint's pin-to-pad numbers (with KiCad's spice library lookup, now in `authoring.symbol_lib`).

SR-3091 (step 7) moved the symbol catalog (`authoring.sch.symbol_catalog`) out of `silkrein-schematic`, because the board's decap inference reads it too. It also moved what the layout code imports: the 3D body generators, model index, attach and height lookups (`threed.attach`, `bodies`, `generate`, `heights`, `index`, `resolve`, `solids`) and the KLC silk marks (`footprints.klc_marks`).

Step 8 (SR-3092) moved the rest, including the pin-function tables (`firmware/pin_functions`). Every old `kicad_mcp` path is an alias of the moved module, importable until `kicad_mcp` is retired (#638).

The package map, the layer table and the rules for adding code are in
[`packages/README.md`](https://github.com/gchen19/SilkRein/blob/main/packages/README.md); `PACKAGE_RULES` in `.github/layer_ratchet.py` is the
authority on which module belongs here.
