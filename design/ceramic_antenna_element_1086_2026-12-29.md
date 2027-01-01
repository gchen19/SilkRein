# A ceramic antenna as a small element on a ground that radiates (#1086)

`compare_ceramic_antennas` says what each catalog ceramic is worth on the caller's own board.
Under it is `silkrein.em.openems.chip_element`; the bench is `chip_element_rigs.json`, made by
`kicad_mcp/scripts/chip_element_bench.py`.

> **Corrected 2027-01-01.** Nine of the twelve parts were drawn here from the catalog's dimensions in a way
> the vendors' drawings contradict: 0868AT43, 0915AT43, 0830AT54, ANT3216, W3006, 1575AT43, and the three
> without a figure. The tables here are what those drawings gave. The redrawn boards, with the
> errors that count now (1.53 dB rms on 13 ceramic figures), are in
> [`ceramic_antenna_match_1086_2027-01-01.md`](ceramic_antenna_match_1086_2027-01-01.md).

## Why a second model

The surrogate of `openems_chip_antenna_check` draws a resonant block with a meander inside.
Four studies of it closed negative (SR-2270, SR-2325, SR-2363 and the ladder before them): its
radiation Q stays at 500 to 1500 where a real 2.4 GHz part's is near 15 to 30, so it has no
usable efficiency or bandwidth, and one solve takes 33 minutes.

A 3 mm part at 2.4 GHz, or a 15 mm one at 800 MHz, is far too small to radiate by itself. It
drives the board's ground, and the ground radiates. So the new model leaves the inside of the
part out: a conductor of the part's outline on its ceramic block, joined to the feed, **not
resonant**. What the inside adds is a circuit at the terminal: the reactance that brings the
part to resonance, with a quality of 100. EMerge solves it in about a minute.

## What it reads against the vendors

Each part on its own vendor's evaluation board, drawn from the dimensions the catalog
records. Published figures are the vendors' own, over the band given. The field model has no
fitted number. Laminate assumed 1.0 mm, εr 4.4, tan δ 0.02: no datasheet states it.

| part | ground, mm | band, MHz | Q | published | model | error |
|---|---|---|---|---|---|---|
| 2450AT18A0100001E | 39.5 x 20 | 2400-2500 | 13.1 | 74 % | 77 % | +0.2 dB |
| ANT3216LL00R2400A | 30 x 18 | 2400-2500 | 12.2 | 70.7 % | 82.7 % | +0.7 dB |
| W3006 | 74 x 37 | 2400-2483.5 | 24.0 | 68 % | 73 % | +0.3 dB |
| 2000AT18A0075001E | 39.5 x 20 | 1965-2040 | 32.5 | 60 % | 54 % | -0.5 dB |
| 1575AT43A0040001E | 80 x 40 | 1561-1602 | 38.4 | 50 % | 43 % | -0.7 dB |
| 0830AT54A2200001E | 120 x 60 | 824-960 | 13.1 | 53 % | 63 % | +0.7 dB |
| 0830AT54A2200001E | 120 x 60 | 700-800 | 29.1 | 43.7 % | 43 % | -0.0 dB |
| 0830AT54A2200001E | 60 x 60 | 824-960 | 61.8 | 17 % | 21 % | +0.8 dB |
| 0830AT54A2200001E | 60 x 60 | 700-800 | 90.0 | 18.3 % | 12 % | -1.7 dB |
| **0915AT43A0026001E** | 40 x 20 | 902-928 | 90.3 | 25 % | 15 % | **-2.2 dB** |
| **0868AT43A0020001E** | 40 x 20 | 858-878 | 94.7 | 26 % | 13 % | **-2.9 dB** |

Three more parts (2450AT42B100, 2450AT43B100E-AEC, ACAG0801-2450-T) are solved and have no
published efficiency to compare with. W3006 is published as 65 % at the band's edges and 70 % at
its peak; 68 % stands for the band. Each row is solved at the middle of its own band.

Five boards test the model with no ceramic in doubt: a metal box of 12 x 3 x 2.4 mm at
863-928 MHz (Ignion NN02-224). **Their figures come from web search excerpts of Ignion's notes
and of doi 10.3390/electronics12092067, not from the documents**: check them before leaning on
them.

| ground, mm | 120 x 60 | 75 x 54 | 40 x 54 | 40 x 40 | 40 x 20 |
|---|---|---|---|---|---|
| Q | 7.7 | 31.4 | 63.4 | 74.4 | 82.8 |
| published | 87.4 % | 61.2 % | 31.7 % | 27.5 % | 27.4 % |
| model | 86.3 % | 54.7 % | 31.7 % | 26.9 % | 23.8 % |

