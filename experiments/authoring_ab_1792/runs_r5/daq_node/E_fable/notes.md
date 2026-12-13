# daq_node — arm E (agent layout, MCP mechanics) — claude-fable-5-1

(Final numbers, deviations and the honest assessment are at the end; filled in as the run closes.)

## How the layout was expressed

### Schematic — one flat sheet (A2), 81 `draw` entries, every one `override: true`
`build_project` refuses multi-unit parts (U6 = MCP6004, 5 units) on a hierarchical design
(`NotImplementedError ... SR-229 v1`), so the 89 parts live on one sheet. U1 (RP2040) is the
root; every other part is positioned relative to it through `place` (34 entries) or hangs off a
pin through a chain (47 entries). Nothing is left to the automatic placer except the absolute
position of U1 itself (irrelevant — all else is relative).

* MCU block: J3 right of U1 with `align pin:U1.2=J3.1` (GPIO0..15 land on the same rows as the
  header pins), J4 right of J3 aligned on J3.20; U2 (flash) mirrored left of U1 with
  `align pin:U1.56=U2.1` — the KiCad symbol pin order makes all six QSPI lines straight, so each
  is drawn with a one-step `{"to": ...}` chain; QSPI_SS chain carries R6 (BOOTSEL) and R7 (pull-up)
  as `shunt_up`s with SW1 placed above R6; RUN chain = R8 + SW2 `shunt_up` + `label`;
  crystal Y1 vertical (rotation 270) left of U1 aligned on XIN, C1 beside it, XOUT chain =
  R1 series + C2 shunt + `to Y1.3`; SWD and USB_DM/DP as short-stub `label` chains; 13 decaps as a
  `place` row above U1; LEDs under J4 with series chains ending in `label` / +3V3.
* USB/power block left of U2: J1, U4 rotated 180 so D+/D- pass through without crossing,
  CC pull-downs as series chains, D3 as `shunt_up` off VBUS, R4/R5 series + `label`;
  buck U5 above J1 with a `branch` chain (input caps + `to J5.1`, and `to U5.3` for EN),
  SW chain = C22 `shunt_up` + L1 series + C24/C25 shunts, FB chain = R21 shunt + R20 series,
  PG = R22 shunt + `label`; U3 LDO below U4 with C3/C4 shunt chains.
* AFE right of J3: four op-amp units stacked (`place ... below`, gap 30.48), each channel =
  3 chains (input: `branch` with C_in shunt + R_in series + `label`, plus `to D.3` for the
  clamp diode placed above the + pin with `align`; output: `branch` with R_out + C_out +
  `to U7.AINk`, plus R_fb shunt; inverting input: R_gnd shunt + `to R_fb.2` with
  `corner hv, jog 15.24`), C_out gaps staggered 2.54/7.62/12.7/17.78 so the four `to U7` legs
  never share a column; U7 aligned on unit 1's output row; J6 mirrored far left; U6 unit 5,
  C40/C41, R50-R52 placed.

### Board — `daq_node.constraints.json`, 89 `fixed` entries, all `lock: true`, 80 x 55 mm, 4 layers
Hand floorplan: USB-C on the left edge at its footprint's "PCB Edge" line, 12 V input below it;
GPIO_B header along the top edge (rotation 270 so its pin order matches U1's top-side pins),
GPIO_A along the bottom (rotation 90), SWD top-right, ANALOG_IN on the right edge.
U1 rotated 90 so GPIO0-11 face the bottom header, GPIO16-29 face the top header, USB/QSPI face
the USB-C / flash on the left and the crystal/SWD/RUN face right. Decaps hug the QFN corners
leaving the pin fan-outs free; buck converter (J5, C20/C21, U5, C22, L1, C24/C25, FB divider)
in the bottom-left corner away from the analog side; AFE on the right: four RC/diode/feedback
columns flanking U6 (channels 1-2 left, 3-4 right), ADC input caps next to U7's input pins,
I2C pull-ups beside U7.
Built with `place_board=True, generate_pours=True, pour_thermal=False, pour_power_planes=True`.

## Iteration log (schematic)
* iter1 (72 entries): refused — `strict_wire_on_pin`: the router drew SWCLK/SWDIO as wires hugging
  U1's pin-stub band down to J2. Also: QSPI data lines rendered as labels despite the row alignment,
  USB_DM/DP labels rotated and overlapping, crystal pin 1 at the bottom (rotation 90 ≠ what I
  assumed), J4 pins 1-4 colliding with J3's power glyphs, R20's +5V glyph on top of C24.
* iter2 (81 entries, all posed): fixes via explicit stub+`label` chains (SWD, USB_DM/DP),
  one-step `{"to"}` chains for the five QSPI lines, Y1 rotation 270, J4 aligned on J3.20.
  New defects: 2 inter-net crossings (two `to U7` legs chose different corners), FB1 wire
  through U6A's body + "R31 drift 315 mm" (ch1's output chain was ORDER-BOUND — C31 landed on
  the placer's provisional spot for R37 — so it re-ran AFTER the inverting-input chain that had
  already wired `to R31.2`), 2 `power_glyph_on_body` (U1's top-pin +3V3 glyphs reached the
  decap row 10 mm above).
