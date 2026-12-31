# An antenna from limits and a drawing (#1085)

`plan_antenna` says whether bands so wide have been held on small boards, before anything is drawn. `construct_antenna` writes,
solves and tunes a drawing given as data. openEMS then grades the written board.

| step | module (`silkrein.em.openems`) | what it holds |
|---|---|---|
| limits → what may fit | `antenna_plan`, `antenna_strip` | the average of inverted-Fs tuned on boards of many shapes |
| drawing → copper | `antenna_kit_geometry` | arithmetic over named lengths, and what cannot be built |
| can it be etched | `antenna_kit_shape` | slots and thin copper in what the pieces make together |
| first drawings | `antenna_kit_starters` | `ifa`, `loop`, `inverted_l`, `element` |
| copper → board | `antenna_kit_board` | footprint `AE1`, port, keepout, ground |
| board → figures | `antenna_kit_tool`, `antenna_match_reading` | EMerge on the written file; a pi of real 0402 parts |
| figures → next drawing | `antenna_kit_tune` | two forecasts, a trust region, sensitivities |

## What the plan rests on

The first plan filled the strip with one plate, on the argument that the most copper has the
lowest Q. **That was wrong, and it was dropped.** On a 30 x 42 mm ground with an 8 mm strip the
plate gave Q 15 at 2.44 GHz, while the tuned inverted-F on the same board holds the bar like a
resonance of Q 2 to 3; over six openEMS-tuned boards the ratio ran from 0.05 to 1.8. A plate
1 mm from the ground is mostly a capacitor to it.

So the boards were solved with the inverted-F itself (`scripts/antenna_strip_study.py`). For
each, `held` reads the widest band it would hold round its own dip once its tap is right. On
boards openEMS had tuned before, that reading agrees with their own -10 dB bandwidth:

| board | 10 dB band in its record | `held`, alone |
|---|---|---|
| `ble_ifa` | 10.7 % | 10.9 % |
| `lte_mid_r9` | 8.8 % | 9.3 % |
| `lte_mid_ifa` | 9.1 % | 9.6 % |
| `lte_low_r7` | 6.5 % | 6.2 % |
| `lora_r7` | 9.3 %, cut off by its window | 6.5 % |
| `wifi5_ifa` | none: off its tap | 26.8 % |

The study tuned the inverted-F on boards of 40 shapes, spread over 0.13 to 1.0 wavelengths of ground
length, 0.1 to 0.65 of width and 0.03 to 0.12 of strip depth, with at most five solves each. 33
were solved: three were too large for the memory at hand, four too narrow for the folded arm. Ten
of the 33 ended with a dip that no impedance level would bring to -10 dB and were left out. The other
23, with the six that openEMS had tuned, give:

| band held | average | 10 to 90 % of boards | average off by (typical / 9 in 10 within) |
|---|---|---|---|
| -10 dB, the shape alone | 9.7 % | 4.7-17.5 % | x1.75 / x2.47 |
| -10 dB, three ideal parts | 25.5 % | 12.8-43 % | x1.68 / x2.04 |
| -6 dB, the shape alone | 22 % | 12-38 % | x1.60 / x2.11 |
| -6 dB, three ideal parts | 41 % | 25-57 % | x1.46 / x1.68 |

"Off by" is for a board left out, foretold by the average of the others. With parts, 8 of the 29
boards held -10 dB, and 14 held -6 dB, up to an end of their sweep, so the second and the fourth
row are on the low side.

**The size of the board did not foretell the band surely enough to use.** Two laws were tried on it:

- Kriging in the three lengths. On the 23 EMerge boards it was off by x1.54 with its settings chosen
  on the boards it was judged on, but by x1.68 with them chosen without the board left out; the
  plain average is off by x1.66. On all 29: x1.51, x1.60 and x1.63. It is no longer in the script.
- A plane in the logarithms of the three lengths, with nothing to choose: x1.55. It beat the average in
  85 % of redraws of the boards' misses, and the rule set before that figure was seen asked for 90 %.
  Fitted again in every redraw it did so in about two of three. The two readings differ: for
  the shape alone size said nothing (x1.66 against x1.68), while with parts the plane did better (x1.43
  against x1.57, in 97 % of redraws), with more band on a deeper strip and a wider board. That split
  was looked at only afterwards, so it is a lead for more boards and not yet a rule.

So `plan_antenna` quotes the average, says "fits" or "does not fit" only where a band is further from
it than nine in ten boards were, and makes no call on a band for a board outside the
solved sizes, nor "fits" for a bar under -10 dB, for which no board was tuned. (Two bands so far apart
that no solved board spans them are still refused to a single resonance.) It
no longer names a strip depth or a ground length at which a band would fit: an earlier version did,
and these boards do not support it. To compare two outlines, solve both.

Part of the spread is the tuner's: eight of the 23 boards kept were still short of -10 dB over the
narrow band they were tuned for, and a board off its tap can read narrower than it is. Leaving out
the ten worst makes the average kinder than a first try will be.

## How the tuner moves

Each solve gives |S11|, Z and the dip. A move is foretold twice: from the resonance (the dip and
R, X move with each length) and from S11 itself. Whichever missed less on the solves so far
chooses the next step, within a trust region that shrinks when both were wrong and grows when
they were right. The first length sets the frequency, so the first steps after the first solve
only centre the dip. When the steps stop gaining it starts once more from the centred drawing:
a drawing far off its band can have the lower |S11| there and lead away from the answer.

On 108 made-up antennas (one resonance or two, with and without a feed's inductance, three starts
each) 78 can meet -10 dB over 2.4-2.4835 GHz by a search of the whole range. Within 12 solves the
tuner met it on 74 of them, with 4.5 solves on average. The sensitivities it reports there miss the
true Z slope by 16 % in the middle case and by over 39 % in one of four.

