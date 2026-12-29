# Results (2026-12-28)

**Placing by explicit costs gives boards that route; it does not beat a good human layout.** Eight open-source boards
were placed with their connectors held where the author put them, three variants each. Those boards also tuned the
rules, so **read the unseen boards below first**.

| the 8 boards the new placer accepts | author | default placer, bare netlist | constraint floorplan |
|---|---|---|---|
| boards with a legal placement | 8 | 1 | **7** (candlelightfd never) |
| boards routed with no signal net open | 7 | 1 | **5** (best of 3 variants; aioc and otter_iron not) |
| median pin-to-capacitor distance, variant 0 | 2.2 mm | 8.1 mm | **1.9 mm** |

- **Routing several variants and keeping the best helps; aiming a round at the failed nets is not shown to.** Signal nets left
  open, by try (`loop:3:2`; `data/rows.jsonl` has the scores):

  | board | variant 0 | variant 1 | variant 2 | round 1 | round 2 | kept |
  |---|---|---|---|---|---|---|
  | aioc, with its brief | 1 | 7 | ILL | 2 | 2 | 1 |
  | otter_iron | 7 | 16 | 12 | 17 | 5 | 5 |

  One round in four beat the best variant, which another variant might have done as well.
- **It is repeatable.** Same input, same poses to the last digit: two boards, in separate processes with different hash seeds,
  and across four versions of the code that changed other things.
- **Its own verdict held on these boards** (no short, overlap or clearance error in the 29 placements it called legal). On the
  unseen boards it did not.
- **The author still wins on the hard boards.** On aioc and otter_iron every variant leaves more nets open than
  the author's placement (0 and 3). One variant is not enough to judge by: aioc gave 3 open, 7 open and an illegal board.

On four of this project's own circuits (one placement per arm; connectors held where the agent put them):

- **afe4ch** and **rs485_node** route fully in every arm. The floorplan has the shortest decoupling (2.5 and 1.9 mm against
  7.3 and 2.9 for the agent, 5.3 and 5.5 for the default placer with the full spec). On afe4ch it also has fewer crossings
  and vias than both; on rs485_node the agent has fewer of both.
- **rp2040_min**: the default placer is ahead, 2 nets open against 4 for the floorplan and 4 for the agent.
- **daq_node** comes out clean in no arm. The floorplan has more DRC errors after routing than the agent (19 against 8).

## Unseen boards (2026-12-29)

24 boards nobody had looked at, one variant each, no change to the code in between. The rule was written down first: from
the 625 boards of KiCadRoutingTools' stress manifests, those pinned to a commit, with 15 to 80 footprints and at most 4
layers, not in a "monster" set or PCBench and from no repository used above; one board per repository, in order of the
sha256 of `repo/path`; the first 24 of 173 boards. None was left out.

| | author | default placer, bare netlist | constraint floorplan, variant 0 |
|---|---|---|---|
| legal placement, of 24 | 24 | 3 | **16** |
| no signal net open, of the 20 boards the router finishes from the author's placement | 17 | 2 | **13** |
| the same, and no DRC error beyond the author's unrouted board | 15 | 1 | **11** |
| median pin-to-capacitor distance (19 boards) | 3.6 mm | 16.4 mm | **2.2 mm** |
| wire length (ratsnest) against the author, median | 1 | 1.85 | **0.99** |
| passives in line with a neighbour (20 boards) | 52% | 30% | **0%** |

- **Legality is what it loses by, not routing.** The four boards the author routes and it does not (h03, h09, h11, h17) are all
  illegal placements. Every legal one routed fully wherever the author's did.
- **Its own verdict was wrong on 5 of the 19 boards it called legal**, two of them with shorts. The faults are in reading a
  saved board (`problem_from_board`), which only this experiment does:
  - parts that share a name are read as one, so all mounting holes called `REF**` but one are unseen (h11, h13);
  - a footprint whose drawn courtyard does not cover its pads is taken to be as small as the courtyard (h09, h15);
  - the board's own edge clearance and `Margin` layer are not read (h03, and one error on h15).

  A spec has unique names and boxes that cover the pads, and `build_project` judges the result again.
