# Matching parts from DigiKey, on solved boards (#1084, #1083, #1097)

`compare_antenna_match` (#990) was written without supplier keys. This is its first run with
live DigiKey and Mouser answers (2026-12-29), and what came of it. Prices, stock and part data
of the two are not repeated here: their terms do not allow it.

## What the suppliers give

| | inductor | capacitor | used for |
|---|---|---|---|
| JLCPCB | series, value, often Q and self-resonance | series, value | choosing |
| DigiKey | value, tolerance, Q at one frequency, self-resonance, DC resistance | value, tolerance, "High Q, Low Loss" | choosing, since #1084 |
| Mouser | a description | a description | price and stock of the chosen parts |

Every part JLCPCB's search chose in four cases was found by its exact number at both others.
Two faults showed, both #1083: a 01005 part, which DigiKey writes `01005 (0402 Metric)`, passed
as 0402; and a part with no stock read as "unknown", because DigiKey sent no total for it and a
zero for each packaging.

## How far listed figures can be trusted

A listing's Q (at 100-500 MHz), self-resonance and DC resistance, modelled by
`match_part_data.from_figures`, against the curve of the part's family. Eleven Murata parts,
1.0-22 nH; the ratio is listed over known, for parts whose self-resonance is at least 1.5 times
the frequency by both (the tuner uses no others).

| | 0.915 GHz | 2.45 GHz | 5.5 GHz |
|---|---|---|---|
| parts compared | 11 | 10 | 4 |
| reactance | 1.00-1.13 | 1.00-1.31 | 1.02-1.15 |
| resistance | 0.62-1.40 | 0.42-1.23 | 0.25-0.85 |

The highest reactance ratios of the first two columns are 22 nH parts; up to 10 nH it stays
within 1.11. A listing states the lowest self-resonance the maker guarantees, which bends the
curve too early. So the value is close and the loss is too kind at 5 GHz. The part's note says it there, and a
part of a known family goes first unless price decides. The known curves are themselves models
(0402HP's circuit for wire-wound, a fit within 22 % for multilayer): this is a comparison of
two models, not with a measurement.

## Real antennas

The recorded full-wave sweeps of #641 instead of made-up resonances: pi footprint, 1.0 mm FR4
pads, 100 boards. S11 and power are the worst in the band.

| 902-928 MHz inverted-F | S11, dB | power less than ideal, dB | boards that pass |
|---|---|---|---|
| ideal | -19.9 | 0 | |
| JLCPCB, recommended | -11.4 | 0.61 | 100 % |
| JLCPCB, lowest part cost | -11.2 | 0.91 | 39 % |
| DigiKey, recommended | -10.9 | 0.65 | 100 % |
| DigiKey, lowest part cost | -10.5 | 0.66 | 57 % |

| 5.150-5.850 GHz inverted-F | S11, dB | power less than ideal, dB | boards that pass |
|---|---|---|---|
| ideal | -16.6 | 0 | |
| JLCPCB, recommended | -13.5 | 0.18 | 100 % |
| JLCPCB, lowest part cost | -10.9 | 0.37 | 68 % |
| DigiKey, recommended | -13.2 | 0.17 | 100 % |
| DigiKey, lowest part cost | -10.9 | 0.30 | 47 % |

The recommended networks hold on every board drawn within the parts' tolerances; the cheapest
ones do not.
The 915 MHz board was refused by its gate with the match it carries (-2.3 dB): parts in stock
bring that same antenna under the bar, on paper. Neither board has been built.

## Choices

- At most six inductor and six capacitor values are asked for: those of the best typical network
  of each part count, then of the next best within 0.5 dB, a network's all or none.
- Two pages of 50 are read for a value, DigiKey's largest page. What is left unread is named in
  `problems`. One value of the 24 above had more than 100 parts in stock.
- A whole value is asked for as listings write it (#1097). Of the first 50 answers to `2nH 0402`
  one was a 2 nH part of that size; of those to `2.0nH 0402`, 46. For 1 pF it was 5 and 44.
- The packaging quoted is the smallest minimum order that has the stock, and "lowest part cost"
  counts that minimum: a reel's piece price does not win an order of 100.
- One supplier per network. JLCPCB's loading fee is not in DigiKey's cost, nor is shipping, so
  the two costs are not one scale.
- Only the maker's part number goes to the board, not DigiKey's.
