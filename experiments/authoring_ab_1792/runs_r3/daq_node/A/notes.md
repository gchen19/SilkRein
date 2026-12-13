# daq_node — arm A (agent, no MCP), notes

## Final check results

Commands exactly as specified:
`kicad-cli sch erc --format json -o erc.json daq_node.kicad_sch`
`kicad-cli pcb drc --format json --schematic-parity --refill-zones -o drc.json daq_node.kicad_pcb`

| check | count |
|---|---|
| ERC errors | **0** |
| ERC warnings | **0** (every PWR_FLAG, NC flag and label resolves) |
| DRC errors | **0** |
| DRC warnings | **1**: `footprint_type_mismatch` on U5. The stock `Texas_HSOP-8-1EP_..._ThermalVias` footprint is attributed SMD but has THT thermal-via pads. That's a library quirk, and I left the stock footprint as it is. |
| DRC unconnected items | **0** |
| Schematic parity issues | **0** |

The DRC severities I set in `daq_node.kicad_pro` are stricter than the stock template I started from. `courtyards_overlap` is an error, and `silk_overlap` and `silk_over_copper` are warnings; the template ignored all three. Before the final silkscreen cleanup there were 3 courtyard overlaps and about 40 silkscreen warnings. All of them are fixed now.

I also checked the netlist separately (`gen/verify_sch.py`): I exported the netlist with `kicad-cli sch export netlist` and diffed it against the spec. All 81 spec nets match exactly, with the same refs, pins, values and footprints. The only extra nets are the 6 `unconnected-(…)` nets for the pins the spec leaves unconnected (J1 SBU1/SBU2, J3.5/6, J4.7/8), and each of those pins has a no-connect flag.

**Net naming:** signal nets use local labels on a single root sheet, so KiCad names them `/XIN`, `/SDA` and so on. The label text is exactly the spec name, and the PCB uses the same `/`-prefixed names, so parity is 0. Power nets have no prefix: `GND`, `+3V3`, `+5V`, `+1V1` and `VBUS` come from power symbols, and `VIN_12V` comes from a `power:+12V` symbol with its value set to `VIN_12V`.

## What was built

* **Schematic:** one A2 sheet with dashed functional frames:
  * top row, left to right: 12V→5V buck, USB-C input + ESD, 3.3V LDO with power LED
  * bottom row, left to right:
    * 4-channel analog front end: RC filter, BAT54S clamp to the rails, x2 non-inverting MCP6004 stage, RC into the ADS1115
    * RP2040 with QSPI flash, 12 MHz crystal and a decoupling bank
    * GPIO headers
    * debug / buttons / status LED

  Each AFE channel is drawn with real wires, left to right. The four ADC outputs fan into U7 with real wires, and the QSPI bus runs as six straight wires from flash to MCU. Supplies point up and grounds point down. Labels are used for cross-block nets such as the GPIO breakout, I2C and USB. `lib_symbols` are embedded with library-qualified names, and the MCP6004 is placed as five units.
* **PCB:** 80 x 95 mm, 4 layers: F.Cu signals + GND pour, In1 solid GND plane, In2 solid +3V3 plane, B.Cu signals + GND pour.
  * J3 and J4 are on the left and right edges, with USB-C, 12 V input and power at the top and the AFE plus analog input connector at the bottom.
  * Routed entirely by hand: every segment and via is an explicit coordinate list in `gen/route.py`. No autorouter was used.
  * The GPIO breakout is two F.Cu fans from the QFN to the headers, using nested Manhattan lanes.
  * RP2040 supply pins, RUN, PWR_GOOD and GPIO25 drop through 0.45/0.2 mm vias in the ring between the pad row and the exposed pad.
  * A +1V1 island on B.Cu ties VREG_VOUT, both DVDD pins and C11–C13 together.
  * +5V runs as 0.6 mm B.Cu trunks to the LDO, J3.19 and J4.17, plus an F.Cu +5V pour at the buck output.
  * USB D−, CC1 and the second VBUS pair cross on B.Cu.
  * Net classes in `.kicad_pro`: Default 0.2/0.15, Power 0.5/0.15 (GND, +5V, +3V3, +1V1, VBUS, VIN_12V, /SW).