- On h02, h14 and h17 it said itself that the placement was not legal.
- **It hardly ever lines parts up**, and no term of its cost asks for it. The last row is KiCadRoutingTools' own survey
  (`tests/stress/placement_survey.py`: two-pad parts sharing an x or y with another within 4 mm; median of boards).
- The router stopped on four boards from the author's placement: three at its time limit, and h13 because a net
  is called `-SOLAR`, which its command line takes for an option. On one of the four (h16) the router ran out of
  memory on the floorplan. None of the four is among the 20.
- One router, one variant, small boards. The default placer has the same handicap as above.

Boards: `boards_unseen.json`; rows: `data/unseen_rows.jsonl` (`python table.py data/unseen_rows.jsonl`).

The rows are from commit `69737458`. A review afterwards corrected the placer (connectors on round outlines, keepouts off the
0.25 mm map, copper beside cutouts, which pin a large capacitor serves and more), so the code here places these boards otherwise.
No correction was made because of one of these boards. #1035 has a repeat of the floorplan arm with the corrected code.

## What a user has to say

On aioc four bare contacts for a radio plug are drawn on the board as mask windows. The netlist does not have them, and the
placer put parts on them. Given as four `keepouts` (`briefs.json`), it left 1 net open instead of 3 (variant 0), 7 both
times (variant 1), and variant 2 was illegal both times. The contacts are clear in all three.

## What this does not show

- **The default placer had a handicap on the open-source boards**: it got a bare netlist and a rectangular outline
  (`README.md`). Its fair comparison is the four circuits above, on a board size an agent chose.
- **One router, not the one production uses.** KiCadRoutingTools, chosen because it is deterministic. On the boards that
  take 10 minutes or more its time limit can decide the result, and other jobs shared the machine.
- **The first eight boards tuned the rules.** The netlist rules in `intents.py` were corrected on them. The unseen boards are the
  test of that.
- **Decoupling distance is what the placer minimises**, so it doing well there is expected. No impedance was simulated.
- **SI was not measured**: no pair skew, no return paths, no crosstalk.

Left out: **watchy** has two parts named TP4 and two named TP5. **nrfmicro** and **esp_rust** are refused as too small, wrongly: each has a
footprint that is the board itself, pins round the rim, and the placer takes every part for a solid rectangle.

## Seen in renders

No number above shows these. Parts crowd together while the rest of the board is empty (afe4ch). A capacitor sits between
a set-back connector and its edge (afe4ch). A regulator lands far from the power input (rs485_node). Silkscreen is
ignored, so the author's labels end up under parts (rp2040_stamp). The default placer's fault is as plain: on afe4ch, 20
resistors stand in a grid by name.

## Every row

`python table.py`. ILL: not legal, not routed. "err": DRC errors beyond the author's unrouted board. In the `repo` set, `cascade_spec` is the default
placer building from the full spec, and `floorplan_free` holds no connector.

