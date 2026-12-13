# Arm E: jetson_agx_thor_baseboard_csi_blk0 (PI4MSD5V9548 I2C mux, 15 parts)

## Final result
- **Netlist parity:** exact. 14/14 partitions matched, 0 extra.
- **ERC:** 0 errors (`erc_errors: {}`). Nothing on this sheet reports `pin_not_driven`.
- **layer2:** all 13 `draw` entries engaged and none declined. One recognizer fired, but it did not touch a posed part.
- **Build:** about 4 s per pass. No hangs.
- **Final spec:** `jetson_agx_thor_baseboard_csi_blk0.spec.json` (source of its `draw` list: `draw_v10.json`). C155 carries `"role": "filter"`.

## How the layout is expressed (13 `draw` entries)
U43 is not placed explicitly. Every other part hangs off it.

- **Upstream host bus (left, flow into the mux).** R162 and R163 are the 0R series links.
  - Each is a `place` relative to U43, `side: left`, `gap_mm: 27.94`, with `align` putting pad 1 on the SDA or SCL pin row.
  - R162 is at rotation 90, so it stands up from the SDA row. R163 is at 270, so it hangs down from the SCL row. This gives a symmetric fork.
  - The one-pin nets `I2C_{CAM}.SDA` and `I2C_{CAM}.SCL` get their labels at the free outer ends.
- **Decoupling.** Chain `U43.21 → gap 5.08 → shunt_down C155 (drop_mm 5.08)`. The cap sits beside the VCC pin, with +1V8 up and GND down.
- **RESET pull-up.** Chain `U43.24 → gap 5.08 → shunt_up R167 (drop_mm 5.08)`, ending in a +1V8 glyph on top.
- **Address strap A0.** Chain `U43.22 → gap 20.32 → branch`:
  - `series R159 (gap 7.62, mirror y)` runs to a +1V8 glyph;
  - `shunt_down R160 (drop 5.08)` runs to GND.
  - This reads as a pull-up/pull-down option on A0. A1 and A2 go to GND through generic glyphs.
- **Downstream channels.**
  - SD0–SC3 are one-pin nets, so the generic pass labels them at the pins.
  - The eight test points on SD4–SC7 are `place` entries relative to U43, each `align`ed to its own pin row.
  - SDA test points are horizontal at `gap 20.32`. SCL test points are at rotation 270 (hanging down) at `gap 5.08`.
  - Staggering the two columns and orientations keeps the SCL wire from passing through the SDA test point's text row. Every channel is a direct wire and no label is needed.

## Where the tools did NOT do what the spec said
1. **Origin-on-pad-1 symbols (the Antmicro R and C).** `shunt_*` centred the part on the node, so the pad landed half a part off the row.
   - This was fixed per step with `drop_mm`: 5.08 when the near pad is pad 2, and 0 when it is pad 1.
   - Pad-1-at-origin also makes `series` pick the wrong rotation. Both rotations tie on pad 1's position, so the far pad folded back toward the IC and the router re-drew the net as a detour.
   - That was fixed with `"mirror": "y"` on the series step (R159).
2. **`series` + `label` on a one-pin net draws no label.** The pose wires the net's only member, claims the net, and the label never appears. This caused 2× `pin_not_connected` ERC errors in v1 and v2.
   - The workaround was to stop chaining R162 and R163 and `place` them instead, so the router labels the free pad.
3. **Label orientation on a horizontal 0R pad is not controllable.** With R162 and R163 horizontal (`rotation 180`, or `0` + `mirror y`), the free-pad label always came out vertical (rot 90), and in one variant it ran through the neighbouring stub.
   - The last-actor horizontalize pass keeps a label vertical when both horizontal sides cost something.
   - Standing the resistors up produced horizontal labels. They point right (rot 0, toward the chip), not left as I would draw them.
4. **Text placement cannot be expressed.** Values are always shown, for example `TP_0.75mm_SMD` on every test point, even though the library hides them.
   - At 2.54 mm pin pitch, every orientation I tried for aligned test points puts some value text between two wire rows.
   - The final stagger avoids overlaps, but the SCL test-point values still sit tight between the next SD and SC wires. The right-hand column of TP refs and values also reads as a list rather than being obviously attached to each TP.
5. **Power-glyph clean-up.** In v4, when R159 stood vertically, the router joined R159's and R167's +1V8 pads with a wire and hung a left-pointing +1V8 glyph mid-wire. Drawing R159 horizontally with its own glyph avoided this.
6. **Minor issues the spec cannot reach.**
   - The `SCL_CAM3` pin label was pushed out on a long stub, apparently to clear the U43 reference text the serializer parked between SC3 and SD4.
   - GND pin 9 carries a GND glyph, a PWR_FLAG and a junction dot stacked together.
   - The A1 and A2 GND glyphs point left at the pin tips.
7. Nothing was moved against its pose. Every `place` and chain shipped where it was put, and the C155 `role: filter` guard held.

## Iterations
10 builds (v1–v10, each `check.py` under `timeout 1200`), plus renders at 120 and 300 dpi. There was some code reading of `user_pose.py` and `pose_dsl.place` to understand the pad-1-origin rotation tie and the label drop. Total wall time was roughly 45–50 minutes.

## Honest assessment
The sheet reads as one functional block:
- host I2C enters on the left through two 0R links;
- supply decoupling sits at VCC, with the reset pull-up and the A0 strap below it;
- the eight downstream channels exit right, four to named camera ports and four to test points.

It is ERC-clean and netlist-exact. Supplies point up and grounds point down. No wire crosses a body, and there is no misleading connectivity.

Where it is weakest:
- test-point text density on the right;
- `I2C_{CAM}` labels that point toward the chip;
- a few serializer artefacts (the SCL_CAM3 stub, the stacked GND/PWR_FLAG glyphs).

Every one of these is a text or glyph placement I could not express through `draw`. The layout vocabulary itself (`place` + `align` + chains) was enough to put every part exactly where I wanted. The costs were:
- learning the pad-1-origin quirks (`drop_mm`, `mirror` on series);
- the silent label drop on fully posed one-pin nets, which I only found by reading ERC and the `.kicad_sch`.
