# Arm E: solar_charger_mcu_touch_display_gdey0213b74_t11_blk0

## Final result
- **Netlist parity:** exact. 13/13 partitions matched, 0 extra.
- **ERC:** one error, `pin_to_pin` between U7 pin 5 (QOD, open collector) and U7 pin 6 (VOUT, power output). Both pins sit on `+3V0_Display` in the source design, so this error comes from the circuit, not the layout. The no-`draw` baseline has the same error. No other ERC errors.
- **Build time:** about 2.5 s for one deterministic pass. There were no hangs.
- **Poses:** all 18 `draw` entries engaged: 12 `place` and 6 chains. None declined, and after the fixes listed below no recognizer overrode them.
- **Spec copy:** parts, values, nets and `_lib_symbols` are identical to the sealed spec. I checked this programmatically. The only additions are `draw` and a hidden `"role": "filter"` on the ten capacitors.

## How the layout is expressed
There are three functional blocks. Signals flow left to right, and ground goes down everywhere.

1. **Display FPC J6 (left edge).** `place` relative to the sheet, `mirror: y`, so its 24 pins face right into the sheet.
   - Pins 2, 3, 9–16, 21 and 23 end on net labels, which read to the right.
   - The HV-rail decouplers hang straight down from their pins in a descending staircase: C34 (pin 24) at 5.08 mm, C32 (pin 22) at 17.78 mm, C31 (pin 20) at 25.4 mm, C30 (pin 18) at 33.02 mm. Each row runs only as far right as its cap, so no cap body crosses a lower row's wire.
   - C25 (pin 5) hangs at 30.48 mm so that its GND glyph clears the signal-label column.
2. **Load switch U7 plus output caps (top middle).**
   - U7 is placed right of J6, with its GND pin aligned to J6 row 1, and rotated 90°.
   - C27 sits right of U7, aligned on U7's GND row. C29 is rotated 180° so its `+3V0_Display` pin is on top.
   - Touch connector J5 goes top-right, mirrored, relative to C29.
3. **Gate-driver charge pump (bottom right).**
   - Q1 is mirrored so its gate faces right, with the gate aligned to J6 row 20. L4 sits above it on the drain column. D3 is mirrored (anode left) and aligned to L4.2. R17 and R4 sit below Q1. C26 is right of D3, and C33 is left of the pump.
   - One chain, anchored on D3.2, wires the whole switch node and the whole negative pump. The chain goes gap, then a `branch` of three sub-chains:
     - `series C28`, then `shunt_down D1`, then `shunt_down D2`
     - `to L4.2`
     - `to Q1.3`
   - That chain claims `Net-(D3-A)` (4 pins) and `Net-(D1-K)` (3 pins) completely. They ship as drawn wires with a junction dot. The PREVGH and PREVGL outputs come off to the right as labels.

## Where the tools did NOT do what the spec said, or where I could not express something
- **Labels on left-facing pins are drawn over the pin.** This is the biggest problem and it shaped the whole layout. The router emits `(label … 180) (justify left)`, and kicad-cli draws that text running +X, straight across the pin, its number and the body text. It affected J6, J5 and U7's inputs in the first build.
  - I could not fix it through the spec. The `label_outward_justify` lever is off-limits for this arm.
  - My workaround was to orient every labelled pin to face right or up: both connectors are mirrored, Q1 and D3 are mirrored, and U7 is rotated.
- **U7 cannot be made clean.** Its labelled input and output pins are on opposite sides, so one side has to face left or down:
  - Facing left: labels print over the pins.
  - Rotated 270°: the two down-facing `+3V0_Display` labels print on top of each other.
  - Rotated 90° (shipped): `+3V0` and `DISPLAY_PWR_EN` sit end to end under the body and read almost as one token, with two PWR_FLAG diamonds beside them.
- **A `label` step removes the chain's wires.** In build 1, `Q1.1 → shunt_down R4 → label` shipped R4 and Q1's gate as separate labels with no wire between them.
- **Nets a pose cannot fully claim are relabelled everywhere.** A chain that wires only some members of a multi-pin net is thrown away. `U7.6 → C27 → C29 → to J6.15` shipped as per-pin `+3V0_Display` labels. GDR, RESE, PREVGH, PREVGL and `+3V0_Display` all reach J6 or J5, so they are labels. That produces duplicate labels on neighbouring pins, such as RESE on both Q1.2 and R17.1, and GDR on both Q1.1 and R4.1.
- **The `bypass_rail` recognizer took over placed parts.** Without `override: true` on their `place` entries, it moved C26 and C33 back to J6 and ran long PREVGH/PREVGL wires across the staircase. Once, when my C25 chain was not engaged, it took C25 over the same way.
- **`place` relative to a chain-posed part lands in the wrong spot.** The placement resolves against the pre-chain solve position. `C33 relative_to C28` put C33 about 50 mm away, near J6. I re-anchored it on L4, which is itself placed.
- **Mirror naming:** `mirror: "x"` is a vertical flip (KiCad convention). The horizontal flip is `"y"`. My first build used `"x"` on D3 and got the wrong orientation.
- **Power glyphs are the tool's choice.** J6.8's GND glyph drops onto the `DISPLAY_BUSY` label on row 9, and J5.1's glyph touches the `FT6336U_INT` label. U7's GND was sometimes wired across to C25's ground. I could not steer any of these.
- **Reference and value text placement is the serializer's.** In the staircase, some `1uF` values sit between caps where it is unclear which cap they belong to. D1's value crowds Q1's reference. D2's value floats above C28.

## Build iterations
- 11 builds of the working spec.
- 3 side-by-side variant builds of U7's orientation (rotated 90°, rotated 270°, mirrored).
- 1 no-`draw` baseline.
- 15 builds in total, each about 2–20 s.

## Honest assessment
The sheet has clear blocks: FPC on the left with its decoupler staircase, the load switch on top, and the gate-driver charge pump bottom right. Grounds point down, and the charge pump reads like the reference drawing. Its switch node and negative pump are fully wired, and the PREVGH and PREVGL outputs are labelled on the right.

It is clearly better than the no-draw baseline, which had parts piled on J6 and overlapping text. The overall weakness is the label-heavy style, and poses cannot change it. Any net that also reaches J6 becomes labels on every pin, so J6's connections to the boost block and U7's output are by name, not by wire.

The remaining defects all come from tool mechanics I could not override from the spec:
- the left-facing label direction bug, which forced orientation choices and leaves U7's input labels cramped;
- per-pin duplicate labels (GDR, RESE);
- two power glyphs touching text;
- a few ambiguous value captions.

Parity is exact and ERC is at the circuit-inherent floor.
