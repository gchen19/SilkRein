# silkrein-core

Part of [SilkRein](https://github.com/gchen19/SilkRein), an MCP server that lets AI agents design, verify and
manufacture PCBs through KiCad 10. To use the server, install
[`silkrein`](https://pypi.org/project/silkrein/); it brings this package with it.

The foundation: reading and writing KiCad files, driving kicad-cli and a running KiCad, DRC, and the circuit and board spec model every other package builds on.

| | |
|---|---|
| Import | `silkrein.core` |
| Layer | L0 |
| May import | nothing (it is the bottom layer) |
| Imported by | every other package |

## Owns

Paths are below `src/silkrein/core/`, the same path each module had below
`kicad_mcp/kicad_mcp/` before the move.

* KiCad S-expression reading and writing (`sexpr`), and the `.kicad_pro` writer (`authoring.project_writer`).
* kicad-cli and KiCad itself: the CLI wrapper (`cli`), install discovery (`kicad_install`), IPC to a running PCB Editor (`ipc`), rendering (`rendering`), and KiCad's netlist of a schematic with the partition and name checks built on it (`authoring.netlist_partition`).
* DRC: running it, its severity overrides and the canonical form results are compared in (`drc*`); ERC severity (`erc_severity`).
* Board and schematic reading: board queries (`queries`), schematic reading (`schematic`, `legacy_schematic`), copper geometry and rasters, zone fill and refill (`zone_*`), NPTH layers, the board outline box (`board_outline`).
* The spec model: the board spec, its parser, validator, rules, density and fab profiles (`authoring.board_spec*`), the PCB spec model (`authoring.pcb.spec_model`), ratings and isolation tables.
* Stackups and the closed-form line math a controlled-impedance spec resolves with: the fab stackup catalog and its data, `analysis.tline`, `single_ended_line`, `line_models`, `board_stackup`, `impedance_width`, `diff_pair_impedance`.
* Small shared data and policy: the reset / enable net-name rule the placer and the schematic share (`control_nets`), what a net name means (`authoring.sch.net_roles`, read by the schematic and the board's test-point plan), the keep-out corridor rule (`keepout_corridor`), which keep-out zones stand open on disk for an `allow_nets` net and are shut for routers (`keepout_zone_flags`), the routing intent read back off a board's `.kicad_dru` (impedance widths and `allow_nets` corridors, `board_route_rules`), the enclosure spec model (`enclosure_spec`), the two-pad land table, fiducial geometry, 3D model scan and strip, lib-id and path policy, workspace and scratch directories, constraints.

## Does not own

Anything that decides a design: placing, routing, simulating, synthesizing or emitting a whole board or schematic belongs to a package above. Core may depend on no other `silkrein-*` package.

## Version

Its own, in `pyproject.toml`. It bumps only when this package changes; the `silkrein` bundle then bumps by at least as much and updates its `==` pin. Other packages depend on it with a compatible range (`~=`). Full rules: [`packages/VERSIONING.md`](https://github.com/gchen19/SilkRein/blob/main/packages/VERSIONING.md).

## Status

Filled by SR-3087 (step 3 of SR-3084), bottom-up, a batch of modules per PR, and complete: every core module lives under `src/silkrein/core/`, and its old `kicad_mcp` path is an alias. `ci_solver_job` is the one module deliberately held in `kicad_mcp/kicad_mcp/`, because it is run as a script by file path. `render_dir` was held for computing repo paths from its own location; SR-3092 moved it when fab's gerber renders needed it, and it now finds the repo root from its new place.

The package map, the layer table and the rules for adding code are in
[`packages/README.md`](https://github.com/gchen19/SilkRein/blob/main/packages/README.md); `PACKAGE_RULES` in `.github/layer_ratchet.py` is the
authority on which module belongs here.
