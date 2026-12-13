# Arm E: cm5_minima_3_pcie_m2_sheet

## Final result
- **Netlist parity:** exact, 9/9 partitions matched, 0 extra.
- **ERC:** 0 errors. No `pin_not_driven` either, because the emitter adds PWR_FLAGs on the single-pin PCIe nets.
- **Build:** one deterministic pass through `check.py` takes about 3.3 s. Every one of the 12 `draw` entries engaged (`posed`) and none was declined.
- **Files:**
  - `build/cm5_minima_3_pcie_m2_sheet.kicad_sch` and `.png` are the final build and its render.
  - `cm5_minima_3_pcie_m2_sheet.spec.json` is the final spec.
  - The `draw_v*.json` files are the draw lists I tried along the way.
  - Helpers: `set_draw.py`, `run.sh`, `diag.py` and `zoom.sh`. `diag.py` monkeypatches `Diagnostics.record` to print the `user_pose` accept/decline records, which `check.py` does not show.

## How the layout is expressed
There are 12 `draw` entries: 6 `place` entries and 6 chains. All nine capacitors also carry `"role": "filter"`.

- **J701 (M.2 socket)** is at the right of the sheet with `mirror: y`. That puts the PCIe signal pins (PERST/CLKREQ/PEWAKE/TX/RX/REFCLK) on the right, so their off-sheet labels run outward toward the rest of the design. The LED1 and SUSCLK pins then face left, toward the parts that serve them. The 3.3 V pins are on top and the GND pins at the bottom.
- **Buck block (U702, AP3441), top left.** U702 is placed left of J701 with LX aligned to the row of J701's top 3.3 V pin.
  - The VIN chain runs from the pin to C706 (100n, closest to the pin), then C705 and C704, each dropping to GND. It carries `+5V`.
  - The FB chain puts C707 (feed-forward) up to M2_3V3, then the R705 (up) / R706 (down) divider further out.
  - The LX chain places L701 as a series part, then the 4×10 µF output bank (C708–C711) as shunts.
  - The EN pin gets a `PCIE_PI.PWR_EN` label. The R704 pulldown is placed directly below U702 on the EN pin's column and picks up the same label.
- **LED indicator.** The chain runs from J701.10 (LED1) through R707 in series to a node, where it branches:
  - one branch continues through D702 in series to an `M2_3V3` label;
  - the other uses `to` to reach TP701, which is placed directly above the node.
- **SUSCLK oscillator.** U703 is rotated 90° so VDD and Out are on top and EN and GND at the bottom. Rotating it avoids the left-facing-label bug described below. It sits left of J701, aligned so that a `to` chain from J701.68 makes a clean L down into the Out pin. C712 is placed beside U703.

## Where the tools did not do what the spec said
1. **Wires on unclaimed nets are dropped silently.** `user_pose.py` emits only the segments of claimed nets, meaning nets where the pose wired every member. That rule has three visible consequences:
   - **No drawn 3V3 rail.** M2_3V3 has 20 members, so the rail wire from L701 through the output caps is never drawn. The router shows it as a label on every cap, and a label's placement and orientation change with cap spacing: 5.08 and 6.35 mm gave overlapping text, 7.62 mm gave a mix of vertical and horizontal labels, and 10.16 mm with `captions` gave a clean bank.
   - **`to` into J701 dropped.** `to: J701.74` / `J701.2` at the end of that chain vanished without a decline record, again because the net was not claimed.
   - **C712's wire to U703.EN was withdrawn.** It became labels.
2. **Router labels on left-facing pins are drawn inward, over the pin name.** This happened with J701's PCIe pins in the unmirrored orientation and with U703.VDD/EN. I worked around it with the J701 mirror and the U703 rotation. Adding `label` chains on those left-facing J701 pins instead made things worse: vertical labels, dangling stubs, and 4 `pin_not_connected` ERC errors.
3. **A `gap_mm` step followed by a `series` step adds the series step's default 6.35 mm.** The series gap has to go inside the step (`{"series": .., "gap_mm": ..}`). My first TP701 `to` ran back over R707's body because of this.
4. **The EN label is not something a pose can move.** PWR_EN is not claimed, because R704 is not in the chain; if it were, the label would be dropped. So the router places the label, and its `gap_mm` has no effect. The label's first letter touches the SGND GND glyph on pin 8. That is a small overlap I could not remove.
5. **Anchoring U702 with `relative_to: sheet, side: left` pushed the FB/VIN chains past the sheet frame on the left.** Making J701 the sheet-anchored leader, with U702 placed relative to it, fixed this.
6. **Remaining small defects I could not express away:**
   - R706's value "2k2" sits against its own GND wire.
   - The TP701/D702/R707 three-way meeting point has no junction dot (parity confirms it is connected).
   - J701's bottom GND pins get the router's staggered glyph and wire treatment.
   - The large empty lower-left quadrant comes from J701's height.

## Iterations
17 `check.py` builds: a baseline with no `draw`, then v1 through v11 including the spacing and EN-gap sweeps. On top of those, about 8 `diag.py` builds to read the pose records. Every build had exact parity. The only ERC regression was v2 (4 `pin_not_connected`), which I reverted. Total time was about 40 minutes.

## Honest assessment
The functional blocks are clear:
- the buck converter at top left, reading input caps → IC → inductor → output bank from left to right;
- the FB divider hanging off FB, with 3V3 up and GND down;
- the M.2 socket at right, with the host-side PCIe labels exiting to the right;
- the LED and 32 kHz oscillator next to the pins they serve.

The sheet is ERC-clean and netlist-exact. The obvious weakness is the 3V3 rail: an engineer will see M2_3V3 as about 12 separate labels rather than a drawn rail from L701 to the connector. That is a tool limit, because a pose cannot draw a partially-claimed net, not a layout choice. There are also two or three small text contacts: the PWR_EN label against the SGND glyph, and "2k2". Placing parts through `place` plus chains is expressive enough for this sheet. Most of the iteration went into working around label mechanics I could not see from the grammar docs: which wires survive, and which way router labels point. Placement itself took little iteration.
