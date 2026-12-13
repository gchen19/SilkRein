# sch_gd VLM-vs-gold layout audit — 2026-05-31

Model: `claude-opus-4-8` · gold-anchored · tight-cropped @ 220dpi · structured fixable defects.
Both images per fixture render the identical netlist; defects are LAYOUT-only, judged vs the hand-drawn gold.

## bq25622_charger
_OURS is far less legible than GOLD: parts are crowded around the IC right side, several labels overlap component bodies and pins, decoupling caps are stacked on top of each other, and related parts (LED/R3) are scattered into a separate sheet box far from their nets._  (9 defects, 24.4s)

1. **[soft] label_collision** — `C5 '100nF' and C4 '100nF' value labels`
   - problem: Value/refdes text overlaps the capacitor symbols on the left (rendered as '1006' over the part bodies), unreadable
   - gold: Places C5 and C4 with refdes and '100nF' value cleanly to the right of each cap, no overlap
   - fix: Move the C4/C5 reference and value text clear of the cap body to a non-overlapping side
2. **[hard] crowding** — `C1, C2, C3 around VBUS/PMID pins`
   - problem: The three decoupling caps are jammed together on the right edge of U1 with overlapping symbols and labels ('C2','C3','1uF','10uF' colliding)
   - gold: Spreads C1/C2 on VBUS rail at top and C3 on PMID rail, each with clear vertical spacing and separate ground stubs
   - fix: Spread C1, C2, C3 horizontally on their respective rails with adequate spacing and individual ground symbols
3. **[soft] annotation_collision** — `C2/C3 value labels '1uF'/'10uF'`
   - problem: Capacitor value labels overlap adjacent symbols and read as merged text ('1Cuf','1G uF')
   - gold: Each cap value sits cleanly below its symbol with no overlap
   - fix: Reposition cap value labels to clear neighboring symbols
4. **[soft] label_side** — `R2 'SDA' net label`
   - problem: SDA label is rotated/placed over the R2 resistor body and is barely legible
   - gold: Places SDA as a horizontal net label on the right at the SDA pin level, away from resistors
   - fix: Route SDA out horizontally and place the net label clear of R2
5. **[soft] part_alignment** — `R1, R2 (10K pull-ups)`
   - problem: R1 and R2 are placed at the top-left far from the SCL/SDA pins they connect to, requiring long routes
   - gold: Places R1/R2 near the SCL/SDA pins on the right side of U1 with short, direct connections
   - fix: Relocate R1/R2 to the right of U1 near the SCL/SDA pins
6. **[hard] part_alignment** — `D1 (LED) and R3 in 'led' sheet box`
   - problem: The status LED and series resistor R3 are placed in a separate floating sheet box at top-right, disconnected from the STAT/STAT_DRV area
   - gold: Places R3 and D1 together below the STAT pin forming a clear vertical LED string to ground
   - fix: Bring R3 and D1 onto the main sheet beneath the STAT pin as a single vertical chain
7. **[soft] label_collision** — `R3 'STAT_DRV' label`
   - problem: STAT_DRV net label is rotated vertically and overlaps the R3 resistor body
   - gold: STAT_DRV is a horizontal label at the junction between R3 and D1, clearly offset
   - fix: Place STAT_DRV horizontally at the R3/D1 junction, clear of the symbol
8. **[soft] signal_flow** — `Overall sheet flow`
   - problem: Power/I2C pull-ups are at top, IC at bottom, decaps crammed right; flow is inconsistent and crosses the sheet
   - gold: Maintains left-to-right flow with U1 centered, inputs left, power top, status/I2C right
   - fix: Recenter U1 and arrange supporting parts around it following gold's left-in/right-out flow
9. **[soft] wire_crossing** — `SYS/REGN routing on left edge`
   - problem: A long net runs down the far left edge and wraps around creating an unnecessary crossing back to the caps
   - gold: Short direct drops from REGN and SYS pins to their caps and ground
   - fix: Shorten left-side nets to direct vertical stubs to C4/C5

## crystal_load_caps
_OURS is cramped with crystal/caps clustered against U1, rotated labels and a GND symbol pointing upward, whereas GOLD spreads parts in a clean left-to-right flow with consistent horizontal labels and downward-pointing grounds._  (6 defects, 13.9s)

