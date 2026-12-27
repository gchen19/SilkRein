# Router design (bga216 class: one 0.8 mm BGA, a TSOP memory, two inner planes)

A C++ program (`router/src`): exact-clearance maze search on a grid, negotiated congestion to get a complete
solution, then a long improvement stage that saves vias and length. Every distance comes from the net classes,
the project minimums, and the rule file.

| Stage | What it does | Board figure behind it |
|---|---|---|
| Rules and shapes | One blocking map per track kind (width, clearance) and per via kind; own, foreign and hole distances kept apart. | 5 track kinds (0.2 to 0.5 mm, clearance 0.15 or 0.2); one worst-case value would close legal gaps. |
| Vias in pads | A via may sit anywhere the rules allow, pads included. No fixed escape pattern. | Gap between balls 0.4 mm: `floor((0.4-0.15)/0.35) = 0` tracks. Diagonal 0.731 mm, a via needs 0.86. So 37 signal balls behind the outer ring can only leave through a via in the pad. |
| Small via | Under a pad array the smallest legal via is used if only that keeps plane copper between diagonal vias. | Web left by the class via (0.6): 0.231 mm, under the pour minimum 0.25. With 0.56: 0.271 mm. |
| Grid 0.2 mm, then 0.1 mm, set to the pad phase | The coarse grid finds the solution, the fine one takes it over and improves it. Nets with no way on the coarse grid wait for the fine one. | BGA and TSOP pitch 0.8 = 4 or 8 steps. Two tracks between vias 1.6 mm apart and one on the diagonal fit on both grids. Four times fewer cells (0.44 M against 1.74 M); USB pads at 0.5 mm need the fine grid. |
| Exact A* estimate | One backward search per two-pad net past fixed copper gives the estimate for all later searches and a lower bound. | 55 of 64 nets have two pads and are searched thousands of times. |
| Negotiated congestion | Nets may overlap; contested cells get dearer each round. | 56 of 62 signal nets cross one line between BGA and memory with mixed pin order, but total track demand is only about 6 % of the free area: order is the problem, not space. |
| Planes as targets | A pad of a plane net is done when its piece of copper has a via; the search picks a new via or a neighbour that has one. Ripped piece by piece. | 142 of 403 pads are GND or +3V3. |
| Improvement | Take out a connection (and neighbours), put it back over others at a price, move those out of the way, keep the result by an annealing test. Bounds cut hopeless tries early. Open nets are priced far above vias. | Total signal cost is within about 10 % of the sum of the per-net bounds at a via price of 4 mm, so gains come only from moving several nets at once. The price is then raised to 15 mm of track per via. |

Power nets use their class width and neck down to 0.2 mm only where that is cheaper than a detour.
