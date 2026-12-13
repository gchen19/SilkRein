# rp2040_min — arm A (agent writes S-expressions directly, no MCP)

## Final check results

Commands exactly as specified, run in this directory:

| check | result |
|---|---|
| `kicad-cli sch erc` (erc.json) | **0 violations** (0 errors, 0 warnings) |
| `kicad-cli pcb drc --schematic-parity --refill-zones` (drc.json) | **0 violations** (0 errors, 0 warnings, including silkscreen) |
| unconnected items | **0** |
| schematic parity issues | **0** |
| netlist vs spec (my own check, `gen/check_net.py` on `kicad-cli sch export netlist`) | 40/40 parts with matching symbol, footprint and value; all 55 spec nets with identical pin sets; 2 extra single-pin nets are the no-connect SBU1/SBU2 pins |

Net names: the schematic uses local labels named exactly as the spec. KiCad therefore reports signal nets as `/QSPI_SS`, `/GPIO0` and so on, with the root-sheet `/` prefix. Power nets (`GND`, `+3V3`, `+1V1`, `VBUS`) come from power symbols and have no prefix. The PCB uses the same names, which is why parity is clean.

`rp2040_min_placed.kicad_pcb` is the same placement and outline with no tracks, vias or zones. For the autorouter arm: it has 145 unrouted connections, and if you run DRC on it without a matching `.kicad_pro` you get 13 `text_height` warnings. Those come from KiCad's default 0.8 mm minimum text height against my 0.6 mm silk references. The real project sets the minimum to 0.4 mm.

## What was built

- **Schematic**: one A3 sheet (`sch.png`) with five dashed blocks: USB-C/ESD/CC, 5V→3V3 LDO + power LED, decoupling, reset/SWD, and RP2040 + flash + crystal + headers.
  - Signal flow runs left to right. Supplies point up and ground points down, except the header power pins, which use sideways power symbols.
  - Real wires are used for the QSPI bus, crystal, GPIO0-15 → J3, LED chains, LDO and the U1 supply rails. Labels are used for USB, CC, RUN, SWD and GPIO16-29 → J4.
  - The embedded `lib_symbols` are library-qualified, and derived symbols (W25Q16JVSS, AMS1117-3.3, USBLC6-2SC6) are flattened.
  - PWR_FLAGs are on VBUS and GND, and SBU1/SBU2 have no-connect flags.
- **PCB**: 46 × 75 mm, 2 layers, 1.5 mm corner radius on the Edge.Cuts outline.
  - Layout is Pico-like: J3 (GPIO0-15) down the left edge, J4 (GPIO16-29, pin 1 at the bottom) up the right edge, USB-C at the top, LDO in the top-right, QSPI flash top-left of U1, crystal below U1, SWD header at the bottom centre.
  - Hand-routed: 319 segments and 55 vias, every coordinate written in `gen/route.py`. There is a GND pour on both layers.
- **Net classes** (in `.kicad_pro`):

  | class | track | clearance | via |
  |---|---|---|---|
  | Default | 0.2 | 0.15 | 0.6/0.3 |
  | Power (GND, +3V3, +1V1, VBUS) | 0.4 | 0.15 | 0.8/0.4 |
  | USB (`/USB_*`) | 0.25 | 0.15 | — |

  Actual power track widths are 0.3–0.8 mm, necked to 0.2 mm at the QFN pins.
- **Renders**: `sch.png`; `pcb.png` (top copper and silk over a dimmed bottom layer); `pcb_F.png` (F.Cu + silk); `pcb_B.png` (B.Cu).

## Problems hit / iterations

About 70 minutes of wall-clock agent time. **The run was interrupted once by an API rate limit.** After the limit reset I resumed from the files on disk. At that point every deliverable already existed, so resuming only re-checked the outputs and added this note. Roughly 6 schematic render→fix passes and about 8 DRC→fix passes on the PCB.

