# silkrein-em

Part of [SilkRein](https://github.com/gchen19/SilkRein), an MCP server that lets AI agents design, verify and
manufacture PCBs through KiCad 10. To use the server, install
[`silkrein`](https://pypi.org/project/silkrein/); it brings this package with it.

Full-wave electromagnetic simulation with openEMS, and antenna synthesis on top of it.

| | |
|---|---|
| Import | `silkrein.em` |
| Layer | L2 |
| May import | core, parts, analysis |
| Imported by | authoring and the server |

## Owns

Everything below lives in `src/silkrein/em/openems/` (it was `kicad_mcp/kicad_mcp/openems/`).

* Board export to an openEMS model: geometry, mesh, ports, conductor and dielectric models (`openems.export*`, `mesh`, `ports`, `conductor_*`, `debye`).
* Running the solver and reading S-parameters, far fields and crosstalk (`openems.run*`, `sparams`, `farfield`, `xtalk`, `solve_lock`).
* Antenna synthesis and gating: inverted-F and chip antennas, matching, return paths (`openems.ifa*`, `chip_*`, `antenna_gate`, `return_path`).

## Does not own

Closed-form impedance and SI (analysis), the stackup itself (core) and the chip-antenna catalogue (parts).

## Version

Its own, in `pyproject.toml`. It bumps only when this package changes; the `silkrein` bundle then bumps by at least as much and updates its `==` pin. Other packages depend on it with a compatible range (`~=`). Full rules: [`packages/VERSIONING.md`](https://github.com/gchen19/SilkRein/blob/main/packages/VERSIONING.md).

## Status

Moved by SR-3088 (step 4 of SR-3084): all of `kicad_mcp/kicad_mcp/openems/` and the chip-antenna calibration data (`footprints/data/chip_antenna_calibration.json`). The old `kicad_mcp.openems.*` names are aliases of the moved modules, and `kicad_mcp/openems/__init__.py` stays a real package that re-exports the same names, so `kicad_mcp.openems.<module>` keeps resolving to the moved file. See `kicad_mcp/docs/antenna_workflow.md` for how the antenna tools are used.

The package map, the layer table and the rules for adding code are in
[`packages/README.md`](https://github.com/gchen19/SilkRein/blob/main/packages/README.md); `PACKAGE_RULES` in `.github/layer_ratchet.py` is the
authority on which module belongs here.
