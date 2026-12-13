# Arm E — cm5_minima_3_root_sheet

## Final result
- Netlist parity: **exact**, matched 6/6, extra 0.
- ERC: **0 errors**. No `pin_not_driven` either.
- Build time: about 3 s per pass. Every build took 3-15 s, and none hung.

## How the layout is expressed
The top-level `draw` list has 22 entries: 20 `place` entries (one for every part) and 2 `label` chains. Two parts also get a per-part field: `"role": "filter"` on C101 and C102, so the decoupler clean-up leaves them alone.

The sheet is laid out as three blocks:

1. **USB-C input block (left, top).**
   - J101 is pinned to the sheet's left side, rotation 0, so its signal pins face right.
   - D101 (RCLAMP0502BA ESD array) sits to the right of J101 at rotation 180, with `align pin:J101.A7=D101.2`. Its 5.08 mm K-pin pitch then lands K2 on the A7 (D−) row and K1 on the B6 (D+) row. Both data lines run straight into the clamp with no crossing, and the clamp's A pin goes to GND on the right.
   - C101, C102 and R101 (the +5V decoupling and the 2k2 bleeder) sit in a row further right. C101 is aligned `pin:J101.A4=C101.1`, so the rail pins share the VBUS row: +5V at the top and GND at the bottom.
   - TP101 (VBUS) and TP102 (+5V_PI) sit above J101, aligned on the VBUS pin column.
   - A chain `J101.A4 → gap 5.08 → label` forces +5V to label rendering. Without it, the VBUS pin got a stack of two +5V power glyphs plus a PWR_FLAG with overlapping text.
2. **Configuration block (right, top).**
   - GPIO_VREF selector: R102 and R103 (0R) are rotated 90 so they lie horizontal. R103 sits under R102 with the GPIO_VREF pins in one column. Each resistor reads as `supply —[0R]— GPIO_VREF`. The chain `R102.2 → label` makes GPIO_VREF show its name; without it, the router drew a bare, unnamed wire between the two resistors.
   - TP103 (+3V3_PI) is left of R102, on the R102.1 row.
   - R104 (10k EEPROM_nWP pull-down) is rotated 180 so GND is at the bottom and the EEPROM_nWP label is at the top.
   - SW101 (nRPIBOOT button) is rotated 180 so its pins face down, with GND glyphs below and the nRPIBOOT label hanging down.
3. **Mechanical / ground block (bottom row).**
   - H101–H105 sit in a row below J101, 22.86 mm apart. The 16-character "MountingHole_Pad" values need that much room.
   - The GND test points TP104–TP106 follow on the same row.

Signal flow runs left to right (connector → ESD → rail decoupling → configuration straps). Supplies are at the top of each part and GND at the bottom, except where a pin orientation forbids it (see below).

## Where the tools did not do what the spec said

**The tools could silently short two nets.** In iteration d5 I pulled the GPIO_VREF block closer and moved TP103 20.32 mm left of R102. The build was **ERC-clean but merged +3V3_PI into +5V**: R102.1 and TP103.1 ended up on the +5V net. This happened while the +5V net was still drawn with power glyphs, before I added the +5V label chain. Only `check.py`'s netlist parity caught it; ERC and the render gave no warning. Moving R102 back out fixed it, and the final gap (88.9 mm) was re-checked for parity.

Other places where the result differed from what I asked:
- **A chain can't draw the +5V rail.** Chain `J101.A4 → gap → shunt_down C101 → gap → shunt_down C102 → gap → shunt_down R101` (d1) was reported as engaged, but it drew no rail wire and the caps landed staggered. The net is never claimed because the 1-pin test points TP101/TP102 cannot be wired by a chain, so the router rendered +5V as a glyph per pin anyway. I switched to `place` for the caps.
- **The decoupler clean-up re-spaced C101 and C102** until I set `role: filter` on them.
- **Label chains behaved inconsistently.**
  - The chain `R102.1 → label` (for +3V3_PI) produced no visible change.
  - The chain `R103.1 → label` on the single-member +1V8 net produced an ERC `pin_not_connected`, so I removed it. As a result, +1V8 renders as an upright power glyph with a PWR_FLAG, while +3V3_PI renders as sideways-rotated names on R102.1 and TP103. That is inconsistent, and I could not express a fix.
- **I could not get vertical 0R resistors with the supplies on top and still name GPIO_VREF.** A label chain needs a horizontal anchor pin, and with both resistors vertical the GPIO_VREF pins face vertically. The router then wires the net fully, which drops its name. I chose horizontal resistors and a named net.
- **The GND side of J101 is the tool's.** The SHIELD pin has a PWR_FLAG plus a GND glyph, and the GND pin has a jog to its glyph.
- **SW101's pin names and numbers overlap its small body.** That comes from the library symbol. Rotation 180 doesn't help, and nothing in the spec can change it.
- **Caption placement is the tool's.** For example, C101's value sits on its left and its ref on its right, while C102's are the other way round.
- **Environment note, not a tool fault.** The scratchpad directory was shared with a sibling arm running at the same time, which overwrote my helper script once. That one build compiled the other arm's spec. I moved my files to a private subfolder, and my spec and outputs were not affected.

## Build iterations
14 builds of this spec:
- 1 baseline with no `draw`;
- 12 layout iterations (d1–d12);
- 1 rebuild of d5 to diagnose the short.

Plus renders, including 300-dpi crops to check text overlaps.

## Honest assessment
The result is a clean, readable sheet. It is ERC-clean and exact on netlist parity. Every part is where I put it, and every pose engaged with no declines.
- **What works:** the USB-C → ESD clamp drawing looks like a hand drawing (straight D−/D+ runs, no crossings), and the three functional blocks are easy to tell apart.
- **What doesn't:**
  - The sheet is wide and sparse; it doesn't look like a design engineer's compact drawing.
  - Power nets render inconsistently (labels for +5V, rotated names for +3V3_PI, an upright glyph for +1V8).
  - The small switch symbol is cluttered.
- **Cost:** about 30 minutes of agent time and 14 cheap builds.

`place` gave me real control over where parts go. The chain vocabulary added little on this sheet, because almost every net is a rail or a one-pin interface net. How things were *rendered* — glyph or label, rotation, captions — stayed mostly the tool's decision.

The riskiest finding is the ERC-clean short from d5: a small change in spacing could silently merge two supply nets, and only the parity check caught it.
