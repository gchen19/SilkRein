# Is the floorplan placer better than the default placer? (#162)

The owner's rule: make the floorplan placer the default if it is better. This says what "better" is, written
before the first board of the comparison was built.

Both placers get the same spec. Nothing else differs: same code, same board, same router.

**Boards.** `tuned`: the 20 of `placement_tune_1192`, which the floorplan was tuned on, so they flatter it.
`fresh`: every other circuit of the repository with a board size, all parts on the front and no position given,
which nobody tuned it on. Most of them carry the `role` and `subsystem` hints that only the default placer reads.
The fresh boards decide.

It is better when all of these hold:

1. **Legal.** No board that is legal with the default placer comes out illegal, or not at all. A build that falls
   back to the default placer where the floorplan refuses or is not legal counts as the default's board.
2. **Seen.** In blind pairs of the placements alone it wins more fresh boards than it loses, and by more than
   chance (sign test, 5 %).
3. **Routed.** Over the fresh boards there are not more connections left open, not more DRC errors, and not fewer
   boards with neither, than with the default placer.

Build time, wire length, crossings and capacitor distances are reported and decide nothing.

## Repeat of the routes, fixed before it was run

The first run of rule 3 **failed**: over the 21 fresh boards that build, 29 connections open against 8 and 15
clean boards against 18, with 6 DRC errors against 3. It ran beside other work (load average near 100 on 16
cores), and the clock cut off 4 floorplan routes and 1 cascade route. `layout-ruler-guard` calls such a route
unresolved, for or against.

So **both** arms of **every** fresh board on which **either** arm was cut off or not clean are routed again, two
at a time so that the two arms of a board run side by side, with none of our own work beside them: rp2040_min,
daq_node_100x80, daq_node_80x55, daq_mcu, c_adp5052, c_tps65263, c_mcu_decoupling_congestion. The repeat replaces
both rows of these boards, whichever way it comes out; the first rows stay in the data. Rule 3 is unchanged. If it
still fails, the default does not change.

**The repeat was stopped before any of its routes had finished**: the defect below had been found, so the first
candidate was not going to ship whatever the repeat said. It counts as failed on rule 3.

## Second candidate, fixed before it was built

The failed boards show a defect: the floorplan gives a pin header one way round at each edge, so of two headers
on opposite edges of a chip one has its pins in reverse. The default placer turns such a header over
(`pin_order._flip_cand`). The floorplan learns that, and whatever else the failed boards show.

The fresh boards have been looked at for this, so they no longer decide alone. Twelve **new** circuits are
written by agents that are told neither what they are for nor that there are two placers, and nobody builds one
before the candidate's code is final. Then:

- Rules 1 to 3 as above, over the fresh and the new boards together.
- Over the new boards alone: rule 1, more wins than losses in the blind pairs, and rule 3.
- A route has 2400 s instead of 900: on the machine this runs on, a loop that does nothing but count got between
  0.15 and 0.5 of a core while this was written, for reasons outside this work.
- Both arms of a board are routed side by side, with none of our own work beside them. A board where either arm
  is cut off or not clean is routed a second time, both arms, and the second pair of rows counts.

The arm `floorplan` is what the branch builds when nobody chose a placer, so with its fallback to the cascade;
`cascade` is the same build with the cascade asked for by name.

If a rule fails, the default does not change on this evidence, and a third candidate needs new boards again.

Settled after the new boards were placed and before one was routed: `invalid_outline` on n04_headphone_amp comes
from open cut-out lines in KiCad's jack and potentiometer footprints, and `drill_out_of_range` on n09, n10 and n12
from the vias in a chip's own footprint. No placement avoids them, so rule 3 leaves these two kinds out of the
error count, for both arms. n03_f103_board has no blind pair: the cascade's board is not legal.

## Results

**The second candidate passes the three rules, so the floorplan is the default** for a board that has a size.

The code changed twice after the main run: `main` was merged (five boards came out differently), and a review
found that a part with a front, such as a right-angle button, could be turned to face into the board. Now only an
upright header or connector may be turned over (eleven boards came out differently). After each change every board
was placed again, and the changed ones were judged and routed again. The table is for the final code: a board's
latest rows count. `main` was merged twice more after that (#1207, #1265): each time every board was placed again
and none changed.

| | cascade | floorplan |
|---|---|---|
| boards built and legal, of 33 (`ecc83` and `pic_programmer` are refused with both) | 32 | 33 |
| blind pairs won, 21 fresh boards (3 split) | 2 | 16 |
| blind pairs won, 11 new boards | 0 | 11 |
| boards routed | 32 | 33 |
| connections left open | 36 | 9 |
| DRC errors | 11 | 2 |
| boards with neither | 24 | 30 |
| vias | 1,889 | 1,217 |
| wire length before routing, mm | 25,486 | 14,531 |
| crossings before routing | 4,924 | 930 |
| capacitors far from the pin they serve | 229 | 16 |

A pair is won when one judge prefers a side and the other does not prefer the other side; `split` is one vote each.
Sign test: p = 0.001 over the fresh boards, p = 0.001 over the new ones. All 40 votes on identical pairs, over all
runs, were ties.

### What is worse, or not shown

- **The turned-over rule cost votes.** Before it the fresh boards stood at 19 to 2. `rp2040_min` and
  `daq_node_100x80` went from won to split and `rs485_node` from won to lost.
- **`daq_mcu` is lost clearly**, both times: the floorplan packs the controller into a corner of a large board and
  brings both headers to it, where the cascade puts them on opposite edges with the controller between them.
- **Over the fresh boards alone the routes are level**: 3 connections open against 2, 2 errors against 3, 19
  clean boards against 18. Alone they would miss rule 3 by that one connection; the rule was set for the fresh
  and the new boards together. The gain in open connections comes from the new boards, most of it from
  `n11_level_shifter`: 27 of the cascade's 36. That route was cut off by the clock both times, so it is
  unresolved, not a loss of the cascade. Without the board it is 9 against 9 (errors 2 against 11, clean boards
  29 against 24).
- Not clean with the floorplan: `n09_c3_sensor`, `c_mcu_decoupling_congestion` and `c_tps65263`. The last one
  routes clean from the cascade.
- `daq_node_80x55` and `daq_power` have longer wires with the floorplan (1,602 to 1,789 mm, 195 to 298 mm).
- **It is slower**: 7.5 s against 0.1 s for 9 parts, 80 s against 1 s for 40, 81 s against 11 s for 93 (Apple M4
  Max, nothing else running).
- `boards.py` was to take the first 16 corpus circuits that qualify; only 7 do.
- `layout-ruler-guard` does not cover this: none of its four boards names a size.

### Files

`boards.py` picks the boards, `new/` holds the twelve new circuits, `compare.py` places both arms, `pairs.py`
draws the blind pairs, `route.py` routes, `total.py` adds the routes up. In `data/`: `placed_1` and `routed_1`
are the first candidate; `placed_2`, `routed_2` and `routed_2_again` the second; `*_merged` after the merge;
`*_final` the final code, with `routed_final_again` its second routes; `votes.json` every vote of every run with
its reasons.
