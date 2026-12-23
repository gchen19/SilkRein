# Third-Party Notices

This file lists upstream open-source projects whose ideas or code were
ported into kicad_mcp. Per-helper attribution is also kept inline in
the ported source files.

## tscircuit/schematic-trace-solver

- Project: https://github.com/tscircuit/schematic-trace-solver
- License: MIT
- Used in: `kicad_mcp/kicad_mcp/authoring/trace_solver/`

The Phase 4d trace-solver pipeline (MST connection-pair grouping,
elbow-variant trace generation, parallel-shift, smart label
placement, cleanup) is a Python port of the staged-solver
architecture from `schematic-trace-solver`. The MIT statement at
the project level (per https://tscircuit.com/ FAQ — "tscircuit is
under the same permissive MIT license as Node.js, React, and
thousands of other popular projects") is treated as authoritative.
The repo's own `LICENSE` file is MIT.

Specific algorithms ported:

- `lib/solvers/MspConnectionPairSolver/getMspConnectionPairsFromPins.ts`
  → `mst_pair_solver.solve_mst_pairs` (Phase 4d-trace-1)
- `lib/solvers/SchematicTraceLinesSolver/SchematicTraceSingleLineSolver/generateElbowVariants.ts`
  → `trace_lines_emitter._generate_elbow_variants` (Phase 4d-trace-2)

The Python ports re-implement the algorithms idiomatically rather
than line-by-line transliterating the TypeScript — graph structures
use NetworkX, geometry helpers reuse our existing
`_segment_crosses_bbox` / pin-anchor types. Attribution is kept in
the docstring of each ported function plus this file.

## pybis2spice test corpus (public IBIS sample files)

- Project: https://github.com/kamratia1/pybis2spice (directory `test/ibis/`)
- License: MIT (Copyright (c) 2021 Kishan Amratia)
- Used in: `kicad_mcp/tests/data/ibis/public/` (test data only, SR-2636)

Ten IBIS sample files redistributed byte-for-byte; each states in its own
`[Copyright]` keyword that no copyright is claimed ("None - public sample",
"Public Sample", "None"). The file list, the upstream commit, and the MIT
text are in `kicad_mcp/tests/data/ibis/public/PROVENANCE.txt`.


## KiCadRoutingTools

- Project: https://github.com/drandyhaas/KiCadRoutingTools
- License: MIT (Copyright (c) 2026 drandyhaas)
- Used as: an optional git submodule at `references/KiCadRoutingTools`, which
  points at a fork (`gchen19/KiCadRoutingTools-silkroute`). Its files are not
  part of this source tree; a recursive clone fetches them, and they keep
  their own `LICENSE`.
- Derived test data: the held-out specs under
  `kicad_mcp/tests/datasets/held_out/` were extracted from boards in its
  benchmark corpus (each fixture's `provenance.json` names the source board).

## KiCad demo projects

- Source: the `demos/` directory of KiCad's source tree,
  https://gitlab.com/kicad/code/kicad. KiCad's `LICENSE.README` puts
  "All the demo files provided in demos/*" under **CC BY-SA 4.0**
  (https://creativecommons.org/licenses/by-sa/4.0/). Several demos were
  contributed with a licence file of their own; where one exists it is listed
  below and the derived files follow it.
- Used in (test data only), as circuit specs (part references, values and
  nets) carved from the demo schematics, the experiment runs built from them,
  and project symbol libraries:
  - `experiments/sealed_large_1777/fixtures/` (each fixture's
    `provenance.json` names the demo and sheet), and the runs, renders and
    judging stimuli under `experiments/arm_e_1814/` and
    `experiments/mechanics_bench_1852/` that were built from those fixtures;
  - `experiments/hier_corpus_157/corpus/` (one whole-project spec per
    hierarchical demo; each `provenance.json` names the demo, its licence and
    its sheet files);
  - `kicad_mcp/tests/fixtures/demo_regen/` (the `ecc83` and `pic_programmer`
    demos);
  - `kicad_mcp/tests/datasets/held_out/` `interf_u`, `sonde_u` and `kit`
    (the `interf_u`, `sonde xilinx` and `kit-dev-coldfire-xilinx_5213`
    demos, by way of the KiCadRoutingTools benchmark corpus).

| demo (fixture prefix) | author | licence of the derived files |
|---|---|---|
| `complex_hierarchy`, `video`, `multichannel`, `ecc83`, `pic_programmer`, `interf_u`, `sonde xilinx`, `kit-dev-coldfire-xilinx_5213` | the KiCad project | CC BY-SA 4.0 (KiCad `LICENSE.README`) |
| `vme-wren` (`vme_wren_*`) | CERN (BE-CEM) | CC BY-SA 4.0 (KiCad `LICENSE.README`) |
| `openair-max` (`one_air_max_*`) | AirGradient | CC BY-SA 4.0 (demo `LICENSE.txt`) |
| `cm5_minima` (`cm5_minima_*`) | Pierluigi Colangeli | CERN-OHL-S v2 (demo `LICENSE.txt`), https://ohwr.org/cern_ohl_s_v2.txt |
| `royalblue54L_feather` (`royalblue54l_feather_*`) | Lord's Boards | CERN-OHL-P v2 (demo `LICENSE`), https://ohwr.org/cern_ohl_p_v2.txt |
| `jetson-agx-thor-baseboard` (`jetson_agx_thor_baseboard_*`) | Copyright (c) 2025-2026 Antmicro | Apache-2.0 (demo `LICENSE`) |
| `tiny_tapeout` (`tinytapeout_demo_*`) | (C) 2023 Pat Deegan, Psychogenic Technologies | Apache-2.0 (demo `LICENSE.txt`) |

**These files are not under this repository's Apache-2.0 licence.** Each
stays under the licence in its row; the ShareAlike (CC BY-SA) and strongly
reciprocal (CERN-OHL-S) ones require that changed versions be shared under the
same licence. They are inputs to tests and experiments; no demo material is
linked into the software.

The `stickhub` demo (CC BY-NC-SA 4.0 with a commercial-use exemption) is
**not** redistributed in the published repository: a NonCommercial term cannot sit in an Apache-2.0
tree. Neither is the `esp_prog` board of the KiCadRoutingTools corpus: it is a
modified copy of the Olimex ESP-PROG Rev.C (CERN-OHL-S v2) that no longer carries
its copyright or licence notice.

## Tigard

- Project: https://github.com/tigard-tools/tigard
- License: CC BY-SA 4.0 ("Copyright Franklin Harding 2020", board title block)
- Used in: `kicad_mcp/tests/datasets/held_out/tigard/`, a circuit spec
  extracted from the board by way of the KiCadRoutingTools benchmark corpus.
  The spec stays under CC BY-SA 4.0.

## STM32_open_pin_data

- Project: https://github.com/STMicroelectronics/STM32_open_pin_data
- License: BSD-3-Clause (Copyright (c) 2020, STMicroelectronics)
- Used in: `kicad_mcp/tests/datasets/pin_function_bench_2617/` (three MCU
  pin-data XML files, test data only). The licence text is alongside them in
  `LICENSE.STM32_open_pin_data`.

## Raspberry Pi Pico SDK

- Project: https://github.com/raspberrypi/pico-sdk
- License: BSD-3-Clause (Copyright 2020 (c) 2020 Raspberry Pi (Trading) Ltd.)
- Used in: `kicad_mcp/tests/datasets/rp2040_funcsel_2667/io_bank0_funcsel.h`
  (one register header, test data only). The licence text is alongside it in
  `LICENSE.pico-sdk`.

## Zephyr

- Project: https://github.com/zephyrproject-rtos/zephyr
- License: Apache-2.0
- Used in: `kicad_mcp/tests/datasets/zephyr_pinctrl_465/macros.json`, a list
  of the pinctrl macro and devicetree label names that exist, extracted from
  the files and commit it names. No Zephyr source text is copied.

## KiCad libraries

Schematics and boards emitted by `kicad_mcp`, including the goldens and
fixtures committed here, embed symbols and footprints from KiCad's standard
libraries (https://gitlab.com/kicad/libraries). Those libraries are
CC-BY-SA 4.0 with an exception that waives the license's conditions for
electronic designs that use them and for files generated from those designs.

One library footprint is also copied on its own, outside a design:
`kicad_mcp/tests/datasets/hand_authored_references/lt3045/footprints/LT3045_DFN10.kicad_mod`,
an edited copy of `Package_DFN_QFN:DFN-10-1EP_3x3mm_P0.5mm_EP1.65x2.38mm`. As a
library item it stays under CC BY-SA 4.0
(https://gitlab.com/kicad/libraries/kicad-footprints/-/blob/master/LICENSE.md).

## Referenced, not redistributed

- `references/OLINUXINO` (https://github.com/OLIMEX/OLINUXINO) and
  `references/MLX90640-Thermal-Camera`
  (https://github.com/Circuit-Digest/MLX90640-Thermal-Camera) are git
  submodules used as real-world test boards. Their files are not part of this
  source tree and stay under their owners' terms.
- `kicad_mcp/tests/datasets/third_party_references/` and
  `kicad_mcp/tests/datasets/ocp_production_priors/` hold only numbers derived
  from upstream design files, with the repository, commit and SHA-256 of each
  file; the files themselves are fetched at test time, not committed. Their
  READMEs record the licence analysis.
- `kicad_mcp/scripts/corpora/pcbworld_d3_eval.json` (#141) lists the 119
  boards of PCBWorld's D3 evaluation split
  (https://github.com/LGAI-Research/PCBWorld, `configs/datasets/d3.json`,
  BSD-3-Clause, Copyright (c) 2026 LG Management Development Institute
  Co., Ltd. (LG AI Research)) with each board's tier, upstream
  source, licence names and the SHA-256 of its PCBench file
  (https://github.com/PCBench/PCBench, MIT). The boards are fetched and
  converted at bench time by `kicad_mcp/scripts/router_bench_corpus.py` and are
  never committed: each keeps its upstream licence, and many name none.
  PCBWorld's GPLv3 routing engine and its non-commercial model checkpoints are
  not used.

## Datasheet facts

Recipes, specs, READMEs and tables in this repository (for example
`packages/silkrein-parts/src/silkrein/parts/footprints/data/chip_antennas.json`
and `kicad_mcp/tests/datasets/hand_authored_references/*/README.md`) record
facts read from manufacturers' datasheets (pin numbers, dimensions, ratings,
recommended values), each with the document and page it came from, and quote
at most a phrase. The datasheets themselves, and text or page images copied
out of them, are not redistributed (next section).

## Not redistributed

The licence audit found files whose owners' terms do not let them be
republished. They are left out of the published repository, and the tests that
read them skip (`kicad_mcp/tests/_withheld_data.py`):

- datasheet text and page images from Texas Instruments, Vishay and u-blox
  (their terms reserve reproduction);
- CAD downloads: Ultra Librarian exports, TE and Amphenol connector
  downloads, and parts converted from the EasyEDA/LCSC library;
- captured DigiKey and JLCPCB/LCSC API responses, and a copy of Mouser's API
  terms;
- fixtures derived from the `stickhub` KiCad demo and the ESP-Prog board
  (above).

Boards and schematics in this repository may still contain a vendor footprint
or symbol embedded in the design, which is the use those downloads are made
for.

## External programs (not distributed)

KiCad (GPL-3.0-or-later), Freerouting (GPL-3.0), ngspice, openEMS (GPL-3.0)
and a Java runtime are run as separate processes. They are installed by the
user or downloaded by the provisioning scripts in `.github/` (Freerouting at a
pinned version, checked by SHA-256), and none of them is included in this
repository.
