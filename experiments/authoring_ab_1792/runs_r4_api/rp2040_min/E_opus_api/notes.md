# Arm E — agent layout, kicad_mcp mechanics — rp2040_min

Model: claude-opus-5-5. Tools called from Python on the `1963-arm-e-r4` checkout (not the live MCP server).

## Final numbers
(filled in below under "Results" after routing + DRC)

## How the layout was expressed

All layout inputs live in two generator scripts so they can be diffed:
`tools/mkspec.py` writes `rp2040_min.spec.json` (parts/nets untouched; adds `board.size_mm` and
the `draw` list), and `tools/mkcons.py` writes `rp2040_min.constraints.json`. Build helper:
`tools/build.py` (`build_project(..., place_board=True, generate_pours=True, pour_thermal=False,
auto_split=False, preserve_edits=False)`, strict defaults).

### Schematic (single flat sheet, 58 draw entries, all posed, 0 declined, 0 drift)
U1 is the root. I placed everything else relative to it (or to a part placed relative to it):
- **Right:** J3 (GPIO_A) `place` right of U1 with `align pin:U1.2=J3.1`. GPIO0–15 sit on a 2.54 mm
  pitch on both parts, so all 16 run as straight horizontal wires. J4 (GPIO_B) sits below J3 on the
  same column. Its pins 1–14 get `gap 2.54 → label` chains, because GPIO16–29 skip a row at GPIO25,
  so they can't wire straight across. GPIO25 → R9 → D1 → GND is a `series/series` chain off U1.37.
- **Left:** the W25Q16 is placed left of U1, mirrored, with `align pin:U1.56=U2.1`. All six QSPI
  rows line up and run as straight wires (5 `to` chains plus the SS chain). The SS chain hangs R7
  (pull-up) and R6 (BOOTSEL) as `shunt_up`s on the SS line. SW1 is placed left of R6's top pin,
  mirrored, with `override` (the `qspi_flash` recognizer had claimed it). C17 sits beside the flash.
- USB_DM/DP: `series R5/R4 → gap → label` off U1.46/47. RUN: `gap → label` off U1.26.
- Crystal: Y1 placed vertical (rot 270), pin 1 aligned to the XIN row. XOUT → R1 → node → branch
  {`to Y1.3`, `shunt_down C2`}. XIN → `shunt_down C1`. J2 (SWD) placed mirrored, with SWCLK aligned.
  SW2 is placed below J2, and its chain is `SW2.1 → shunt_up R8 → label RUN`.
- **Above U1:** a decoupling bank: C10 above U1, then 3V3 caps chained left and 1V1 caps
  (C13/C11/C12) chained right (`place … left/right gap 3.81`).
- **Top strip:** J1 (USB-C) above the bank, with CC pull-downs as `series` chains (staggered gaps).
  U4 (ESD) sits right of J1 with every pin labelled by `gap → label` chains. U3 (LDO) is further
  right, with chains VI → `shunt_down C3` → VBUS label and VO → `shunt_down C4` → R10 → D2.

### Board (final 60 × 40 mm — v1 was 60 × 34; 2-layer, every footprint locked in constraints.json)
USB-C sits on the right edge (rot 90, mouth out). GPIO_A runs along the top edge (pin 1 at the right,
so GPIO0–15 fan up from U1's top side) and GPIO_B along the bottom edge. U1 is in the middle at
rot 270, so its GPIO0–15 side faces J3, its GPIO16–29 side faces J4, and its QSPI/USB side faces
the flash and the connector. The flash is up-right of U1, and the ESD + 27 Ω resistors sit between
U1 and the USB-C. The LDO + bulk caps are bottom-right by VBUS. The crystal is left of U1, and
SWD + both buttons are on the left edge. The decoupling caps ring U1 near their supply pins.
All 40 footprints shipped at exactly my x/y/rotation (verified against the unrouted PCB).

## Results (final project: rp2040_min.kicad_pro / .kicad_sch / .kicad_pcb, routed)
| check | result |
|---|---|
| ERC (`kicad-cli sch erc --severity-all`) | **0 violations** (erc.json) |
| build netlist partition (kicad-cli netlist vs spec) | exact: 55/55 nets, 0 merged, 0 split |
| schematic lethal scans | wire-on-pin 0, wire-on-body 0, visual-short 2 (GND glyph overlapping a cap body, decap bank) |
| draw entries | 58 posed / 0 declined / 0 drift / 0 anomalies |
| DRC (`--schematic-parity --refill-zones`) | **0 errors**, 29 warnings (19 silk_overlap, 10 silk_edge_clearance from header silk at the edge) |
| unconnected | **8** |
| schematic parity | **0** |

The 8 unconnected items, all routing failures caused by my placement:
- GPIO2, GPIO4, GPIO6, GPIO8, GPIO9 (U1 top side → J3). The top fan wedge still holds C5/C6/C16 plus the
  flash, so Freerouting ran out of room there.
- GPIO23 (U1 bottom → J4). C8 is still in the bottom wedge.
- +3V3 between U1 pads 22 and 33, and Y1's two GND pads (they don't reach the pour; the crystal
  sits boxed in by C1/C2/R1/C7/C11).

