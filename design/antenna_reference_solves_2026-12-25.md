# Reference solves of three antennas (2026-12-25, #641)

`antenna_estimate` states its error against fine solves on record, and three of
those records were in doubt (`antenna_estimate_bench_2026-12-22.md`). This solves
the three boards with `antenna_gate`, each with a mesh ladder.

## Result

| board | quantity | reference | runs |
|---|---|---|---|
| 915 MHz inverted-F (`openems_2624/lora_matched`) | series resonance, bare | **908 MHz ± 0.5 %** | 906.0 to 909.8, 6 runs |
| 5.5 GHz inverted-F (`openems_2759/wifi5_ifa`) | anti-resonance, bare | **5.65 GHz ± 0.5 %** | 5.637 to 5.663, 5 runs |
| asset tag, antenna `E1` | \|S11\| minimum | **not converged** | 2.381 to 2.469 GHz, 3 runs |

* **The tuner's records are the outliers.** 855.8 MHz is 5.7 % below the first
  reference and 5.513 GHz is 2.4 % below the second. Neither mesh ladder moves by
  a tenth of the first gap or a quarter of the second.
* **The quick engines are better below 1 GHz than `BENCH` says**, on this one
  board: EMerge 903.3 MHz (-0.5 %) and the quick openEMS tier about 910 MHz
  (+0.2 %), where the table charges them 5.5 and 6.3 %.
* **The tag has no reference frequency.** Halving `min_gap_mm` moved its dip by
  2.8 % and its reactance at f0 from -71 to -37 ohm.

"± 0.5 %" is the spread over cell, laminate planes, `min_gap_mm` and air margin,
rounded up. It says nothing of the laminate, the etch or a measurement: no board
here has been measured.

## Runs

Bare values come from the sign changes of Im Z at the feed port, interpolated;
matched values have the board's own parts applied as ideal ones, read to the sweep
step (1.2, 7.1 and 3.2 MHz). Every run decayed to -50 dB. `c` is the cell; the
absorber is 8 background cells deep, so the air margin follows the cell to hold the
clear air constant.

| run | changes | cells | bare | matched dip | worst in band |
|---|---|---|---|---|---|
| lora_base | default, c 0.78 mm | 2.77 M | 906.90 MHz | 967.9 MHz | -2.27 dB |
| lora_z6 | 6 cells through the laminate, not 3 | 2.89 M | 908.58 | 969.1 | -2.23 |
| lora_c055 | z6, c 0.55 | 5.03 M | 907.07 | 965.6 | -2.34 |
| lora_c039 | z6, c 0.39 | 10.37 M | 906.03 | 965.6 | -2.40 |
| lora_gap05 | z6, `min_gap_mm` 0.05 | 3.24 M | 909.84 | 969.1 | -2.19 |
| lora_air | z6, 25 mm more air | 3.90 M | 908.49 | 969.1 | -2.23 |
| wifi5_base | default, c 0.30 mm | 3.16 M | 5645.5 MHz | 5.613 GHz | -13.69 dB |
| wifi5_c021 | c 0.21 | 6.04 M | 5636.9 | 5.599 | -13.93 |
| wifi5_c015 | c 0.15 | 12.54 M | 5663.2 | 5.599 | -13.32 |
| wifi5_gap05 | `min_gap_mm` 0.05 | 3.57 M | 5662.2 | 5.606 | -13.21 |
| wifi5_air | more air | 4.23 M | 5645.5 | 5.613 | -13.67 |

The 5.5 GHz ladder goes down, then up: it is a spread, not a trend to extrapolate.
The 5.5 GHz board passes its -10 dB brief in every run and the 915 MHz board fails
it in every run.

| run | changes | cells | dips | worst in band | Z at 2.45 GHz |
|---|---|---|---|---|---|
| tag_base | default, c 0.30 mm | 10.03 M | 2.403 GHz -7.3 dB, 2.576 GHz -6.5 dB | -3.87 dB | 38.5 - 71.1j |
| tag_c042 | c 0.42, **coarser** | 8.43 M | 2.381 -6.9, 2.570 -6.7 | -3.44 | 31.5 - 68.3j |
| tag_gap05 | `min_gap_mm` 0.05 | 21.93 M | 2.469 -9.1, 2.595 -5.3 | -4.88 | 39.8 - 36.8j |

## What the tag runs can and cannot say

* It misses -10 dB everywhere in 2.400 to 2.4835 GHz, in all three runs.
* It has two dips and no zero of Im Z near the band, so a single resonance
  describes it badly. Compare Z(f), and only once a finer ladder settles.
* `min_gap_mm` is what matters, and about 1,300 copper edges sit off a mesh line in
  every run (2 to 4 on the other boards), the likely reason. A 0.05 mm run takes 10
  hours here; finer was not tried.
* The gate refuses the runs as a rig: openEMS dropped tracks on four or five signal nets
  (`BTN`, `BUZZ_PWM`, `LED_G`, `SWDCLK`, `SWDIO`; `BTN` is kept at 0.05 mm). It names
  the net, not the piece. Each of those nets has a stub shorter than 0.25 mm, the
  likely piece.
* Three static rules fail as well: two on the keepout, one on the substrate.
* Not in the model: 23 pads (20 with no net, and `SW1.1`, `SW1.2`, `BT1.1`, whose
  part uses the number twice), the coin cell and its holder, the body of U1, and the
  solder mask, which the board gives no permittivity.
* The port is drawn as a gap on the antenna side of L1 (0 ohm); about 2.4 mm of open
  feed hangs on it. L1 is not cascaded.

## The first tag runs were of the wrong board

Three tag runs were first made on 223ea272, before #659. That exporter drew no plated
through-hole pad, and pad 2 of `E1`, **the antenna's ground pin**, is one. They read a
dip at 2.069 to 2.122 GHz, 13 to 14 % below the runs with the pin, decayed just as well, and
nothing in their reports named the missing pin. They are not kept.

**The bench's EMerge figure for the tag, 2.195 GHz, needs a new run**: EMerge draws
with the same exporter stages, and it was made before #659.

The other two boards are drawn the same before and after: primitives and mesh lines are
identical on 223ea272, where they were solved, and on 2249a6bf. The kept tag runs were
solved on 28962c55; the drawing is identical there and on 2249a6bf.

## Left for a separate change

`BENCH`, the `lora` reference in `antenna_estimate_bench.py`, and that record's "both
engines are 5 to 6 % off" at 915 MHz should follow these figures. `evals/README.md` calls
the tag's old 2.787 GHz a bench measurement; it was a solve.

## Files

`antenna_reference_solves_641/`: `figures.json` (every run), `<board>_base.verdict.json`
(the gate's verdict, paths cut) and `<board>.zin.json` (bare Z(f) of every run). Remake
with `kicad_mcp/scripts/openems_641_references.py`.
