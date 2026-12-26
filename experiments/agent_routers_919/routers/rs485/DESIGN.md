# Router for a small two-layer board with a ground pour

C++20, single thread, no libraries. `router/build.sh` compiles it; `router/route` is the result.
Board size, classes, holes, edge clearance and zones are read from the board file and the `.kicad_pro` beside it.

**Idea.** The board is roomy but tangled. The router gets a legal board within seconds, then spends the rest of
its time ripping a few branches and rerouting them, keeping the change when it saves vias or length.
A second, gridless stage pulls every track tight.

| Stage | What it does | Board figure behind it |
|---|---|---|
| Maze search (A*) on a 0.2 mm grid, 45 degree steps, two layers | Joins one piece of a net to the nearest other piece. Clearance is kept per pair of net classes, so a cell can be shut for a 0.5 mm track and open for a 0.2 mm one | Pitch 0.35 mm rounds to 0.4 mm. The grid is lined up with the pads, and the finest pad pitch is 0.8 mm. 195,000 cells make a search take a few ms or less |
| Greedy first pass, shortest nets first, ground last | Gives a starting point; may leave nets open | Rough demand figure 0.10. The fullest cut across the board needs 8.0 of 52.8 mm |
| Rip and reroute under simulated annealing | Removes a via, a branch, a whole net or a small area. New paths may cross other tracks at a price; those tracks are then ripped and rerouted too, up to 14 steps. All kept or all undone | Crossings, not space, cost vias: 29 signal and power nets, all parts on the front. Demand is far below capacity everywhere |
| Two hot starts, the better one is cooled slowly | Spreads the risk of a poor start | Results differed by up to 10 % in cost between seeds |
| Ground as a net that ends at the pour | A ground track is done when a via reaches the main piece of the pour. The pour is recomputed after every change on its layer, and pieces that lose contact are reconnected | 28 of 32 ground pads are surface pads on the front; the pour is on the back, where signals also run |
| Gridless tightening of the best 24 results | Pulls each corner, branch point and via towards shorter copper with exact clearances, at any angle. Rechecks the pour. The shortest result wins | Saves 4 to 7 % of track; 0.2 mm steps are coarse next to 0.15 mm clearance |

**Cost.** One via counts as 30 mm of track, because fewer vias rank before shorter tracks. Before tightening,
10 mm per via gave 43 vias and 1329 mm; 30 mm per via gave 29 to 31 vias and 1497 to 1574 mm.

**Choices left out.** No escape stage: no track fits between two pins of the 0.8 mm quad package (gap 0.25 mm), but
every pin can leave outwards or inwards. No negotiated congestion or channel planning: no cut is near full.

**Checks against the sheet.** Board and sheet agree. The sheet counts 105 connections and the grader 102, because
the pour already joins the four through-hole ground pads.