| set | board | arm | signal open | ground open | vias | decap mm | loop mm | crossings |
|---|---|---|---|---|---|---|---|---|
| corpus | aioc | human | 0 | 14 | 31 | 1.7 | 5.6 | 32 |
| corpus | aioc | cascade | ILL | - | - | 5.0 | 10.6 | 374 |
| corpus | aioc | cascade_refine | ILL | - | - | 12.3 | 24.6 | 240 |
| corpus | aioc | floorplan:0 | 3 | 21 | 44 | 2.2 | 5.8 | 39 |
| corpus | aioc | floorplan:1 | 7 | 22 | 51 | 2.4 | 5.9 | 78 |
| corpus | aioc | floorplan:2 | ILL | - | - | 2.4 | 6.9 | 52 |
| corpus | aioc | floorplan_brief:0 | 1 | 21 | 55 | 2.2 | 6.0 | 41 |
| corpus | aioc | floorplan_brief:1 | 7 | 17 | 61 | 2.0 | 4.9 | 87 |
| corpus | aioc | floorplan_brief:2 | ILL | - | - | 1.9 | 4.7 | 127 |
| corpus | aioc | loop:3:2 | 1 | 21 | 55 | 2.2 | 6.0 | 41 |
| corpus | bp5_irtoy | human | 0 | 3 | 3 | 2.3 | 4.8 | 14 |
| corpus | bp5_irtoy | cascade | ILL | - | - | 2.9 | 8.0 | 62 |
| corpus | bp5_irtoy | cascade_refine | ILL | - | - | 9.7 | 19.5 | 37 |
| corpus | bp5_irtoy | floorplan:0 | 0 | 5 | 15 | 1.6 | 5.7 | 31 |
| corpus | bp5_irtoy | floorplan:1 | 0 | 10 | 13 | 2.4 | 5.2 | 34 |
| corpus | bp5_irtoy | floorplan:2 | 0 | 9 | 14 | 2.0 | 4.9 | 31 |
| corpus | bp5_rs232 | human | 0 | 2 | 4 | 3.2 | 6.6 | 24 |
| corpus | bp5_rs232 | cascade | 0 | 6 | 27 | 14.7 | 29.0 | 103 |
| corpus | bp5_rs232 | cascade_refine | 0 | 3 | 18 | 24.6 | 48.5 | 63 |
| corpus | bp5_rs232 | floorplan:0 | 0 | 7 | 6 | 2.0 | 5.9 | 17 |
| corpus | bp5_rs232 | floorplan:1 | 0 | 4 | 3 | 2.3 | 5.5 | 19 |
| corpus | bp5_rs232 | floorplan:2 | 0 | 4 | 6 | 2.0 | 6.4 | 15 |
| corpus | candlelightfd | human | 0 | 17 | 26 | 2.1 | 6.5 | 52 |
| corpus | candlelightfd | cascade | ILL | - | - | 10.0 | 18.5 | 174 |
| corpus | candlelightfd | cascade_refine | ILL | - | - | 10.5 | 21.4 | 114 |
| corpus | candlelightfd | floorplan:0 | ILL | - | - | 2.2 | 6.2 | 51 |
| corpus | candlelightfd | floorplan:1 | ILL | - | - | 2.0 | 4.4 | 45 |
| corpus | candlelightfd | floorplan:2 | ILL | - | - | 2.0 | 5.4 | 46 |
| corpus | esp_rust | human | 0 | 31 | 67 | 2.1 | 4.8 | 102 |
| corpus | esp_rust | cascade | ILL | - | - | 10.7 | 19.9 | 370 |
| corpus | esp_rust | cascade_refine | ILL | - | - | 14.8 | 29.1 | 273 |
| corpus | mjuart | human | 0 | 5 | 11 | 6.0 | 10.1 | 3 |
| corpus | mjuart | cascade | ILL | - | - | 6.1 | 13.0 | 7 |
| corpus | mjuart | cascade_refine | ILL | - | - | 9.4 | 19.2 | 4 |
| corpus | mjuart | floorplan:0 | 0 | 8 | 16 | 1.6 | 4.5 | 4 |
| corpus | mjuart | floorplan:1 | 0 | 10 | 16 | 1.6 | 4.6 | 4 |
| corpus | mjuart | floorplan:2 | 0 | 6 | 17 | 2.5 | 6.0 | 3 |
| corpus | nrfmicro | human | 3 + 1 err | 14 | 36 | - | - | 77 |
| corpus | nrfmicro | cascade | ILL | - | - | - | - | 257 |
| corpus | nrfmicro | cascade_refine | ILL | - | - | - | - | 249 |
| corpus | opulo_ringlight | human | 0 | 7 | 0 | 2.1 | 6.1 | 7 |
| corpus | opulo_ringlight | cascade | ILL | - | - | 2.4 | 8.3 | 20 |
| corpus | opulo_ringlight | cascade_refine | ILL | - | - | 4.9 | 9.7 | 12 |
| corpus | opulo_ringlight | floorplan:0 | 0 | 8 | 2 | 1.8 | 3.6 | 3 |
| corpus | opulo_ringlight | floorplan:1 | 0 | 7 | 0 | 1.7 | 3.5 | 2 |
| corpus | opulo_ringlight | floorplan:2 | 0 | 9 | 0 | 1.8 | 3.6 | 4 |
| corpus | otter_iron | human | 3 + 1 err | 24 | 51 | 2.1 | 5.1 | 60 |
| corpus | otter_iron | cascade | ILL | - | - | 27.0 | 51.0 | 348 |
| corpus | otter_iron | cascade_refine | ILL | - | - | 25.4 | 53.1 | 296 |
| corpus | otter_iron | floorplan:0 | 7 | 35 | 63 | 1.6 | 5.4 | 43 |
| corpus | otter_iron | floorplan:1 | 16 | 34 | 46 | 2.2 | 5.9 | 43 |
| corpus | otter_iron | floorplan:2 | 12 | 28 | 37 | 1.6 | 4.8 | 31 |
| corpus | otter_iron | loop:3:2 | 5 | 32 | 69 | 1.5 | 4.5 | 41 |
| corpus | rp2040_stamp | human | 0 | 18 | 37 | 2.8 | 8.2 | 33 |
| corpus | rp2040_stamp | cascade | ILL | - | - | 11.5 | 20.8 | 195 |
| corpus | rp2040_stamp | cascade_refine | ILL | - | - | 11.6 | 21.5 | 156 |
| corpus | rp2040_stamp | floorplan:0 | 0 | 25 | 59 | 2.1 | 7.5 | 32 |
| corpus | rp2040_stamp | floorplan:1 | 0 | 20 | 55 | 2.3 | 7.7 | 45 |
| corpus | rp2040_stamp | floorplan:2 | 1 | 22 | 62 | 1.9 | 6.0 | 67 |
| repo | afe4ch | agent | 0 | 1 | 34 | 7.3 | 13.0 | 66 |
| repo | afe4ch | cascade_spec | 0 | 19 | 149 | 5.3 | 13.8 | 273 |
| repo | afe4ch | floorplan:0 | 0 | 1 | 29 | 2.5 | 9.5 | 11 |
| repo | afe4ch | floorplan_free:0 | 0 | 4 | 19 | 2.4 | 8.0 | 16 |
| repo | daq_node | agent | 3 + 8 err | 10 | 115 | 5.1 | 12.4 | 115 |
| repo | daq_node | cascade_spec | 6 + 35 err | 21 | 96 | 4.1 | 9.9 | 69 |
| repo | daq_node | floorplan:0 | 2 + 19 err | 15 | 86 | 2.1 | 9.3 | 125 |
| repo | daq_node | floorplan_free:0 | 5 + 47 err | 15 | 85 | 2.1 | 8.8 | 32 |
| repo | rp2040_min | agent | 4 | 7 | 55 | 2.8 | 10.7 | 105 |
| repo | rp2040_min | cascade_spec | 2 | 24 | 81 | 4.0 | 9.6 | 102 |
| repo | rp2040_min | floorplan:0 | 4 | 14 | 77 | 2.2 | 9.2 | 59 |
| repo | rp2040_min | floorplan_free:0 | router stopped | 1 | 0 | 2.0 | 8.3 | 144 |
| repo | rs485_node | agent | 0 | 0 | 29 | 2.9 | 8.8 | 29 |
| repo | rs485_node | cascade_spec | 0 | 6 | 41 | 5.5 | 12.9 | 46 |
| repo | rs485_node | floorplan:0 | 0 | 7 | 51 | 1.9 | 5.6 | 35 |
| repo | rs485_node | floorplan_free:0 | 0 | 2 | 22 | 2.2 | 5.7 | 13 |
