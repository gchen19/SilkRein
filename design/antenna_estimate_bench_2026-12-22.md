# Antenna estimate: measured error and speed of the three engines (2026-12-22)

`antenna_estimate` answers "is this antenna near its band, and is the full solve
worth running" before `openems_antenna_gate`. This is the record of how wrong and
how fast each of its engines is, and the source of the `BENCH` table the tool
decides with. Re-measure with `kicad_mcp/scripts/antenna_estimate_bench.py`.

## Result

* On the three bare 1.9 to 5.5 GHz inverted-F boards both field engines put the
  resonance within 1.2 % and the worst in-band S11 within 2 dB of the fine record.
  EMerge took 36 to 114 s there, the quick openEMS tier 152 to 544 s.
* Inside a housing, beside a battery, and with both, EMerge is within 1.4 % and the
  quick tier within 0.5 % of a 0.5 mm openEMS run.
* At 915 MHz both field engines are within 0.7 % and 0.1 dB, on one board. Until
  2026-12-25 this record charged them 5 to 6 % and 7.7 dB: the reference was wrong,
  not the engines (#641, #775; see References).
* The closed form is 3 to 24 % off. It says "wrong by an octave", not "on band".
* A routed board is not covered, nor is a flex film (see the end).

## Table

Size is tetrahedra (EMerge) or cells (openEMS). `f_dip` is what the tool returns:
the |S11| minimum with the board's own match applied as ideal parts, as the gate
does. `bare error` is of the antenna without its match, on the feature of the
reference's kind; `BENCH` takes the larger of the two. A resonance is read to the
step of the sweep, 0.1 to 0.4 % of f0. Wall times are from a 4-core box that other
work was loading, at `nice 5`: read them as upper bounds, since the same EMerge
solve took 36 s and 63 s on the same afternoon. One solve ran at a time.

| case | engine | level | size | wall s | f_dip GHz | error % | bare error % | worst in band dB | error dB | radiation eff. | error points |
|---|---|---|---|---|---|---|---|---|---|---|---|
| ble | closed_form | - | - | 0.04 | 2.385 | -3.4 | - | - | - | - | - |
| ble | emerge | fast | 14972 | 36.0 | 2.476 | +0.3 | +0.3 | -13.7 | +0.7 | 0.93 | +1 |
| ble | openems_quick | 1.2 mm | 233928 | 142.3 | 2.479 | +0.4 | +0.4 | -14.8 | -0.4 | 0.92 | -0 |
| ble | openems_quick | 0.802 mm | 323360 | 178.1 | 2.486 | +0.7 | +0.7 | -14.6 | -0.2 | 0.91 | -1 |
| wifi5 | closed_form | - | - | 0.04 | 5.078 | -10.3 | - | - | - | - | - |
| wifi5 | emerge | fast | 37305 | 113.7 | 5.660 | +0.7 | -1.2 | -11.9 | +1.8 | 0.82 | -4 |
| wifi5 | openems_quick | 0.8 mm | 522160 | 152.1 | 5.605 | -0.3 | +0.1 | -11.7 | +2.0 | 0.86 | +1 |
| lte_mid | closed_form | - | - | 0.13 | 1.475 | -24.1 | - | - | - | - | - |
| lte_mid | emerge | fast | 30821 | 88.6 | 1.915 | -0.1 | +0.5 | -7.9 | -0.6 | 0.91 | +0 |
| lte_mid | openems_quick | 1.5 mm | 476000 | 346.5 | 1.898 | -1.0 | -1.2 | -5.9 | +1.4 | 0.90 | +0 |
| lte_mid | openems_quick | 1.01 mm | 633654 | 544.1 | 1.917 | -0.0 | +0.0 | -7.1 | +0.3 | 0.90 | -1 |
| lora | closed_form | - | - | 0.06 | 0.741 | -18.3 | - | - | - | - | - |
| lora | emerge | fast | 42188 | 143.5 | 0.963 | -0.3 | -0.3 | -2.3 | +0.1 | 0.79 | - |
| lora | openems_quick | 2.141 mm | 804264 | 706.5 | 0.973 | +0.7 | +0.4 | -2.3 | +0.1 | 0.75 | - |
| tag | emerge | fast | 35964 | 143.3 | 2.467 | - | - | - | - | - | - |
| tag | openems_quick | - | - | 900.3 | refused: the quick openEMS solve did not finish in 900 s and was stopped | - | - | - | - | - | - |
| ble_housing | emerge | fast | 18552 | 50.4 | 2.290 | -0.8 | -0.8 | -8.9 | +0.8 | 0.90 | -4 |
| ble_housing | openems_quick | 0.802 mm | 319176 | 135.0 | 2.304 | -0.3 | -0.3 | -9.6 | +0.1 | 0.93 | -1 |
| ble_housing | reference | 0.5 mm | 780192 | 306.8 | 2.310 | - | - | - | - | - | - |
| ble_battery | emerge | fast | 15966 | 38.4 | 2.527 | -0.8 | -0.8 | -10.4 | +0.1 | 0.94 | +5 |
| ble_battery | openems_quick | 0.802 mm | 269610 | 122.8 | 2.539 | -0.4 | -0.4 | -11.2 | -0.7 | 0.90 | +0 |
| ble_battery | reference | 0.5 mm | 777480 | 295.6 | 2.548 | - | - | - | - | - | - |
| ble_product | emerge | fast | 19236 | 48.3 | 2.347 | -1.4 | -1.4 | -12.4 | +2.0 | 0.92 | -2 |
| ble_product | openems_quick | 0.802 mm | 349125 | 216.3 | 2.366 | -0.5 | -0.5 | -13.5 | +0.9 | 0.93 | -1 |
| ble_product | reference | 0.5 mm | 829920 | 559.9 | 2.379 | - | - | - | - | - | - |
| dipole | closed_form | - | - | 0.05 | 2.501 | +7.1 | - | - | - | - | - |
| dipole | emerge | fast | 16764 | 61.4 | 2.315 | -0.8 | -0.8 | -10.5 | +1.1 | 0.99 | -1 |
| dipole | openems_quick | 0.827 mm | 161280 | 83.4 | 2.315 | -0.8 | -0.8 | -10.7 | +0.9 | 0.99 | -1 |

The `reference` rows are the 0.5 mm openEMS runs the cases with a body are
compared with. The rows without a default level (BLE at 1.2 mm, LTE at 1.5 mm) are
not in `BENCH`.

## References

| case | reference |
|---|---|
| ble | tuner record, 2.07 M cells: 2.469 GHz, -14.4 dB, 0.92 |
| wifi5 | gate verdict, 3.16 M cells: 5.620 GHz matched (anti-resonance 5.660 GHz bare), -13.7 dB, 0.86 |
| lte_mid | gate verdict, 4.46 M cells: 1.918 GHz matched (1.942 GHz bare), -7.4 dB, 0.90 |
| lora | finest of six mesh-ladder runs (`antenna_reference_solves_2026-12-25.md`), 10.4 M cells: 0.966 GHz matched (series resonance 0.906 GHz bare), -2.4 dB, no efficiency |
| ble_housing | quick recipe at 0.5 mm, 0.78 M cells: 2.310 GHz, -9.7 dB, 0.94 |
| ble_battery | quick recipe at 0.5 mm, 0.78 M cells: 2.548 GHz, -10.5 dB, 0.89 |
| ble_product | quick recipe at 0.5 mm, 0.83 M cells: 2.379 GHz, -14.4 dB, 0.94 |
| dipole | moment method, 60 x 1 mm strip in air as a wire of radius w/4: 2.334 GHz |

**The references have an error of their own.**

* The wifi5 board had two fine records 2.6 % apart: the tuner's trace has its
  anti-resonance at 5.513 GHz and -12.4 dB matched, the later gate verdict 5.660 GHz
  and -13.7 dB. Five more solves put it at 5.65 GHz +/- 0.5 % (#641), so the tuner's is
  the low one. The bench uses the gate's.
* The body references come from the same solver as one of the engines. On the bare
  BLE board that recipe at 0.5 mm reads 2.492 GHz, 0.9 % above the record. The
  shift a body causes is steadier than the frequency: EMerge has the housing at
  -7.5 % and the battery at +2.1 %, the 0.5 mm runs -7.3 % and +2.3 %. A class with
  a body is never given a smaller error than the same antenna bare.
* The LoRa board's first reference was the tuner's record, 0.856 GHz bare and -10.0 dB
  matched. Six solves on a mesh ladder read 0.906 to 0.910 GHz, and -2.2 to -2.4 dB with
  the same match (#641): the record is 5.7 % low, and the match on that board was chosen
  for it. Why it is low is not known. It did not lose its short: EMerge without that via
  resonates at 0.689 GHz.
* The LoRa solves kept no radiation efficiency, so that class states no error for it.
* The dipole's first reference was the induced-EMF formula, 2.361 GHz. It assumes a
  one-sine current. A moment-method solve puts the zero of the reactance at
  2.354 GHz and NEC2 at 2.343 GHz, against the formula's 2.368 GHz.

The housing is a 2 mm shell of er 3.0, tan d 0.01; the battery a 31 x 16 x 4 mm
metal block 1 mm under the ground; `ble_product` is both, the housing deep enough
for the battery.

## What the tool decides with

Worst absolute error by class, at the engine's default level. `n` is the number of
boards; one board is one board. So `trace_sub_ghz` claims no less than `trace`: its one
board reads 0.3 and 0.7 % and 0.1 dB, but at -2 dB, which says little of the error at a
-10 dB bar.

```json
{
 "emerge": {
  "trace": {"n": 3, "f_pct": 1.2, "s11_db": 1.8, "eff_pp": 3.5},
  "trace_sub_ghz": {"n": 1, "f_pct": 1.2, "s11_db": 1.8, "eff_pp": null},
  "gap_fed": {"n": 1, "f_pct": 0.8, "s11_db": 1.1, "eff_pp": 0.7},
  "trace+dielectric": {"n": 1, "f_pct": 1.2, "s11_db": 1.8, "eff_pp": 4.4},
  "trace+metal": {"n": 1, "f_pct": 1.2, "s11_db": 1.8, "eff_pp": 4.7},
  "trace+dielectric+metal": {"n": 1, "f_pct": 1.4, "s11_db": 2.0, "eff_pp": 3.5}
 },
 "openems_quick": {
  "trace": {"n": 3, "f_pct": 0.7, "s11_db": 2.0, "eff_pp": 1.0},
  "trace_sub_ghz": {"n": 1, "f_pct": 0.7, "s11_db": 2.0, "eff_pp": null},
  "gap_fed": {"n": 1, "f_pct": 0.8, "s11_db": 0.9, "eff_pp": 0.5},
  "trace+dielectric": {"n": 1, "f_pct": 0.7, "s11_db": 2.0, "eff_pp": 1.3},
  "trace+metal": {"n": 1, "f_pct": 0.7, "s11_db": 2.0, "eff_pp": 1.0},
  "trace+dielectric+metal": {"n": 1, "f_pct": 0.7, "s11_db": 2.0, "eff_pp": 1.0}
 },
 "closed_form": {
  "trace": {"n": 3, "f_pct": 24.1, "s11_db": null, "eff_pp": null},
  "trace_sub_ghz": {"n": 1, "f_pct": 24.1, "s11_db": null, "eff_pp": null},
  "gap_fed": {"n": 1, "f_pct": 7.1, "s11_db": null, "eff_pp": null}
 }
}
```

`decide` moves the solved Z(f) by 1.5 times `f_pct` both ways, widens the worst
in-band S11 by 1.5 times `s11_db`, and calls "clear pass" or "clear fail" only
when every shift agrees. On its own brief the 915 MHz board comes back "clear fail" from
both engines, and it does fail. The other briefs are hard ones, met or missed by 0 to
5 dB: those 14 runs come back "too close to call". The reference is inside the range the
tool prints in all 16. Asked instead for 13 bands 3 % wide from 0.85 to 1.15 f0 at bars
of -6, -10 and -14 dB, the same sweeps give 345 clear calls and 279 "too close" ones.
None of the 345 is wrong against the reference sweeps (for wifi5 the finest cell of
#641). That check is in-sample: the same boards set the errors.

A class is no wider than its boards. These have no entry, so they get figures and
never a clear call: a routed board, a loop or a slot, a patch, a laminate under
0.3 mm, a body of
er 10 or more (a hand), a trace antenna under 0.6 GHz or over 7.2 GHz, a gap-fed
one outside 1.2 to 7.2 GHz.

## EMerge's absorber

The first version of the worker put the absorber a quarter wavelength out. On the
dipole in air that read 2.282 GHz, 2.2 % low, and 0.95 radiation efficiency for a
lossless antenna; a finer mesh changed neither. At half a wavelength it reads
2.315 GHz and 0.99 with a fifth more tetrahedra, and the BLE board went from
+0.9 % to +0.3 % of its record. The table is at half a wavelength.

## Not covered

* **Routed boards.** On the asset tag (52 vias, 293 pads and tracks) the quick
  openEMS run was stopped at 900 s. EMerge solves it in 143 s: dip at 2.467 GHz, Z at
  2.45 GHz 42.7-39.1j, -5.7 dB worst in band. The finest gate solve, 22 M cells and 10
  hours, reads 2.469 GHz, 39.8-36.8j and -4.9 dB (#641). That ladder has not converged
  (2.381 to 2.469 GHz over three runs), so the match shows the engine is not lost on a
  routed board and sets no error for it. The figure first printed here, 2.195 GHz, was of
  the board without its antenna's ground pin, which the exporter did not draw before #659;
  the older 2.787 GHz (`pcb_antenna_verification_2026-07-28.md`) predates its pads and
  filled pours.
* Chip antennas: the ceramic is not in the `.kicad_pcb`, so the tool refuses and
  names `openems_chip_antenna_check`.
* EMerge's copper is a perfect conductor and its model has no solder mask or
  coverlay.
* The closed form on a thin film: its `sqrt((er + 1) / 2)` is a half-space of
  laminate, far too much for 0.05 mm of polyimide (7 % low on a 2.44 GHz flex
  dipole).
* EMerge needs about 0.16 GB per 1000 tetrahedra; a mesh over the free memory is
  refused before the solve.
* **Flex, monopoles and slots** have no fine record, only the 0.8 mm openEMS solves
  their synthesizer makes. A flex dipole with its U.FL land reads 2.425 GHz in EMerge
  and 2.376 GHz there: the coverlay EMerge leaves out is worth about that 2 %. An FR4
  monopole has its reactance zero at 2.906 GHz against a dip of 2.897 GHz, and -9.6
  dB in band against -10.2. The slot board did not finish in EMerge in 280 s.
