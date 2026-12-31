# The committed 2.4 GHz antenna, drawn again with the construction kit (#1085)

The last point of #1085's verification: "the construction kit reproduces the committed BLE inverted-F
board within the estimate's own error". No record of it was found, so it is done here.

The board is `kicad_mcp/tests/fixtures/openems_2442/ble_ifa.kicad_pcb`, which `openems_synthesize_ifa`
wrote and tuned: an inverted-F on 35 x 29 mm of FR-4, 1.6 mm thick. `antenna_redraw_1085/ble_ifa.json` is
its copper as a drawing for `construct_antenna`.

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
