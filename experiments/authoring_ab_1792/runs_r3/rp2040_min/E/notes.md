# Arm E — rp2040_min — agent decides the layout, kicad_mcp does the mechanics

## Final numbers (project `rp2040_min.kicad_pro/.kicad_sch/.kicad_pcb`, routed)
| check | result |
|---|---|
| ERC (`kicad-cli sch erc --severity-all`, `erc.json`) | **0 violations** (0 errors, 0 warnings) |
| DRC errors (`kicad-cli pcb drc --schematic-parity --refill-zones`, `drc.json`) | **2** `drill_out_of_range`: two vias on USB_CONN_DM that KRT's cooperative finish added below the fab drill minimum |
| DRC warnings | 18 `silk_overlap` (value/ref text), 1 `via_dangling` |
| Unconnected | **1**: QSPI_SCLK (U1.52 to U2.6) |
| Schematic parity | **141**: 133 `net_conflict`, 8 `footprint_symbol_field_mismatch` (see below) |
| sch_gd diagnose lex (eyeball `score_schematic`) | lethal 4 / hard 23 / soft 56 / cosmetic 62 (the unposed baseline read lethal 2 but was a label soup; see renders) |
| Board | 66 x 36 mm, 2 layers, GND pours; 564 track segments, 74 vias |
| Part positions honoured | board: 40/40 footprints exactly at my locked coordinates (checked against the emitted PCB). Schematic: 76 draw entries, 0 declined in the final build, but 2 posed parts were moved afterwards (see below) |

Route: `route_serial.py … best`. Freerouting left 5 nets unrouted. KRT's cooperative finish closed GND but not QSPI_SCLK, and it added the two sub-minimum vias (the route result says "cooperative finish adopted but it ADDED DRC errors … not fab-clean, SR-1229").

## How I expressed the layout
**Board** (`board_layout.py` writes `rp2040_min.constraints.json`, 40 `fixed` entries with `lock: true`; `board.size_mm=[66,36]`; `build_project(place_board=True, generate_pours=True, pour_thermal=False, auto_split=False)`):
- The design is Pico-like. J3 (GPIO0-15) runs along the top edge and J4 (GPIO16-29) along the bottom. U1 sits in the centre, rotated 270° so that its GPIO0-11 side faces J3 and its GPIO18-29 side faces J4. Header pin order was chosen to match the QFN pin order (J3 runs right-to-left, J4 left-to-right), so the fan-outs don't cross.
- The QSPI flash sits to the right of U1, with pins 1-4 facing the QSPI pins. USB-C is on the right edge, with its "PCB Edge" line on the board edge. Next to it are the USBLC6 and the 27 Ω series resistors, and the CC resistors sit beside the connector. BOOTSEL is in the top-right corner, and the LDO and bulk caps are bottom-right with both LEDs.
- The crystal is left of U1: rotated 270 so XOUT reaches R1 and then Y1.3 without crossing XIN. SWD is a 3-pin header on the bottom edge next to J4, and RUN is bottom-left.
- Decaps sit within about 2–5 mm of U1's edges. I placed them away from the left-side escape corridor after the first route showed that corridor was the bottleneck.
- I iterated with my own ratsnest/courtyard preview (`renders/board_plan_v*.png`) and did two routes. v1 (`pcbtry/`) reached 0 unconnected, but KRT added 18 DRC errors. For the final I moved SWD to the board edge, moved the crystal and R1, and moved C7/C11 out of the SWD/RUN corridor. That reduced DRC errors from 18 to 2 but left 1 net unconnected.

**Schematic** (`design.py` writes `design.spec.json`, a `draw` list of 76 entries: 31 `place` entries and 45 chains):
- **J3:** placed right of U1 with `align pin:U1.2=J3.1`, plus 16 `to` chains. GPIO0-15 are straight horizontal wires.
- **J4:** placed right of J3 and mirrored so its pins face outward; GPIO16-29 connect by name (label chains on U1).
- **Flash U2:** placed left of U1, mirrored, with `align pin:U1.56=U2.1`, plus 5 `to` chains. All six QSPI lines are straight wires. The SS chain hangs R7 (to 3V3) and R6 (to BOOTSEL) up off the SS wire.
- **Crystal:** Y1 is placed left of U1 on the XOUT row. XOUT runs through R1 to C2 and then Y1.3; Y1.1 runs through C1 and back to XIN.
- **GPIO25 LED:** a series R9 with D1 hanging from it. **RUN:** R8 pull-up plus a label.
- **Decap bank:** two rows above U1, with the 1V1 caps aligned on the DVDD column.
- **USB block:** J1 is above the flash, the ESD is aligned on D+, and R4/R5 are placed beside the ESD. The CC resistors are chained off J1.
- **LDO block:** U3 is to the right of J4, with the power LED chained off D2.
- I used `_run_once` plus the `draw_ab` readout (`iterate.py`) to read the decline reasons between builds, 8 iterations in all (`renders/iter_v*.png`). All final outputs come from `build_project`.