* iter3: `corner: "vh"` + wider stagger on the ADC legs (crossings gone), decap row at 20.32
  (glyphs gone), output chains reordered — which only moved the ORDER-BOUND collision to ch2
  (R35 drift, FB2 through U6B). Plus a router-drawn collinear overlap on GPIO26/28 to J4.
* iter4 (89 entries): the feedback resistors are `place`d (place resolves before any chain) and
  both chains `to` them; GPIO26-29 made explicit stub+label chains.
* iter5: GPIO20/21 doglegs to J4 had become one collinear overlap — label chains for GPIO20/21/24 too.
  Then J3/J4 rail-pin glyphs (+3V3/+5V/GND on pins 17-20 / 15-18) were flagged overlapping each other,
  and the ch1 AIN1_RAW label landed on J6's pins.
* iter6 (96 entries, 96 posed, 0 declined, 0 drift): staggered stub chains on J3.17/19 and J4.15/17,
  J6 gap 60.96. Result: `lethal_wire_on_pin` 0, `lethal_visual_short` 0, `lethal_wire_on_body` 0,
  netlist partition exact (81 nets, 330 pins), ERC 0/0. This is the shipped schematic. One A2 sheet.
  Schematic build 256 s (2 pipeline runs — the ORDER-BOUND retries of U1.47 and J3.19).

## Board / routing log
* `board1`: constraints with 89 locks; first pass had 1 real courtyard overlap (J3/R20 — the THT
  header's placer envelope includes silk + reference text, taller than the pad bbox I had budgeted) and
  a J1/R2 overlap (the USB-C envelope reaches x = 9.8 mm); fixed by hand, `placement.legal: true`,
  32 "spacing-only" 0.25 mm-margin touches left (the placer's own classification, DRC-silent).
  J1 is kept at its footprint's "PCB Edge" marker (1.35 mm courtyard overhang — correct mechanically,
  reported as a keepout/outline warning).
* Routed with `autoroute(engine="best")` via `route_serial.py` (lock wait ~21 min behind other arms,
  then KRT 1086 s + Freerouting 1004 s; chosen: Freerouting): **2 unconnected** (GPIO7 → U1.9,
  PWR_GOOD → U1.35, both QFN pin escapes), 0 DRC errors, 150 vias, 2000 mm track.
  `kicad-cli pcb drc --schematic-parity --refill-zones`: 0 errors, 2 unconnected, 0 parity items,
  51 warnings (50 `silk_overlap` reference-text clashes from the emitter's default silk placement,
  1 `track_dangling`). Saved as `drc_board1_rules0.15.json` / `route_result_board1_rules0.15.json`.
* `board2`: same placement, `board.design_rules` set to 0.15 mm track / 0.127 mm clearance (the
  Default class was 0.20/0.15, i.e. 0.35 mm per escape on a 0.40 mm-pitch QFN — tight for 14 pins a
  side), re-routed the same way.
  Result (14:25, after a ~70 min lock wait): Freerouting chosen, **0 unconnected, 0 DRC errors,
  132 vias, 2000 mm track, 123 s route time** (KRT: 4 unconnected). This is the shipped board.

## FINAL NUMBERS (shipped files: daq_node.kicad_pro / .kicad_sch / .kicad_pcb in this directory)
| check | result |
|---|---|
| `kicad-cli sch erc --severity-all` (`erc.json`) | **0 errors, 0 warnings** |
| `kicad-cli pcb drc --schematic-parity --refill-zones --severity-all` (`drc.json`) | **0 errors; 0 unconnected; 0 parity items; 50 warnings, all `silk_overlap`** |
| route (`route_result.json`) | Freerouting via `engine="best"`, 0 unconnected, 132 vias, 1999.9 mm track |
| schematic emit scans | wire-on-pin 0, visual-short 0, wire-on-body 0; netlist partition exact (81 nets / 330 pins) |
| draw entries | 96 / 96 posed, 0 declined, 0 drift (2 ORDER-BOUND retries) |
| board placement | 89 / 89 locked at my coordinates, `placement.legal: true` |

Supporting files: `daq_node.spec.json` (spec + `draw` + `board`), `daq_node.constraints.json`,
`daq_node_unrouted.kicad_pcb`, `build_result_final_sch.json`, `drc_board1_rules0.15.json` +
`route_result_board1_rules0.15.json` (first route, 2 unconnected), `renders/` (what I looked at
for the shipped files), `iter1..iter5/` (earlier schematic builds + the crops I inspected),
`board1/`, `board2/` (board-only builds + routes).

## Where the tools did NOT do what the layout said
* **No hierarchy possible.** I wanted three sheets (mcu / power / afe); `build_project` refuses
  multi-unit parts on a multi-sheet design (SR-229 v1). Everything went onto one A2 sheet.
* **Alignment is pin-origin, not pin-tip, for the crystal:** `align pin:U1.20=Y1.1` put Y1's pin 1
  one pin-length above the XIN row, so XIN gets a 1.27 mm dogleg instead of a straight wire.
  `rotation=90` also put pin 1 at the bottom (I expected top) — fixed with 270.
* **The QSPI straight wires were not drawn by the router even though I aligned the rows** (iter1
  labelled all six); I had to add one `{"to"}` chain per line to get what the alignment implied.
* **`single_sheet_global_labels="one"` adds a label to every net I drew as bare wire** (CC1, CC2,
  QSPI_*, XIN, XOUT, SW, BUCK_FB, ...). It is the parity mechanism, so it stays, but it costs
  legibility: duplicate names on short straight wires.
* **ORDER-BOUND retries re-pose parts AFTER a later chain already wired onto them.** A chain
  declined by a collision with an *unposed* part's provisional placer position (C31 on R37's spot;
  then, after reordering, C31 under ch2's run) is retried at the end of the list, so the
  inverting-input chain's `to R_fb.2` was drawn to the pre-pose position and R_fb then moved
  (drift 315 mm / 136 mm, FB wire through the op-amp body). The fix was to `place` the feedback
  resistors (place resolves before every chain) — not expressible as "run these chains in order".
* **The router's own wires for the GPIO fan-out produced visual shorts twice** (junction-free
  crossings in iter2, collinear overlaps of GPIO20/21 and GPIO26/28 later); I ended up forcing
  stub+`label` chains on GPIO20/21/24/26-29, SWCLK/SWDIO and USB_DM/DP — i.e. deciding wire-vs-label
  per net myself rather than trusting the router's choice.
