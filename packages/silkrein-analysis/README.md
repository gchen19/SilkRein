# silkrein-analysis

Part of [SilkRein](https://github.com/gchen19/SilkRein), an MCP server that lets AI agents design, verify and
manufacture PCBs through KiCad 10. To use the server, install
[`silkrein`](https://pypi.org/project/silkrein/); it brings this package with it.

Checks and calculations over a design that change nothing in it: power, signal integrity, reliability and traceability.

| | |
|---|---|
| Import | `silkrein.analysis` |
| Layer | L1 |
| May import | core |
| Imported by | layout, em, fab, authoring and the server |

## Owns

Paths are below `src/silkrein/analysis/`, the same path each module had below
`kicad_mcp/kicad_mcp/` before the move.

* Power: PDN graph, solver, ampacity, AC PDN, power tree, sequencing and enable trees (`analysis.pdn*`, `power_tree`, `sequence`, `enable_tree`).
* Signal integrity without a field solver: impedance, lossy lines, IBIS models, eyes and reflections (`analysis.impedance`, `lossy_line`, `analysis.ibis*`).
* Layout rules derived from a design: classes, crosstalk, length, keep-outs, switcher rules, `.kicad_dru` output (`analysis.layout_rules*`), RF and antenna rules.
* Reliability: derating, FMEA, thermal, stencil, connector protection (`analysis.reliability*`, `derating`, `fmea`, `thermal*`).
* The spec's nets as a graph (`authoring.circuit_to_netgraph`).
* SPICE and simulation (`simulation`, `spice_*`), the matching-network synthesis (`authoring.matching_network`) and requirements traceability (`traceability/`).

## Does not own

Full-wave EM (em) and DRC itself (core). The stackup and closed-form line math that the spec model needs live in core so the spec can resolve a stackup without this package.

## Version

Its own, in `pyproject.toml`. It bumps only when this package changes; the `silkrein` bundle then bumps by at least as much and updates its `==` pin. Other packages depend on it with a compatible range (`~=`). Full rules: [`packages/VERSIONING.md`](https://github.com/gchen19/SilkRein/blob/main/packages/VERSIONING.md).

## Status

Started early by SR-3088 (step 4 of SR-3084), which moved what the openEMS package imports: the PDN chain (`analysis.pdn*`, `annotate`, `graph`, `power_tree`), `analysis.impedance`, the antenna rules and reference substrates, the coupling-model envelope (`analysis.xtalk_envelope`), the matching network and the E-series value helpers (`authoring.filter_synth_values`).

SR-3091 (step 7) moved what the layout code imports: the layout-rule derivation (`analysis.layout_rules*`), the AC PDN, the stencil review, the thermal via-field geometry and the spec's net graph (`authoring.circuit_to_netgraph`).

SR-3092 (step 8) moved the rest: the remaining `analysis` modules, `simulation`, the SPICE helpers (`spice_*`) and `traceability`. Every old `kicad_mcp` path is an alias of the moved module, importable until `kicad_mcp` is retired (#638).

The package map, the layer table and the rules for adding code are in
[`packages/README.md`](https://github.com/gchen19/SilkRein/blob/main/packages/README.md); `PACKAGE_RULES` in `.github/layer_ratchet.py` is the
authority on which module belongs here.