* `daq_node_placed.kicad_pcb` (+ `.kicad_pro` copy) has the same placement and outline with no copper, for the autorouting arm.

## Files

* `daq_node.kicad_pro`, `daq_node.kicad_sch`, `daq_node.kicad_pcb`, `daq_node_placed.kicad_pcb`, `erc.json`, `drc.json`
* `sch.png`: the full schematic at 7000 px
* `pcb.png`: 3D top render
* `pcb_bottom_3d.png`
* `pcb_2d_composite.png`
* `pcb_F.Cu.png`, `pcb_In1.Cu.png`, `pcb_In2.Cu.png`, `pcb_B.Cu.png`
* `pcb_placed.png`
* Generators in `gen/`:
  * `gen_sch.py` + `schlib.py`: schematic
  * `place.py` + `pcblib.py`: placement
  * `route.py`: hand routes
  * `verify_sch.py`, `drc.py`: checks
  * `gen_pro.py`: project

## Iterations / problems hit (roughly 2.5 h)

* **Schematic (about 8 generate→ERC→render loops):**
  * The +5V rail wire ran through D3 and merged VBUS into +5V. The netlist diff caught it.
  * Two labels sat off their wires.
  * Wire stubs dangled past labels.
  * GND was missing a PWR_FLAG.
  * Symbol field text on rotated or mirrored symbols came out rotated, and justification flipped on mirrored parts. I learned that field angles are stored relative to the symbol.
  * Stacked hidden pins (RP2040 IOVDD/DVDD) were counted as junctions.
  * Overlapping PWR_FLAG / power-symbol text, cramped crystal and flash reference text, and a RUN group spilling outside its frame were all fixed from the renders.
* **PCB (about 10 DRC loops):**
  * The first layout had no room for supply vias around the 0.4 mm-pitch QFN. I solved that with in-ring vias under the package.
  * The J1 USB-C pad order (D+/D− interleaved, CC1 between D− and VBUS) forced B.Cu hops for D−, CC1 and the VBUS pair.
  * Several B.Cu corridor conflicts had to be resolved topologically: RUN vs PWR_GOOD vs GPIO25, SDA/SCL vs ALERT, +5V vs PWR_GOOD.
  * Other fixes:
    * power-class clearance made in-ring vias too close, so I lowered it to 0.15 mm
    * two passives were rotated the wrong way (C2 pad order)
    * starved thermals on GND pours; switched the pours to solid connection
    * three courtyard overlaps
    * silkscreen reference collisions: references are now upright at 0.7 mm, with hand offsets in dense clusters

## Honest self-assessment

* **Strong:** it's electrically complete and checks clean: 0 ERC, 0 DRC errors, 0 unconnected, 0 parity, and an exact netlist match with the spec. It has real planes and pours. The schematic is organized by function, and the AFE and QSPI read naturally.
* **Weaker:**
  * Decoupling placement is poor. With the dense fans around the QFN, only C16/C17 (at the flash) and the planes are near U1. Eight of the +3V3 100 nF caps sit in a grid about 20 mm away, and the +1V1 caps are about 10 mm away over a B.Cu island. A real RP2040 design would put 100 nF at each IOVDD pin, probably on the back side.
  * The buck layout is compact but not optimised: the input-cap / switch-node loop is reasonable, but FB routes near the switch node, and there is no dedicated GND copper under L1 apart from the pours.
  * The GPIO fans on F.Cu use a lot of board area, which makes the board larger (80 x 95 mm) than it needs to be.
  * USB D+/D− are not length- or impedance-controlled; they are short 0.2 mm tracks.
  * In the schematic, the GPIO header block is label-to-label only. The page is large (A2) with some empty space. Many small symbols render small at full-page zoom.
