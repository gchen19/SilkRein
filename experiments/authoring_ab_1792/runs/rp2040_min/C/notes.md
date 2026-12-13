# Arm C (agent driving the MCP) — rp2040_min

Start: 2026-09-28 23:42 PDT.

## Log
- b0: baseline `build_project(spec, place_board=True)` on the unmodified spec.
- spec_v1: added role / subsystem / decouples (each 100nF/1uF to its RP2040 supply pin) / edge hints
  (J1 USB left, J2 SWD right, J3 top, J4 bottom). b1 = build_project(place_board, generate_pours GND, pour_thermal=False).
- b0 result (948 s wall, box load ~45): ERC 0, eyeball lex (4,82,48,57); render = decaps piled on J4, labels over pin numbers of J3/J4/RP2040,
  PCB placement a tall 1-column strip (J3/J4 stacked far below). Parity 141 (133 net_conflict: /-qualified local labels + Net-(C2-Pad1) wire-only nets).
- b2ms: spec_v1 + 4 sheets (usb_power / mcu / flash_debug / gpio_headers) + board 64x44.
- b3: spec_v1 + board 64x44, flat, single_sheet_global_labels, levers {wire_net_names, interior_pin_labels, decap_anchor, align_decaps}.
- b4: b3 + draw `place` entries (J3 right of U1 aligned GPIO0 row, J4 below J3, U2 left of U1 mirrored, J1 at sheet left).
- FINDING: `subsystem` tags are also a schematic partition hint — b3/b4 auto-split into 7 sheets named like
  `debug_and_flash_and_gpio_and_power_and_x_p1`. b2ms (explicit sheets) auto-split each sheet again into 2-3 pages. Killed b1/b2ms.
  => use auto_split=False from here.
- FINDING (PCB): board placer models a pin-1-origin header (PinHeader_1x20) as symmetric about its origin: J3 courtyard reported
  (-42.3..58.3) for a 48 mm header at x=8 — `edge: top` put J3/J4 hanging 25 mm off the right edge (pcbtry/cascade.png), and
  parts are legalized against the phantom extent. Workaround: `.constraints.json` sidecar with absolute poses for J1/J2/J3/J4
  plus a keep-in `region` for every other part (pcbtry/c6*.png). cascade then overlapped U1/U3 and U2/SW1; `placement=global`
  (+refine) gives 0 overlaps but scatters decaps away from U1.
- b5: flat (auto_split=False), spec_v5 (roles/decouples, board 64x44, no edge hints) + constraints sidecar, placement=global,
  GND pour, single_sheet_global_labels, levers {wire_net_names, interior_pin_labels, decap_anchor, align_decaps}.
- b6: b5 + draw `place` entries.  b7: b5 with 4 explicit sheets (usb_power / mcu / flash_debug / gpio_headers).
- b5 (flat, levers): lex (11,29,63,97) — overlapping subsystem boxes, decap pile; parity net_conflict 133->2 (single_sheet_global_labels
  + wire_net_names) but NEW 40 footprint_symbol_field_mismatch: the emitter writes `Role`/`MCP_Decouples` symbol fields that the
  footprint doesn't carry (caused by adding role/decouples to the spec).
- b6 (b5 + draw place): lex (5,29,65,98) — fewer lethal, same look.
- b7 (4 explicit sheets, auto_split off): lex total (2,20,52,85), 228 s, clearly the most legible. BUT ERC 2 errors (pin_to_pin): the
  multi-sheet emitter inserts PWR_FLAGs per SHEET, incl. on +3V3 (clashes with U3 VO on another sheet) and on SIGNAL nets
  (QSPI_SCLK -> clashes with RP2040 output; also RUN, SWCLK). Workaround: nets[].pwr_flag=false on +3V3, QSPI_SCLK (spec_v8).
- b8: spec_v8, selector per sheet (only wire_net_names pinned).  b9: spec_v8 + b7's pinned levers.
- PCB floorplan loop with `place_board` (sub-second, board only): zone keep-in regions per subsystem (power / usb / mcu+xtal / flash / ui)
  + locked edge connectors. cascade leaves 2-6 courtyard overlaps inside regions (legalizer does not resolve within keep-ins);
  global+refine with widened zones -> 0 overlaps, decaps around U1, crystal under U1 (pcbtry/c11gr.png).
  build_project cannot pass `refine`, so the c11gr poses were read back from the placed board and fed as locked constraints
  (cons_final.json) — place_board with it reproduces c11gr exactly.
- b9 (spec_v8, pwr_flag fix, pinned levers): ERC 0 (fixed), lex total (1,20,52,83), 128 s.
- Parity field mismatches are driven by spec metadata: every part with role/decouples/subsystem gets a `Role`/`MCP_Decouples`/
  `Subsystem` symbol field the footprint lacks (1 report per footprint -> 40). b10 (role/decouples stripped, subsystem kept):
  still 40 (Subsystem), lex (1,22,54,85). b11 (subsystem stripped too): parity field mismatch 4 (the connector roles in the
  original spec) but legibility worse (3,35,67,70) — subsystem boxes/grouping help the schematic. Chose legibility.
