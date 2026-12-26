# Stage 1: agent places and a tool draws (P) against agent writes the file (A)

**Not separated. The registered rule asks for stage 2, but stage 2 can no longer show that P is better.**
12 cells: 6 circuits, each drawn once per arm by Opus 5.5 and by Sonnet 5.5. All 24 sheets match their netlist with 0 ERC
errors, so only the look and the effort differ. The first cell is in [`stage1_afe4ch`](../stage1_afe4ch/README.md), the other 11 are here.

| | P | A | tie |
|---|---|---|---|
| Model panel, 12 cells (**the registered score**: P 3 + 2/2 = **4 of 12**) | 3 | 7 | 2 |
| Owner, 11 cells, one vote corrected (as first cast: 2, 2, 7) | 3 | 1 | 7 |
| Sheets the owner would use as they are | 5 of 11 | 5 of 11 | |
| Median cost, Opus / Sonnet | $1.56 / $0.36 | $1.88 / $0.77 | |
| Median minutes, Opus / Sonnet | 7.9 / 2.8 | 9.0 / 6.4 | |
| Median output tokens, Opus / Sonnet | 40,215 / 17,965 | 54,732 / 43,741 | |
| Dollars per passing sheet, all 12 | $1.08 | $1.40 | |

P was cheaper, faster and used fewer output tokens in 11 of 12 cells, and in all 4 pairs where the owner found both sheets usable.

## What the rule says

Stage 1 stops at 2 or fewer and calls P better at 11 or more; 4 is in between, so the plan is 12 more cells. The sum can then
reach 4 to 16. "P is better" needs 17. So stage 2 can only choose between "not separated" (it needs at least 4 of the 12) and
"P is worse". Under "not separated" the registered tie-break is gate passes and median tokens; P meets both so far.

## Per circuit

| caller | circuit | parts | panel | owner | usable P / A |
|---|---|---|---|---|---|
| Opus | afe4ch | 42 | A | not asked: seen unblinded | |
| Opus | rs485_node | 45 | A | tie | no / no |
| Opus | USB hub flash | 9 | A | tie | yes / yes |
| Opus | rp2040_min | 40 | A | tie | yes / yes |
| Opus | solar charger buck | 14 | A | A | no / yes |
| Opus | daq_node | 89 | P | tie | yes / yes |
| Sonnet | solar charger buck | 14 | A | tie, then P when shown again | no / no |
| Sonnet | rs485_node | 45 | tie | P, by a tiny margin (corrected, see below) | no / no |
| Sonnet | afe4ch | 42 | P | tie | no / no |
| Sonnet | USB hub flash | 9 | tie | tie, and tie again | yes / yes |
| Sonnet | rp2040_min | 40 | A | P | no / no |
| Sonnet | daq_node | 89 | P | P | yes / no |

Panel controls: 0 false preferences in 10 (2 + 4 + 4).

## The judges and the owner

- Both chose a winner on 3 pairs: they agree on 2 and are opposite on 1. They also both tie on 1.
- **On 6 pairs the panel had a preference and the owner had none** (4 for A, 2 for P). By rule 12 of `DEVIATIONS.md` these are
  reported as style preferences, not better sheets. In 3 of the 6 the owner found both sheets usable, in 3 neither.
- Several judges marked P down for loose power flags at the bottom of the sheet; the owner never mentioned them.
- The owner named faults no judge raised: a protection diode not wired to its connector, a decoupling capacitor away from its
  chip, supplies and ground written as text.
- **One owner vote was corrected.** On Sonnet's rs485_node the vote cast was A, but the only fault named for one sheet alone, a crystal not
  wired to the controller, is a fault of A. Asked, the owner said P was meant, "only a tiny margin". The arms had been revealed by then, but the reason was
  written blind. `owner/votes.json` holds the votes as cast, `owner/votes_corrected.json` the corrected ones. No rule outcome changes.
- On that sheet the owner also named the odd placement of the reset-button filter and the analog filters: R1 and C12 stand at the same height, so
  the reset wire doubles back over C12, and C13 and C14 stand slightly off their resistors, so each wire has a small kink. The agent placed them so; the tool drew
  it without a warning, since it reports overlaps but not detours or kinks.

## Why fewer than half the sheets are usable

One theme: **a small support part is joined by name to the part it serves, where the owner wants a wire.** Counted by
`harness/faults.py` on all 24 sheets: sheets with the fault, of the sheets where it can occur.

| fault the owner named | P | A | rule today |
|---|---|---|---|
| Protection diode not wired to its connector | 4 of 4 | 4 of 4 | none |
| Pull-up or pull-down not wired to its pin | 7 of 10 | 6 of 10 | O6, checked |
| Decoupling capacitor not tied to its chip by wire or note | 7 of 10 | 6 of 10 | O4, checked |
| Input filter not wired to its connector | 2 of 4 | 3 of 4 | O10, no check |
| Feedback or regulator output not wired | 2 of 6 | 2 of 6 | O5, checked |
| Crystal not wired to the chip | 0 of 6 | 4 of 6 | none |
| Ground written as text, not a symbol | 0 of 12 | 3 of 12 | none |
| Repeated channels drawn flat, not as a sub-sheet | all | all | none; the prompt demanded one sheet |

The first five are faults of **both** arms. Crystals and ground symbols favour P. These counts describe; they do not predict the owner's
answer: Opus's daq_node and rp2040_min carry three of the faults and the owner would still use them. The agents' notes
give the usual reason: a name avoids a wire crossing.

## Limits

- One run per cell; cells share circuits; 11 pairs with 7 ties cannot separate the arms. Not separated is not the same as equal.
- The owner answered one of two repeated pairs differently, and had seen the first cell with its arms named.
- The tool prints no "GND" text, which the owner knew. So the ballot was blind to labels, not to style.
- All three judges are models of one vendor. The disagreement fits a shared taste but does not prove one.
- Times come from a shared machine; P and A of a cell ran side by side.

Spent: $3.55 + $29.48 = **$33.03**.

Files: `sheets/` (both files, the judged pictures, P's sheet file), `ballots/` (every model ballot, reasons and key), `owner/` (votes and key; SHA-256 of
the key as committed before the vote), `panel.json`, `effort.json`, `faults.json`. The owner's written comments are summarised above, not published.
