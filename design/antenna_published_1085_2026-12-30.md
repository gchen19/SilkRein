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
