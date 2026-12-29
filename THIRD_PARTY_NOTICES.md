# Third-Party Notices

This file lists the upstream projects whose ideas, code or data are in this
repository, and the separately installed libraries and programs whose licences
matter to anyone who redistributes or hosts SilkRein
([Copyleft libraries](#copyleft-libraries-installed-separately)). Attribution
for ported code is also kept inline in the ported source files.

## tscircuit/schematic-trace-solver

- Project: https://github.com/tscircuit/schematic-trace-solver
- License: MIT (Copyright (c) 2024 tscircuit Inc.); the text is below
- Used in: `packages/silkrein-schematic/src/silkrein/schematic/authoring/trace_solver/`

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

```
MIT License

Copyright (c) 2024 tscircuit Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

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
- License: MIT (Copyright (c) 2026 drandyhaas); the text is below
- Used as: an optional git submodule at `references/KiCadRoutingTools`, which
  points at the project itself. Its files are not part of this source tree; a
  recursive clone fetches them, and they keep their own `LICENSE`.
- Used in: `packages/silkrein-route/src/silkrein/route/autorouter/krt_patches/`,
  patch files with SilkRein's changes to it. They quote the lines around each
  change, and `silkrein-route` ships them, under the licence below.
- Adapted code, in `packages/silkrein-route/src/silkrein/route/autorouter/krt_tools/`
  (#908): the geometry functions in `copper_geometry.py` (from `check_connected.py`,
  `check_drc.py`, `net_queries.py`, `plane_pad_tap.py` and `geometry_utils.py`),
  `orphan_model.py` (from `check_orphan_stubs.py`), and `_copper_layers` in
  `prune_orphan_stubs.py` (from `check_connected.py`). Each file says so. The other
  scripts there are SilkRein's own and call the project's functions.
- Adapted in: `packages/silkrein-layout/src/silkrein/layout/authoring/pcb/`
  `quench_moves.py`, `quench_legality.py`, `quench_clearance.py` and
  `route_feedback_quench.py` (#908);
  see the list below
- Derived test data: the held-out specs under
  `kicad_mcp/tests/datasets/held_out/` were extracted from boards in its
  benchmark corpus (each fixture's `provenance.json` names the source board).

The router-in-the-loop placement repair is adapted from version 0.22:

- `py_placer/place_route_loop.py` → `route_feedback_quench` (the rounds: which nets
  count as failed or blocking, keep or revert, the cap that widens 1.5 times)
- `py_placer/placement/quench.py` → `quench_moves` (the cost and its weights, the
  candidate grid, the order of nudges, quarter turns and swaps)
- `py_placer/placement/quench.py` and `legality.py` → `quench_legality` and
  `quench_clearance` (a rule is measured against the starting placement; a part as big as
  the board is a frame)

The code is written anew on SilkRein's own board readers and legality rules.

```
MIT License

Copyright (c) 2026 drandyhaas

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Fabrication-Toolkit

- Project: https://github.com/bennymeg/Fabrication-Toolkit
- License: Apache-2.0 (no NOTICE file upstream)
- Used in: `packages/silkrein-fab/src/silkrein/fab/fab_placement_rotations.py`

The rotation offsets of the JLCPCB placement file are a changed selection of
`plugins/transformations.csv` at commit
`7f627b6be76081b962161b9eb9fe3a326a18c915`: some patterns narrowed, and rows left
out where a second public table (JLCKicadTools, GPL-3.0) disagrees. That second
table was compared, not copied; the module records its differing angle for two
package families.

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

## kicad-footprint-generator (IPC-7351B values)

- Project: https://gitlab.com/kicad/libraries/kicad-footprint-generator
- License: GPL-3.0-or-later
- Used in: `packages/silkrein-parts/src/silkrein/parts/footprints/ipc7351.py`

The IPC-7351B fillet goals, rounding grids and default tolerances in that module
were read from the generator's `ipc_7351b.yaml` and `ipc7351B_2terminal.yaml`.
They are numeric values that the generator restates from the IPC standard; none
of its code or text is copied.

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

Library material is also copied outside a design:

- `kicad_mcp/tests/datasets/hand_authored_references/lt3045/footprints/LT3045_DFN10.kicad_mod`,
  an edited copy of `Package_DFN_QFN:DFN-10-1EP_3x3mm_P0.5mm_EP1.65x2.38mm`. As a
  library item it stays under CC BY-SA 4.0
  (https://gitlab.com/kicad/libraries/kicad-footprints/-/blob/master/LICENSE.md).
- Pad sizes and positions only, as numbers: the 01005, 0201, 1210, 1812, 2220
  and 2512 lands in `silkrein-core` `authoring/passive_lands.py`, and the
  SOT-223 and TO-220 lands in `silkrein-parts`
  `authoring/pcb/footprint_catalog.py`.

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

- CERN's KiCad libraries (https://gitlab.com/ohwr/cern-kicad-libs, (c) CERN,
  CERN-OHL-P-2.0, https://ohwr.org/cern_ohl_p_v2.txt) are a source of parts for
  `generate_part` and `fetch_footprint` (#827). Files are downloaded to the user's
  machine when a part needs them, and the symbol and footprint made from them name the
  library and the licence. None is in this repository; the tests write a small
  library of their own.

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

## Copyleft libraries (installed separately)

SilkRein's own source is Apache-2.0. The libraries below are **not** included
in this repository. They are installed from their own projects, keep their own
licences, and are imported into the same Python process as SilkRein. A plain
install needs none of them.

| library | licence | needed by | imported in |
|---|---|---|---|
| [openEMS](https://github.com/thliebig/openEMS) Python bindings | GPL-3.0-or-later | antenna and field simulation. No extra installs it: the user builds it, or runs `.github/provision_openems.sh` | `silkrein-em`: `openems/` |
| [CSXCAD](https://github.com/thliebig/CSXCAD) Python bindings | LGPL-3.0-or-later | with openEMS | `silkrein-em`: `openems/` |
| [Open CASCADE](https://github.com/Open-Cascade-SAS/OCCT), inside the OCP wheel that build123d uses (that wheel's metadata names only Apache-2.0) | LGPL-2.1 with the Open CASCADE exception | the optional `solids` extra | `silkrein-parts`: `threed/` |

One more is optional and runs as a program of its own, never in SilkRein's
process: [easyeda2kicad](https://github.com/uPesy/easyeda2kicad.py) (AGPL-3.0),
the `lcsc` extra, and `dev` for the tests. `silkrein-parts` starts
`footprints/easyeda_process.py`, the only file that imports it, sends it a request as JSON on its standard input and
reads JSON back. That small file is Apache-2.0 like the rest and shares no code
with SilkRein; together with easyeda2kicad it is covered by the AGPL.
KicadModTree (GPL-3.0-or-later), which every install used to need, was replaced
by our own `footprints/writer.py`
([#600](https://github.com/gchen19/SilkRein/issues/600)). A test fails
when product code imports either of them again.

What that means in practice, as the project reads these licences. This is not
legal advice.

- **Using SilkRein yourself**, commercially or not, places no conditions on
  you under these licences, and they do not reach the boards you design with
  it: a program's output is not normally covered by the program's licence.
  Symbols, footprints and 3D models taken from KiCad's libraries, SnapMagic,
  LCSC/EasyEDA or Ultra Librarian keep their owners' terms, which may allow use
  in a design without allowing the part files to be republished.
- **SilkRein's source stays Apache-2.0**, and may be reused under that licence
  on its own. Apache-2.0 code may be combined with GPLv3 code.
- **Distributing SilkRein together with openEMS** (for example
  in a container image, an installer or an application) means distributing a
  combined work. SilkRein, those libraries and any code of yours built into the
  same program have to be offered under GPLv3, with the complete corresponding
  source, the licence texts and the copyright notices. Closed-source code cannot
  be part of that program. Separate, independent programs that are only shipped
  alongside it are not affected (GPLv3 section 5, "aggregate").
- **Hosting SilkRein for other people** is not distribution under the GPL and
  by itself brings no duty to offer source. With the `lcsc` extra,
  easyeda2kicad stays under AGPL-3.0, whose section 13 says that if others use a
  modified version over a network, they must be offered its complete
  corresponding source, free of charge. Since it runs as a separate program,
  that reaches easyeda2kicad and `easyeda_process.py`, not the rest of
  SilkRein: if you host SilkRein with that extra, offer your users the source
  of those two, including your own changes to them.
- **Distributing SilkRein together with easyeda2kicad** means including its
  licence and complete source as well. The two are separate programs in one
  package (GPLv3 and AGPLv3 section 5, "aggregate").

Other things that matter to a distribution:

- Every install brings in `certifi` (MPL-2.0) and, inside the Linux scipy wheel,
  `libquadmath` (LGPL-2.1-or-later). They put no condition on SilkRein's own
  code, but a bundle has to keep their licence texts and say where their source
  is.
- The optional `embeddings` extra adds `tqdm` (MPL-2.0 and MIT) and PyTorch,
  whose default Linux build brings in NVIDIA's CUDA libraries under NVIDIA's own
  proprietary terms.
- Five research scripts in `kicad_mcp/scripts/` need GPL solvers that the reader
  installs: `antenna_nec_model.py`, and `antenna_nec_screen.py` and
  `antenna_nec_vs_openems.py` through it (PyNEC, GPL-3.0-only);
  `antenna_emerge_planar.py` and `antenna_emerge_ifa.py` (EMerge,
  GPL-2.0-or-later, which installs the Sparta solver, AGPL-3.0-or-later). No
  SilkRein package imports or installs them.

## External programs (not distributed)

KiCad (GPL-3.0-or-later), Freerouting (GPL-3.0), ngspice, poppler's `pdftoppm`
(GPL, used to render PNGs) and a Java runtime are run as separate processes. So
are the optional routers Trouting, KiCadRoutingTools, Topola and GridLess (all
MIT). KiCad's `pcbnew` Python module is used only by small worker scripts, and
by Trouting, in a separate process that runs under KiCad's own Python. For
openEMS see the section above.

`ibischk`, the IBIS Open Forum's parser, is an optional cross-check that runs
only when `IBISCHK_BIN` is set. It is not open source: its IBIS Binary Code
License allows only the unmodified binary to be redistributed, together with the
licence text, and prohibits reverse engineering.

All of these are installed by the user or downloaded by the provisioning scripts
in `.github/` (Freerouting at a pinned version, checked by SHA-256), and none of
them is included in this repository.
