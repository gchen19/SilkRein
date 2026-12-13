# Arm E — royalblue54l_feather_nrf54l15_sheet

## Final result
- **Parity: exact.** 22/22 partitions matched, 0 extra (`final_check.json` = `iter10.json`).
- **ERC: 0 errors.** Not even `pin_not_driven`.
- Build time is about 4-5 s for a single deterministic pass. No build hung.
- Parts, values, symbols, nets and `_lib_symbols` are unchanged against the sealed spec (checked by diffing the JSON). The only per-part change is a hidden `"role": "filter"` on C9, C12, C13 and C14.
- `layer2`: all 27 `draw` entries engaged, nothing declined, and nothing fell back to the generic placer.

## How the layout is expressed (27 `draw` entries)
**U1 (BM15x module) is the hub.** It is placed with `mirror: "y"` (`place U1 relative_to sheet`). The mirror puts its 26-pin P1/P2 field on the RIGHT and the P0/SWD pins on the LEFT, which gives this signal flow:
- **Left side:** inputs and debug: button, NPM1300 I²C pull-ups, SWD test points, reset.
- **Right side:** crystal, NFC, analog and digital labels, flash.

The mirror had a second reason: see tool bug 1 below.

**Blocks, top to bottom:**
- **Decoupling.** C12 and C9 are `place`d above U1 (`align pin:U1.J4=C12.1`, C9 right of C12). VDD is on top and GND at the bottom.
- **32 kHz crystal.** Y1 is `place`d right of U1 at 7.62 mm, mirrored, with its XL1 pin aligned to U1.D8. The router finishes the classic XL1-straight, XL2-under-the-body drawing.
- **NFC antenna connector.** J6 is `place`d right of U1 at 43.18 mm, with J6.4 aligned to the XL1 row so the connector sits ABOVE the NFC rows. Two chains draw it with no crossings:
  - `U1.E8 → gap 35.56 → shunt_down C13 → to J6.4 (vh)`
  - `J6.2 → gap 12.7 → shunt_down C14 → to U1.D9 (vh, jog -5.08)`
  
  Both tuning caps hang down to GND from their own line. I had to work out this topology by hand. With the connector level with the NFC rows, the upper line's cap always lands on the lower line.
- **I²C pull-ups.** R2 (SCL) and R3 (SDA) on the right, and R5 and R7 (NPM1300 SCL/SDA) on the left, are `shunt_up` chains at staggered gaps so their bodies clear the neighbouring label rows.
- **Flash.** U4 is `place`d right of U1, mirrored so its pins face away. Six `[gap 2.54, label]` chains force all six flash nets to render as named labels at both ends.
- **Status LED.** A chain `U1.K7 → series D1 → series R6 → GND`, with `captions: true`.
- **Buttons.** SW2 is a `series` chain off D11 to GND. SW1 is a chain `U1.G2 → shunt_down SW1 → to TP2`.
- **Test points.** TP1 and TP3 are `place`d with row alignment and wired with `to` chains. TP4 (GND) is placed below U1.

## Where the tools did NOT do what the spec said
1. **Tool bug: every router-placed net label at rotation 180 is emitted with `justify left`.** Its text therefore renders INTO the symbol body, over the pin names. The first builds (U1 unmirrored) had about 16 such labels on U1's left pin field. I could not fix it from the spec, and `label` steps on single-pin nets are dropped (below), so mirroring U1 was a workaround. Two remain, on the left side: **DIG.D6 and NPM1300.INT** still overlap U1's P0.01/P0.02 pin names. U4 was also mirrored for the same reason.
2. **`label` step on a single-pin net is dropped entirely.** Tried on ANALOG.A0/A1/A2. The pins then had no label at all, and ERC reported 3 × `pin_not_connected`. Reverted.
3. **`label` after a pull-up chain is dropped** because the pose wires the net completely. As a result **I2C.SCL, I2C.SDA, NPM1300.SCL, NPM1300.SDA and the SWD/RESET nets show no net name** on the sheet. Only the U1 pin names (SWDIO/SWDCLK/RESET) identify the SWD nets, and the I²C ones show only P1.08/P1.11/P0.03/P0.04. This is a real legibility loss that I could not express around.
4. **The router drew wires straight through U4's body.** In iter3, with U4 facing away, the CLK and MISO wires ran through the body. In iter5 they wrapped round U4 with a crossing, outside the subsystem frame and through a label. The fix was the forced-label chains; see Flash above.
5. **Router re-did a chain's net.** The SW1 chain on RESET (iter1) was discarded while TP2 was not part of the chain. The whole net was re-rendered as labels, including a vertical one over SW1. Fixed by ending the chain with `to TP2.1`.
6. **The decoupler clean-up moved the posed caps.** C9 ended up stacked above C12 instead of beside it (iter3). Fixed by setting `role: filter` on C9 and C12.
7. **The subsystem frame (grey rectangle) does not follow the posed geometry.** Its bbox is taken from an earlier stage, so R7, and the "TestPoint" value text of the SWD test points, sit a few mm outside its left edge. The J6 value text touches its right edge. Changing U1's `sheet` side made no difference, and turning R7 into a `place` did not help either. I could not fix it.
8. **Part-level `"mirror": "y"` on U1, without a `place` entry, was not honoured the way I expected** (iter11). U1 came out unmirrored while the poses assumed a mirrored part, and the sheet fell apart. Reverted to mirroring U1 through the `place` entry.
9. **Captions are erratic.**
   - `captions: true` did not stop R5's reference being drawn next to R7 when they were 7.62 mm apart. Widening to a 12.7 mm pitch fixed it.
   - On SW2, captions put "SW_Push" over the actuator, so they are off there.
   - The SW2 value still touches the J2 wire.
   - Test-point ref/value text is crowded, because three 1-pin parts sit on a 2.54 mm pitch.
10. **No junction dots are emitted** at the three-way nodes: the SW1 tap on RESET, and the C13 corner. Connectivity is correct (ERC-clean, parity exact), but a dotless T reads worse.
11. **Constraint I designed around: one `to` per target part.** It forced the NFC topology to anchor one chain on J6 and the other on U1. The crystal could not also use a `to` into U1, so it is left to the router, which drew it fine.

## Iterations
16 builds: the no-draw baseline, 14 distinct `draw` specs (draw_1 … draw_14) and a final rebuild of draw_10. Each build took about 4-23 s. draw_10 is final. draw_11 to draw_14 were experiments (frame fix and compression) that came out worse and were rejected.

## Honest assessment
The sheet is far better than the no-draw baseline:
- It has recognisable blocks: decoupling, crystal, NFC, pull-ups, flash, LED, buttons and debug test points.
- VDD is up and GND is down everywhere. The NFC and crystal drawings are clean and textbook-like.
- The flash is a tidy labelled block with no misleading wires.

The layout was fully mine, and every part's position came from a `place` or a chain.

What still costs it:
- the two inside-the-body labels (a tool emission bug);
- the missing names on the pull-up and SWD nets;
- labels that the router staggers unevenly on U1's right-side field;
- crowded test-point text;
- the subsystem frame that does not enclose the left-most parts;
- missing junction dots.

About half the time went on reverse-engineering tool behaviour: which labels survive, when the router rewires a pose, and why the frame ignores placement. That is the real cost of "agent layout, MCP mechanics" today. The vocabulary could express almost every placement I wanted. The emitter's label and frame handling then undid some of the legibility.