Over the 16 figures: **1.11 dB rms, 13 within 1 dB, worst -2.9 dB**; the ceramics alone
1.31 dB. Is that better than no model? Each figure guessed from the others:

| guess | all 16 | ceramics |
|---|---|---|
| the model | 1.11 dB | 1.31 dB |
| a line through efficiency against frequency | 1.91 dB | 1.65 dB |
| the mean of the others | 2.36 dB | 2.51 dB |

The one free number is the quality of the tuning reactance. It was set to 100, a round figure,
with the first boards already solved, so it is not a blind choice. At 50 / 100 / 200 / 300 the
rms is 1.72 / 1.11 / 0.87 / 0.82 dB. It was left at 100 because 200 is more than an 0402 part has.

## The misses

- **868 and 915 MHz on a 40 x 20 mm ground read 2 to 3 dB low.** It is not the assumed laminate
  or ceramic: 0.8 mm at tan δ 0.014 gives 15.3 % for 13.3, εr 20 gives 13.9 %, the conductor at
  the board instead of on top of the block 13.6 %. Nor is it the small ground as such: the metal
  box on the same 40 x 20 mm reads only 0.6 dB low. That leaves these two parts, or how they were
  measured. A feed cable that radiates would have this sign; it was not tested, and it would have
  to have spared the box.
- **The radiation efficiency is read at one frequency, the middle of the band.** On a small ground
  it rises steeply: 0830AT54 on 60 x 60 mm over 700-800 MHz read 14.5 % with it taken at 830 MHz
  and 12.3 % at 750 MHz, 0.7 dB apart with the same Z and Q. So each band has its own solve.
- **|S11| is the weak side.** It is read behind one reactance and a transformer; the vendors'
  boards have up to eight parts. It is within 4 dB of the vendors' minimum on every ceramic,
  on either side of it, and 6 dB off on the metal box. Do not quote it as a return loss.
- **The matching values are not predicted.** They need the inductance inside the part.

## From the vendor's board to yours

Two readings are at hand: what the model says of the part on your board, and the same with the
miss it had on the vendor's board taken off. The second is right if the miss belongs to the part,
the first if it belongs to the board. Where a part was published on two grounds, each can be
foretold from the other:

| rms, dB | the model alone | half the miss off | all of it off |
|---|---|---|---|
| a ceramic (0830AT54, 4 ways) | 1.02 | 0.99 | 1.20 |
| the metal box (20 ways) | 0.35 | 0.33 | 0.39 |

So taking the whole miss off, which is what the first version of this tool did, helps nobody.
The tool answers with the middle, and its range spans both readings plus the furthest a published
figure lay outside them, **1.7 dB**. That rests on **one** ceramic, so today a part may give a
third less than its figure says. It is a way to see that a board halves an antenna, not to choose
between two parts 1 dB apart; `close_to_best` marks those.

## One run

`compare_ceramic_antennas([30, 50], [2.4e9, 2.4835e9], 8, ground_lengths_mm=[20, 72],
max_solves=7)`: 594 s beside three other solves.

| part | vendor | expected here | range | Q here |
|---|---|---|---|---|
| 2450AT42B100 | none | 92 % | 53-95 % | 4.4 |
| W3006 | 68 % | 92 % | 60-95 % | 2.6 |
| ACAG0801-2450-T | none | 91 % | 53-95 % | 4.8 |
| 2450AT18B0100001E | 75 % | 86 % | 58-95 % | 6.7 |
| 2450AT18A0100001E | 74 % | 86 % | 57-95 % | 6.7 |
| ANT3216LL00R2400A | 70.7 % | 72 % | 45-95 % | 11.2 |

All six are `close_to_best`: a 30 x 42 mm ground is 0.34 wavelengths long at 2.44 GHz and
radiates well whatever drives it. Size, stock and price decide there. A seventh, 2450AT43B100E-AEC,
was left for want of a solve and is named in `not_solved`.

A longer ground is not always better (2450AT42B100):

| ground, mm | wavelengths | expected | Q |
|---|---|---|---|
| 20 | 0.16 | 83 % | 14.8 |
| 42 | 0.34 | 92 % | 4.4 |
| 72 | 0.59 | 81 % | 16.3 |

## What it does not know

A housing, a battery, a hand, a cable. Copper is a perfect conductor. Parts whose body lies in
from the board's edge or over ground, or that need a printed trace beside them, are not modelled;
the tool lists each with the vendor's figure and the reason as `not_modelled`. So is a band in
which a part was never checked, such as the 5 GHz side of W3006. 2450AT43B100E-AEC is drawn in
the strip at the edge, while its vendor puts it in a pocket cut into the ground. The rigs assume a body lies at the outer edge
of its strip where the catalog does not say. **No board of ours has been measured.**
