# rp2040_min — arm E (agent layout, MCP mechanics) — claude-opus-5-5

## Final numbers

* **ERC** (`erc.json`, `kicad-cli sch erc --severity-all`): **0 violations** (0 errors, 0 warnings).
* **DRC** (`drc.json`, `kicad-cli pcb drc --schematic-parity --refill-zones --severity-all`): **0 errors**. There are 22 warnings:
  20 `silk_overlap` (cosmetic: ref/value silk over neighbours) and 2 `via_dangling`.
* **Unconnected: 2.** One is a GND B.Cu zone split into two islands (zone ↔ zone). The other is GPIO9 (J3.10 ↔ U1.12),
  which Freerouting left open.
* **Schematic parity: 0.**
* build_project lethal scans: wire_on_pin 0, visual_short 0, wire_on_body 0, net_merge 0. netlist_partition ok
  (55/55 nets, 198 pins, nothing merged, split or renamed). draw: 86/86 posed, 0 declined, 0 drift.
* The router chose Freerouting (2 unconnected, 0 DRC errors, 87 vias, 1632 mm of track) over KRT (6 unconnected,
  4 DRC errors, which the fab check vetoes).

## How the layout was expressed

Everything is in two files I wrote, plus build arguments. I did not hand-edit any KiCad file.

* `make_draw.py` → `rp2040_min.spec.json["draw"]` (86 entries: 27 `place`, 59 chains).
  Every one of the 40 parts has a position I chose. U1 is the reference; 27 parts are `place`d relative to
  it or to each other; the other 12 are drawn by chains.
  * **Flash (U2)** goes left of U1, mirrored (`mirror:"y"`), with `align pin:U1.56=U2.1`. Because of the align
    the six QSPI rows sit on U1's six QSPI rows, so they are six straight wires (`to` chains).
    The QSPI_SS chain runs U2.CS → R7 pull-up (`shunt_up`) → R6 (`shunt_up`) → U1.SS. SW1 is `place`d to the
    right of R6's top pin, with that pin and SW1.1 on one row.
  * **Crystal**: Y1 is `place`d left of U1 with Y1.3 on the XOUT row. One chain goes XOUT → R1 → C2 shunt → `to Y1.3`.
    A second goes Y1.1 → C1 shunt → `to U1.20` (XIN), which draws an L-shaped wire back to the XIN pin.
  * **RUN**: R8 pull-up `shunt_up`, and the net is then named. SW2 sits beside the SWD header J2, below U1.
  * **Status LED**: GPIO25 → R9 → D1 → GND, drawn as a single chain.
  * **Power LED**: R10 (vertical) with D2 `place`d below it (rotation 90, so the anode is at the top).
  * **Power entry**: J1 USB-C at the far left. The CC pull-downs R2 and R3 are `shunt_down`, with gaps of 27.94
    and 22.86 mm so neither crosses the other's wire. U4 (ESD) sits below J1. R4 and R5 are `place`d right of
    U4 (rotation 270) with a label chain on each pad. The AMS1117 is above J1, with C3 and C4 shunts and a
    VBUS label and a +3V3 rail glyph.
  * **Headers**: J3 is `place`d right of U1 with `align U1.2=J3.1`, so header rows line up with GPIO0-15.
    J4 is right of J3, top-aligned. All GPIOs connect by a short stub plus a label. The header rail pins
    (J3.18/20 and J4.14-18) have explicit stub lengths so their glyphs don't land on the next row.
  * **Decoupling**: there are two rows above U1. Ten +3V3 caps run leftward from the IOVDD column
    (C5 is aligned to U1.1), and the three +1V1 caps (C11-C13) sit to the right.
* `board_layout.py` writes `rp2040_min.constraints.json`. Every one of the 39 footprints is `fixed`,
  `lock:true`, with x, y and rotation I chose. The board is 70 × 46 mm (`board.size_mm`). U1 is rotated 90° so
  GPIO0-11 face the bottom header (J3, GPIO0-15) and GPIO18-29 face the top header (J4, which runs
  right-to-left so pin 1 is near GPIO16). USB-C is on the left edge with ESD and the 27 Ω resistors between it
  and U1's USB pins. The LDO is top-left, the flash bottom-left near the QSPI pins, the crystal right of U1
  near XIN/XOUT, and the SWD header at the right edge. The buttons are at the bottom corners. Decaps sit
  around the U1 corners.
* Build: `build_project(spec, ".", "rp2040_min", preserve_edits=False, place_board=True, generate_pours=True,
  pour_thermal=False, auto_split=False, strict_wire_on_pin=False)`. See `scratch/full.py`.
  `board.design_rules.default_track_width_mm = 0.15` was added for the 0.4 mm-pitch QFN escape.
* Route: `route_serial.py <unrouted> <routed> best`. The routed board was copied over `rp2040_min.kicad_pcb`.

## Iterations

| build | change | lethal (wire-on-pin / visual-short) |
|---|---|---|
| base | no draw (reference only) | auto layout, messy |
| s1 | first full draw | refused: SWD wires raked U1.25; 1 visual short at J3 rails |
| s2 | SWD by label, R4/R5 moved, D2 below R10 | 0 / 1 |
| s3 | R4/R5 rot 270 + gap, header-rail stubs | 0 / 1 (VBUS PWR_FLAG under J3.18 GND wire) |
| va/vb | two variants run in parallel to locate the PWR_FLAG clash | va 0/0 |
| s4 = final | GPIOs as label pairs (see below), wider cap pitch | 0 / 0, ERC 0 |

## Where the tools did NOT do what my layout said

