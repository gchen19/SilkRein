# #157 — whole-project hierarchical specs with a human original

Every other spec + human-drawing pair in the tree is one sheet: the 44 under
`kicad_mcp/tests/datasets/hand_authored_references/`, and SR-1777's
`experiments/sealed_large_1777/` carved one sheet (or one block) at a time.
This directory holds WHOLE projects: one spec per hierarchical KiCad demo,
every sheet and every part, next to a pointer to the designer's original.

It lives beside `sealed_large_1777/` and not under `kicad_mcp/scripts/`
because it is the same kind of thing — a corpus with a recorded split, its
data and its licence table — and `THIRD_PARTY_NOTICES.md` already points at
`experiments/` for demo-derived material. The reusable code is not here: it is
`silkroute.schematic.authoring.sch_to_spec` (the `schematic_to_spec` MCP tool).

## What is here

| path | what |
|---|---|
| `split.json` | the DEV / TEST split, committed before any spec existed |
| `build_corpus.py` | projects directory -> `corpus/`, `results.json`, `results.md` |
| `corpus/<project>/spec.json` | the whole project as one spec (`parts`, `nets`, `_lib_symbols`), no coordinates |
| `corpus/<project>/provenance.json` | source, licence, split, sheet tree with a SHA-256 per sheet file, both netlist checks, the board-build result |
| `results.md` / `results.json` | the table below, and its rows |

11 projects, 127 sheet instances, 3,738 parts: 4 DEV, 7 TEST.

## The originals are not here

No `.kicad_sch` is committed. They are KiCad's demo projects (the `demos/`
directory of https://gitlab.com/kicad/code/kicad); fetch that tree and point
the script at it:

```bash
cd kicad_mcp
PYTHONPATH=$PWD .venv/bin/python ../experiments/hier_corpus_157/build_corpus.py \
    --src-root <path to demos/> --try-board     # or: export SILKROUTE_KICAD_DEMOS=<path>
```

`provenance.json` names each sheet file by its path inside the project
directory and its SHA-256, so a fetched copy can be checked against the one
the spec was read from. `upstream_commit` is `null`: the commit the local copy
was taken at was not recorded (`--upstream-commit` sets it on a rebuild).
kicad-cli runs on a temporary copy of the schematic files; the source tree is
not written to.

## How a spec is made

* **Parts, sheets and nets are KiCad's own netlist**
  (`kicad-cli sch export netlist` of the root sheet), the rule SR-1777's
  `carve.py` used per sheet: `sheet` is the instance's sheet path (`None` on
  the root, nested names joined with `__`), a multi-unit part is one entry per
  placed unit, a one-pin `unconnected-(…)` / `Net-(…)` net is dropped.
* **Symbols are the sheets' embedded `lib_symbols`.** A symbol KiCad saved
  under a `lib_name` (a variant of its library symbol) keeps its own id.