- Routing queue: route_serial.py is serialized across all arms; waited behind other arms' routes (38+ min queue at one point).
- b12: spec_v8 + cons_final (locked floorplan) + b9 levers. PCB byte-identical to b10's, so b10's routed board serves it.
- refine_region on whole sheets (b13): production lens improved on all 4 sheets, eyeball lens mixed (flash_debug HARD 5->7), and
  on the RENDER it made mcu and gpio_headers visibly worse (labels rotated vertical, GPIO16 label over the box title —
  renders/b13_refine_*_rejected.png). Kept only usb_power's refine plus a region-limited refine on the mcu decap cluster
  (4 glyph/label rotations; lethal 1->0). = b14, eyeball total (0,19,50,80).
- Route (runs/b10/routed, `route_serial.py ... best`, 1636 s + queue wait): FR chosen (8 unconnected, 7 DRC errors added by the
  cooperative KRT finish: 6 drill_out_of_range sub-rule vias + 1 clearance, the wrapper reports ok=false); KRT arm 18 unconn /
  127 errors; krt_then_fr skipped (FR 2.2.4 jar). No time left in budget for a second route (queue ~30-60 min per route).
- RUN WAS INTERRUPTED by an API rate limit after the route finished; resumed and assembled deliverables.

## Final (work dir root)
rp2040_min.kicad_pro / .kicad_sch (root, 4 sub-sheets: mcu, flash_debug, usb_power, gpio_headers) / .kicad_pcb (routed),
rp2040_min.constraints.json (placement sidecar), rp2040_min.spec.json (original parts/nets + guidance: role/subsystem/decouples,
sheet per part, board 64x44, pwr_flag=false on +3V3/QSPI_SCLK), erc.json, drc.json, route.json, renders/.

- ERC: 0 errors, 0 warnings (erc.json).
- DRC (`--schematic-parity --refill-zones`): 7 errors (6 drill_out_of_range, 1 clearance — all from the router's cooperative
  sub-rule rescue), 11 warnings (8 silk_overlap, 2 via_dangling, 1 track_dangling); 8 unconnected
  (+3V3 U1.10, +1V1 U1.45-50, RUN, GPIO22, GPIO24, GPIO25, GPIO28, USB_DP); parity 42 = 40 footprint_symbol_field_mismatch
  (spec metadata fields Subsystem/Role/MCP_Decouples not copied to footprints) + 2 net_conflict (J1 SBU1/SBU2 no-connect).
- Schematic eyeball lex total (0,19,50,80) vs baseline b0 (4,82,48,57).

## Tools that helped
- build_project with explicit per-part `sheet` + auto_split=False: biggest legibility win (5 clean pages vs one A2 tangle).
- sch_gd_levers pinning (SR-1438) — reachable above the 30-part gate; wire_net_names + single-sheet/multi-sheet naming took parity
  net_conflict 133 -> 2.
- place_board (sub-second) as a floorplan loop, constraints sidecar (locks + keep-in regions), render_pcb, score_schematic eyeball
  lens + render_schematic, verify (ERC/DRC in one call), refine_region when region-limited.
## Tools that hurt / missing
- Board placer models pin-1-origin headers as symmetric about the origin (100 mm phantom for a 48 mm 1x20): `edge` hints hang
  J3/J4 off the board; legalizer then works against phantom extents. Needed a lock+region workaround.
- `subsystem` silently drives the schematic auto-splitter (7 sheets with names like `debug_and_flash_and_gpio_and_power_and_x_p1`)
  and adds a symbol field that fails parity on every part.
- Multi-sheet emitter inserts PWR_FLAGs per sheet, including on signal nets (QSPI_SCLK, RUN, SWCLK) and on a rail driven by a
  regulator on another sheet -> 2 ERC pin_to_pin errors until pwr_flag=false was set per net.
- build_project does not expose place_board's `refine`; region keep-ins with cascade leave overlaps.
- refine_region's accept gate (production lens) accepted moves that look worse on the render.
- Freerouting on a 0.4 mm QFN-56 fanning out to two 1xN headers on 2 layers: 8 unconnected; cooperative finish adds fab errors
  and is not switchable through the harness; one route costs ~30 min + serialized queue across arms.
- Build cost on this loaded box (load ~45): 950 s for the flat 40-part build; 130-230 s per multi-sheet build.

## Time
~2 h 15 min of active work (23:42 -> ~01:55 PDT), plus an unmeasured interruption; ~45 min of it waiting on builds/route queue.

## Honest assessment
Schematic: readable hierarchical design, ERC-clean, labels mostly per-pin (few drawn wires), MCU decap bank above the RP2040 is
still cluttered and the crystal sits in its own box connected by labels. PCB: sensible floorplan (USB-C at the left edge, GPIO
headers along top/bottom, decaps around U1, crystal under U1) but NOT fab-ready — 8 unconnected nets and 7 DRC errors.