1. **[hard] power_symbol_orientation** — `GND symbol near pin 8 / Y1`
   - problem: The ground symbol below pin 8 is drawn pointing upward (inverted)
   - gold: Draws all ground symbols pointing downward
   - fix: Rotate the GND symbol 180 deg so its stem points down
2. **[soft] label_side** — `C1 (22pF), C2 (22pF), Y1 (12MHz) value/refdes labels`
   - problem: Component value and refdes labels are rotated 90 deg (vertical text)
   - gold: Places C1/C2 22pF and Y1 12MHz labels as horizontal text
   - fix: Set label orientation to horizontal for these part annotations
3. **[soft] crowding** — `Y1, Cvcc, C1, C2 cluster`
   - problem: Crystal, decap and load caps are packed tightly together and overlapping near U1, with Cvcc directly above Y1
   - gold: Separates Cvcc on the far left, Y1 in the middle, and load caps in their own column with clear spacing
   - fix: Spread the parts horizontally: move Cvcc left, give Y1 and the two load caps distinct columns
4. **[soft] signal_flow** — `crystal/cap network vs U1`
   - problem: Oscillator network sits left of U1 but is rotated/compressed so the XTAL pin connections cross awkwardly
   - gold: Orients the crystal horizontally with caps stacked above/below feeding cleanly rightward into U1
   - fix: Lay out Y1 horizontal with C1 above and C2 below, routing straight horizontal nets into the U1 XTAL pins
5. **[soft] annotation_placement** — `Cvcc label '100nF'`
   - problem: 100nF value is placed above the cap, separated from its Cvcc refdes
   - gold: Keeps 100nF and Cvcc labels together beside the capacitor
   - fix: Group the 100nF value adjacent to the Cvcc refdes near the part
6. **[soft] part_alignment** — `VCC power symbol vs Cvcc`
   - problem: VCC symbol and decoupling cap are offset and not on a clean vertical rail
   - gold: Places VCC directly above its cap on a vertical net
   - fix: Align the VCC symbol vertically over the decoupling capacitor

## crystal_rotated
_OURS is functionally identical but cluttered with rotated/colliding labels, a misoriented decoupling cap, and overlapping wires near the title block, whereas GOLD is cleanly laid out with horizontal labels and tidy vertical flow._  (6 defects, 18.2s)

1. **[soft] label_collision** — `U1 GENERIC_MCU_W_OSC label`
   - problem: The part value/name label is rotated vertically and runs up through the title block and off the top of the schematic, overlapping the 'mcu_osc' title box.
   - gold: Places GENERIC_MCU_W_OSC as a horizontal label cleanly above the U1 part body, clear of the title block.
   - fix: Rotate the label to horizontal (0deg) and reposition it just above U1, below the title block.
2. **[soft] power_symbol_orientation** — `Cvcc / VCC decoupling capacitor`
   - problem: The decoupling cap and its 100nF label are rotated to a vertical/sideways orientation with the label running vertically and overlapping VCC routing.
   - gold: Draws Cvcc as an upright vertical capacitor with horizontal 'Cvcc' and '100nF' labels and a ground symbol below.
   - fix: Rotate the cap to vertical orientation with pins top/bottom and set its reference/value labels horizontal.
3. **[soft] crowding** — `U1 title block / part body`
   - problem: The U1 part is placed overlapping the mcu_osc title block, with pin labels and the title text packed together.
   - gold: Separates the title block at top from U1 lower down with clear vertical spacing.
   - fix: Move U1 and its pin connections downward to leave clear separation from the title block.
4. **[soft] label_side** — `Cl1 / Cl2 reference designators`
   - problem: Cl1 and Cl2 refdes/value labels are swapped in position relative to their caps and placed on the inner sides, crowding the crystal Y1.
   - gold: Places Cl1 label on the left cap and Cl2 on the right cap with values cleanly below each, symmetric around Y1.
   - fix: Reassign Cl1 label to the left cap and Cl2 to the right, moving labels to the outer sides for symmetry.
