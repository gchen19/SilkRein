# #491: board edges and holes. What the board says now reaches Freerouting and Trouting

**2026-12-29.** `main` at `affe3940` against the fixes. Freerouting 2.6.0, Trouting at its pin, KRT 0.25.2 with this
repository's patches, limit 300 s a route.

Rows are in `2026-12-29-491-board-edges-and-holes/rows.jsonl`. A cell is open nets / new DRC errors, from KiCad's DRC
in place after a refill, less what the pre-route board has. The boards are the ones the #434 census names, and more of
the same set with an outline that is no rectangle.

## Result

| router | code | boards | clean | open | new errors | vias | track, mm |
|---|---|---|---|---|---|---|---|
| Freerouting | `main` | 47 | 39 | 13 | 39 | 475 | 21,334 |
| Freerouting | fixes | 47 | **45** | 13 | **13** | 474 | 21,278 |
| Trouting | `main` | 7 | 3 | 0 | 6 | 69 | 1,640 |
| Trouting | fixes | 7 | **7** | 0 | **0** | 69 | 1,640 |

**The boards with errors on `main`:**

| board | router | `main` | fixes |
|---|---|---|---|
| 0018 | Freerouting | 0/3 edge | 0/0 |
| 0075 | Freerouting | 0/2 edge | 0/0 |
| 0079 | Freerouting | 0/3 edge | 0/0 |
| 0344 | Freerouting | 0/9 edge | 0/0 |
| 0448 | Freerouting | 0/3 edge | 0/0 |
| 0100 | Freerouting | 0/3 hole | 0/0 |
| 0599 | Freerouting | 0/12 edge | 0/9 edge |
| 0496 | Freerouting | 13/4 edge | 13/4 edge |
| 0045 | Trouting | 0/3 hole | 0/0 |
| 0055, 0085, 0400 | Trouting | 0/1 hole each | 0/0 |

The boards that were clean on `main` stay clean.

- **0599** draws the slots of three plated pads of its connector J1 a second time, as board edge. A track that ends in
  such a pad crosses that edge, so these errors are of the design.
- **0496** runs out of time in both columns. Its track beside the edge can move only into another net's clearance, so
  the move is refused.

## The checklist of #491

| item | on `main` today |
|---|---|
| KRT, `hole_clearance` and `clearance` | none on the 13 boards it was run on (0021, 0035, 0042, 0045, 0048, 0055, 0069, 0085, 0100, 0448, 0473, 0496, 0571). Gone before this change |
| KRT, vias smaller than their class | none on 0021, 0448, 0571. Gone before this change |
| Trouting, `hole_clearance` | 6 on four boards; none with the fixes |
| Freerouting, `copper_edge_clearance` | 36 on seven of the 47 boards; 9 with the fixes on 0599, and 4 on 0496 |
| Freerouting, `hole_clearance` | 3 on 0100; none with the fixes |
| Freerouting, `drill_out_of_range` on 0035, 0100 | none. Gone before this change |
| `trouting_then_krt` on 0045, 0085, 0344, 0400, 0496 | no error; 0496 leaves 5 nets open at the limit |

Hole clearance on KRT when the board states it only in its design rules is #1018 and not part of this.

## Why each error was there

- **Edge.** The band along the edge was drawn for a rectangle only, and the repair after the route looked at the box
  round the outline. Both now read the outline as it is: arcs, notches, slots and cut-outs, and pads on them.
- **Hole beside a plated pad with a thin ring.** Trouting measures to copper, so with a ring thinner than the hole rule
  it went too near the hole. Such a pad now states the difference as its own clearance, for the route only.
- **Unplated hole that states a clearance.** In the DSN it is a keep-out of the board's minimum. The keep-out now gets a
  clearance class, as a pin does since #489.
- **Net classes.** `class_clearance_of` read a pattern as a file name pattern and took the first class that matched.
  It now agrees with KiCad 10.0.9 on 1,812 nets of 151 random projects, and on the bus patterns, regular expressions and
  older project files tried beside them.

## Which commit each row belongs to

The `code` field of a row names it. The fixes grew over several reviews, and a board was run again when a later commit
could reach it: outlines on `be2c8b44`, holes with a clearance of their own on `043479f5`, the thin rings on `9d80ffca`.
The three boards that Trouting routed clean on `main` were routed on `0ce5d78b`: nothing is told on their copies, and the
vias and track lengths are the same. That commit changes cases that none of the boards has: 0100 and 0496, the two with
a hole that states a clearance, give Freerouting the same DSN byte for byte before and after it.

## Checks

- **solar_charger:** the DSN Freerouting gets is the same byte for byte, and all 109 of its nets have KiCad's clearance.
- **rs485_node, bga100, bga216:** no unplated hole states a clearance.

**Not run:** the layout-ruler guard's `routed` stage, which needs an idle machine; other platforms than Linux; boards of
more than four layers other than through the unit tests. Up to four processes ran at once on a 4-core container, so
read all times as rough.