* **Power glyph placement is not controllable** — the header rail pins (J3.17-20, J4.15-18) got
  overlapping +3V3/+5V/GND glyphs; staggered stub chains fixed the overlap but the +5V glyph now
  sits on U1's GPIO18 label text (cosmetic). Likewise U1's top-pin +3V3 glyphs grew into the decap
  row until I moved the row to 20.32 mm.
* **5-member nets (USB_CONN_DP/DM) can only be labels**: a chain claims a net only when it reaches
  every pin, so the inline ESD array is drawn with per-pin labels and the result is cluttered
  around U4. VBUS / +5V / +3V3 runs through D3, U3, L1 are "undrawn" by design (rails).
* **Board:** nothing was moved — every part is where the constraints file says, and the placer's
  verdict was `legal`. What I could not express: the emitter's silkscreen reference placement
  (50 `silk_overlap` warnings on the 0603 clusters), and the first route left 2 QFN escapes
  unrouted under the fab-profile default 0.20/0.15 mm class — a `board.design_rules` change
  (0.15/0.127) made Freerouting route it fully in 123 s.
* **Unused automation**: lever auto-selector (`reason: explicit_levers`, i.e. not selecting), no
  `place_board` search modes, no `refine_region`, no `lever_budget_seconds`; the placer only
  determined U1's absolute sheet position.

## Time spent
~2 h 40 min of agent work (11:31 → 14:10 PDT; the run was then cut by an API usage limit at ~14:10
with the second route still queued, resumed 15:42, closed 15:50). Wall clock was dominated by the
tool side: 6 schematic builds of 4-13 min each on a box with load ~50, and two Freerouting runs that
waited ~21 and ~70 min on the box-wide lock behind other arms.

## Honest assessment
"Agent decides layout, tools do mechanics" worked, but the split is not clean. The *topology-level*
layout — which block goes where, which pins face which, pin-row alignments, chain geometry, the
board floorplan — was genuinely mine and the tools carried it faithfully: 96/96 poses honoured,
0 drift, 89/89 locked footprints, exact netlist, ERC/DRC/parity all zero. The AFE in particular
(four identical channels with clamp diode above, feedback loop below, staggered ADC legs) came out
exactly as specified, and the board routed to 0 unconnected on the second attempt.

What cost the time was the layer BETWEEN my intent and the mechanics: the router's wire-vs-label
decisions, the power-glyph pass, the global-label-for-parity pass and the ORDER-BOUND retry all
act after my poses and are only steerable indirectly (by adding more chains, more gaps, or
converting a chain-posed part into a placed one). Four of the six schematic iterations were spent
repairing artefacts those passes introduced, not improving my layout. The schematic is legible and
clean by the engine's own scans, but it is visibly a "chain" drawing: labels on almost every net,
stubs, and a cluttered USB-C/ESD corner; a human would draw the USB block and the header rails
with fewer names. On the board side the mechanics were excellent — locked constraints + placer
legality + pours + Freerouting gave a clean 4-layer board with no manual copper — the only
layout-vs-tool friction was the default net class, which an agent has to know to override.
Cost: ~2.7 h of agent time for an 89-part board, roughly 60 % of it waiting on builds and the
router lock.