## Where the tools did NOT do what my layout said
1. **Place relative to a chain-posed part resolves against the pre-Layer-2 position.** In v1, `place SW1 relative_to R6` and `place D2 relative_to R10` landed at random spots (D2 went to the top of the sheet). A chain part is not yet posed when `place` resolves. Workaround: anchor chains *on* the placed part instead.
2. **Decap bank staircased without an explicit `align`.** Each `right` place drifted down one step (v1/v2). The fix was to add `align pin:Cprev.1=C.1` and a 7.62 mm gap.
3. **C3 (VBUS bulk) and C4 (3V3 bulk) were moved after being posed.** The diagnostics say "posed … decoupler retracted", yet the emitted sheet had C3 about 67 mm away, on top of J3's pin field (a `wire_through_body` lethal), and C4 35 mm up. No diagnostic records the move. This happened with both a chain (v3) and a `place` (v4/v5). Workaround: I put C4 in the bank row and C3 above C7, where the unexplained pull lands it harmlessly. I could not keep them beside U3, which was the layout I wanted.
4. **A chain on a net the pose does not fully wire is harmful.** The router still labels every member pin, so the labels collide with the chain's parts. This is what left the U4/R4/R5 USB cluster with overlapping `USB_CONN_*` / `USB_*` labels. Two lethals remain there, and an attempt to re-place R4/R5 (v8) made it worse, so I reverted.
5. **Declines seen during iteration** (all fixed in the final):
   - a `to` chain crossed a foreign pin tip (the misplaced SW1);
   - the SS chain was blocked by a foreign wire until I widened U2's gap;
   - C2's body covered Y1's GND pin until I widened Y1's gap;
   - R10's pad landed on C16's body.
6. **J4 labels:** label chains anchored on J4 pins were "left to the router", and `label_slide` rotated the labels into a garbled zig-zag. Mirroring J4 (pins facing outward) fixed it.
7. **Not expressible:**
   - GND-down power glyphs on the RUN/SWD labels: the power pass drew J2's GND glyph over the SWDIO label and J4's +3V3 glyph over the RUN label (the other 2 lethals).
   - Pin labels on U1's left side sit inside the body text (12 `label_inside_body`).
   - The `subsystem_2` group frame.
   - U1's own position is left to the solver; everything else is relative to it.
8. **Board mechanics:**
   - Placement honoured all 40 locks exactly.
   - Freerouting could not finish the QSPI/USB area around the flash, and KRT's rescue added sub-minimum vias.
   - Parity is noisy for mechanical reasons. Wired nets get auto names (`Net-(U1-XIN)`), and root-sheet labels get a `/` prefix (`/VBUS`), while the pads carry the spec names. I did not try `single_sheet_global_labels`, which the docstring says causes label collisions.

## Time
- 08:51–10:00 active work (~70 min): board planning, 2 board builds, 1 baseline build (12 min under load average 60), 8 schematic iterations, and the final build.
- The final route was queued behind other arms on the shared Freerouting lock and finished at 11:29, after a 1231 s route.
- **Interruption:** an API rate limit stopped this agent partway through the run, while the final route was queued/running. I resumed at 12:12, with the work dir intact, to run DRC, render and write these notes.
- Agent effort was about 1.5 h of active work. Wall clock was about 3.3 h, dominated by build and route queueing.

## Honest assessment
- **Schematic:** giving the agent the layout pays off clearly. The auto baseline (`renders/baseline_sch.png`) is a label soup with parts scattered over an A2 sheet. The final sheet (`renders/final_sch.png`) reads like a hand drawing in its main areas:
  - GPIO0-15 and all QSPI lines are straight wires;
  - the crystal network is drawn classically;
  - the LED legs and decap bank are tidy;
  - J4 is labelled cleanly.
- **Where it breaks down:** the grammar controls positions, but not the downstream movers (C3/C4), the power-glyph and label passes, or the router's labelling of partially-posed nets. That leaves 4 lethal overlaps, which are small but visible (the USB/ESD cluster is the ugliest part). Each fix needs one diagnose-and-rebuild cycle of about 1.5 min (12 min for the baseline under load).
- **Board:** exact placement works perfectly. The result depends on the router: 1 unconnected net and 2 drill errors remain. A third placement iteration around the flash (for example, rotating U2 so SCLK/SD0/SD3 face U1) would probably close it, but each route costs 20+ minutes of queue plus route.
- **Cost:** most of the effort went into learning where the tool overrides or ignores a pose, not into deciding the layout.