* **Nothing was declined and nothing drifted.** All 86 entries came back `posed` and `drift {}`. Every `place`
  and chain resolved as written, including `followed` (SW1 followed R6).
* **The one-global-label-per-net pass works against straight wires.** I first drew GPIO0-15 as 16 straight
  wires into J3. The pass that puts one global label on every net drawn as bare wire (needed for
  schematic parity) then placed an inline label on every such wire. For the one or two nets next to J3's
  rail pins, it stood the label vertically *across the neighbouring wires* (GPIO15 in s2, GPIO14 in va).
  The same happens to GPIO25, LED_STAT, XTAL_R, XIN, CC1, CC2 and BOOTSEL: they get vertical global labels
  hanging off the wire, a position I can't control from the spec. I gave up on the J3 wires and used label
  pairs, the same as J4.
* **PWR_FLAG placement isn't controllable.** The VBUS PWR_FLAG was injected on J3.19, pointing up into
  J3.18's GND wire (a lethal `wire_over_power_glyph`). My only lever was to stop drawing J3.19 myself.
  After that the flag landed somewhere clean.
* **Rail glyphs choose their own orientation.** For example, J3.17's +3V3 was drawn sideways, which blocked
  label spots on the neighbouring rows. IOVDD (U1.1, with its hidden stacked pins) gets a glyph plus a second
  +3V3 glyph on a wire above, and the "+3V3" text is drawn twice.
* **Ref/value text in the decap row was de-stacked to the left of some caps.** "100nF 100nF" sits between C5
  and C11, so it is ambiguous which value belongs to which cap. The RP2040 value text overlaps the GPIO15 label.
* **`place` with `mirror:"y"` is a left-right flip**, as KiCad does it. The grammar doc doesn't say which axis
  is which. `rotation` is counter-clockwise on screen.
* **Board:** every lock was honoured exactly (`placement.legal: true`, 0 collisions after I moved two parts
  apart). The board-only build is byte-identical to the full build's PCB, which made fast board iteration possible.
* **Routing — my own mistake cost one full route.** For the first route I copied the unrouted `.kicad_pcb` into
  `scratch/` *without* its `.kicad_pro`. pcbnew's DSN export then fell back to KiCad's built-in rules
  (0.2 mm clearance, every net in one class). On a 0.4 mm-pitch QFN the pad gap is 0.2 mm, so with
  Freerouting's 5 µm margin none of U1's pins could be escaped: **40 unconnected**. I confirmed this by exporting the
  DSN with and without the `.kicad_pro` beside the board (clearance 200 µm vs 150 µm). The wrapper does not warn
  about this at route time; it only warns at DRC time. The second route had the `.kicad_pro` beside the board
  and `default_track_width_mm=0.15` in the spec, and finished with 2 unconnected.
* Remaining tool limits I hit and could not change from the spec: power/ground net classes are named templates
  (Power 0.3 mm, Ground 0.4 mm, `current_a` only ever widens them), which is marginal for 0.2 mm QFN pads. On
  2-layer, the GND pour is a whole-B.Cu `plane` in the DSN.

## Time

Start 11:30. Schematic final at ~12:25 (6 full builds at 2-4 min each, plus one 10-min baseline). Board
layout at ~11:50. The rest was routing: two routes, each about 8-15 min of compute, behind 40-80 min of
box-wide Freerouting queue. Interrupted by an API usage limit (429) at ~14:10 and resumed 15:42; route 2 had
finished in the meantime. Wall time is about 4h15m, of which about 2h40m was active agent work. About 1h of
that was waiting in the router queue.

## Honest assessment

**Schematic: this worked well.** The `place` + chain grammar was expressive enough to put every one of the
40 parts where I wanted. The flash sits row-aligned with QSPI as six straight wires, the crystal network is
drawn as a loop, there are pull-ups and LEDs inline, a decap bank, and a USB/power column. The engine honoured
all of it: 86/86 posed, zero drift, netlist exact, ERC 0, no lethal geometry. The
result is far more legible than the auto-placed baseline (`renders/base_sch.png`, a scattered sheet), and it
cost only six 2-4 minute builds once I understood the grammar. Every remaining wart comes from passes the
spec cannot steer:
* the parity-driven one-global-label-per-net pass (vertical labels on wires, which forced me to label
  GPIO0-15 instead of wiring them);
* PWR_FLAG injection;
* power-glyph orientation;
* ref/value de-stacking (ambiguous values in the decap row, the RP2040 value over a label).

If the agent owns the layout, those passes need spec hooks too: a `label_at` on a wired net, a
flag-pin hint, text sides.

**Board: placement lock is exact, and routing is where the mechanics are fragile.** All 39 locks held and
`placement.legal` reported true. The final board is DRC-error-free with parity 0 and 2 opens: one GND
island and GPIO9. The 2 opens would need a stitching via and one hand-routed track. The rules say
autoroute only, so they stay. My floor plan was hand-made from footprint geometry, so it is plausible
rather than optimised: generous 70×46 mm, decaps at the U1 corners rather than on each power pin, 87 vias.
I did not iterate the board against routing at all. Each route was gated by a shared queue (40-80 min), so I
had exactly one honest route. The first attempt failed for a reason invisible to an agent that does not know
the wrapper reads netclasses from a sibling `.kicad_pro`.

Net: "agent decides layout, tools do mechanics" is clearly better than the auto layout for the schematic,
and good enough for a fab-able (modulo 2 opens) board on the first real route. The cost was about
2h40m of agent time, dominated by learning the grammar's interactions and by router-queue latency, not by
layout thinking.
