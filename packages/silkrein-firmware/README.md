# silkrein-firmware

Part of [SilkRein](https://github.com/gchen19/SilkRein), an MCP server that lets AI agents design, verify and
manufacture PCBs through KiCad 10. To use the server, install
[`silkrein`](https://pypi.org/project/silkrein/); it brings this package with it.

The handoff from hardware to firmware: which MCU pin does what, and a Zephyr board definition from the schematic.

| | |
|---|---|
| Import | `silkrein.firmware` |
| Layer | L2 |
| May import | core, parts, schematic |
| Imported by | the server, and authoring (`pin_swaps`) |

## Owns

Paths are below `src/silkrein/firmware/`, the same path each module had below
`kicad_mcp/kicad_mcp/` before the move.

* Pin maps and pin functions, pinmux and its kinds, what a net reaches through a series part such as a damping resistor (`firmware.pin_*`, `pinmux*`, `series_walk`). `firmware.pin_swaps` says which pins two nets could trade and what that would break; it knows no geometry.
* Zephyr devicetree and board generation, bindings, peripherals, vendor and west files (`firmware.zephyr*`).
* What a GPIO line and a bus device are, read off the sheet with the evidence, once for the Zephyr and the Linux output (`firmware.sheet_facts`, `firmware.bus_devices`).
* The pin-function extraction bench, which scores an extraction with `check_pinmux`'s own reader (`extraction/pin_function_bench`).

## Does not own

The schematic itself (schematic) and part pin data (parts).

## Version

Its own, in `pyproject.toml`. It bumps only when this package changes; the `silkrein` bundle then bumps by at least as much and updates its `==` pin. Other packages depend on it with a compatible range (`~=`). Full rules: [`packages/VERSIONING.md`](https://github.com/gchen19/SilkRein/blob/main/packages/VERSIONING.md).

## Status

Moved by SR-3092 (step 8 of SR-3084). Every module listed above lives in `src/silkrein/firmware/`;
its old `kicad_mcp` path is an alias of the moved module, importable until `kicad_mcp` is retired (#638). The
pin-function tables (`firmware/pin_functions`) moved to parts in the same step.

The package map, the layer table and the rules for adding code are in
[`packages/README.md`](https://github.com/gchen19/SilkRein/blob/main/packages/README.md); `PACKAGE_RULES` in `.github/layer_ratchet.py` is the
authority on which module belongs here.
