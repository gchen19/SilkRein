# Ceramic antennas, second round: bandwidth, place along the edge, start values (#1086)

The first round (`ceramic_antenna_element_1086_2026-12-29.md`) compared **efficiency** with the
vendors. Against the issue's four points that left open:

| the issue asks for | first round | open |
|---|---|---|
| 1. bench of bandwidth and efficiency | efficiency, 16 figures | bandwidth |
| 2. calibrate on one vendor board, foretell another | efficiency | matching values |
| 3. the tool ranks by bandwidth and total efficiency, with start values for the match | efficiency, matching loss in it | bandwidth, start values |
| 4. ground length and place along the edge as sweeps | ground length | place along the edge |

## Written before the solves

**Bandwidth.** For each vendor board, the widest range round the band's middle that the tuned
element holds under the vendor's own |S11| bar, over the vendor's band. Same tuning as before:
one reactance of quality 100 and an ideal transformer, here set for the widest range. Most
datasheets state only that the bar holds over the band, so their width is a **floor** and a ratio
under 1 is a miss. Two give the edges themselves (ANT3216LL00R2400A 160 MHz, ACAG0801-2450-T
157 MHz): there a miss is a ratio outside 0.8 to 1.25. No number is fitted to this.

*Not blind*: the worst |S11| in band of each board was known, so which rows pass is nearly known
too; the widths are not. Expected: the 2.4 GHz parts on short boards pass; 2000AT18, 1575AT43,
0868AT43, 0915AT43, ACAG0801 and 0830AT54 miss, with ratios of 0.5 to 0.9.

2450AT43B100E-AEC is now drawn in its 10 mm pocket and not with the whole end clear. Expected: a
higher Q than the 14.2 it had.

**The 2 to 3 dB at 868 and 915 MHz.** The first page names a feed cable that radiates as an untested
cause. Test: a 2.2 mm metal rod from the ground's far end, 100 and 300 mm long, on 0868AT43 and on
the metal box over the same 40 x 20 mm ground. The cable *can* account for the miss if 0868AT43
rises by 1.5 dB or more with either length. If the box, which the model reads only 0.6 dB low,
rises as much, then the cable is a possible cause and not a shown one. Expected: both rise.

**Place along the edge.** 2450AT42B100 on a 30 x 50 mm board at 2400-2483.5 MHz, all of the end
clear: on the short edge at 0.5, 6 and 12.5 mm from the corner, on the long edge at 0.5, 8, 16 and
22.5 mm (the middle). Expected: on the short edge Q moves by less than a third; on the long edge it
at least doubles from corner to middle, because the middle of a board is where the voltage of its
lengthwise current is zero.

**Start values.** The unknown is what the part holds inside. Taken as one series inductance of
quality 100, it is set so that the vendor's own network, on the vendor's own board, holds the
vendor's band best. That is one number a part, so whether the network then meets the bar tests the
model. Where a vendor publishes networks for two boards, the number from one board foretells the
other's; 0830AT54 is the only part with that, and the order of its eight parts is not in the
catalog, so this waits for the datasheet.

**Added the same day, before any datasheet was opened.** LCSC, a distributor of these parts, serves
the vendors' datasheets, with return loss plots in them, so:

- *Widths.* Where a plot shows both crossings of the vendor's bar, the published width is the one
  read from the plot, and the ratio is judged both ways: a miss is outside 0.8 to 1.25. Where it does
  not, the floor stands. The range is taken with the band's middle at its middle, the stricter
  reading of "round the band's middle", on both sides. Four of the widths had been looked at by then
  (2450AT18 pass; 2000AT18, 0868AT43, 0915AT43 short).
- *Start values, held out.* 0830AT54A2200001E has four published networks: two boards, two bands. For
  each, the inside inductance is set from that board alone. Then for a pair of boards A, B in one band,
  both ways (four cases): a network is designed for B from A's inductance, and is judged on B with
  B's own. What it must beat is what a user has today, A's published network soldered on B
  unchanged. **Passed** if in at least three of the four it gives at least 1 dB more power to the
  antenna at the band's worst point, and never less. Then the tool gives start values. If not, it
  gives the vendor's own network and says that is all there is.
- Seven other parts have one published network each. The inductance that fits is listed with the
  worst |S11| it leaves; those fits hold nothing out and decide nothing.

**Second addition, before any redrawn board is solved.** The datasheets show that eight of the eleven
vendor boards of the first round were drawn wrong; the catalog they were drawn from does not say.
Two readers read every sheet without seeing each other's answer and agree on all of this:

| part | drawn in the first round | the datasheet |
|---|---|---|
| 0868AT43, 0915AT43 | lying across the board's end, nothing beside it | standing out from the ground, a **hook of 0.5 mm trace** on its far pad (5 x 7 mm) |
| 0830AT54 | in the middle of the end, fed toward the middle | in the corner, fed at the corner, a **7 x 1 mm trace** on its far pad |
| ANT3216 | across, at the outer edge | standing out from the ground, 2.15 mm off it, a 2.5 mm strip on its far pad |
| W3006 | corner of the 37 mm end | a pocket in the middle of the 80 mm side (2021 edition; the 2007 one does not say) |
| 2450AT42B100 | 6 mm strip, fed across it | 3.86 mm strip, fed from the ground beside it |
| 2450AT43B100 | whole end clear; this morning a pocket in the middle | a 10 mm clearance in the **corner**, fed from the ground beside it |
| 1575AT43 (CE2) | fed across the strip | fed from the ground beside it |
| ACAG0801 | on the 50 mm end, fed across the strip | the populated one of two places is on the 90 mm side, fed from the ground beside it |

2450AT18 and 2000AT18 were right. What follows:

- The boards are drawn again from the datasheets and solved once. **Nothing in the model changes**: not
  the block's permittivity, the quality of 100, or the reading. Both tables are given, old and new.
- A trace on a far pad is joined to the part's conductor there.
- New to the bench: 0900AT43A0070 on its two grounds (a 22.5 mm trace; 48 % on the longer one),
  1575AT43 CE1 (width only, and **no matching part at all**), and an efficiency for ACAG0801, 73 %.
- Expected: 0868AT43 and 0915AT43, 2 to 3 dB low, come within 1.5 dB, because the hook makes the
  element three times as wide. The rest stay within 1.5 dB. If a board that read well gets worse, it says
  so here, and the better first figure was luck.
- The cable test is overtaken as an explanation if the drawing accounts for the miss; its runs are
  reported all the same.

**Third addition, after eight of the redrawn boards and before the rest.** The hook does not explain the miss:
0868AT43 reads 13.7 % with it (13.3 without), 0915AT43 15.0 %. The expectation above is wrong.
1575AT43 CE1, without any matching part, holds -9.5 dB over 77 MHz in the vendor's plot, and the model
makes its Q 44, a third of that width. Its ground is the same 40 x 20 mm. So the cable test is
run on the redrawn 0868AT43 and, new, on CE1, where no part's loss or value can be at fault. This one
is chosen after seeing the result, so it can suggest a cause and not prove it.

## What came out

*Corrections to the text above. The table lists nine parts of the twelve drawn, not eight of eleven. The two
readers did not agree on everything in it: ACAG0801's sheet has two places and does not say which was
measured; one reader took each, and the rig has the one drawn with a part in it beside the patterns. W3006's
sheet shows three places and names none; the rig has the one in its photograph. And "13.7 % with the hook, 13.3
without" compared two drawings that also differ in how the body lies.*

**The boards, drawn from the datasheets.** Error is the model's efficiency over the vendor's; width is
what the model holds at the vendor's bar over what the vendor's plot shows, both with the band's middle
at their middle. A dash: not published.

