# rp2040_min — arm A (agent, no MCP) — claude-opus-5-5

## Final check results
| check | command | result |
|---|---|---|
| ERC | `kicad-cli sch erc --format json -o erc.json rp2040_min.kicad_sch` | **0 errors, 0 warnings** |
| DRC | `kicad-cli pcb drc --format json --schematic-parity --refill-zones -o drc.json rp2040_min.kicad_pcb` | **0 violations of any severity** (no errors, no warnings) |
| Unconnected | same | **0** |
| Schematic parity | same | **0** |
| Netlist vs spec | `gen/check_net.py` (exports the schematic netlist and diffs it against the spec) | 55/55 nets identical: same refs, pins, values, footprints. The only extra nets are the two no-connect SBU pins. |

## What was built
- **Schematic** (`rp2040_min.kicad_sch`, one A3 sheet, `lib_symbols` embedded with library-qualified names, `extends` resolved). It has these titled blocks: USB-C + ESD, 5V->3.3V LDO (with power LED), decoupling bank, RP2040, QSPI flash, BOOTSEL, RUN, 12 MHz crystal, SWD, GPIO headers and status LED.
  - Supplies go up and ground goes down.
  - Real wires are used inside blocks. Global labels connect blocks and the MCU pins. They are global because local labels on the root sheet get a `/` prefix, and then the net names would not match the spec (that gave 116 parity mismatches in an early pass).
  - PWR_FLAG is on VBUS and GND. SBU1/SBU2 have no-connect flags.
- **PCB** (`rp2040_min.kicad_pcb`): 2 layers, 69.2 x 34 mm rectangular outline.
  - Headers run along the long edges, like a Pico: J3 on top carries GPIO0-15, J4 on the bottom carries GPIO16-29.
  - The USB-C connector is on the right edge, lined up with the footprint's PCB-edge mark. ESD, 27 R series resistors, flash, LDO and BOOTSEL are on the right. Crystal, SWD, RUN and the power LED are on the left.
- **Routing, done by hand** (354 segments, 49 vias, GND pours on both layers).
  - The QFN is rotated 270 deg so the pin order runs monotonically into both headers. That lets all 30 GPIOs fan out on F.Cu with no crossings. Each fan is a nested 45 deg staircase (0.2 mm tracks at 0.4 mm pitch), and every staircase coordinate was worked out by hand.
  - The ESD part is flow-through. DP is joined in front of the connector pads and DM behind them, so the pair needs no via.
  - B.Cu is mostly a GND plane. It also carries short 3V3 / 1V1 links, RUN to J4-14, GPIO25 to the status LED, and VBUS to J3-19.
  - Net classes are in `.kicad_pro`:
    - Default: 0.2 mm / 0.15 mm.
    - Power (VBUS, GND, +3V3, +1V1): 0.5 mm, clearance 0.15.
    - USB: 0.3 mm.
    - Minimum via is 0.45/0.2; most vias are 0.6/0.3.
- `rp2040_min_placed.kicad_pcb`: the same placement and outline with no tracks, vias or zones (145 unconnected, 0 DRC errors). A copy of the `.kicad_pro` sits next to it so the same rules apply.
- Renders:
  - `sch.png`
  - `pcb.png` (F.Cu + silk, zones filled); `pcb_top.png` is identical
  - `pcb_F_Cu.png`, `pcb_B_Cu.png`, `pcb_F_Silk_Fab.png`
  - `pcb_both_layers.png` (both copper layers overlaid; harder to read)
- Generators are in `gen/` (Python stdlib only):
  - `sx.py` (S-expression parser)
  - `symlib.py`, `schlib.py`, `gen_sch.py`
  - `pcblib.py`, `gen_pcb.py`, `routes.py` (the hand-routing data)
  - `silk.py` (reference-designator placement)
  - `check_net.py`, `drc.sh`, `render_pcb.sh`

## Iterations / problems hit
1. **Schematic.** About 8 render -> fix passes.
   - Field rotation on rotated symbols works differently in KiCad than I expected: power-symbol text came out vertical or on top of the symbol, and justification is mirrored at 90/270 deg.
   - Labels overlapped wires; I moved them onto stubs.
   - The flash was first wired directly to the MCU. The labels sat on top of the wires, so I split it into a labelled block.
   - Local labels produced `/NET` names and **116 parity mismatches**. I switched to global labels.
   - Missing footprint Description/Datasheet fields caused 40 more parity items. I now copy them from the schematic.
2. **PCB.**
   - The first routed pass had 9 clearance errors: 0.3 mm USB tracks at 0.4 mm pitch, and the 0.2 Power-class clearance on GND pads under the crystal.
   - It also had 7 courtyard overlaps: the SOT-223 against the USB-C and J4, and the crystal caps.
   - It had 1 real unconnected VBUS island (a missing via bridge).
   - It had starved thermals on the USB GND pads; these went away when I switched the pour to solid pad connections.
   - It took 4 more DRC passes to reach 0/0/0. A last pass fixed silkscreen: an automatic reference placer that avoids pads, vias, other silk and the board edge took the warnings from 31 to 0.

## Honest self-assessment
- **Strong:** all four signals are fully clean (ERC 0, DRC 0 including warnings, 0 unconnected, 0 parity), and the netlist matches the spec exactly. The GPIO fan-out is tidy and has no crossings. The USB pair is short and needs no via. The flash, crystal and ESD are placed sensibly.
- **Weaker:**
  - Decoupling is not ideal. Only pins 1, 10 and 33 have a cap within about 3 mm. The right-side 3V3/1V1 pins share a row of caps about 4-10 mm away. The 1V1 DVDD pin 23 cap (C11) is about 7 mm away through a via. C7 and C17 are bulk caps far from U1.
  - B.Cu carries several long power/control tracks (VBUS about 55 mm, RUN about 42 mm, 3V3 links). That cuts the ground plane into strips, although the top GND pour and stitching vias tie it back together.
  - The USB pair is not length-matched or impedance-controlled. That is acceptable for full-speed USB.
  - The schematic uses global labels heavily; that was forced by the spec's unprefixed net names. The lower part of the A3 sheet is sparse.
  - There is no 3D render, because the saved file keeps zones unfilled (DRC and the 2D renders refill them).
- **Time:** about 50 minutes of wall time (09:07-09:57), far under the 2-3 h budget. I stopped early because every check was already clean.
