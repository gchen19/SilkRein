# The registered run of #1006

Both arms drawn on 2026-12-29 at commit `f7e9b8568` (the freeze), one after the other on an idle machine
with 4 cores, 3 circuits at a time. This part was written before the locked pairs were judged.

## Drawn

| | 16-25 parts, rule | 16-25, search | 26-40, rule | 26-40, search |
|---|---|---|---|---|
| circuits | 40 | 40 | 40 | 40 |
| drawn, netlist equal to the spec | 38 | 38 | 37 | 37 |
| declined | 2 | - | 2 | - |
| no sheet, the build refused it | 0 | 2 | 1 | 3 |
| seconds, median | 29 | 335 | 40 | 296 |
| crossings, median | 2 | 0 | 8 | 0 |
| LETHAL / HARD of `score_schematic`, sum | 47 / 9 | 38 / 168 | 40 / 21 | 58 / 242 |
| ERC errors, sum | 4 | 4 | 7 | 16 |

Both arms draw 71 circuits: 36 and 35 pairs. Without a rule sheet, and so ties: `lock028`, `lock038`,
`lock041`, `lock067`. Without a search sheet, and so left out: `lock005`, `lock006`, `lock048`, `lock052`.
`lock045` has neither.

`lock006` (24 parts: six displays, six resistor networks, six latches) has 3226 crossings on its rule
sheet. Its netlist is right and nobody can read it. It is in no pair, for the search engine delivers no
sheet of it, so the judging does not show it. All other rule sheets have 99 crossings or fewer.

## Measure 1, correct

- Netlist: holds on all 75 rule sheets.
- **ERC: does not hold as written, in either band.** "No kind of ERC error occurs more often than on the
  search engine's sheet of the same circuit": `power_pin_not_driven` occurs more often on the rule sheet of
  `lock009` (1 to 0), `lock070` (1 to 0) and `lock072` (2 to 0).
- What it is: a plain output pin of the circuit feeds a supply net. KiCad reports that on every drawing:
  as `pin_to_pin` (output against power output) when the net has a PWR_FLAG, which the search engine sets,
  and as `power_pin_not_driven` when it has none. On each of the three circuits the search engine's sheet
  has as many ERC errors in all, or more (4 to 4, 1 to 2, 2 to 2).
- The measure did not foresee that one fault can have two names. It is not reworded after the fact: by
  the protocol both bands fail on it. Whether that decides is the owner's call.
