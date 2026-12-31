# Two published antennas, rebuilt and compared with their measurements (#1085)

No antenna figure in this repository had been compared with a measurement. This page does it for
two antennas of Texas Instruments whose copper, board and measured |S11| are all published.

## Result

Judged on the openEMS gate by the rule below, which was committed before the first solve:

| board | dip solved | measured | frequency | width at -10 dB |
|---|---|---|---|---|
| DN023, 868 MHz, L6 = 11 mm | 851.1 MHz | 849.0 | +0.2 %, agrees | none, fails |
| DN023, L6 = 9 mm | 861.8 MHz | 861.4 | 0.0 %, agrees | none, fails |
| DN023, L6 = 3 mm | 885.4 MHz | 897.2 | -1.3 %, agrees | none, fails |
| DN023, L6 = 1 mm | 891.7 MHz | 911.2 | -2.1 %, agrees | none, fails |
| CC2430DB, 2.4 GHz | 2283.0 MHz | 2424.1 | -5.8 %, close | 301 MHz against 378 (-20 %), passes |

Only L6 = 3 mm ran to the gate's own end. L6 = 11 and 1 mm were stopped at about -32 dB; L6 = 9 mm and the
CC2430DB were cut off after two hours and read from their port records. The last section says why, and what
it is worth.

* **The one width that passes is not a firm pass.** TI's curve lies within 0.3 dB of -10 dB from 2184 to 2260
  MHz, and 0.3 dB is the error of reading it. Its width is 378 MHz as read and 358 to 471 within that error, so
  the solved one is 16 to 36 % narrower, and 30 % was allowed.
* **A millimetre of DN023's arm: fails.** 4.0 MHz solved, 6.2 measured (-35 %, and 15 % was allowed).
* **The match of DN023: fails.** It is -4.6 to -5.3 dB at the dip, where TI measured -26 to -31 dB. The
  cause is open: a measuring cable accounts for part of it, on a model with a guess in it.
* **CC2430DB, not judged: with its feed redrawn as TI measured it, it agrees.** It solved at 2398.3 MHz
  (-1.1 %) and 414 MHz wide (+9 %). The drawing was corrected after the first result was seen, so it does not
  change the row above.

**What this supports.** The frequency of an antenna drawn with `construct_antenna` and solved by the gate, to
about 2 %. That is judged on DN023 alone. The 2.4 GHz board was 5.8 % low, and met it only as redrawn after its
result was known. **What it does not.** The depth or the width of a match on a ground much smaller than a
quarter wave, or what a small change of a length does there. Two antennas of one maker are a small sample.

## The rule, written before the first solve

The figures read from the documents and the rule are in `antenna_published_1085/measured.json`.
They were committed before anything was solved. Two judged figures changed since: the CC2430DB's
-10 dB edges were read again as 2259.6 and 2638.0 MHz, not 2266.8 and 2639.0, after EMerge had solved the
board and before the gate had. The measured width went from 372 to 378 MHz, and the verdict is the same with either.

* **What is judged.** The openEMS gate, at its default cell, on the board that `construct_antenna`
  writes from the drawing. Nothing is tuned. The laminate is FR-4 with a dielectric constant of 4.5
  (what TI states for its boards of this kind) and a loss tangent of 0.02, under a solder mask of
  the thickness JLCPCB publishes.
* **Frequency of the dip.** Within 3 % agrees, within 6 % is close, beyond it does not agree.
* **Width at -10 dB.** Within 30 %.
* **What a millimetre of arm is worth** (DN023, four lengths). Within 15 %.
* **Depth of the dip** is not judged beyond reaching -10 dB.

EMerge, which `construct_antenna` tunes with, is reported beside it and not judged.

## A second question, written after the first solve and before the second

The first solve (DN023, L6 = 11 mm, EMerge) put the dip at 851.9 MHz against 849.0 measured, and
its match far off: 11.6 + j14.5 ohm and -3.8 dB, where TI measured -27 dB. TI measured through a
coaxial cable soldered to a ground of 45 x 31 mm at a wavelength of 350 mm, and its AN058 warns
that a ground this small drives the outside of the cable. If the cable is the cause, then a metal
shield joined to the ground at the feed and led away from the antenna

* raises the resistance at the dip several times, and the dip passes -10 dB for some lengths;
* moves the frequency of the dip by little, under 3 %;
* changes the CC2430DB, whose ground is 0.8 of a wavelength long, much less.

The cable's length and route are not published, so agreement here explains the gap and does not
prove its cause. It cannot turn the judged result, which stays the bare board's.

*Corrected after all solves; the text above is as first written.* DN023 does not say how its curves were
taken. It refers to AN058, which solders a cable to the board and puts ferrites on it where the ground is
small. So a plain cable on that ground is an assumption. The 0.8 is the length of the CC2430DB's board; its
ground is 0.72 of a wavelength.

