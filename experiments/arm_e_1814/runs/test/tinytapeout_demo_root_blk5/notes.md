# Arm E: tinytapeout_demo_root_blk5

## Final result
- **Parity: exact.** 27/27 partitions matched, 0 extra. Parts, symbols, values, nets and `_lib_symbols` are byte-equal to the sealed spec. Only a top-level `draw` list was added; no per-part fields were needed.
- **ERC: 0 errors.** kicad-cli reports warnings only: 31 `lib_symbol_issues`, 24 `isolated_pin_label` (single-pin interface nets from other sheets, which is expected), and 9 `footprint_link_issues`. There is not even the expected `pin_not_driven`.
- `layer2`: all 39 draw entries engaged. None declined, and none fell back to the generic placer.
- One deterministic build takes about 20 s.

## How the layout is expressed (39 draw entries)
Every one of the 31 parts is posed, either by a `place` entry or as a chain part.
- **Left: J9, the 24-pin breakout.** `place` against the sheet's left edge, with `mirror: y` so the pins face right and their net labels read to the right.
  - Pull-ups hang up to +3V3 from the pin wire: R33 on J9.7 and R32 on J9.12, both `shunt_up`.
  - Pull-downs hang down to GND: R30 on J9.14 and R31 on J9.17, both `shunt_down`. They use staggered `gap_mm` (15.24 and 25.4 mm) so one's GND glyph does not sit on the other's wire.
  - HK_CSB continues from R33's node with a `to` into NT1, which is `place`d on J9.7's row. NT1's far side gets a MUX_SEL label.
- **Centre: the 7-segment driver.** U1 is `place`d right of J9 and mirrored so the segment pins face right.
  - The eight JPs are `place`d in a column at a 12.7 mm pitch: JP4 on U1.D's row via `align`, the others stacked above and below it.
  - Each `JPn.2` anchors a chain `series Rn` with `captions: true`, so each resistor's ref and value sit directly above and below it.
  - Each U1 segment pin anchors `gap → to Rn.2` with corner `vh`. The turn distances are nested (2.54 to 10.16 mm), so the 2.54 mm pin pitch fans out to the 12.7 mm row pitch without any crossings.
  - The `outN` nets are left to the router, which labels them on the JP's right-facing pin. So the flow is U1 ← R ← JP ← outN, all drawn as wires.
- **Right: J1, J2, J8 and J17** (the user I/O headers). They are stacked in a column and mirrored so their labels read to the right.
- **Bottom left: MT1–MT4**, in a row with a GND glyph each.

## Where the tools did not do what the spec said
1. **Labels on left-facing pins overlap their own pin.** The emitter writes them as `(at … 180) (justify left)`, so the text runs back over the pin number; J1 at native orientation showed it in build 1. This is why every labelled part is mirrored to face right. As a result the 7-segment block reads right-to-left (display on the left, sources on the right), instead of the left-to-right flow I wanted.
2. **A `label` step on a net the pose wires completely is dropped.** This hit me in two ways:
   - On single-member nets (out4–out7, MUX_SEL) the pin was left dangling, which gave 5 `pin_not_connected` ERC errors. A `gap` before the label, or ending the chain without a label, did not help. The fix was to stop posing the part that carries that net (`place` + `to` instead of `series`), so the router labels it.
   - On the four J9 pull-resistor nets (ctrl_sel_inc, ctrl_ena, ~{ctrl_sel_rst}, HK_CSB), the wire is drawn but the **net name is not shown**. A `label` inside a `branch` was dropped too. Letting the router draw R32 instead gave two overlapping labels and no wire.
   - I chose drawn wires with no names on these four nets. This is information a reviewer would want, and the grammar cannot express both.
3. **Captions of `place`d 2-pin parts.** The engine puts them symmetrically at about ±4 mm. At a 6.35–7.62 mm row pitch, one row's value lands above the next row's reference, so the association reads wrong. `captions: true` works only on parts a chain poses, not on `to` targets or `place`d parts. The fix was to pose the resistors in chains and space the JP rows at 12.7 mm, which makes the block about 90 mm tall.
4. **Power glyphs on J9 are outside my control.**
   - The per-pin GND glyphs on pins 4, 8, 15 and 19 hang down into the next pin's label (usrclk2, HK_SDI, mio35, RPIO29).
   - Pins 20–23 carry a cluster of PWR_FLAG and rotated glyphs.
   - A bare `gap_mm`-only chain on a GND pin, meant to push the glyph out, was a no-op.
   - J1's rotated +5V glyph text touches the pin-1 GND glyph.
5. The prompt warned about origin-on-pad-1 symbols and the decoupler clean-up; neither came up. No `drop_mm` or `role` override was needed, and no posed part moved.

## Iterations
10 builds: 1 baseline with no `draw`, 8 layout iterations, and 1 final rebuild of the chosen spec.

## Honest assessment
The blocks read clearly:
- the header breakout with its pull resistors;
- the 7-segment driver, drawn as a clean, crossing-free fan-out with per-row R/JP captions and named outputs;
- the user I/O headers and the mounting holes.

Parity is exact and ERC has no errors. The main weaknesses:
- The J9 power-pin glyphs overlap neighbouring labels. This is the largest visible defect, and I could not reach it through the spec.
- Four control nets lose their names because the pose wires them.
- The display block flows right-to-left, a forced workaround for the left-facing-label bug.
- The sheet is fairly sparse; the 12.7 mm JP pitch trades compactness for unambiguous captions.

Deciding the layout myself was fast, about 20 s per build. Most of the effort went into finding tool behaviours (label justification, label dropping, caption placement), not into deciding the layout.
