# silkrein-route

Part of [SilkRein](https://github.com/gchen19/SilkRein), an MCP server that lets AI agents design, verify and
manufacture PCBs through KiCad 10. To use the server, install
[`silkrein`](https://pypi.org/project/silkrein/); it brings this package with it.

Routing a placed board: the autorouters, the orchestration around them, and fanout.

| | |
|---|---|
| Import | `silkrein.route` |
| Layer | L1 |
| May import | core |
| Imported by | layout, authoring and the server |

## Owns

Unless a path says otherwise, everything below lives in `src/silkrein/route/autorouter/` (it was `kicad_mcp/kicad_mcp/autorouter/`).

* The Freerouting backend: DSN export, the CLI invocation, its budget and watchdog (`autorouter.freerouting`, `dsn*`, `fr_*`).
* KiCadRoutingTools (`autorouter.krt_*`) and the cooperative router, the `engine=` choice and `best` (`autorouter.engines`, `orchestrator`, `cooperative`).
* SilkRein's own scripts on KiCadRoutingTools' engine (`autorouter/krt_tools/`): plane stitching, fine-pitch plane escape, orphan-stub pruning and the dogbone fanout. They run with that project's Python and reach it through one file, `krt_adapter.py`, which lists every name they use. After an update of KiCadRoutingTools, run that file as a script: it says what no longer fits.
* Fanout, per-net finish, residual routing, neck and via repair, length matching, diff pairs, planes and pour confirmation.
* External routers (`autorouter.external`, `external_arm`): the built-in `topola`, `gridless` and `trouting` specs (`BUILTIN_SPECS`) and any declared in the JSON file named by `$SILKREIN_ROUTERS`. Each is an `engine=` of its own, found through its env vars and never downloaded; `router_backends` lists them.
* The board's own routing constraints (`autorouter.board_constraints`): `orchestrator.autoroute` reads the impedance widths, `allow_nets` keep-out corridors and isolation rules a caller leaves `None` off the board's `.kicad_dru` / `.kicad_pro`, so every caller routes under them (pass `[]` for none).
* Two-stage pipelines (`autorouter.hybrid`, `HYBRIDS`): engine A routes, A's error nets are ripped, engine B finishes around A's locked copper (`trouting_then_krt`, `trouting_then_fr`, `fr_then_trouting`, ...). `best` runs `DEFAULT_BEST_ARMS` (`engines.py`: `freerouting`, `krt`, `krt_then_fr`, `trouting`, `trouting_then_krt`); the rest join through `best_arms`.
* The routing intent (`intent*.py`), the one table of router dials (`dials.py`) and the channel that carries them to each router (`router_settings.py`, `autorouter.trouting_launch`).
* Why a routed board is not clean (`explain.py`, `explain_errors.py`), the step that gives a starved pad one more joint to its pour (`pad_spokes.py`), the comparison of drawn mask openings (`mask_bridges.py`), the record beside each routed board (`run_record.py`) and the capped loop of intent patches (`patch_loop.py`).
* Routability checks and the routing verdict (`autorouter.routability*`, `route_verdict`).

## Does not own

Placement and BGA escape planning (layout), the DRC verdict itself (core), and the impedance, PDN and net-class models (analysis). Provisioning the Freerouting jar and the KRT submodule are repo scripts under `.github/`.

## Version

Its own, in `pyproject.toml`. It bumps only when this package changes; the `silkrein` bundle then bumps by at least as much and updates its `==` pin. Other packages depend on it with a compatible range (`~=`). Full rules: [`packages/VERSIONING.md`](https://github.com/gchen19/SilkRein/blob/main/packages/VERSIONING.md).

## Status

Moved by SR-3089 (step 5 of SR-3084): all of `kicad_mcp/kicad_mcp/autorouter/`. The old `kicad_mcp.autorouter.*` names are aliases of the moved modules, and `kicad_mcp/autorouter/__init__.py` stays a real package that re-exports the same names, so `kicad_mcp.autorouter.<module>` keeps resolving to the moved file and the backend registry is filled once. The router reads layout's BGA escape plan through core's `escape_plan` interface and the SR-1895 net-class floor rule from core's `netclass_floors` (SR-3191). Length matching reads its models from core (`silkrein.core.analysis.length_match`, `pdn_parse`), so the package imports nothing but core: `layer_ratchet.py --report` shows no crossing left.

The package map, the layer table and the rules for adding code are in
[`packages/README.md`](https://github.com/gchen19/SilkRein/blob/main/packages/README.md); `PACKAGE_RULES` in `.github/layer_ratchet.py` is the
authority on which module belongs here.
