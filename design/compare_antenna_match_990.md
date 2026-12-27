# Ideal, buyable and your own part, side by side (#990)

`compare_antenna_match` answers what `tune_antenna_match` leaves open: is the part sold, what
does it cost, what is lost against ideal, and is the part in the drawer good enough.

## Two made-up antennas on the live catalogue

One series resonance each, 12 % and 10 % above the band, pi footprint, 1.0 mm FR4, 100 boards.
JLCPCB's catalogue read on 2026-12-27: 278 LQW15AN, 89 LQG15HS and 208 GJM1555C1H part
numbers in stock. S11 and power are the worst in the band.

| 2.400-2.4835 GHz, 18 ohm | S11, dB | power less than ideal, dB | boards that pass | parts, $ a board | loading fee, $ an order |
|---|---|---|---|---|---|
| ideal, 3 parts | -24.6 | 0 | | | |
| the ideal values in typical parts | -10.7 | | | | |
| recommended, 2 parts | -20.1 | 0.14 | 100 % | 0.084 | 6 |
| lowest part cost, 1 part | -10.9 | 0.41 | 100 % | 0.019 | 3 |
| fewest parts, 1 part | -11.1 | 0.37 | 100 % | 0.041 | 3 |
| around an LQG15HS3N0S02D, 3 parts | -21.1 | 0.13 | 100 % | 0.119 | 9 |

| 5.150-5.850 GHz, 20 ohm | S11, dB | power less than ideal, dB | boards that pass | parts, $ a board | loading fee, $ an order |
|---|---|---|---|---|---|
| ideal, 3 parts | -17.2 | 0 | | | |
| the ideal values in typical parts | -7.8 | | | | |
| recommended, 1 part | -8.3 | 0.63 | 0 % | 0.055 | 3 |
| lowest part cost, 1 part | -8.2 | 0.66 | 0 % | 0.020 | 3 |
| most power, 2 parts | -9.1 | 0.51 | 0 % | 0.092 | 6 |
| most boards pass, 3 parts | -9.5 | 0.56 | 22 % | 0.103 | 9 |

At 2.4 GHz the choice is about money. At 5 GHz ideal parts pass the -10 dB bar with 7 dB to
spare and no network of stocked parts reaches it: the antenna has to move, and the ideal row
alone would have hidden it.

`ideal` runs on a finer grid than parts are sold in (0.05 pF and 0.1 nH steps at the small
end). On standard values it lost to stocked parts by up to 1 dB of power; on the fine grid no
network of 66 random antennas (434 MHz-5.5 GHz, 4-300 ohm, Q 3-20) beat it by 0.03 dB.

## What a part's curve rests on

- `measured`: the maker's `.s2p`. A part in series has S11 + S21 = 1, one to ground
  S21 - S11 = 1; which one is read from the file, and a file that is neither is refused. Written
  out and read back, a part returns within 0.2 % in the band.
- `datasheet`: Q at one frequency, self-resonance and DC resistance make an L with a parallel C
  and a loss that rises as the root of frequency.
- `typical`: the family. For the multilayer LQG15HS, `R = L (a sqrt(f) + b f^2)` in parallel
  with C, fitted to five values of `design/openems_real_part_match_2026-12-08.md`: Q comes back
  within 22 % at 0.9, 1.94 and 5.5 GHz.

## Choices

- Only JLCPCB is searched by series: its catalogue answers by part-number prefix without a
  key, 100 rows a request. The answer is kept for an hour.
- A catalogue row whose stated value contradicts its part number is dropped.
- The stock asked for is a part for every slot of every board, so a network that uses one value
  twice can still be bought.
- A listing's Q and self-resonance are a guaranteed minimum, so they do not replace the
  family's curve of a known part. Figures the caller gives do.
- Mouser's figures are shown on the chosen parts only, never used to model or choose one: its
  terms allow display.
