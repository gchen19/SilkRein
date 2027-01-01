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
