# SR-2081 — calibrating the ratsnest-crossings warning across circuits

2026-10-12, main at 0c2f6212. Item 5 of SR-1892 (`RESULTS.md` §4 item 5). No
board was routed for this: every outcome below was recorded by an earlier
round. Rows: `data/crossings_calibration.jsonl` (`crossings_collect.py`);
every table here is printed by `crossings_calibration.py`.

## Result

A threshold holds up as a **gross-quality warning** and does not hold up as a
route prediction. It ships as an advisory field on `check_placement`
(`ratsnest.advisory`): crossings per ratsnest edge, warn above 2.3.

## Data

57 recorded boards with a routed outcome; 48 distinct placements used.

| circuit | parts | ratsnest edges | agent placements | `place_board` placements |
|---|---|---|---|---|
| rp2040_min | 40 | 103 | 21 | 8 |
| afe4ch | 42 | 63 | 11 | 1 |
| daq_node | 89–93 | 135–174 | 5 | 1 |
| rs485_node | 45 | 74 | 1 | 0 |

- Agent = an agent wrote every pose (SR-1792 arms A and E, all models; the
  twelve SR-1883 / SR-1892 boards; afe4ch arm C, which its notes say was placed by
  hand). Automatic = `place_board` chose the poses (SR-1792 arms B / B_retry / Br,
  `E_haiku_rebuilt`, rp2040_min arm C, the five SR-1883 tool boards).
- Dropped: 5 duplicates (arms D / D2 re-route arm A's placement), 2 `A_haiku`
  boards that are not boards of the circuit (0 pads; 2 parts), and 2 `E_haiku`
  boards with parts stacked on each other (199 courtyard overlaps), which
  legality rejects first. Those two read 1.4 and 3.6 crossings per edge.
- The five SR-1883 tool boards were not kept. Each was rebuilt by the package as
  it was at that round's main. The two with a recorded crossings figure (445,
  577) reproduce it exactly; the other three are identified by outline only.
- Counts are `check_placement`'s (every pad, poured nets excluded), read
  through `read_placed_board`. 26 of the 40 committed SR-1792 boards have no net
  table. The figures in `RESULTS.md` come from the prototype counter and are
  2–27 % lower on the same board.

## Which normaliser

Within one circuit the normaliser is a constant, so this is decided by three
circuits, not 48 boards.

| crossings | highest agent: afe4ch / daq_node / rp2040_min | spread | lowest gross automatic | gap |
|---|---|---|---|---|
| per part | 1.67 / 2.47 / 4.28 | ×2.56 | 6.93 | ×1.62 |
| per net | 2.69 / 2.88 / 3.17 | ×1.18 | 5.96 | ×1.88 |
| **per edge** | 1.11 / 1.44 / 1.66 | ×1.49 | 3.13 | ×1.88 |
| per edge pair | 3.58 % / 2.14 % / 3.26 % | ×1.67 | 6.13 % | ×1.71 |

- Every normaliser gives the same verdict on all 48 placements at its own
  midpoint. None is better by error count.
- Per part (what SR-1924 shipped) is the weakest on every cross-circuit figure.
- Per edge and per net cannot be told apart on separation. Per edge was chosen
  because it moves least when the pour set changes: daq_node arm A's placement
  read with +3V3 and +5V poured as well as GND goes 169 → 112 crossings; per
  part and per net fall by a third, per edge by 9 %. That is one pair of boards.

Agent placements sit at 0.27–1.66 per edge (median 0.79). Nine of the ten
automatic placements sit at 3.13–10.11. The threshold is the geometric mean of
1.66 and 3.13: **2.3**.

## Separation

By who placed the board:

| | fires | silent |
|---|---|---|
| automatic (10) | 9 | 1 |
| agent (38) | 0 | 38 |

The one silent automatic board is `place_board` at 64 × 36 since SR-1917 (pin
order): 1.02 per edge, inside the agent range. It routed to 10 open.

By routed outcome (bad = unconnected + DRC errors ≥ 10):

| | fires | silent |
|---|---|---|
| routed badly (12) | 7 | 5 |
| routed (36) | 2 | 34 |

- The 2 false alarms are both automatic placements on a larger outline that
  routed anyway: afe4ch `B_retry` (0 open, 2.7× the track of an agent board)
  and the SR-1883 tool board on its own 65 × 66 outline (2 open, 1.85× the area).
- The 5 misses: daq_node arm E (82 open, 1.44 per edge), rp2040_min `E_sonnet`
  round 4 (637, 1.66), afe4ch `E_haiku` round 4 (18, 1.11), rp2040_min
  `E_opus` round 3 (10, 1.32), and the pin-order tool board (10, 1.02).
- Moving the cut to 5 or 15 changes the bad count to 18 or 10. The 7 flagged
  and the 2 false alarms do not change.

## Holdout across circuits

Both values the threshold is made from are rp2040_min boards, so 2.3 is an
rp2040_min fit and the other three circuits are the holdout.

| fitted on | threshold | held out | agent flagged | automatic flagged |
|---|---|---|---|---|
| rp2040_min | 2.28 | afe4ch | 0 of 11 (highest at 0.49× the threshold) | 1 of 1 (at 2.03×) |
| rp2040_min | 2.28 | daq_node | 0 of 5 (0.63×) | 1 of 1 (4.44×) |
| rp2040_min | 2.28 | rs485_node | 0 of 1 (0.17×) | none recorded |
| afe4ch + daq_node | 2.58 | rp2040_min | 0 of 21 (0.64×) | 7 of 8 (the pin-order board) |

Per part, the same exercise flags one agent board (fitted on afe4ch + daq_node,
4.14; rp2040_min `E_sonnet` round 4 at 4.28) and leaves afe4ch `B_retry` 1.18×
above the rp2040_min fit.

## It does not rank reasonable placements

- The twelve SR-1883 / SR-1892 agent boards (one circuit, one outline, one main,
  one router) span 0.65–0.86 per edge and 0–6 open + DRC: rank correlation
  +0.46, n = 12. The clean board is at 0.72; the two at 0.86 routed to 2 and 6.
- Across the SR-1792 agent boards the ones that routed badly are at the top of
  their circuit's agent range in two circuits (afe4ch 70 of 17–70; rp2040_min
  136 and 171 of 64–171) and in the middle in the third (daq_node 194 of
  110–230). Three, two and one boards.

## What changed

- `check_placement` → `ratsnest.advisory`: `{name, value, norm, warn_above,
  far_above_norm, advisory: true, calibrated_on, extrapolated, note}`.
  `far_above_norm` is never true under 20 edges; `extrapolated` is true outside
  63–174 edges. `ratsnest.edges` is new.
- `ratsnest.warning` / `warn_above_crossings` (5 per part) are unchanged, and
  `warnings` still counts that flag. The two rules agree on all 48 placements.
- `placement_report.py` is now a front for the shipped tools (legality,
  channels, the advisory, the located probe). Its totals, net lists, escape
  rings and what-if moves are gone; `load` and `analyse` stay for the harness.

## Limits

- Two automatic boards outside rp2040_min, both the SR-1792 one-shot arm.
- Outcomes come from different mains and routers: arm A boards were routed by
  hand, SR-1792 arm E boards went through the cooperative finish before SR-1864,
  the SR-1883 rows are round 4. The by-placer table does not depend on outcomes;
  the by-outcome table does.
- Nothing under 63 or over 174 ratsnest edges was measured. The 20-edge floor
  is a guard, not a measurement.
- Arm C of SR-1792 is classed per circuit from its notes; classing both as
  automatic would add one silent automatic board (afe4ch, 0.49, routed clean).
