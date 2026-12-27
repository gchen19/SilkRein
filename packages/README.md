# SilkRein packages

SilkRein is one repo and one MCP server, built from eleven Python distributions in
this directory. They form a uv workspace (root `pyproject.toml`, `uv.lock`). Each one
has its own version. The `silkrein` distribution is the bundle: it is the MCP server,
and its version is the release version.

Every package's code has moved here (epic SR-3084); the MCP server runs from
`silkrein.server`. `kicad_mcp/kicad_mcp/` keeps an alias at each old module path, and
a re-exporting package at each old package path, so `kicad_mcp.<path>` still imports
the moved code. That folder is being retired, starting in 0.2.0 (#638); nothing here needs it. One module is held there on purpose (`ci_solver_job`,
run as a script by file path); `silkrein-core`'s README says why.

## The layers

```
L4  silkrein (the MCP server: the bundle)
      |
L3  silkrein-authoring
      |
L2  silkrein-schematic   silkrein-layout   silkrein-em   silkrein-firmware   silkrein-fab
      |
L1  silkrein-parts   silkrein-analysis   silkrein-route
      |
L0  silkrein-core
```

A package imports only packages in lower layers, and only along the edges below.
Two L2 packages sit on another L2 package: firmware on schematic, and fab on layout.
Imports inside function bodies count too, because once the packages install
separately such an import fails at call time.

| Distribution | Import | Layer | Owns | May import |
|---|---|---|---|---|
| [`silkrein-core`](silkrein-core/README.md) | `silkrein.core` | L0 | KiCad file I/O, kicad-cli, DRC, IPC, the circuit and board spec model, stackup math, board parsing | nothing |
| [`silkrein-parts`](silkrein-parts/README.md) | `silkrein.parts` | L1 | footprints, symbols, connectors, 3D models, datasheets, part generation, part resolvers and sourcing | core |
| [`silkrein-analysis`](silkrein-analysis/README.md) | `silkrein.analysis` | L1 | PDN, impedance, IBIS, SPICE, layout-rule derivation, reliability, thermal, traceability | core |
| [`silkrein-route`](silkrein-route/README.md) | `silkrein.route` | L1 | the autorouters (Freerouting, KiCadRoutingTools, cooperative) and fanout | core |
| [`silkrein-schematic`](silkrein-schematic/README.md) | `silkrein.schematic` | L2 | the schematic engine (sch, sch_gd, trace solver) and the schematic edit tools | core, parts |
| [`silkrein-layout`](silkrein-layout/README.md) | `silkrein.layout` | L2 | board emission, placement, BGA escape, board craft, layout recipes | core, parts, analysis, route |
| [`silkrein-em`](silkrein-em/README.md) | `silkrein.em` | L2 | openEMS simulation and antenna synthesis | core, parts, analysis |
| [`silkrein-firmware`](silkrein-firmware/README.md) | `silkrein.firmware` | L2 | firmware handoff: pin maps, pinmux, Zephyr devicetree | core, parts, schematic |
| [`silkrein-fab`](silkrein-fab/README.md) | `silkrein.fab` | L2 | fab outputs, gerber inspection, fab DRC, copper balance, enclosures, quoting, panels, impedance coupons, isolation-spacing evidence | core, parts, analysis, layout |
| [`silkrein-authoring`](silkrein-authoring/README.md) | `silkrein.authoring` | L3 | `build_project` and its stages, design synthesis, templates, review | every package below it |
| [`silkrein`](silkrein/README.md) | `silkrein.server` | L4 | the MCP server: tools, tool profiles, provenance, call log, release manifest | every other package |

The rule itself is code, not this table: `LAYERS`, `ALLOWED` and `PACKAGE_RULES` in
`.github/layer_ratchet.py`. If the two ever disagree, the script is right and this page
is stale.

## Versions

Each package versions on its own; the bundle moves with all of them. In short:

* **A package version** versions that package's Python API. It bumps only when that
  package changes.
* **The release version** is the `silkrein` bundle's. It versions what an MCP client
  sees: the tool surface and the exact set of packages behind it. A user of the server
  only ever needs this number; `server_info` reports it with every package's version.
* **The release bumps whenever any package bumps, by at least as much.** A package's
  breaking change (a minor while 0.x) makes the release a minor; a package patch makes
  it at least a patch. A removed or renamed tool is a release minor on its own.
* **The bundle pins every package with `==`**, so one release names one set of
  packages. Packages depend on each other with compatible ranges
  (`silkrein-core ~= 0.0.3`).
* **`kicad-mcp` carries the release version** while it exists.
* Bumps happen in a release PR, not in feature PRs.

The full rules, with the bump table and what CI checks, are in
[`VERSIONING.md`](VERSIONING.md).

## Where a module lives

* Moved code lives at `packages/silkrein-<name>/src/silkrein/<name>/` and keeps its
  old path below the package: `kicad_mcp/authoring/ratings.py` became
  `silkrein/core/authoring/ratings.py`.
* The old `kicad_mcp` name stays importable until that folder is retired (#638). The legacy file becomes a
  one-line alias that hands back the moved module, so both names are the same module
  object and a monkeypatch through either patches both.
* Nothing is left to move: `kicad_mcp/kicad_mcp/` holds only the aliases and `ci_solver_job`.
* To ask which package a module belongs to, moved or not:

      kicad_mcp/.venv/bin/python .github/layer_ratchet.py --which kicad_mcp.authoring.pcb_writer

## Adding or moving code

* **A new top-level module needs a `PACKAGE_RULES` entry**, or the layer check fails.
  A new file inside an existing directory inherits that directory's package.
* **Import only from packages yours may use.** When a lower package needs something
  from a higher one, pass it in or put an interface in the lower package.
* **Moved code may not import `kicad_mcp`.** That is why modules move bottom-up: a
  module moves once everything it imports has moved below it.
* **Declare what you import.** A third-party import at module level goes in that package's
  `dependencies`; one inside a function that has a fallback goes in an extra, which the
  bundle repeats. `kicad_mcp/tests/test_packages_stand_alone_638.py` checks both, and
  `.github/check_standalone_install.py` starts the server from the built wheels alone.
* **Data read at runtime goes in the wheel.** Declare it under
  `[tool.setuptools.package-data]` in the package's `pyproject.toml`, as core does for
  the fab stackup catalog.
* **After changing a dependency, run `uv lock` and commit `uv.lock`.**

## What CI checks

| Check | Fails when |
|---|---|
| `.github/layer_ratchet.py` | any package-to-package crossing count rises over the merge base, or a product module has no package |
| `.github/version_ratchet.py` | a version goes down, a package bumps without the release, a `==` pin is wrong, a dependency breaks the layer table, or `kicad-mcp` differs from the release |
| `uv lock --check` (lint job) | `uv.lock` is stale |

`layer_ratchet.py --report` lists the crossings that are left; since step 8 of SR-3084 there
are none, so any new crossing fails CI.
