# Telling the placer where things go

A `placement` block in a circuit spec says what you already know about the board: what is fixed,
what sits on an edge, what must be near or far. The board is then placed by those constraints,
unless `place_board=False` is passed, which is a warning. A schematic `at_mm` is not a board position.

**Without the block** the same placer, the floorplan, places every board that has a size
(`board.size_mm` or `board.outline_polygon`); see [below](#a-spec-without-the-block).

```json
{"board": {"size_mm": [60, 45],
           "mounting_holes": [{"at_mm": [4, 4], "diameter_mm": 3.2, "keepout_diameter_mm": 6.4}]},
 "placement": {
   "fixed":    {"J1": {"at_mm": [5, 18], "rotation_deg": 90}},
   "edges":    {"J2": "right", "J3": "any"},
   "regions":  [{"refs": ["U5", "L1"], "rect_mm": [0, 0, 20, 45], "why": "power on the left"}],
   "keepouts": [{"rect_mm": [50, 0, 60, 10], "why": "antenna"}],
   "near":     [{"a": "C5", "b": "U1.3", "max_mm": 2}],
   "apart":    [{"a": "L1", "b": "Y1", "min_mm": 10}],
   "group":    [{"refs": ["R1", "R2", "C9"]}]
 }}
```

Every key is optional; `"placement": {}` places the board by its netlist alone. Millimetres are
from the board's top-left corner. `U1.3` is pad 3 of U1 (the nearer land where it has two), `U1.*` its nearest pad, `U1` alone its origin.

| key | meaning |
|---|---|
| `fixed` | the part's position, and its rotation when given. It does not move |
| `edges` | `left`, `right`, `top`, `bottom` or `any`: mating side out (the side its pads are not on, where the footprint shows it; the wire side of a Phoenix MKDS, PT or MPT or an Altech AK300 terminal), free to slide along the edge. An upright pin header or connector, which has no such side, may stand either way round |
| `regions` | the parts' courtyards stay inside the rectangle |
| `keepouts` | no part in the rectangle (copper is `board.keepouts`) |
| `near`, `apart` | a largest or smallest distance between two pads or parts |
| `group` | the parts stay together: no more than 3 mm between one and the next |
| `variant` | 0, 1, 2 …: another floorplan of the same board |

`board.size_mm` or `board.outline_polygon` is required. The board's cutouts and mounting holes are
kept clear, and so are its keepouts that bar footprints and the areas a footprint itself keeps
clear, such as a radio module's antenna. `pcb_at_mm`, a part's `edge`,
`placement_prefs.keep_together` and `edge_connectors`, and the `.constraints.json` file are read as part of the brief; the
block wins where they contradict it, and what gave way is listed too. What that file says and a brief cannot hold (`edge_pos`, `relative_to`
without `max_dist_mm`, a rotation without a position, `lock: false`, `side`, `orient`, `layer`) is listed in
`result["placement"]["constraints_not_applied"]` and in a warning. So are the cascade's options
(`refine`, `density` and the like), which mean nothing here (`options_not_used`). An edge connector whose
spec names no edge is on the left one while that has room, else on `any`. Connectors, switches and buttons (`J`, `P`, `CN`, `CON`, `X`, `SW`, `BTN`, `KEY`, or `role: "connector"`) you say nothing
about go to an edge; name one in `regions` or `fixed` to have it elsewhere. They leave the edge where one of
your rules cannot be kept there or no edge has room.

A mounting hole that is a part (`MountingHole:…`) and that you say nothing about goes to a corner of the board that has no hole
yet, two of them to opposite ones, or beside what is there, up to a quarter of the board's shorter side away;
`result["placement"]["corner_holes"]` names those that are there. Where a rule of yours or an isolation distance cannot be kept or a
connector would lose its edge because of them, the search is made again, which takes as long again, with the holes placed like the
other parts, and the better result is kept.

**What cannot hold is refused before anything is placed**, with every reason in one message: a key
no entry has (`why` and keys that start with `_` are free), an unknown part or pad, two fixed parts that KiCad would report (courtyards or copper of two nets in each other, a courtyard on a hole), a region, a board or an edge too small for its parts, two
fixed parts further apart than their `near` limit, a fixed part in a keepout.

**What was asked is answered row by row** in `result["placement"]["constraints"]`: the constraint,
`met`, and by how many millimetres it is broken. One that is not met is also a build warning.
`result["placement"]["legal"]` is about overlaps and the outline only.

What the netlist asks for needs no key: each bypass capacitor sits at one supply pin (`decouples`
names it, else it is the chip the schematic draws it at; `result["decoupling"]` has the lines to copy into the spec), a regulator's input capacitor at the regulator, a crystal at its pins, an inductor and diode at the switch pin, a
divider at the feedback pin. A bead or coil between a chip's supply and its filtered one (`AVCC`, `VDDA`) sits near
the filtered pin, and that supply's small capacitors at the pin. The bulk capacitors of a rail go to
the switching converters and half-bridges it feeds first, one each, then to where the rail is made (the coil's output end, or
the regulator's output pin, and not a sense pin; one without a name is
found out when the supply is called `VIN`, `VBUS`, `VBAT` or the like), then to the linear regulators it feeds. On a rail that comes in by a
connector, the largest left over is at that connector. A load switch or an eFuse makes no rail:
after the converters and half-bridges behind it, it gets one, and the rest is at the other loads. The two transistors
of a half-bridge stand side by side. A current-sense resistor sits at the
chip that measures across it. A fuse, a clamp or an ESD array sits at the connector it protects; a clamp on a fused
supply sits at the fuse, and a dual diode on a signal behind its resistor sits by that
resistor, the two of them nearer to the connector than to the chip. A
transceiver or driver near the connector it serves. Switching inductors and measured motor current keep off
crystals, regulators keep off temperature and humidity sensors, and the two sides of an isolation
barrier aim at 6 mm apart; an isolated converter, coupler or relay stands across it with
each side's pins on that side. `result["placement"]["links"]` has each distance and its limit.
A part also keeps off the pins such a bridge has for the other side, as far as the bridge's own two sides are
from each other (3.2 mm at a small relay, whose common contact lies between the pins of its coil) and no more than 6 mm.
The way of a supply from its connector to the converter and on is kept short on any number of layers. On a board with
inner layers it is measured between the parts the current goes through, and not to the capacitors, pull-ups and clamps
that have a place of their own. There, the rail with the most pins is left out when ten parts or more are on it, several of
them chips and none a converter: it is taken to get a plane. A build pours one only when asked (`pour_power_planes` with
`generate_pours`); otherwise that rail is routed.
These are aims, not conditions, and no creepage check: `result["placement"]["isolation"]` has where the two
sides come closest for what is asked there (`between`, a part or a pin such as `K1.1`; `mm`; `wanted_mm`), and less
is a warning. The placer knows a barrier by a relay, a transformer (`T` or `TR`, on four nets or more), a chip with two
grounds, an `Isolator:` symbol or the number of a common optocoupler; `null` means it saw none, not that there is none.
Domains that only meet connectors (the contacts of two relays, a field input) keep off the other parts and not off each other:
`not_measured` lists the connectors of each where there are several, and no `met` speaks for them.
An optocoupler, an isolator or a transformer is no barrier when other parts join its two sides: a capacitor from
the primary's supply to the secondary's ground does that, one between the two grounds does not. No room is
kept between the sides then. `joined` names such a part (`part`) and what joins its sides (`by`), and a warning says it.
Both speak up where capacitors, resistors of 100k or more and at most one other part join the sides; where several
others do, as round a coupler with one supply and one ground on both sides, the board counts as not isolated. They do not name a
relay, a DC/DC module known by its two grounds alone, or a `T1` that neither symbol, footprint nor value calls a
transformer, unless the same parts join the sides of an optocoupler too. An `apart` rule makes a distance a condition.
A `decouples` that finds no pin, or a
capacitor that ends up far from its pin, is a warning as it is without the block; where the named pin has no pad on the footprint,
the capacitor goes near the chip's supply pin.

A part's `role` and `subsystem` and a net's `driver`, by which the cascade groups parts, are not
read (but for `role: "connector"` and `"edge_connector"`): use `group`.

**Equal channels come out alike.** Parts that occur several times wired the same way (four relays, each with
its diode and terminal) are moved as copies of one layout, in a row at one pitch.
`result["placement"]["channels"]` lists the parts of each and says whether they are `alike`. Channels
with a part you fixed or named in a rule, or whose connectors are asked onto different edges, are placed part
by part and are not listed.

The search begins four times and keeps the best, so a board takes four times as long as one search: ten
seconds to about two minutes. The same spec gives the same board. The placer is not a router: route it, and if nets stay open try
another `variant`; `place_by_rules` tries several and keeps the best. On a board with several large equal
channels the variants differ most: the lowest `ratsnest_mm` and `crossings` are worth a look. A placement plan made from a block
is checked against the block's rows again after you edit it.
If the plan is edited so that two parts short or their courtyards overlap, or a part is on a mounting hole, the build is not `ok` and names them; `place_board=False` builds it as it is. A part in a keepout that bars footprints does not stop the build: `check_placement_plan` names it under `keepouts`, before you build.

Say what the netlist cannot know. A bare contact, a window in the case or a finger beside a button is a
keepout; without it the placer uses the space.

Resistors, capacitors, inductors, diodes, ferrite beads and LEDs with two pins end up in line with a neighbour
where that costs little. It may add a crossing or a few tenths of a mm to a connection; it never makes a placement
illegal, breaks a rule or takes a part past a distance limit it was within. `fixed` puts a row where you want it.

A part from a KiCad library takes the room of the courtyard it draws, round or stepped as it is, and of its pads
and holes, also a locating hole outside the courtyard. `legal`, the outline and the keepouts are judged by the same shapes.
Copper keeps `board.design_rules.min_hole_clearance_mm` from a hole, 0.25 mm at least: a rule below that is held to only by a
project file beside the board. The placer makes room for the rule of `design_rules`; one that only the project
file has is judged, no more.
No room is kept for the reference text; the build moves it where it can. A footprint of the built-in catalog is a rectangle.

Not covered: placing a part on the back of the board (a spec that asks for it is refused; one you turn over later is judged in its own shape), heights, and a row or a spacing you ask for. A courtyard is full: a
footprint that is a whole board (header pins round the rim, parts inside) is refused as too big when it draws one round all of it.

## A spec without the block

A build that places its board and was not told how (`placement="auto"`, the tools' default) uses the
floorplan, as if the spec had `"placement": {}`. The older placer, the cascade, places the board instead when

- the spec gives no board size, has parts on the back, has more than 100 parts, or gives every part its position;
- something was asked for that only the cascade has: `placement_prefs` with `density: "spaced"`, `silk_room`,
  `group_by` or `reseat_decouplers`, `board.backside_decouplers`, `board.silk_references: "library"` (room
  for the reference where the library draws it), a layout recipe, `refine`, or an entry in
  `.constraints.json` that a brief cannot hold (above);
- `build_budget_seconds` is set and is less than eight seconds for each part (80 for up to ten parts). Some boards
  have to be searched again, and each further search takes another eight for each part: one whose mounting holes,
  given as parts, do not work out in the corners, or one that breaks a `min_hole_clearance_mm` wider than KiCad's own. When the
  budget does not cover that search the cascade places the board, and that is a warning;
- the floorplan refuses the board, or its result is not legal or breaks something the spec asks for.
  That one is a warning too.

`result["placement"]["placer"]` says which one ran and why. `placement="cascade"` on `build_project`,
`build_pcb`, `place_board` or `plan_placement` always takes the cascade. A spec that has a `placement` block is
never handed to the cascade: it is placed by the block or refused.

The floorplan takes longer: 8 s for a board of 9 parts, 80 s for one of 40 and one of 93, where the cascade takes 0.1,
1 and 11 s (Apple M4 Max, nothing else running; a loaded machine takes several times that). It is asked once in a
build, however often the build needs the board. What it was measured on, and by which rule it became the default:
[`experiments/placement_default_162`](../experiments/placement_default_162/README.md).