| part | ground, mm | band, MHz | Q | published | model | error | first drawing | width ratio |
|---|---|---|---|---|---|---|---|---|
| 2450AT18A | 39.5 x 20 | 2400-2500 | 13.1 | 74 % | 77 % | +0.2 dB | same | 0.81 |
| 2000AT18A | 39.5 x 20 | 1965-2040 | 32.5 | 60 % | 54 % | -0.5 dB | same | **0.71** |
| 2450AT42B100 | 36.1 x 20 | 2400-2500 | 22.7 | — | 68 % | — | — | **0.64** |
| 2450AT43B100 | 35.1 x 20 | 2400-2500 | 14.6 | — | 81 % | — | — | 0.87 |
| ANT3216 | 30 x 18 | 2400-2500 | 14.8 | 70.7 % | 77 % | +0.4 dB | +0.7 | **0.80** |
| W3006 | 30.8 x 80 | 2400-2483.5 | 16.7 | 69.5 % | 84 % | +0.8 dB | +0.3 | **1.55** |
| ACAG0801 | 43 x 90 | 2400-2500 | 14.0 | 73.3 % | 80 % | +0.4 dB | — | 0.84 |
| 1575AT43 CE2 | 80 x 40 | 1561-1602 | 27.7 | 50 % | 63 % | +1.0 dB | -0.7 | **0.78** |
| 1575AT43 CE1 | 40 x 20 | 1561-1602 | 43.7 | — | 47 % | — | — | **0.54** |
| 0900AT43 | 70 x 30 | 858-928 | 36.7 | 48 % | 45 % | -0.2 dB | — | 0.81 |
| 0900AT43 | 35 x 30 | 858-928 | 77.7 | — | 20 % | — | — | **0.34** |
| 0868AT43 | 40 x 20 | 858-878 | 90.5 | 26 % | 14 % | **-2.8 dB** | -2.9 | **0.36** |
| 0915AT43 | 40 x 20 | 902-928 | 85.6 | 25 % | 15 % | **-2.2 dB** | -2.2 | **0.39** |
| 0830AT54 | 120 x 60 | 700-800 | 18.7 | 43.7 % | 59 % | +1.3 dB | 0.0 | 0.84 |
| 0830AT54 | 120 x 60 | 824-960 | 7.4 | 53 % | 78 % | +1.7 dB | +0.7 | 1.15 |
| 0830AT54 | 60 x 60 | 700-800 | 61.8 | 18.3 % | 23 % | +1.0 dB | -1.7 | **0.57** (floor) |
| 0830AT54 | 60 x 60 | 824-960 | 40.0 | 17 % | 35 % | **+3.1 dB** | +0.8 | **0.67** (floor) |

- **Efficiency: the right drawings read worse.** The 13 ceramic figures are 1.53 dB rms off, 7 within
  1 dB; the 11 of the first round were 1.31 dB, 8 within 1 dB. The agreement on 0830AT54 was luck. A
  straight line through the vendors' figures against frequency, each guessed from the rest, does 1.60 dB (1.38
  when fitted to all 13), so for a part **on its
  vendor's own kind of board** the model is hardly better than that line. What it adds is the board:
  on the metal box, one part on five grounds, it is within 0.6 dB from 24 to 87 %.
- **Width: 6 of 17 pass, and 15 of 17 are too narrow.** ANT3216 misses by a hair (0.796). On grounds of
  40 mm and less below 1.6 GHz the model holds a third to a half of the vendor's width.
- **Three expectations were wrong.** (1) 868 and 915 MHz: the right drawing moves 0868AT43 from 13.3 to
  13.7 % only. The hook does matter: the standing body without it, solved afterwards to tell the two apart, gives
  7.5 %. (2) "The rest stay within 1.5 dB": 0830AT54 at 824-960 MHz reads +1.7 and +3.1 dB. (3) Widths:
  2450AT42B100 and ANT3216 were to pass and miss; ACAG0801 and 0830AT54 on its long ground were to miss and pass;
  0868AT43 and 0915AT43 are under the 0.5 to 0.9 expected.
- 1575AT43 CE2 was first redrawn with its body 0.8 mm too far in; a review of the drawings found it, and it was
  solved again (+0.8 dB before, +1.0 after).

**The cable.** A bare 2.2 mm rod from the end of the ground:

| | none | 100 mm | 300 mm | the vendor |
|---|---|---|---|---|
| 0868AT43, efficiency | 13.7 % | 75.6 % | 41.1 % | 26 % |
| 0868AT43, width at -9.5 dB | 12 MHz | 47 MHz | 17 MHz | 34 MHz |
| 1575AT43 CE1, width at -9.5 dB | 35 MHz | 44 MHz | 95 MHz | 65 MHz |
| metal box on 40 x 20 mm, efficiency | 23.8 % | 81.2 % | 48.2 % | 27.4 % |

By the rule above the cable *can* account for the miss, and since the box too rises by far more than
1.5 dB (5.3 and 3.1, against 7.4 and 4.8) and reads right without one, it is a possible cause and **not a shown one**. CE1 has no matching part, so
there the missing width is not in our parts either. What follows for a user: a product has no
measuring cable, so on a short ground its own figure may be below the datasheet's, toward the low end of
`range_pct`.

**Place along the edge.** 2450AT42B100, 30 x 50 mm board, 2400-2483.5 MHz:

| | from the corner | Q | model | width at -10 dB |
|---|---|---|---|---|
| short edge (44 mm ground behind it) | 0.5 mm | 7.1 | 89 % | 234 MHz |
| | 6 mm | 9.7 | 85 % | 186 MHz |
| | 12.5 mm, the middle | 10.6 | 84 % | 171 MHz |
| long edge (24 mm ground behind it) | 0.5 mm | 8.6 | 88 % | 210 MHz |
| | 8 mm | 17.8 | 77 % | 107 MHz |
| | 16 mm | 33.3 | 62 % | 59 MHz |
| | 22.5 mm, the middle | 33.4 | 62 % | 59 MHz |