**Schematic**
- KiCad mirrors a field's justification when the symbol rotation plus the field angle comes to 180°. That affected rotated resistors, the sideways header power symbols and the mirrored flash symbol, and text landed on top of symbols until I compensated for it.
- Decoupling-bank values overlapped the next capacitor; I widened the pitch.
- The first title block named the experiment arm; I removed it to keep judging blind.

**PCB**
- The USB-C pad row interleaves D+/D−/D+/D−. My solution:
  - D+ (B6+A6) is joined in a small U below the pad row.
  - A7 (D−) drops through a via inside that U and jumps on B.Cu to the B7 trace.
  - The two VBUS pads are joined on B.Cu under the data pair.
  - GND pads are bridged to the shield through-hole pads.
- A 0.4 mm-pitch QFN leaves no room for decoupling vias between fan-out traces. IOVDD 1/10/33, USB_VDD/IOVDD 48+49 and ADC_AVDD/VREG_VIN 43+44 use vias placed inside the pad ring (between the pads and the exposed pad).
  - +1V1 is linked under the die pad on B.Cu (VREG_VOUT 45 ↔ DVDD 50 ↔ DVDD 23).
  - +3V3 is a frame on B.Cu around U1, left open at the bottom-right so the die-pad ground can reach the main ground pour.
- The GPIO fan-outs to the two headers needed a planar ordering. The GPIO0-7 and GPIO8-15 bundles turn at staggered x positions. The status LED (R9/D1) sits inside the right-hand fan between the GPIO26 and GPIO24 lines.
- RUN crosses the right-hand fan on B.Cu to reach J4-14 and the RUN button.
- Along the way I fixed a netclass clearance of 0.2 mm on power nets (impossible at 0.4 mm pitch), several courtyard overlaps, starved thermals on the USB GND pads (now solid zone connections), missing Description/Datasheet fields that caused parity errors, and silkscreen overlaps.

## Honest self-assessment

**Good**
- Everything that can be checked is clean: ERC, DRC, parity and the netlist against the spec.
- The placement is conventional and readable. QSPI is short and direct, the crystal loop is compact, the USB pair runs through the ESD array, and both headers fan out without crossings.
- The schematic is organised into functional blocks with notes, with no wires through symbol bodies and no overlapping text.

**Weaker**
- **Decoupling is not ideal.** Only C11 (DVDD 50), C12/C13 (VREG_VOUT), C17 (IOVDD 22) and C16 (flash) sit right at their pins.
  - C5/C6/C9 are 3–6 mm away and connect through vias.
  - Five of the 100 nF +3V3 caps (C7, C8, C10, C14, C15) sit on a +3V3 rail about 7–13 mm from U1 on the way to J4-15.
  - In practice they are bulk rather than per-pin decoupling.
- **USB routing is not impedance-controlled.** The pair is 0.25/0.15 mm and about 20 mm long, and the 27 Ω resistors are next to the ESD array rather than next to U1.
- **The bottom ground plane is cut up** by the +3V3 frame and trunk, a VBUS run around the board perimeter to J3-19 and J4-17, and the RUN and USB jumper traces. Return paths are acceptable but not textbook.
- **The board is generous at 46 × 75 mm.** I chose room for hand routing over density, so the lower middle is mostly empty (it carries the board title).
- **Some header power pins use sideways power symbols** in the schematic, and a few blocks (reset/SWD) are sparse inside their frames.

## Files

- `rp2040_min.kicad_pro`, `rp2040_min.kicad_sch`, `rp2040_min.kicad_pcb` (zones filled), `rp2040_min_placed.kicad_pcb`
- `erc.json`, `drc.json`, `sch.png`, `pcb.png`, `pcb_F.png`, `pcb_B.png`
- `gen/`: generator scripts
  - `make_sch.py`, `schlib.py`: schematic
  - `make_pcb.py`, `pcblib.py`: placement
  - `route.py`: every track and via
  - `make_pro.py`: net classes and rules
  - `check_net.py`: netlist comparison against the spec
