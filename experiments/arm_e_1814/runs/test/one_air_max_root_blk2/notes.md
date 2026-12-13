# Arm E — one_air_max_root_blk2 (6x TPS27081A load switches, 24 parts)

## Final result
- Parity: **17/17 matched, 0 extra** (exact).
- ERC: **0 errors, 0 warnings** (the `.erc.json` has no violations at all).
- Build: one deterministic pass, ~15-30 s. The final build is byte-identical to its dry run (build10).
- All 24 `draw` entries engaged (24 `user_pose` emissions). No declines.

## The circuit, and the layout I chose
The sheet has six TPS27081A load switches. Each one has a 10K pull-up (R1/C1 -> VIN), a rail
decoupler on its VIN rail (4x 22uF on +5V, 2x 1uF on +3V3), and a 2.2uF output cap on VOUTn.
Enables are EN_PM, EN_CO2, EN_CE (shared by U15 and U16) and EN_NO2 (shared by U17 and U18).

- **A 2 x 3 grid, one identical block per switch, in VOUT order:** U13/U14, U15/U16, U17/U18.
  `place` entries: U13 is anchored to the sheet. U14, U16 and U18 are placed `right` of their row
  leader (gap 58.42 mm). U15 and U17 are placed `below` the switch above them (gap 22.86 mm). Every
  `align` is `pin:<prev>.4=<this>.4`, so the VIN pins line up in rows and columns.
- **Every switch is at `rotation: 180`.** The native symbol has VOUT on the left and VIN on the right.
  Rotated, the inputs are on the left (VIN at the top, ON/OFF, R1/C1) and the outputs on the right
  (VOUT, VOUT, R2/GND at the bottom). That gives left-to-right flow, the supply at the top and
  ground at the bottom.
- **Pull-up:** chain `U.6 -> gap 12.7 -> shunt_up R`. R stands vertically left of the pins, with its
  rail glyph on top and a wire to R1/C1.
- **Input decoupler:** `place Cin relative_to U side left gap 20.32 rotation 90 align pin:U.4=Cin.2 override`,
  plus `role: filter`. The cap stands upright in the same row as VIN, with the rail glyph on top and
  GND below.
- **Output:** chain `U.2 -> gap 12.7 -> shunt_down Cout -> gap 5.08 -> label` (`override`), plus
  `role: filter` on Cout.

## Where the tools did NOT do what the spec said
1. **Labels on left-facing pins read into the symbol body (serializer defect, the main flaw).**
   Every net label the router puts on a left-facing pin tip is emitted as `(at x y 180)` with
   `(justify left)`. KiCad draws that text running *right*, over the pin name. With the inputs on
   the left, all six ON/OFF labels (EN_PM, EN_CO2, EN_CE x2, EN_NO2 x2) overprint "ON/OFF". The
   same thing happens in every orientation I tried:
   - native orientation, where the VOUT labels break instead;
   - `mirror y`;
   - a chain `label` step. A `gap_mm + label` chain on EN_CE still put the label at the pin tip.

   The single-pin enables (EN_PM, EN_CO2) cannot be posed at all. The label step is dropped on a
   fully wired net, which left U13.5 `pin_not_connected` in build1. I found no way to fix this from
   the spec without changing net fields, so I left it. `rotation: 90` avoids it (all labels come
   out vertical), but the result is a top-to-bottom sheet with crowded vertical pin text, so I
   rejected it.
2. **Power-rail wires from poses are not drawn.** A chain step that lands on +5V, +3V3 or GND
   positions the part, but the wire is not drawn: the net is not claimed, so the power pass gives
   each pin its own glyph. As a result, "decoupler next to VIN" can only be shown by placement
   (same row, glyph on top); it cannot be shown by a wire. In one build (build9) the router did
   wire VIN to the pull-up's rail end. After the Cin gap changed it stopped doing so, and I could
   not control this.
3. **The VOUT chain did not draw its wire.** The `label` step forces label rendering on every
   member, so the output cap is connected by name ("VOUTn" on pin 3, pin 2 and the cap) instead
   of by wire. Without the `label` step (build2), the router wired it but the VOUTn name vanished
   from the sheet. I kept the names.
4. **Decoupler clean-up moved a posed cap.** In build1 the chained Cin C57 ended up in the far
   corner. `role: filter` fixed it.
5. **A horizontal pull-up gave an upside-down power glyph.** With `series` R (build6), the rail
   glyph on the left-facing far pad was drawn pointing down, and "+3V3" sat on top of the Cin.
   Switching to `shunt_up` fixed it.
6. **Columns too close means chains get pushed.** At a column gap of 50.8 mm, the right column's
   Cin landed in the left column's output area and the Cout chain parts were displaced, with no
   decline reported. Widening the gap fixed it.

## Iterations
12 builds in total:
- 1 no-`draw` baseline;
- 3 orientation and label probes;
- 7 layout iterations;
- 1 final build.

## Honest assessment
The agent-decides / tool-draws split worked well for placement. The `place` + `align` grid and the
per-block chains gave a sheet that looks deliberate: six identical, aligned blocks, inputs on the
left, outputs on the right, the pull-up next to its pin, decouplers upright with the rail up and
ground down, no wire crossings, no body overlaps. It is exactly netlist-equivalent and ERC-clean
in 12 cheap (~15-30 s) builds.

The clear weakness is text I could not control. The six ON/OFF enable labels overprint the pin
name because of the serializer's left-facing label justification, and a reviewer will see that
immediately. The rails and the output caps are also connected by glyph or name rather than by
wire, so the decoupling is next to its pin only by position. The vocabulary expresses where parts
go well; it expresses how power nets and labels are drawn poorly.
