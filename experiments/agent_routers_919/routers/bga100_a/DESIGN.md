# Design

One C++ program (`router/`, `route` is the entry point). It searches on a grid but keeps every track as exact any-angle geometry, and it spends its time on what this board leaves open: vias and length. The board is not congested, so a complete result exists within seconds.

**What was measured** (sheet and board file agree)
- 49 x 77 mm, signals on F.Cu and B.Cu only. In1 is a solid GND plane, In2 a solid +3V3 plane, so 62 of 205 pads need only a via, or a track to a neighbour that has one.
- BGA: 0.8 mm pitch, 0.5 mm balls. The gap is 0.3 mm and a track needs 0.5 mm (0.43 mm even at the minimum width), so **no track fits between balls**. The diagonal space leaves 0.63 mm where a via needs 0.9 mm (0.86 at minimum). A via centred in the ball does fit: 0.25 mm to the next ball, and exactly the 0.5 mm hole-to-hole limit to a via in the next ball.
- All 29 nets connect when routed alone, so there is no access problem. The sum of those costs, 1247, is a reference for how much is lost to crossings.
- USB-C pads are 0.5 mm apart beside 0.2 mm-clearance VBUS pads: some pads have no legal grid point.

**Stages**

| Stage | Board figure it is there for |
|---|---|
| Exact model: each pad, hole, edge, track and via is a box or capsule with its own class clearance. | Four class widths (0.2 to 0.5 mm), clearances 0.15 and 0.2 mm, 0.8 mm ball pitch that allows no rounding. |
| Via-in-ball as an ordinary search move, no separate escape stage. | No track and no diagonal via fits in the BGA; inner balls have this one exit. |
| Planes as a net-wide target: any legal via ends the search for GND and +3V3. A fill check rejects boards whose vias cut a plane apart. | 62 plane pads; 0.8 mm via rows perforate the planes. |
| Grid A*, step 0.2 mm (0.1 mm at start and end), anchored on the pad centres, with checked stubs to off-grid pads. Its lower bound counts a layer change where one is unavoidable. | 0.8 mm pitch is a multiple of the step; USB-C pads are off grid; enclosed balls always need a via. |
| Conflicts allowed at a price; cut nets are ripped and queued. | Nets from the BGA to the headers cross the USB, CC and VDDA nets, so order matters. |
| Taut-string relaxation: nodes move, merge, split at branches and land in pads while tracks get shorter. | About 1 m of track in open space; any-angle beats 45 degrees. |
| Annealed search: rip a chain, via, net or window, reconnect at random prices, keep by cost (one via = 10 mm of track). Several starts, then crossing and kicking the best boards. | Runs end in different local optima, about 2 % apart; 29 nets make a step cheap (about 120 per second). |

A fresh self-check of all clearances and connections runs before the last write, and the best board so far is written during the run.