5. **[soft] wire_crossing** — `VCC / oscillator routing near U1 pins 1-5`
   - problem: Wires from the left supply and the crystal network cross and run close together under the part, creating tangled overlapping segments.
   - gold: Routes VCC straight down to Cvcc and the crystal branches symmetrically below the MCU with no crossings.
   - fix: Re-route VCC vertically on the far left and run the crystal load-cap branches symmetrically downward to avoid crossings.
6. **[soft] signal_flow** — `Y1 crystal and load caps`
   - problem: The crystal/load-cap network is shifted right and asymmetric relative to U1, breaking the clean symmetric layout.
   - gold: Centers Y1 between the two load caps directly below the relevant MCU pins with a symmetric layout.
   - fix: Center Y1 horizontally between Cl1 and Cl2 and align both caps symmetrically below their MCU pins.

## dual_ldo_power_tree
_OURS is cramped and disorganized with overlapping labels and a vertically rotated input net label, whereas GOLD lays out each LDO left-to-right with clean horizontal nets and non-colliding annotations._  (8 defects, 19.6s)

1. **[soft] label_collision** — `VDD_3V3 / U1 / MCP1700-3.3 labels in vdd_3v3 block`
   - problem: The VDD_3V3 net label, U1 refdes, and MCP1700-3.3 part label overlap on the right side of U1 making them unreadable
   - gold: Places the VDD_3V3 net label at the far left input, U1 refdes above the part, and MCP1700-3.3 above-left, all clearly separated
   - fix: Spread the three text items apart: net label on the output pin, refdes above the part body, value label clear of pins
2. **[soft] label_collision** — `C6 '100nF' / 'C6' label in vdd_1v8 block`
   - problem: C6 value/refdes text overlaps adjacent net text ('C6 100nF' collides with output net label)
   - gold: GOLD shows C5/C6 with values cleanly below each cap and no overlap
   - fix: Move C6 refdes/value text clear of the net wire and adjacent labels
3. **[soft] label_collision** — `VDD_3V3 net label / C3 / U2 pin region in vdd_1v8 block`
   - problem: 'VDD_3V3' net label and 'C3' refdes overlap near U2 pin 3
   - gold: GOLD routes VDD_3V3 into pin 3 with the label cleanly placed and C4 refdes separated
   - fix: Reposition the VDD_3V3 label and C3/C4 refdes to non-overlapping locations
4. **[soft] label_side** — `VDD_3V3 input net label (both blocks)`
   - problem: VDD_3V3 input net label is rotated vertically and placed awkwardly mid-block instead of horizontal at the input
   - gold: GOLD places input net labels (VDD_3V3, VDD_1V8, VIN_5V) horizontally at the left end of the input wire
   - fix: Rotate the input net label to horizontal and attach it at the left end of the input net
5. **[soft] signal_flow** — `U1 / U2 LDO orientation`
   - problem: LDO output/regulator flow is muddled with inputs and outputs not consistently left-to-right; U2 sits low-right of its caps
   - gold: GOLD consistently flows input on left, regulator on right, output net labeled, with caps in a tidy row
   - fix: Place each regulator at right with pins ordered, input nets entering from left, decaps in a horizontal row to the left
6. **[soft] crowding** — `vdd_3v3 block parts (C1, C2, C3, U1)`
   - problem: Caps and regulator are packed tightly with short wires causing label overlap and dense routing
   - gold: GOLD spaces C1/C2 below, C3 left, U1 right with generous wire lengths and clear gaps
   - fix: Increase spacing between caps and regulator and lengthen connecting wire segments
7. **[soft] part_alignment** — `C1/C2/C3 in vdd_3v3 block`
   - problem: Decoupling caps are not aligned on a common baseline; C1 sits lower-left while C2/C3 are mid-height
   - gold: GOLD aligns the bypass caps' tops on the same horizontal net and bottoms to a common ground rail
   - fix: Align cap pins to a shared horizontal supply net and a common ground row
8. **[soft] annotation_collision** — `'C3F' / C3 value text in vdd_3v3 block`
   - problem: C3 value text is truncated/overlapping ('1F'/'C3F') with neighboring net text
   - gold: GOLD shows each cap value clearly (1uF, 10uF) with no overlap
   - fix: Move C3 value label to a clear area below the cap

