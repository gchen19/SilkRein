# Two published antennas, rebuilt and compared with their measurements (#1085)

No antenna figure in this repository had been compared with a measurement. This page does it for
two antennas of Texas Instruments whose copper, board and measured |S11| are all published.

## The rule, written before the first solve

The figures read from the documents and the rule are in `antenna_published_1085/measured.json`.
They were committed before anything was solved.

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
