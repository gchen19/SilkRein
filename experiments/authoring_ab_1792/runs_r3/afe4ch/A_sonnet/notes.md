# afe4ch - arm A (agent, no MCP), model claude-sonnet-5-5

Time: about 30 min wall (09:07-09:36), far less than the 2-3 h budget; I stopped because ERC/DRC/parity are clean, not because the layout is polished.

## Final numbers
- ERC: 0 errors, 0 warnings (erc.json).
- DRC (--schematic-parity --refill-zones): 0 errors, 0 unconnected, 0 parity issues.
  19 warnings remain: 13 silk_overlap and 6 silk_over_copper. All are reference-designator text touching 0603 silk or pads.
- afe4ch_placed.kicad_pcb (unrouted, no zones): loads, 89 unconnected as expected.

## What was built (Python generators: gen_sch.py, gen_pcb.py, gen_pro.py)
- Schematic: one A3 sheet. J1 fans out to 4 rows, each row = R1 -> node (C1, BAT54S clamp) -> MCP6004 unit (gain-of-2 feedback R2/R3) -> R4/C2 -> fan-in to ADS1115. U1E power unit, decoupling and the 3V3 LDO block sit on top; I2C pull-ups and J2 on the right.
  Net names are GLOBAL labels so they match the spec names exactly. Local labels become "/NAME" and fail parity.
  PWR_FLAGs on +5V and GND are needed for ERC and are not PCB parts.
- PCB: 82 x 58 mm, 2 layers. Four channel clusters around a horizontal U1, one per quadrant. U2 to the right, J2 further right, U3/LED at the bottom right.
  Hand-specified routes (waypoint lists, no search): top-layer signals, +3V3 as bottom-layer spines/trunk, GND pours on both layers stitched with about 30 vias.
  The AIN2/AIN3 amplifier outputs (ADC2/ADC3) run the long way around on B.Cu.
  Net classes in .kicad_pro: Default 0.25/0.2, Power 0.5.

## Problems hit
- kicad-cli segfaults on --schematic-parity without a .kicad_pro.
- Pad angle in .kicad_pcb must include the footprint rotation, otherwise rotated pads render unrotated and short. This gave 148 DRC errors that dropped to 52 after the fix.
- Rotated symbol properties need their own angle (90 for a 90/270 symbol) or the text draws vertical.
- BAT54S COM pin side: KiCad applies mirror after rotation, so the placement needed rot=90 with mirror y.
- Schematic R2 had pins 1/2 swapped versus the spec; parity caught it and it is fixed.
- Adjacent 0.5 mm-pitch TSSOP pads leave no room for a via between neighbouring tracks, so U2's VDD/GND vias sit inside the package strip.

## Honest assessment
Electrically correct as far as ERC/DRC/parity can tell, and legible. It is not pretty.
- Schematic: 34 global-label flags clutter it, the U1E power unit floats alone, and the BAT54S COM pin text sits close to C1.
- PCB: board is bigger than needed. Two of the channels have long lanes. Reference text overlaps the silk of neighbouring parts. The +3V3 net on the bottom layer cuts the bottom GND pour into peninsulas.
- No length or impedance considerations, no thermal design for the LDO beyond the tab via, no mounting holes.
- I did not open any GUI, so zone fill correctness relies on kicad-cli refill only. The saved fills are in the .kicad_pcb.