## Iteration history
- Baseline, no draw (scratch/base, renders/sch_baseline_nodraw.png): the auto placer's sheet, for reference
  only. 12 min.
- it1: REFUSED by strict wire-on-pin (5 router wires raking J4's pin stubs). I lost the 12-min build
  with no artefact, then switched to strict=False for iterations (still strict=True for the final).
- it2: 36/38 entries posed. SW1 was declined by the `qspi_flash` recognizer (fixed with `override`).
  The U4 place was declined because J1 overlapped the decap bank and a pin tip landed on C8.1 (short
  guard). U4 then fell to the auto placer.
- it3: all posed and lethal-clean, but cluttered at U4/R4/R5.
- it4: moved R4/R5 to U1 with `series → label`, which gave vertical, stacked labels (regression).
- it5/final: `series → gap → label` for R4/R5, `gap → label` on every U4 pin, RUN button cluster under
  SWD. This is the final schematic.
- Board v1 (60×34): every pose honoured. Routed: 9 unconnected + 3 copper-edge errors (VBUS run above J3
  along the edge). Kept in scratch/final_v1 and renders/pcb_v1_routed_60x34.png.
- Board v2 (60×40, J3 pushed to y=1.4, status LED moved to the left edge, bottom caps moved out of the
  GPIO wedge): edge errors gone, 8 unconnected. This is the final board.

## Where the tools did not do what my layout said / what I could not express
- **U1's absolute sheet position is the placer's.** Every other part is placed relative to U1 (or a
  chain of parts relative to it), so the arrangement is mine, but I never gave U1 a sheet coordinate.
- **Recognizer claim**: the `qspi_flash` recognizer owned SW1, so `place SW1` declined until I added
  `override: true`.
- **The short guard declined my U4 placement** in it2. That was a real collision caused by my layout
  (J1 above the flash collided with the decap bank), reported loudly.
- **I don't control label shape/orientation.** `single_sheet_global_labels="one"` promotes or adds one
  global label per net for parity, and puts them vertically on short wires (XIN, XOUT, XTAL_R, SWCLK,
  SWDIO, CC1/CC2, GPIO15, GPIO25, LED_STAT, BOOTSEL, USB_DM). That clutter is the main legibility defect
  left, and no draw verb moves those labels. Router-placed power glyphs on J3/J4 pins 15-20 overlap pin
  numbers and the VBUS text.
- `series → label` vs `series → gap → label` behave very differently (forced per-member label rendering vs a
  single label). The docs say so, but it cost me an iteration.
- **Board: `layer: "B.Cu"` in constraints is ignored.** I tested it on C8 and it shipped on F.Cu. So
  decaps could not go under the QFN on the back, which is the standard fix for the fan-wedge congestion
  that left my unconnecteds.
- No board-side tool moved anything: all 40 footprints shipped at exactly my x/y/rotation in both board
  versions. The tool's own placement scorer flags "locked_overlap" on parts that KiCad's real courtyard
  DRC calls clean (it inflates courtyards by a routing channel). I treated KiCad DRC as truth.
- The autoroute wrapper is the only router I was allowed. Each attempt cost 25–28 min of wall time (queue +
  Freerouting), so I got two board routes.

## Time / cost
22:33 → ~00:45 (≈2 h 10 min wall). Schematic builds took 2–12 min each (the first two ~12 min; later ones
~2 min). There were 7 full builds, 3 board-only builds and 2 completed routes (~24 + 28 min). Roughly half the
wall time was waiting on builds and the router.

## Honest assessment
- **Schematic: this division of labour works well.** Expressing the layout as relative placements +
  aligned pins + chains gave a sheet that reads like a hand-drawn reference: GPIO0–15 and all six QSPI
  lines as straight aligned wires, a decap bank, a crystal/SWD/RUN cluster, and a USB/ESD/LDO strip. It
  stayed ERC-clean and netlist-exact the whole way, because the mechanics layer refuses to short or open
  anything. The cost was 5 iterations, each needing a render to judge. The gates and diagnostics
  (declines, lethal scans) were precise and actionable. The remaining ugliness is mostly the
  auto-promoted global labels, which my vocabulary can't steer.
- **Board: placement is fully expressible and honoured, but I am a weak placement engine for routability.**
  I can't predict Freerouting's corridors, and I didn't solve the 2-layer QFN fan-out with front-side
  decaps (B.Cu was unavailable). I ended at 8 unconnected / 0 DRC errors / 0 parity. A third route
  iteration (moving C5/C6/C16 out of the top wedge, giving Y1 a GND escape) would likely have cut that
  further, but it costs ~30 min per try.