## A third question, written before its solves

Four readers who had not drawn the boards checked them. They found the plots read right to 0.5 MHz,
the copper right to 0.1 mm, and three things wrong:

* **The CC2430DB's port was in the wrong place.** Figure 14 of SWRA161B is a photograph of TI's cable
  on this very board, soldered to the 0.46 mm trace at the ground's edge. The judged drawing has
  its port 3 mm behind, down a line that is not 50 ohm. `cc2430db_feed_point.json` is the corrected
  drawing. It was made after the first result was seen, so it does not replace the judged one.
* **The first cable was no fair test.** A bare metal rod with an open end resonates by its length;
  a cable to an analyser is long and loses what runs along it. Its three lengths moved the dip by
  -2.2 to +5.6 % and the resistance to 16 to 30 ohm, so two of the three expectations above failed.
* **The width says more than the depth.** TI's curves have a quality factor of 11. The bare board
  solved here has one of about 40, and an object this small can hardly get under 20 on its own.

What is expected now:

* CC2430DB with its port at the feed point: the dip between 2350 and 2450 MHz. Under 2350 the
  port does not explain the gap.
* DN023, L6 = 9 mm, with 250 mm of cable under a lossy sleeve: over 45 ohm and 45 to 65 MHz wide
  at -10 dB if the cable is the cause; under 25 ohm it is not. Two sleeves, since the loss is a guess.

*Added after the solves; the text above is as first written.* The 0.5 MHz holds for the dips. One edge of the
CC2430DB's curve was 7 MHz off (see the rule). Its corrected drawing changes more than the port's place: it
has TI's pad and the end of its trace behind the port, and the opening of the top ground and the vias as in
the gerbers.

## What EMerge says (reported, not judged)

Every row is in `antenna_published_1085/predicted.jsonl`; `antenna_published_bench.py report` prints
them beside the measurements. EMerge has no solder mask and no copper
loss.

| board as drawn | dip solved | measured | | S11 at the dip | measured |
|---|---|---|---|---|---|
| DN023, L6 = 11 mm | 851.9 MHz | 849.0 | +0.3 % | -3.8 dB | -27.1 dB |
| DN023, L6 = 9 mm | 862.8 MHz | 861.4 | +0.2 % | -3.9 dB | -31.3 dB |
| DN023, L6 = 3 mm | 887.4 MHz | 897.2 | -1.1 % | -4.1 dB | -30.6 dB |
| DN023, L6 = 1 mm | 894.5 MHz | 911.2 | -1.8 % | -4.1 dB | -26.2 dB |
| CC2430DB | 2301.8 MHz | 2424.1 | -5.0 % | -38.3 dB | -24.2 dB |
| CC2430DB, port at the feed point (drawn later) | 2428.5 MHz | 2424.1 | +0.2 % | -28.8 dB | -24.2 dB |

* **DN023: the frequency is right and the match is not.** The board alone is 12 to 13 ohm at its dip
  and never reaches -10 dB. A millimetre of L6 is worth 4.2 MHz and TI measured 6.2 (-31 %).
* **CC2430DB: the way its feed was drawn was the error.** With the feed as TI's cable saw it the dip
  moves up by 127 MHz, inside the 2350 to 2450 MHz written down first. Its width at -10 dB is
  458 MHz against 378 (+21 %). The port's place, the pad behind it and the opening in the ground changed
  together and were not solved apart. By an estimate on the judged sweep, taking 2.7 mm of ideal line off
  it, the port's place is worth half to two thirds of the shift.

## The measuring cable: a large effect, and not the whole answer

DN023 at L6 = 9 mm, 250 mm of cable with a lossy sleeve from 30 mm on:

| | dip | resistance | S11 | width at -10 dB | radiated, at 866.5 MHz |
|---|---|---|---|---|---|
| board alone | 862.8 MHz | 12 ohm | -3.9 dB | none | 81 % |
| sleeve of loss tangent 1 | 886.2 MHz | 34 ohm | -13.9 dB | 32 MHz | 28 % |
| sleeve of loss tangent 3 | 878.8 MHz | 32 ohm | -12.3 dB | 26 MHz | 23 % |
| written down first, if the cable is the cause | | over 45 ohm | | 45 to 65 MHz | |
| measured | 861.4 MHz | | -31.3 dB | 52 MHz | |

The answer is between the two bars, so **the cable is neither confirmed nor ruled out as the cause**.
It does raise the resistance nearly three times and takes the dip past -10 dB. The added resistance is
power lost in the sleeve, which stands for what a long cable carries away. At 866.5 MHz over 70 % of what
goes in is lost, about two thirds of the input in the sleeve and the rest in the laminate, with no more
radiated than before. It does not mend the
trend: from L6 = 9 to 1 mm the dip moves 27 MHz with the cable, 32 without and 50 measured. The
route and the loss could be varied until the figures fit. TI publishes neither, so that would show
nothing, and it was not done.

