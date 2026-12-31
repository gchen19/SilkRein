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
- **It hardly ever lined parts up**, and no term of its cost asked for it (see the next section). The last row is KiCadRoutingTools' own survey
  (`tests/stress/placement_survey.py`: two-pad parts sharing an x or y with another within 4 mm; median of boards).
- The router stopped on four boards from the author's placement: three at its time limit, and h13 because a net
  is called `-SOLAR`, which its command line takes for an option. On one of the four (h16) the router ran out of
  memory on the floorplan. None of the four is among the 20.
- One router, one variant, small boards. The default placer has the same handicap as above.

Boards: `boards_unseen.json`; rows: `data/unseen_rows.jsonl` (`python table.py data/unseen_rows.jsonl`).

The rows are from commit `69737458`. A review afterwards corrected the placer (connectors on round outlines, keepouts off the
0.25 mm map, copper beside cutouts, which pin a large capacitor serves and more), so the code here places these boards otherwise.
No correction was made because of one of these boards. #1035 has a repeat of the floorplan arm with the corrected code.

## Legality and alignment (2026-12-29)

The section above says legality is what the placer loses by, and that it lines nothing up. Both were worked on, with those
24 boards as the development set, and tried on three more sets of 24 from the same list and order. Each set was written down
with the code frozen before a board of it was placed, looked at once, and joined the development set after that.
"Before" is `022c81dc`.

| legal placements, first look | code frozen at | before | now |
|---|---|---|---|
| second set (boards 25 to 48), of 22 | `44bbd82d` | 11 | **15** |
| third set (49 to 72), of 24 | `46fa89d5` | 18 | **22** |
| **fourth set (73 to 96), of 23** | `56070d53` | 14 | **22** |

**The fourth row is the one to go by.** The others found faults that were then corrected. A review after it corrected
places at an edge and in the gaps on boards that lie on no 0.01 mm grid; run again with those, 21 of the 23 boards come out the
same, h84 and h86 differ, and it is 22 legal again. The boards of the first three sets, which it was corrected on, were run
again at `56070d53`: 65 of 70 legal by the rule of each row (22 of 24, 20 of 22, 23 of 24). All it gets wrong it names itself,
except h28 below.

| placement only | author | before | now |
|---|---|---|---|
| fourth set: calls a placement legal that KiCad rejects | - | 6 | **0** |
| fourth set: two-pad parts in line with a neighbour, median of 22 boards | 39% | 0% | **59%** |
| fourth set: median pin-to-capacitor distance (17 boards) | 3.8 mm | **2.1 mm** | 2.6 mm |
| third set: calls a placement legal that KiCad rejects | - | 4 | 2 |
| third set: in line, 23 boards | 44% | 0% | **54%** |
| third set: pin-to-capacitor (16 boards) | 4.3 mm | **1.9 mm** | 2.3 mm |

- **It costs something.** The capacitors sit 0.1 mm farther from their pins than before (median of boards; farther by more than
  0.1 mm on 17 boards of 33, nearer by as much on 5), and placing takes about twice as long: 22 s a board, four minutes on the
  two most crowded. On small circuits given as specs, lining up added about a third to the crossings (140 to 189 over 23 runs).
- **The one failure of the fourth set**, h75, it reported itself.

Only the second set was routed, with the code of its row:

| second set | author | default placer, bare netlist | before | now |
|---|---|---|---|---|
| no signal net open, of 22 | 14 | 0 | 4 | **5** |
| the same, and no DRC error beyond the author's unrouted board | 11 | 0 | 2 | **3** |
| median pin-to-capacitor distance | 2.8 mm | 21.1 mm | 2.2 mm | **2.2 mm** |
| wire length (ratsnest) against the author, median | 1 | 1.71 | 1.07 | **1.01** |
| two-pad parts in line, median of 20 or 21 boards | 33% | 49% | 0% | **76%** |

- **Routing did not get better by much, and the author is far ahead: 14 boards against 5.** The misses are not all illegal
  placements, as they were on the first set: of the 14 boards the author routes, four are legal here and still leave nets
  open (h34 15, h46 8, h26 1, h44 1).
- **Two boards that were legal before were not at that first look** (h31, h47), and one of the third set (h61): the gains above
  are net. All three are legal with the code as it is; h53 of the third set was legal then and is not now.

What was wrong at the first looks:

- Second set, six illegal boards, five of which it called legal: copper too near the edge, because the courtyard was taken to
  keep more room round the copper than it does (h25, h32, h47); a mounting hole that asks for 1.6 mm of its own (h31); a
  real overlap it admitted (h33); one part whose own pads touch its own drawn copper, which no placement changes (h28).
  h27 is refused by both versions: the courtyards on the front need 2743 mm2 and the board has 2723.
- Third set, two (h61, h68), both called legal: slots whose lines on `Edge.Cuts` close no outline, which the reader dropped.
- Corrected since: all but h27 and h28. h33 now comes out legal, while the placer itself says three parts overlap.