## four_sided_chip
_OURS reproduces the same netlist but with multiple decoupling caps crowding the chip, overlapping labels, inconsistent power-symbol orientation, and the IO net labels missing, making it noticeably less legible than the cleanly organized gold._  (8 defects, 16.8s)

1. **[soft] label_collision** — `C3 label and '100nF' value`
   - problem: C3 reference designator and its 100nF value are overlapping/superimposed at the top, rendered as garbled 'C13/0nF' text
   - gold: Gold places C3 above the cap and 100nF below it with clear separation
   - fix: Move C3 refdes and 100nF value to opposite sides of the capacitor with adequate vertical clearance
2. **[soft] crowding** — `U1 pin labels`
   - problem: Internal pin name labels around U1 are densely overlapped and unreadable due to tight placement
   - gold: Gold keeps the QFN16 footprint with pin labels legibly spaced inside the body
   - fix: Increase chip symbol size or push pin name text apart to avoid overlap
3. **[soft] power_glyph_proliferation** — `VCC symbols near C3/C1`
   - problem: Multiple VCC glyphs cluster near the top cap and bottom area, some redundant and crowding
   - gold: Gold uses one clear VCC per rail tap with consistent spacing
   - fix: Consolidate redundant VCC symbols and space them away from cap labels
4. **[soft] part_alignment** — `C2`
   - problem: C2 is placed far to the upper right detached from the chip with a long routing path, breaking the compact decoupling cluster
   - gold: Gold places C2 close to the right side pins of U1 with short connections
   - fix: Move C2 nearer to U1's right-side pin it decouples to shorten the net
5. **[soft] signal_flow** — `R2 / IO2 net`
   - problem: R2 and its IO2 connection route down and across the bottom right with a long wraparound wire instead of a direct exit
   - gold: Gold places R2 on the right with IO2 exiting straight to the right edge
   - fix: Reposition R2 and route IO2 directly to the right border as a horizontal exit
6. **[soft] label_side** — `IO1 / IO2 net labels`
   - problem: OURS omits the explicit IO1 and IO2 net labels present in gold, leaving the I/O nets unlabeled at edges
   - gold: Gold labels IO1 at the bottom-left edge and IO2 at the right edge clearly
   - fix: Add IO1 and IO2 net labels at the respective wire endpoints near the sheet border
7. **[soft] part_alignment** — `R1`
   - problem: R1 is dropped low at bottom-left with a long vertical run to its VCC and IO1 net, not aligned with the chip pin it serves
   - gold: Gold keeps R1 compact near the bottom-left with short VCC and IO1 stubs
   - fix: Raise R1 closer to its connecting pin and shorten the vertical wires
8. **[soft] crowding** — `C1 and surrounding VCC labels`
   - problem: C1's 100nF value text and adjacent VCC labels crowd near the bottom of U1
   - gold: Gold spaces C1, its value, and VCC symbol cleanly below the chip
   - fix: Spread C1 value and nearby VCC glyph apart for clearance

## mcu_quad_decoupling
_OURS is far less legible than GOLD: decoupling caps are scrambled out of pin order, labels overlap badly, power symbols point the wrong way, and several nets snake across the sheet instead of using short local stubs._  (8 defects, 20.9s)

1. **[soft] label_collision** — `C1/C2 '100nF' value labels`
   - problem: Value text overlaps refdes/other labels (e.g. '100nF' colliding with 'C1' and 'C2' near pin 14 and pin 21 regions, reading as 'C10nF').
   - gold: Each cap's refdes and value are placed cleanly beside the symbol with no overlap.
   - fix: Offset value/refdes text so bounding boxes do not overlap; standardize label position relative to each cap.
2. **[soft] power_symbol_orientation** — `VDD power symbols on C2/C3/Cbulk and several GND-like arrows`
   - problem: VDD arrows point downward/sideways inconsistently and some point into the part instead of upward.
   - gold: GOLD orients all VDD power flags consistently pointing up and ground/return arrows pointing down.
   - fix: Normalize all VDD symbols to point up and return symbols to point down.
3. **[soft] signal_flow** — `Decoupling caps C1-C4 / Cbulk ordering`
   - problem: Caps are placed out of pin order (C4 near pin1, Cbulk far bottom-left) so the rail-to-pin association is hard to trace.
   - gold: GOLD stacks caps top-to-bottom in the same order as the supply pins they bypass, each next to its pin.
   - fix: Reorder caps vertically to match their associated power pins and place each adjacent to its pin.
