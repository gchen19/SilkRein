# Arm E: one_air_max_root_blk0 (20 parts)

## Final result
- **Parity: exact.** 15/15 partitions matched, 0 extra.
- **ERC: `pin_not_driven` ×4 only.** These are the cross-sheet-driver nets the prompt says to expect. There are no other ERC errors.
- Build time is about 7 s per build, deterministic: a rebuild of the final spec gave a byte-identical render.
- All 17 `draw` entries (6 `place`, 11 chains) engaged. `fell_back_to_generic` is empty.

## How the layout is expressed
There are two rows, and signal flow runs left to right in each.
- **Row 1: USB input and power mux.**
  - `U7` is placed at the sheet top.
  - `USB1` is placed 40.6 mm to the left of U7 and mirrored (`y`), so its signal pins face right toward the circuit.
  - Shell RC: `C1` and `R3` are placed to the left of the shell pins with pin alignment. R3 is rotated 90.
  - Chains on the USB side:
    - DP1/DN1 end on `label` (USB_D+/USB_D-).
    - CC1 and CC2 each get a `shunt_down` resistor to GND, staggered at 20.3 mm and 12.7 mm so they clear the label field.
  - Chains on the mux side:
    - `U7.8` (ST) takes a `shunt_up` R45 pull-up to +5V.
    - `U7.7` (VOUT) runs `series` F1, then `shunt_down` C2 and C14 (bulk +5V), with `captions`.
- **Row 2: buck regulator.**
  - `U2` is placed 40.6 mm below U7 and mirrored, so VIN/EN and the control pins face left (input) and SW/VOS face right (output). `align` puts U2.VIN in U7.VOUT2's column.
  - The left side is a staircase of chains, so no vertical part crosses a longer row: EN takes decouplers C5 and C50 (with `drop_mm` so their +5V glyphs clear the pin rows), then MODE takes R57 at 35.6, SS takes C4 at 48.3, and FB takes a `branch` at 61 with R52 `shunt_up` to +3V3 and R56 `shunt_down` to GND.
  - The right side: SW runs `series` L3, then `shunt_down` C63.
  - `C3` is placed with `place` (rotation 90) to the right of C63, aligned to the SW row.
- All caps are `role: filter`, so the decoupler clean-up leaves them alone.

## Where the tools did not do what the spec said
1. **Power-net chain wires are dropped.** On +5V and +3V3, every pin gets its own power glyph, and the wires a pose draws on those nets do not ship. `gap_mm` on a power rail only sets positions. The F1→C2→C14 rail and the L3→C63 rail show up as separate glyphs, not a drawn rail.
2. **VIN/EN glyph clash on U2.** Two adjacent +5V pins get sideways glyphs whose "+5V" texts overlap each other. I could not express "tie EN to VIN": a `to` into the anchor's own part declines. The same happens on U2's VOS pin, whose +3V3 glyph comes out rotated.
3. **Labels on left-facing pins are drawn into the symbol body.** The emitter writes angle-180 labels with `justify left`, so KiCad runs the text rightward across the pin names. This hits PR1 on U7 and the four shell `Net-(C1-Pad2)` labels on the mirrored USB1. On some builds the shell labels instead come out vertical and overlap each other in pairs. Mirroring USB1 moves the problem from the four USB_D± labels to the four shell labels. I chose the shell side because it carries only auto-named nets.
4. **The shell net can't be drawn as wires.** It has 6 members, over the 3-member fanout limit, so it is forced to labels. A pose cannot claim it either, because `to` cannot go into the anchor's own part and only one `to` per target part is allowed.
5. **VMUX is drawn as a loop.** The router joins U7.VOUT2 (left) to VOUT7 (right) with a loop under U7 that crosses the VIN1 (+5VUSB) stub, a crossing with no junction. The alternative, a forced `label`, put a broken left-facing label over the "VOUT" pin name (item 3), so I kept the wire.
6. **C3's symbol origin is about 127 mm from its pads.** It is an easyeda import, with pads at (-106.68..-96.52, 76.2).
   - `shunt_down` puts the origin at the pad centre, so on iteration 1 the body landed about 100 mm away. `drop_mm` cannot fix a horizontal offset.
   - `place` puts the body in the right spot, but the Reference/Value captions are laid out from the origin (`property_offsets` uses origin-relative y for vertical bodies). "C3 22uF/16V" floats about 100 mm above the body at the top-right of the sheet, and it inflates the crop.
   - No rotation fixes it: 0/180 moves the offset into x instead.
7. The router's glyphs on U7's GND pin and USB1's A1B12 GND pin come out sideways or rotated. Nothing in the vocabulary controls glyph direction.

## Iterations
10 builds with `check.py`: 1 baseline with no `draw`, 8 layout iterations, and 1 final rebuild confirming the output is deterministic. There was also 1 diagnostic build that dumped the build result.

## Honest assessment
The blocks read clearly: USB input, then the power mux and fuse, then the buck with its decoupling and output filter. Parity and ERC are clean, and every pose landed where I put it with zero declines.

The legibility ceiling is set by the mechanics, not by the placement:
- Power rails come out as glyph forests, not drawn rails.
- Adjacent same-rail pins collide.
- Labels on left-facing pins are drawn across the symbol body.
- One easyeda symbol's off-origin caption floats 100 mm away.

The layout is about as good as the vocabulary allows. The remaining defects need tool fixes: label justify at 180°, off-origin captions, and glyph placement for adjacent power pins. A judge will see the overlapping USB shell labels, the U2 VIN/EN "+5V" clash, the VMUX loop crossing, and the stray C3 caption.