On the long edge Q grows 3.9 times, as expected (at least 2). On the short edge it grows by half, more
than the third expected. **Keep the part at a corner; in the middle of a long edge this one kept
28 % of the width it had at the corner.**

**Start values: failed, so the tool gives none.** 0830AT54, power to the antenna at the band's worst
point, through 0402 parts with their losses:

| band | from | to | designed from the other board | the other board's network unchanged | gain |
|---|---|---|---|---|---|
| 700-800 | large | small | -13.3 dB | -23.5 dB | +10.2 |
| 700-800 | small | large | -7.5 dB | -7.4 dB | **-0.1** |
| 824-960 | large | small | -7.9 dB | -11.0 dB | +3.1 |
| 824-960 | small | large | -3.1 dB | -7.1 dB | +4.0 |

Three of four gain, one loses a tenth, and the rule said never less. The reason to believe the failure is
beside the table: the inductance that should be one number of the part comes out at 26.8, 0, 10.0
and 4.4 nH on its four boards. On the other parts the vendor's own network, with the best inductance,
meets the vendor's bar on three of twelve boards (2450AT43B100, W3006, ACAG0801). CE1 says why: with no part at all it
is at 50 ohm on the vendor's board, and the model has 6 ohm there. What is inside also transforms the
resistance, and that is not in any datasheet. So each ranked part carries the **vendor's own
network** (`vendor_match`), and the values for a board come from a VNA and `tune_antenna_match`.

The datasheets showed a **second part with two networks**, which the text above did not know of: 0900AT43 on its
70 and 35 mm grounds. There the inductance agrees, 38.3 and 39.4 nH, and the design gains 0.6 and 0.2 dB: never
worse, and under the 1 dB asked. It was run after the rule had failed and does not change that. It says that the
one inductance is not hopeless for a part with a plain network, and that even there it buys little. A third,
0915AT43, has in its current sheet a second board (CE2, 22 %, 2.2 nH and 5.6 pF) that is not drawn, because its
ground is not recorded in the catalog and the sheet at hand has one board.

`chip_element_bench.py starts` repeats the fits and this table from the sweeps `run` saved.

## Left as it is

- Half of the vendor board's miss is taken off. On the redrawn 0830AT54 the whole miss would do better
  (rms 1.96 / 1.22 / 1.03 dB for none / half / all), on the metal box worse (0.35 / 0.33 / 0.39). That is one
  ceramic, so the middle stays. A published figure now lies up to 1.4 dB outside the two readings, and every
  range is widened by that.
- The list is ordered by expected total efficiency, the matching loss in it. The width stands beside it with its
  own rank (`bandwidth_rank`); the two are not weighed into one number.
- 2000AT18 and 0915AT43 are drawn, and their plots read, from older sheets (2009, 2015) whose networks differ from
  the current revision's in the catalog: 5.6 / 10 / 10 nH for 3.3 / 7.5 / 10 nH, and a 4.7 **nH** shunt for
  4.7 **pF**. `vendor_match` is the current one and the answer names the other. With either, the fit misses the
  bar. 0868AT43's 26 % is also from a later revision than its drawing.
- Simplified in the drawings: lines and lands are bare 1 mm strips, side pads are left out, ground is on both
  layers though ANT3216's is on the bottom only, W3006 lies 0.4 mm out of its place to fit its pocket,
  and the empty second places on W3006's and ACAG0801's boards are drawn as ground.
- NN02-224's figures are still from search excerpts. The datasheet LCSC serves has no board drawing and
  only says "above 75 %".
- No board of ours has been measured.

## One run

`compare_ceramic_antennas([30, 50], [2.4e9, 2.4835e9], 8, parts=["2450AT42B100", "2450AT18A0100001E", "W3006"],
ground_lengths_mm=[72], edge_positions_mm=[6, 12], max_solves=6)`: 173 s.

| part | expected | range | width at -10 dB |
|---|---|---|---|
| 2450AT42B100 | 91 % | 52-95 % | 322 MHz |
| W3006 | 87 % | 57-95 % | 479 MHz |
| 2450AT18A0100001E | 86 % | 61-95 % | 254 MHz |

All three are `close_to_best`. The sweeps take the surest, 2450AT18A: 72 mm of ground gives 71 % and 93 MHz; at 6
and 12 mm from the corner it keeps 82 and 80 %, 200 and 181 MHz.