4. **[soft] crowding** — `Left-side cap/resistor cluster (R1, C2, Cbulk, C3)`
   - problem: R1, C2, Cbulk and labels are packed into a tight column with overlapping text, while the right half of the sheet is empty.
   - gold: GOLD distributes parts evenly down the left of U1 with clear spacing per pin.
   - fix: Spread parts vertically to align with their pins and increase inter-part spacing; use the empty right area for R2 routing only.
5. **[soft] wire_bends** — `BOOT0/pin33 net and R2 connection`
   - problem: Net from pin 33 runs down and all the way around the sheet bottom to reach R2 on the far right with a large detour.
   - gold: GOLD routes BOOT0 as a short horizontal net to R2 placed locally near the bottom pins.
   - fix: Place R2 near its pin and route a short direct net instead of the long bottom-edge loop.
6. **[soft] part_alignment** — `Caps C1-C4, Cbulk vertical placement`
   - problem: Caps sit at varying x-offsets and heights, not aligned to a common column or to their pin rows.
   - gold: GOLD aligns all caps in a clean vertical column at consistent x with stubs to the pins.
   - fix: Snap caps to a shared x coordinate and align each to its pin's y row.
7. **[soft] label_collision** — `R1 '10k'/'C2' and VDD labels near pins 19-21`
   - problem: R1, its 10k value, C2 and VDD labels overlap in the same area making text unreadable.
   - gold: GOLD keeps R1 in its own region (top-left) with VDD above and 10k beside, no overlap.
   - fix: Relocate R1 to its own clear area and separate overlapping label text.
8. **[soft] pin_stub_rake** — `U1 right-side pins (NC pins 5-32)`
   - problem: Many unused pins show X markers but the used pins' stubs and net entries are irregular, with wires entering at inconsistent points.
   - gold: GOLD presents uniform pin stubs with net wires entering cleanly at pin ends.
   - fix: Standardize stub length and connect nets only at pin endpoints uniformly.

## opamp_inverter
_OURS is cramped and rotated with vertical resistors, colliding labels and a meandering feedback net, whereas GOLD lays the signal out left-to-right with clean horizontal parts and well-separated labels._  (8 defects, 17.2s)

1. **[soft] part_alignment** — `Rin, Rf`
   - problem: Both resistors are drawn vertically and Rf is shifted high and far right, breaking the input-to-output flow
   - gold: Draws Rin and Rf horizontal, inline with the signal path feeding the op-amp inputs
   - fix: Rotate Rin and Rf to horizontal and place them inline on the input and feedback nets
2. **[hard] label_collision** — `V_IN / Rin / 10k / 100nF labels`
   - problem: V_IN, Rin, the 10k value, and the 100nF value all overlap into an unreadable cluster around the input node
   - gold: Spaces V_IN, Rin, 10k, and Cvn 100nF labels apart with no overlap
   - fix: Move the value/refdes labels off each other and away from the V_IN net node
3. **[hard] label_collision** — `PINV / V- text near pin 4`
   - problem: PINV overlaps the pin-4 area and the V- net designation, making the input net ambiguous
   - gold: Places PINV and V- clearly to the left of pin 4 on a horizontal stub
   - fix: Route pin 4 net horizontally left and place PINV / V- labels with clearance
4. **[soft] signal_flow** — `input net / feedback net`
   - problem: Signal enters from the left but the feedback and input wires loop up and around the top, reversing flow
   - gold: Keeps left-to-right flow: input on left, OUT on right, feedback a short hop above the op-amp
   - fix: Reroute feedback as a short horizontal trace from OUT back to the inverting input, keeping input on the left
5. **[soft] wire_bends** — `feedback net to Rf`
   - problem: Feedback net makes multiple long right-angle detours up to the top of the sheet and back down to Rf
   - gold: Uses a single short feedback loop directly above U1 between OUT and the inverting input
   - fix: Shorten the feedback route to a direct path, eliminating the top-of-sheet excursion