The cable moves the frequency too: at 9 mm it takes the dip from +0.2 % to between +2.0 and +2.9 %, and at
1 mm from -1.8 to -0.6 %. The metal rods moved it by up to 5.6 %. If a cable did act on TI's board, part of the
agreement of the bare one is chance.

TI also writes that a larger ground brings no "big changes in reflection or bandwidth" (DN023, page 10),
though on page 3 that the ground's size affects the impedance. If the first holds here, the gap in the match
is not an effect of the ground's size alone. That was not tested.

On the CC2430DB with its port at the feed point, the same cable led as in TI's photograph moves the
dip by +1.7 % to 2470.0 MHz, with -26.3 dB and 379 MHz of width. That board's ground is 0.72 of a
wavelength long; DN023's 45 x 31 mm is 0.13 by 0.09.

**So |S11| taken through a plain cable cannot settle a disagreement on a ground much smaller than a
quarter wave.** Such a board needs a choke or ferrites on the cable, or a measurement without one.

## How the gate was run, written after its first case and before the others

The gate stops when the energy has fallen by 50 dB. DN023 rings for so long that it would first meet
the gate's cap of four pulse lengths: at L6 = 9 mm it was stopped by a two-hour limit on the job, at
step 209,898 of 227,720 and -42.7 dB. The row is read from the port signals that run had written
(`antenna_published_bench.py recover`). Cutting the same record shorter shows what the last part adds:

| energy left | -18 dB | -28 dB | -34 dB | -38 dB | -42.7 dB |
|---|---|---|---|---|---|
| dip, MHz | 861.8 | 861.4 | 861.4 | 861.6 | 861.8 |
| S11 at the dip | -7.5 dB | -5.3 dB | -4.9 dB | -4.8 dB | -4.6 dB |

The frequency is settled early and the dip only gets shallower, so what the rule judges here does not
depend on the end of the ring-down. The other cases were then stopped at -32 dB, on the gate's own
mesh. This was a change to how the rule was to be applied, made for time.

**It was a bad saving, and two cases are to be run again.** Written before those runs:

* DN023, L6 = 3 mm: the gate refused the row, because |S11| reached +0.17 dB on a passive port. The
  record had been cut off while it still swung. Its dip had stood at 884.8 MHz since step 130,000 of
  156,492, but a refused row judges nothing.
* CC2430DB as first drawn: read from its port record at 2286.8 MHz, because a fault of the bench, since
  mended, lost the gate's own answer. Its dip was still falling, by 1 MHz in the last
  1,800 steps, and at -5.7 % it stands close to the 6 % where "close" ends.

Both run again to the gate's own end, -50 dB or its cap of steps. Those rows are the judged ones, on
whichever side of a bar they fall. DN023 at 1 and 11 mm are kept: the gate accepted them, and their
dips moved by 0.2 MHz or less over the last 25,000 steps.

What the two runs gave:

| | stopped at -32 dB | run to the gate's end | |
|---|---|---|---|
| DN023, L6 = 3 mm | refused (884.8 MHz, -5.3 dB) | 885.4 MHz, -4.7 dB | accepted, -49.8 dB at the cap |
| CC2430DB | 2286.8 MHz, 294 MHz wide | 2283.0 MHz, 301 MHz wide | stopped at two hours, -41.0 dB |

The CC2430DB did not reach the gate's end: the two-hour limit on the job stopped it at step 60,088, and
its row was read from the record, as at L6 = 9 mm. Its energy was then swinging between -47 and -41 dB.
Over the last 8,000 steps its dip moved by 0.5 MHz and its -10 dB edges by 0.1 MHz. "Close" ends at 2278.7
MHz, 4.3 MHz lower.

So the two DN023 rows that were kept may be 0.6 MHz or so low and half a decibel too deep. The drawing with
its feed corrected was stopped at -32 dB too, a little earlier; the first drawing moved by another 7 MHz down
from that step, and grew 7 MHz wider, so it may too. None of this turns a verdict. Do not shorten the gate's ring-down to save time on a board that rings.

A run stopped by the job's time limit is read by `antenna_published_bench.py recover`. It asks of the log what
the gate asks: that no copper was left out, that the source had ended well before the run did, and that the
energy fell. Both judged rows that came this way pass. On the 1 mm case,
whose run the gate finished, that gives the gate's own figures to the last digit.

The quick openEMS engine of `antenna_estimate` was started on DN023 and not run to a result. It had 1.79 million
cells and a time step of 4.59e-14 s, the gate 3.38 million and 8.01e-14 s: about the same work for the same
ring-down. Its own stop is -30 dB, so it would have ended sooner, and no better rung down than the row that
was refused.

The boards declare a solder
mask on their top face only, since `construct_antenna` writes none for the bottom.
