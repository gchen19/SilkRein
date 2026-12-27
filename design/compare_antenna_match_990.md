# Ideal, buyable and your own part, side by side (#990)

`compare_antenna_match` answers what `tune_antenna_match` leaves open: is the part sold, what
does it cost, what is lost against ideal, and is the part in the drawer good enough.

## Two made-up antennas on the live catalogue

One series resonance each, 12 % and 10 % above the band, pi footprint, 1.0 mm FR4, 100 boards.
JLCPCB's catalogue read on 2026-12-27: 278 LQW15AN, 89 LQG15HS and 208 GJM1555C1H part
numbers in stock. S11 and power are the worst in the band.

| 2.400-2.4835 GHz, 18 ohm | S11, dB | power less than ideal, dB | boards that pass | parts, $ a board | loading fee, $ an order |
|---|---|---|---|---|---|
| ideal | -22.8 | 0 | | | |
| the ideal values in typical parts | -15.2 | | | | |
| recommended, 2 parts | -20.6 | 0.14 | 100 % | 0.087 | 6 |
| lowest part cost, 1 part | -10.9 | 0.41 | 100 % | 0.019 | 3 |
| fewest parts, 1 part | -11.1 | 0.36 | 100 % | 0.041 | 3 |
| around an LQG15HS3N0S02D, 3 parts | -20.9 | 0.12 | 100 % | 0.121 | 9 |

| 5.150-5.850 GHz, 20 ohm | S11, dB | power less than ideal, dB | boards that pass | parts, $ a board | loading fee, $ an order |
|---|---|---|---|---|---|
| ideal | -10.7 | 0 | | | |
| the ideal values in typical parts | -7.1 | | | | |
| recommended, 1 part | -8.3 | 0.33 | 0 % | 0.036 | 3 |
| most power, 2 parts | -9.1 | 0.21 | 0 % | 0.092 | 6 |
| most boards pass, 3 parts | -9.5 | 0.26 | 18 % | 0.103 | 9 |

At 2.4 GHz the choice is about money. At 5 GHz ideal parts reach the -10 dB bar and no
network of stocked parts does: the antenna has to move, and the ideal row alone would have
hidden it.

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
- Mouser's figures are shown on the chosen parts only, never used to model or choose one: its
  terms allow display.