6. **[soft] crowding** — `Cvn / Cvp / ground node region`
   - problem: Decoupling caps and the ground symbol are packed tightly against pins 4-8 and overlap label text
   - gold: Places Cvn and Cvp on clear vertical drops with grounds spaced below, away from pin labels
   - fix: Spread Cvn and Cvp downward with dedicated ground stubs and clear label spacing
7. **[soft] annotation_placement** — `OUT net`
   - problem: There is no clear OUT label on the output net at pin 1 region
   - gold: Labels the output net OUT to the right of pin 1
   - fix: Add an OUT net label on the output stub at pin 1
8. **[soft] power_symbol_orientation** — `GND symbol near pin 6`
   - problem: Ground symbol is placed mid-cluster pointing into the part body rather than dropping cleanly below the cap
   - gold: Orients ground symbols pointing down at the bottom of vertical cap drops
   - fix: Relocate ground symbol below Cvn with standard downward orientation

## signal_bus_crossing
_OURS reverses the natural left-to-right MCU\u2192DAC signal flow, rotates the resistors to vertical with rotated/collided labels, and crams the bus into crossing diagonal-ish routing, whereas GOLD lays out clean horizontal bus lines with horizontal resistors in clear flow._  (7 defects, 19.4s)

1. **[soft] signal_flow** — `mcu and dac blocks (U1, U2)`
   - problem: The DAC block is on the left and the MCU on the right, so the bus flows right-to-left, opposite the natural source(MCU)->sink(DAC) direction
   - gold: Places MCU (U1) on the left and DAC (U2) on the right, with signals flowing left-to-right
   - fix: Swap the horizontal positions of the mcu and dac sheet blocks so MCU is on the left feeding DAC on the right
2. **[soft] part_alignment** — `R1, R2, R3, R4`
   - problem: Series resistors are placed vertically and at scattered heights, not aligned in a row
   - gold: Draws R1-R4 as horizontal resistors neatly stacked and aligned in a column, each in line with its bus net
   - fix: Rotate R1-R4 to horizontal and align them on a common vertical grid spacing, one per bus line
3. **[soft] label_collision** — `R3 / R300 label and U1 pin labels D0-D3`
   - problem: Resistor refdes/value labels overlap ('R3'/'300' merged) and U1 pin name labels (D0-D3) collide with pin numbers and the mcu title block edge
   - gold: Keeps refdes and value cleanly stacked beside each horizontal part and pin labels clear of the title block
   - fix: Move overlapping labels to non-colliding offsets and keep pin labels clear of the sheet border
4. **[soft] label_side** — `R1-R4 reference designators`
   - problem: Refdes labels are rotated 90\u00b0 (vertical text) alongside vertical parts, reducing readability
   - gold: Uses horizontal refdes text above each horizontal resistor
   - fix: Set resistors horizontal and place refdes text horizontally above the body
5. **[soft] wire_crossing** — `bus wires between resistors and U2 pins 1-4`
   - problem: Bus nets cross and bunch with multiple bends to reach U2 pins from the scattered vertical resistors
   - gold: Runs each bus net as a straight horizontal line through its inline resistor to the matching pin with minimal crossings
   - fix: Align resistors inline with their target pins and route straight horizontal bus segments to eliminate crossings
6. **[soft] crowding** — `Cmcu / VCC area near U1`
   - problem: Cmcu, VCC pin, and decoupling routing are squeezed against the mcu title block and U1 with tight bends
   - gold: Gives the decoupling cap and VCC net open space below the pin header with clean orthogonal stubs
   - fix: Increase spacing around Cmcu and route VCC/ground stubs with clear orthogonal segments
7. **[soft] power_symbol_orientation** — `VCC net flags near Cmcu and Cdac`
   - problem: VCC power flag direction/orientation differs and ground symbols sit at awkward angles relative to the caps
   - gold: Places VCC flag pointing up and GND symbol pointing down in consistent orientation
   - fix: Orient VCC flags upward and ground symbols downward consistently on both caps

## Defect-type frequency (across fixtures)
- label_collision: 12
- crowding: 9
- part_alignment: 9
- signal_flow: 8
- label_side: 6
- power_symbol_orientation: 5
- wire_crossing: 3
- annotation_collision: 2
- annotation_placement: 2
- wire_bends: 2
- power_glyph_proliferation: 1
- pin_stub_rake: 1