* **As committed, a spec builds as ONE flat sheet (#767).** `build_project` takes its
  hierarchy path only when every part names a sheet, and the root's parts here carry
  `sheet: null`. The build says so (`sheets flattened` in `warnings`). A measurement
  of the hierarchy has to give the root's parts a sheet name first, which is what
  `experiments/multisheet_backtest_741` calls its `rooted` variant; the specs were
  not rewritten, because the TEST half stays unopened.
* **No coordinates.** The spec is an evaluation input; a build must not be
  able to read the human's placement back.
* `netlist_check` in the provenance compares the written spec with the
  netlist again (parts by reference, nets as a pin partition): exact on 11/11.

## Finding: the drawing extractor is not exact on any of these

The issue asked for `extract_multi_sheet_spec` to be run over the demos and
checked. It was, on all 16 readable projects (11 hierarchical, 5 flat), and
its spec matched KiCad's netlist on **none**. The committed specs are
therefore NOT its output; its result is recorded per project under
`drawing_extractor` in `provenance.json` and in the "extractor" columns below
(`--keep-extracted` also writes its spec, for debugging).

What the numbers show, each checked against the extractor's source:

* it walks the root's own `(sheet …)` blocks only, so a nested sheet's parts
  are missing (vme-wren: 444 of 1,507 parts);
* a sheet file drawn more than once yields one set of references, the
  `Reference` property's (complex_hierarchy 39/68 parts, multichannel 36/114);
* a multi-unit part is one entry per placed unit with no `unit` ("dup refs");
* it does not read `(mirror …)` (stickhub: 69 mirrored symbols, 26 of 45 nets
  identical on a flat sheet), buses or bus entries (interf_u: 36 bus entries,
  15 of 110 nets identical), and sheets are joined by net NAME, not through
  the sheet's pins.

These are limits of the extractor on human drawings, written down in
`LIMITATIONS.md`; they are not fixed here.

## Known faults in a source design

A spec here is what its designer drew, faults included. Do not repair one: it would no longer
be the netlist of its original, and `spec_sha256` would not match.

* **jetson-agx-thor-baseboard, U54 (AT24CS01): SDA and SCL are exchanged (#1052).** Pad 5 (SDA)
  is on `I2C_{SYS}.SCL` and pad 6 (SCL) on `I2C_{SYS}.SDA`. The original has it: the two net
  labels stand on each other's wire in the demo's `peripherals.kicad_sch` (same SHA-256 as in
  `provenance.json`), kicad-cli's netlist says the same, and the demo's own board has those nets
  on those pads. The symbol is right: Microchip's datasheet (20006330A, table 2-1) and KiCad's
  `Memory_EEPROM:AT24CS01-SSHM` also give 5 = SDA, 6 = SCL. Antmicro's own repository has the
  two labels the right way round (read 2026-12-29). `check_bus_lines` reports
  `i2c_lines_exchanged` on this spec, and that is a true finding, so an evaluation must not
  count it as a false alarm. No test or evaluation in this repository needs the spec to be free
  of it: tests open only the DEV specs, this project is TEST, and none of its fixtures in
  `../sealed_large_1777/` carries U54.

## The nets depend on the kicad-cli version

"Netlist exact" below was measured with kicad-cli 10.0.0. Read again with 10.0.9 (#1052), two
projects whose sheet files are unchanged by SHA-256 no longer match, because 10.0.9 joins bus
members across sheets that the committed spec keeps apart: jetson-agx-thor-baseboard has 833 of
893 nets (its `I2C_{SYS}` is one bus in 10.0.9 and on the designer's board, but one per sheet in
the spec), royalblue54L_feather 67 of 68. The specs were not rewritten.

## Results (2026-12-14, kicad-cli 10.0.0)

Columns: `spec` is the committed, netlist-derived spec; `extractor` is
`extract_multi_sheet_spec` on the same project. "nets identical" counts nets
of two or more pins whose pin set is exactly one KiCad net. "shorts" = a spec
net that joins separate KiCad nets, "opens" = a KiCad net split over several
spec nets, "pins missing" = connected pins on no spec net.

`board build accepts?` is `build_project(spec, schematic=False)` — the board
path alone, no schematic engine. **No full schematic build of any of these was
run** (hours each on the machine this was made on). The reason is recorded as
given and nothing was changed to make a build pass: the specs name the
projects' own footprint libraries, which the spec does not carry, and
no-pad footprints (mounting holes, fiducials).

## Hierarchical projects

| project | split | sheets (files, depth) | parts | spec: netlist exact? | symbols missing / conflicting | extractor ok? | extractor: netlist exact? | extractor parts | extractor nets identical | extractor shorts / opens / pins missing | board build accepts? |
|---|---|---|---|---|---|---|---|---|---|---|---|
| cm5_minima | test | 8 (8, 1) | 89 | yes | 0 / 0 | yes | NO | 89/89 (0 dup refs) | 20/96 | 13 / 72 / 36 | NO: FootprintResolutionError: could not resolve library footprint 'CM5IO:C_0402_1005Metric'. Tried: <dir>/C_0402_1005Metric.kicad_mod Check the Lib:Footprint id (KiCad's footprint chooser shows the exact  |
| complex_hierarchy | dev | 3 (2, 1) | 68 | yes | 0 / 0 | yes | NO | 39/68 (29 dup refs) | 16/50 | 10 / 8 / 69 | yes (2.3 s) |
| jetson-agx-thor-baseboard | test | 15 (15, 1) | 1123 | yes | 0 / 0 | yes | NO | 1123/1123 (3 dup refs) | 475/851 | 156 / 332 / 34 | NO: FootprintResolutionError: could not resolve library footprint 'antmicro-footprints:Spacer_Drill3.7mm_H6.5mm_9774065151R'. Tried: <dir>/Spacer_Drill3.7mm_H6.5mm_9774065151R.kicad_mod Check the Lib:Foot |
| kit-dev-coldfire-xilinx_5213 | dev | 3 (3, 1) | 160 | yes | 0 / 0 | yes | NO | 160/160 (2 dup refs) | 115/209 | 56 / 86 / 0 | NO: FootprintResolutionError: could not resolve library footprint 'kit-dev-coldfire:SW_PUSH_SMALL'. Tried: <dir>/SW_PUSH_SMALL.kicad_mod Check the Lib:Footprint id (KiCad's footprint chooser shows the exa |
| multichannel | dev | 5 (2, 1) | 114 | yes | 0 / 0 | yes | NO | 36/114 (27 dup refs) | 13/79 | 9 / 1 / 194 | NO: FootprintResolutionError: could not resolve library footprint 'Capacitors THD:CAPPRB254-500X840'. Tried: <dir>/Capacitors THD.pretty/CAPPRB254-500X840.kicad_mod Check the Lib:Footprint id (KiCad's foo |
| openair-max | test | 3 (3, 1) | 204 | yes | 0 / 0 | yes | NO | 204/204 (0 dup refs) | 105/120 | 6 / 13 / 2 | NO: FootprintResolutionError: could not resolve library footprint 'easyeda2kicad:C0402'. Tried: <dir>/C0402.kicad_mod Check the Lib:Footprint id (KiCad's footprint chooser shows the exact library + name), |
| pic_programmer | dev | 2 (2, 1) | 63 | yes | 0 / 0 | yes | NO | 63/63 (1 dup refs) | 21/34 | 6 / 7 / 0 | NO: FootprintResolutionError: could not resolve library footprint 'MountingHole:MountingHole_4.3mm_M4'. Tried: <dir>/MountingHole_4.3mm_M4.kicad_mod (parsed but has no numbered pads) Check the Lib:Footpri |
| royalblue54L_feather | test | 5 (5, 1) | 71 | yes | 0 / 0 | yes | NO | 71/71 (0 dup refs) | 18/68 | 17 / 49 / 0 | NO: FootprintResolutionError: could not resolve library footprint 'MountingHole:MountingHole_2.5mm'. Tried: <dir>/MountingHole_2.5mm.kicad_mod (parsed but has no numbered pads) Check the Lib:Footprint id  |
| tiny_tapeout | test | 2 (2, 1) | 150 | yes | 0 / 0 | yes | NO | 150/150 (2 dup refs) | 53/108 | 17 / 55 / 0 | NO: FootprintResolutionError: could not resolve library footprint 'Fiducial:Fiducial_1mm_Mask2mm'. Tried: <dir>/Fiducial_1mm_Mask2mm.kicad_mod (parsed but has no numbered pads) Check the Lib:Footprint id  |
| video | test | 8 (8, 1) | 189 | yes | 0 / 0 | yes | NO | 189/189 (0 dup refs) | 108/371 | 5 / 263 / 0 | NO: FootprintResolutionError: could not resolve library footprint 'Connector_Dsub:DSUB-9_Female_Horizontal_P2.77x2.84mm_EdgePinOffset14.56mm_Housed_MountingHolesOffset15.98mm'. Tried: <dir>/DSUB-9_Female_ |
| vme-wren | test | 73 (36, 3) | 1507 | yes | 0 / 3 | yes | NO | 444/1507 (31 dup refs) | 75/1307 | 9 / 110 / 4636 | NO: FootprintResolutionError: could not resolve library footprint 'Pads:MTG270_500'. Tried: <dir>/MTG270_500.kicad_mod Check the Lib:Footprint id (KiCad's footprint chooser shows the exact library + name) |

## Flat or unreadable projects (measured, no spec written)

| project | split | sheets (files, depth) | parts | spec: netlist exact? | symbols missing / conflicting | extractor ok? | extractor: netlist exact? | extractor parts | extractor nets identical | extractor shorts / opens / pins missing | board build accepts? |
|---|---|---|---|---|---|---|---|---|---|---|---|
| ecc83/ecc83-pp | — | 1 (1, 0) | 15 | yes | 0 / 0 | yes | NO | 15/15 (1 dup refs) | 2/9 | 2 / 2 / 0 | not run |
| ecc83/ecc83-pp_v2 | — | 1 (1, 0) | 15 | yes | 0 / 0 | yes | NO | 15/15 (1 dup refs) | 1/9 | 2 / 4 / 0 | not run |
| interf_u | — | 1 (1, 0) | 24 | yes | 0 / 0 | yes | NO | 24/24 (0 dup refs) | 15/110 | 9 / 95 / 0 | not run |
| microwave | — | — | — | — | — | NO: no root .kicad_sch beside the .kicad_pro | — | — | — | — | — |
| sonde xilinx | — | 1 (1, 0) | 25 | yes | 0 / 0 | yes | NO | 25/25 (2 dup refs) | 1/26 | 9 / 21 / 11 | not run |
| stickhub (no spec written: licence) | — | 1 (1, 0) | 94 | yes | 0 / 0 | yes | NO | 94/94 (0 dup refs) | 26/45 | 19 / 19 / 0 | not run |

## Rules of use

* **TEST** projects are for pre-registered tests only (design and analysis
  committed before a verdict is read). Do not render a TEST emit, read its
  diagnose lex or tune on it. A whole-project TEST emit also draws that
  project's SR-1777 TEST sheets, which is why those projects are TEST here.
* **DEV** projects may be built, rendered, judged and iterated on.
* The split rule and its caveat are in `split.json`.

## Licences

Each spec stays under its project's licence (`provenance.json`, and the table
in `THIRD_PARTY_NOTICES.md` "KiCad demo projects"); none is under this
repository's Apache-2.0. `stickhub` (CC BY-NC-SA) is measured when present and
never written: `LICENCES` in the script marks it, and a project directory the
table does not list gets a results row and no spec.

## External corpora: candidates, not vendored

Each of these would need a licence review before any use; nothing from them is
in this repository, and nothing here says what they contain.

* Open Schematics (Hugging Face) — candidate.
* Microsoft SchGen dataset — candidate.
* PCBnet — candidate.
