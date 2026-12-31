# The committed 2.4 GHz antenna, drawn again with the construction kit (#1085)

The last point of #1085's verification: "the construction kit reproduces the committed BLE inverted-F
board within the estimate's own error". No record of it was found, so it is done here.

The board is `kicad_mcp/tests/fixtures/openems_2442/ble_ifa.kicad_pcb`, which `openems_synthesize_ifa`
wrote and tuned: an inverted-F on 35 x 29 mm of FR-4, 1.6 mm thick. `antenna_redraw_1085/ble_ifa.json` is
its copper as a drawing for `construct_antenna`.

**Result.** It does. Both redrawn boards keep every figure of the rule on both engines. In the openEMS gate the
board drawn the same is 0.1 dB and no sweep step away from the committed one; with the rim a fab asks for it is 0.25 %
lower and 0.6 dB better, and all three pass. Given wrong lengths, the kit's tuner held the band in four solves,
with other lengths than the committed ones.

**What it does not show.** The kit was given the lengths, so this tests what it writes (copper, laminate, via, port, the pour's
fill), not the solvers: each is compared with itself. Whether solvers agree with a measurement is
`antenna_published_1085_2026-12-30.md`. It is one board, with no solder mask.

## The rule, written before the first solve

* **Two redrawn boards.** The committed ground runs to the board's edge, and the kit asks for some laminate
  beyond its copper. `flush` leaves 0.001 mm, so it is the same board. `rim` leaves 0.35 mm, as a fab wants.
* **The copper.** On each layer the area that only one of the two boards covers, by the solvers' own reading of
  the file: under 0.01 mm2 of the 700 mm2 of ground. This needs no solver.
* **The solve.** The redrawn board against the committed one, by the same engine with the same call: EMerge
  through `antenna_estimate`, and the openEMS gate. Allowed is what `antenna_estimate` states as its own
  error for a trace antenna (`BENCH["emerge"]["trace"]`, three boards): the dip within 1.2 %, the worst |S11|
  in 2.4 to 2.4835 GHz within 1.8 dB, the radiation efficiency within 3.5 points. The point holds if both redrawn
  boards keep all of it on both engines.
* **What is expected.** The bar is wide for a board that is meant to be the same. `flush` should be within
  0.3 % and 0.3 dB. If it is not, the file differs in something the copper does not show, and that has to be found,
  whatever the bar says. `rim` should be lower by a few tenths of a percent, since the laminate reaches further.

## What came out

`antenna_redraw_bench.py report` prints it from `antenna_redraw_1085/rows.jsonl`.

**The copper.** 0.0000 mm2 apart on both layers, for both boards. The laminate, the via's barrel and the port agree too. Two things
differ and touch no result by more than the scatter below: the kit's via ring is 0.6 mm wide and the committed one 1.0, both inside other
copper, and the committed file draws its ground up to the board's edge.

| | EMerge: committed | `flush` | `rim` | openEMS gate: committed | `flush` | `rim` | allowed |
|---|---|---|---|---|---|---|---|
| dip, MHz | 2475.9 | 2473.1 | 2466.2 | 2482.6 | 2482.6 | 2476.3 | |
| off by | | -0.12 % | -0.39 % | | 0.00 % | -0.25 % | 1.2 % |
| worst S11 in the band, dB | -13.65 | -14.04 | -14.61 | -13.41 | -13.51 | -14.01 | |
| off by | | -0.39 dB | -0.96 dB | | -0.10 dB | -0.60 dB | 1.8 dB |
| radiation efficiency | 0.932 | 0.930 | 0.934 | | | | |
| off by, points | | -0.2 | +0.2 | | | | 3.5 |

The gate gives no efficiency, so that line is EMerge's alone. The gate reads a dip to a step of 3.1 MHz, 0.13 %.
Each gate run was let run to the gate's own end, -50 dB, on 2.2 to 2.3 M cells, in 13 to 18 minutes.

**One expectation failed: `flush` on EMerge is 0.39 dB off, over the 0.3 dB expected.** It is the scatter of
EMerge's mesh, and not something in the file. The committed board solved again, with changes that cannot
matter to an antenna (`antenna_redraw_bench.py scatter`):

| the committed board | dip, MHz | worst S11 in the band, dB |
|---|---|---|
| as it is | 2475.9 | -13.65 |
| its laminate 0.001 mm larger | 2471.1 | -14.07 |
| its laminate 0.002 mm larger | 2473.5 | -13.78 |
| without the via's ring, which lies inside other copper | 2473.5 | -13.77 |

So on this board two EMerge solves closer than about 0.2 % and 0.4 dB are not to be told apart. `rim` is
lower than `flush` on both engines, as expected.

**DRC.** KiCad's DRC after a refill, under JLCPCB's two-layer rules, has nothing to say of either redrawn board. The
committed one has two errors there: its rule area forbids the antenna's own pads. The synthesizer writes that area
differently today.

## A second question, added after those solves and before its own

The rule above hands the kit the finished lengths. It does not ask whether the kit finds them. So: the `rim`
drawing with its arm at 15.0 mm in place of 18.14 and its tap at 2.8 in place of 4.28, and the kit's tuner told
only the band and the -10 dB bar. Expected: the bar is held, and the worst |S11| in the band is at most 1.8 dB worse than
the `rim` board with the committed lengths, which EMerge reads as -14.6 dB. The lengths themselves are reported and not
judged, because more than one pair can serve the band. This is no part of the rule.

**What came out.** Held, after four solves and 91 seconds:

| | arm, mm | tap, mm | dip, MHz | worst S11 in the band |
|---|---|---|---|---|
| started at | 15.0 | 2.8 | | |
| the kit's tuner | 17.065 | 3.050 | 2426.5 | -15.7 dB |
| the committed lengths, `rim` | 18.136 | 4.284 | 2466.2 | -14.6 dB |

By EMerge alone; the tuned board has not been through the gate. It started 17 % and 35 % off, on the right structure.
From much further off the tuner may stop elsewhere (LIMITATIONS.md: it is local).

## A third board, added after review and before its solves

Review found that `flush` and `rim` pass DRC only after KiCad's refill has cut their ground back, so what passes is not
what was solved. `default` is the same drawing with the kit's own margin of 0.5 mm. It has no DRC violation as it is written. The
rule is the one above. Expected: it lies a little lower than `rim`, by 0.1 to 0.2 % on the gate.