What changed for a **spec with a `placement` block**: copper is measured to the edge itself; a part that fits nowhere has
others make room; a board that does not come out legal gets one fresh start; small parts are lined up last, never at the cost
of a rule. The default placer is untouched.

What changed for a **saved board only**, which is what these sets are: a part is the shape of its courtyard and pads, and its
leads count on the other side. A spec's part was still one box, on the front, so the legal placements above are not a
measure of specs. The next section is.

How to read the numbers:

- Left out: h36 (nothing on it is free to move; the rule for the second set says so) and h37 and h72 (no outline the reader
  finds). The rule for the fourth set did not leave out boards with next to nothing to move: h79 has no free part and h88 two.
  Without them it is 13 before and 20 now, of 21.
- In the third and fourth set, errors inside one part are counted apart (`inside_one_part`: h66 before, h86 in both).
- A module that draws no courtyard and has the author's parts under it takes only the room of its pads (`raise_modules`;
  `raised` in the rows). Only "now" is told so: h35, h57, h79.
- The router had 900 s a board with three jobs on the machine. It stopped on h36 from every placement, and on h40 and h42 from
  the floorplan's.
- In line: the same x or y as another two-pad part within 4 mm on the same side. This is the experiment's own count, not the
  survey of the section above.

Rows: `data/unseen2_rows.jsonl`, `data/unseen3_placed.jsonl`, `data/unseen4_placed.jsonl` (`floorplan_main` is "before").

## Parts of a spec in the shape they have (2026-12-30)

A spec with a `placement` block took each part as one box, with room for its reference text. Now a part from a library is
placed, and judged after the build, by what its footprint draws: courtyards of either side, holes, and copper with its
clearance. To measure it, 35 of the boards above were written as specs: the author's outline, parts and nets, the connectors,
holes and unconnected parts `fixed` where the author has them, all others free. "Legal" is no KiCad error of the placement
beyond those of the author's own. "Before" is `37fbb879`, "now" `c0dc7d14`.

| | development, before | now | **held out, before** | **now** |
|---|---|---|---|---|
| boards | 22 | 22 | **13** | **13** |
| built | 19 | 21 | **13** | **13** |
| legal | 18 | 20 | **12** | **13** |
| its own verdict is KiCad's, of those built | 16 | 21 | **11** | **13** |
| ratsnest, boards built by both | 22.5 m | 21.4 m | **11.8 m** | **11.9 m** |
| seconds, all boards | 1046 | 1792 | **1166** | **1040** |

The 13 were set aside before anything was measured and placed once, with the code frozen, old and new side by side.

- **Most of these boards were legal before.** What the boxes did was to refuse boards that people have built (h25, h34), to call
  legal boards not legal (h51, h55, h78, h89), and to miss a part that has holes outside its courtyard (h33; h05, which it
  reported).
- **Connections are not clearly shorter**: on the held-out boards the ratsnest is shorter on 7, longer on 5, and the same in
  sum; on the development set shorter on 13 of 19.
- **h33 is not legal yet, says so now, and takes 14 minutes instead of 3.** It is most of the added time on the development set,
  whose two columns were not timed under the same load.
- h53 is refused by both: its module does not fit the board it hangs over.
- The saved boards of the fourth set above are as legal as before, 22 of 23, at the same cost on 21. h77 is 0.9% lower. **h86 is
  20% higher** (679, was 567) since a slot without plating gets its 0.5 mm. The old placement still passes at its old cost, so the search
  missed it. Over six starts h86 costs 573 to 816, mean 706; before 556 to 843, mean 662.
- None of these placements was routed.

The faults that later reviews found were corrected after that, up to `8e8069dd`, and all 35 boards were placed again with that code: the
same ratsnest, verdict and KiCad result on each, or the same refusal, so the table stands. They did so once more after
`main` was merged in. For the held-out set that was its fourth run. Parts on the back are now judged in their shape too; the placer itself uses the front only.

Random pairs of footprints at the limit of a clearance were held against KiCad's checker with the final code, on one side and on
two: 3374 poses, 2 where KiCad reported something and this did not, both of one pair with a hole that sticks out of its own pad. Where it reported
more than KiCad it was mostly by 0.03 mm or less, once by 0.39 mm.

The hole clearance of the board is held to since #1207: at hole and edge clearances of 0.4 and 0.5, 0.6 and 0.3, 0.15 and 0.8 mm,
7224 random poses, 5 where KiCad reported something and this did not. Those are the first two limits below.
In and round courtyards drawn as a frame, as a shield has: 2520 random poses, 1 where this reported something and KiCad
did not, by 0.014 mm at a round opening.

What it still does not see: copper of one net at a slot without plating that has a net itself; a hole by less than 0.001 mm
inside a courtyard; copper text; a circle of 5 mm radius by up to
0.02 mm; copper of a *fixed* part nearer than 0.5 mm to the edge, which stays `legal`, as it did before. A courtyard that is
not closed, and a round pad near a slanted edge, count as their box.

Rows: `data/spec_shapes_rows.jsonl`.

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