## Measured runs

All on 1.53 mm FR4, EMerge's `fast` mesh, on a machine busy with other solves.

| asked | starter, board / strip | solves | result |
|---|---|---|---|
| 2.4-2.4835 GHz, -10 dB | `ifa`, 30 x 50 / 8 mm | 2 | met: -12.8 dB, total efficiency 88 % |
| 2.4-2.4835 GHz, -10 dB | `loop`, 30 x 50 / 8 mm | 2 | met: -11.3 dB, 85 % |
| 698-960 MHz, -6 dB, `goal="matched"` | `element`, 60 x 125 / 14 mm | 7 | met behind a pi: -6.8 dB; the first drawing had -5.0 |
| 902-928 MHz, -10 dB | `ifa`, folded, 40 x 80 / 15 mm | 7, then 9 more | **not met**: -6.4 dB; -10.1 dB behind two parts |

A solve took 1 to 2 minutes at 2.4 GHz and 2 to 6 below 1 GHz.

The margins of the loop, the LTE element and the 915 MHz match are under the 1.8 dB that EMerge has
been off by, so they are not proof; the tool says so in `notes`. The parts leave out their
tolerance: `tune_antenna_match` has the yield.

The folded 915 MHz inverted-F shows what its two lengths cannot do. Moving limb and tap took R at the
band's middle only from 16 to 20 ohm, where the shape needs 26 or more for -10 dB, and with a Q of 24
nothing was left over for the band's ends. `sensitivities` says as much (1 to 2 ohm a millimetre); the way on
is another drawing (a wider arm, fewer folds) or the two parts.

One run of each of the two lower bands was stopped by the machine's memory with other solves beside
it. The tool kept what it had solved, and the 915 MHz tune went on from that `drawing`.

## Against the second solver

`openems_antenna_gate` on two boards tuned for 2.4-2.4835 GHz, each the file as
`construct_antenna` wrote it, about 3 M cells at 0.3 mm. **Both passed.** The runs took 76 and 81
minutes on a machine shared with other solvers.

| | inverted-F: EMerge | openEMS | loop: EMerge | openEMS |
|---|---|---|---|---|
| worst S11 in the band | -12.8 dB | -12.6 dB | -11.3 dB | -11.4 dB |
| dip | 2.468 GHz | 2.495 GHz (+1.1 %) | 2.475 GHz | 2.486 GHz (+0.5 %) |
| band held at -10 dB | 380 MHz | 344 MHz | not kept | 277 MHz |

Two boards at one frequency, so they show that the drawing, the file and the port are read alike
by both solvers. They are not a measure of the error over other shapes. The LTE element and the
902-928 MHz board have not been through the gate.

The committed 2.4 GHz inverted-F, drawn again with the kit, gives the committed board's result on
both solvers: `antenna_redraw_1085_2026-12-31.md`.

## DRC

KiCad's DRC, every severity, as written and again after a refill, under the project made for JLCPCB's
two-layer process, at the kit's default margin of 0.5 mm. No board has an error or an unconnected item.

| board | violations |
|---|---|
| starters `ifa` and `loop`, 30 x 50 mm, 2.4 GHz | none |
| starters `inverted_l` and `element`, the same | one warning, `isolated_copper`: their ground has no pad |
| the committed 2.4 GHz inverted-F drawn again (`antenna_redraw_1085_2026-12-31.md`) | none |
| the published antennas, all six drawings (`antenna_published_1085`) | none |

A drawing that asks for less than 0.5 mm to the edge can break KiCad's default clearance: two of the three
redrawn boards do, on purpose. The tests are `test_what_drc_says_of_every_starter` and
`test_the_default_board_passes_drc_as_it_is_written`.

## What review found

Two rounds of adversarial review ran on the code. The first found 43 defects, all reproduced:
among them a drawing whose short ended on nothing, a ground via in the feed pad, a gap port with
no gap, `met: true` for a match that was not on the board, and a sweep file that could overwrite
a measurement. Each has a test in `test_construct_antenna_1085.py` or
`test_compare_ceramic_antennas_1086.py`.

The second round reported 42 more; its own check confirmed 36, and those are fixed. The largest
group was in the rule for folds and gaps. It compared legs and edges in pairs, and so it refused a
finely stepped arc and a closed ring while it passed a needle, a slot beside a joint and two pieces
that meet at a point. It was replaced by `antenna_kit_shape`, which lays the pieces over one another
on a 12.5 um grid and looks at the metal that results. Others: a tuner that followed a start off its
band, sensitivities with the wrong sign, a dual-band option its own tool refused, a sweep of a
renamed board that was deleted, and a ground pour that lost half its area at KiCad's next refill.

A third round looked only at what the second had changed, and found 12 more, all fixed: a sound
meander refused where a turn met the edge of the window looked at, a matched tune that gave back a
drawing that missed the bar though it had solved one that held it, two bands 143 % apart offered to
one resonance, and networks of parts that held the bar but were never tried.

A last, small round on the planner after its study found ten things, all confirmed and fixed: most of
them claims in this page that said more than the boards show, and one wrong result, "fits" at a
bar of -15 dB for a band that a third of the solved boards do not hold there.

The shape check now agrees with an exact geometry library (shapely) on 97 % of 1,792 random sets of
rectangles and spiky polygons; the rest are needles and notches near the limits, nearly all let
through. Of 1,179 random meanders with traces from 0.12 and gaps from 0.2 mm, at any angle, it
refused none.

## What it does not know

- No board drawn with it has been made or measured. Two published antennas were rebuilt with it since
  and compared with their measurements: `antenna_published_1085_2026-12-30.md`.
- A housing, a battery, a hand, the parts beside the antenna.
- A patch over ground, inner layers, more than one port.
