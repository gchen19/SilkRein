# DESIGN (written 18:05 UTC, before the router)

## 1. Diagnosis
Sheet and board agree on size, layers, nets and rules. Differences: the sheet counts 149 connections (pad-to-pad),
KiCad reports 137 open (doubled USB-C pads coincide). HPWL without GND is 1904 mm (sheet 1858, MST 1641).

| Quantity | Value | Reading |
|---|---|---|
| Fill figure, no GND, 2 layers | 0.15 | low |
| Worst whole-board cuts | 35 nets / 12.8 mm of pitch against 46 + 63 mm free (x=146.5); 18 nets against 48+48 tracks through the 20-pin header row | not binding |
| QFN pad gap 0.2 mm, J1 pad gap 0.2 mm | 0 tracks fit | each QFN pin leaves straight in or straight out |
| Tracks on adjacent QFN pins | 0.3 mm (Power) next to 0.2 mm: gap exactly 0.15 | legal with zero reserve: rounding must not eat it |
| Ring between QFN pads and thermal pad | 1.4 mm; one via column (0.6+2*0.15 = 0.9) | via spacing is set by hole-to-hole 0.5: 0.8 mm; at most about 23 vias in 18.4 mm of ring |
| Pin order U1 -> 20-pin header | 16 nets, 120 of 120 pairs inverted seen from outside, 0 inverted seen from under the chip | |
| Pin order U1 -> 18-pin header | 14 nets, 91 of 91 inverted from outside, 0 from under the chip | |
| Crossings of straight net trees | 392 | many vias if solved net by net on the outside |
| GND | 45 pads: 9 through-hole (free contact with the pour), 36 surface pads on the wrong side | each needs a via or a front track to a neighbour |
| Pour | on the bottom, shared with signals; solid connect; min thickness 0.25, clearance 0.15; islands without pads removed | a bottom signal may cut GND |
| Grid | QFN pads sit on one 0.1 lattice in both axes, pitch 0.35 | at h=0.1 a straight channel costs 0.4 (-14%), at 0.05 nothing. 0.8 M or 3.2 M cells |

Two header groups (30 of 54 signal nets) are perfectly inverted, so two members of a group cannot both stay on the
front without going round the chip. But both ends are on through-hole headers, so one via per net is enough, and if the
via sits under the chip the bottom layer sees the whole group in planar order. A net needs 0 vias only if it can stay on
the front. So *completion* is an ordinary problem; *via count* is the interesting one.

Ranking of what decides success:
1. Vias and GND: about 36 GND pads and 30 inverted nets put the natural floor somewhere around 40-60 vias. The pour must be
   part of the routing problem, otherwise bottom tracks open GND.
2. Exact rule modelling at the QFN and the USB connector (0.2 mm gaps, 0.8 mm via spacing by the hole rule, neck-down of wide classes).
Looks hard but is not: overall congestion, the header rows, USB pairs (no length or coupling rule is set; the series
resistors are placed 25 mm away from the pads so a real pair is impossible anyway).

## 2. Approaches considered
| Approach | For | Against |
|---|---|---|
| A. A* one net at a time, rip-up | fill 0.15; quick | 392 crossings: order decides vias; no way back from bad early choices |
| B. Negotiated congestion on a fine grid, then large-neighbourhood improvement (rip a few nets, reroute, keep if better) with the pour inside the model | nets compete for ring via sites; result judged on vias and length, which needs global rearrangement; low fill makes each reroute cheap | needs a fast compiled core and exact incremental occupancy |
| C. Dedicated escape: assign inward vias under the chip by flow, then planar bottom routing | the 0-inversion order under the chip is exactly this pattern | only 30 of 54 nets; the rest (GND, power, flash, USB) still needs a general router; hard-wires one via for nets that could have none |
| D. Topological / rubber band | few layers, any angle gives the shortest tracks | most geometry code; no congestion to justify it |

## 3. Choice: B, in C++
1. **Read** board, project classes and custom rules. Grid origin fitted to the fine-pitch pads; step is a parameter (0.1 first).
2. **Rule model**: one map per "mover" (track half-width + clearance class, via type, pour neck). Every piece of copper is stamped
   into every map with its own exact radius (row-interval of a capsule), so a cell centre is legal iff its count is 0. Static maps store the one
   net that may enter. Holes (hole-to-hole, NPTH) go in the via maps with their own radius. Wide classes may neck down where the
   full width does not fit, at a cost.
3. **GND**: a cell where a 0.25 mm neck of pour fits is a zero-cost bottom move for GND. GND joins its pads through these cells; islands
   appear by themselves as separate components and must be joined by via or track.
4. **Negotiation** until no overlap (first clean board).
5. **Improvement** for the rest of the time: rip a small neighbourhood, reroute with a varied order and noise, accept by J = W*vias + mm (W about 10 mm),
   with slow cooling; GND re-checked each time.
6. **Finish**: straighten to any angle with exact checks, write.
Beats C because it finds the under-chip pattern itself where it pays and is free to leave it; beats A because of 4 and 5.

## 4. What would show this is wrong
- After 60 rounds overlaps stay at the same place -> a local cut (ring); add an escape stage (C). Check at first full run.
- Fewer than 5 net reroutes/s -> grid too fine or no heuristic; go to h=0.1 / static-distance heuristic. Check when A* runs.
- Grader finds errors on a board my model calls clean -> stop optimising, fix the model.
- Improvement gains < 3% from 200 s to 800 s, or seeds differ by > 5 vias -> neighbourhoods too small; change the moves, not the constants.

## 5. Build order
Reader/writer + maps -> all nets by negotiation with GND as pour -> grade (target 18:40) -> improvement loop -> smoothing.

## Changes
- 18:28 Evidence: plain ejection routing (one net at a time, last one wins) left 15-60 nets waiting and 200+ vias; simultaneous rounds with
  overlap allowed fell to 25-30 nets in conflict and then stayed in the same place, the QFN ring (the first "this is wrong" sign in section 4).
  Tuning constants twice did not help. Change: rounds only make a starting plan; overlapping nets are then lifted, and the
  neighbourhood search of stage 5 also *completes* the board, with 60 mm per open connection in the cost. No separate escape stage yet.
