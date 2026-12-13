# E_sonnet — rp2040_min (agent layout, MCP mechanics)

Final (rp2040_min.kicad_sch/.kicad_pcb, routed by route_serial.py engine=best -> krt chosen):
- ERC: 0 violations (erc.json). DRC (--schematic-parity --refill-zones): 0 errors, 8 via_dangling + 23 silk_overlap warnings.
- Unconnected: 10 (GPIO7, GPIO15, XOUT, SWDIO, GPIO21, USB_DM, USB_DP, QSPI_SD0/SD1/SD2). Parity: 0 items.
- Router census: freerouting 3 unconnected but 2 track_width DRC errors (fab veto); krt 10 unconnected / 0 errors (kept); krt_then_fr timed out.

Layout expression: spec `draw` list (draw.json -> mkspec.py): `place` for J3 (aligned U1.2=J3.1), J4, U2, J2 (mirror y), Y1, J1, U4, U3, R10, D2, SW1 (override), 13 caps in two tidy rows above U1; chains for RUN/R8/SW2, USB R4/R5 (override), QSPI_SS R7/R6, XIN/C1, XOUT/R1/C2, CC R2/R3, U3 C3/C4, GPIO25 R9/D1, label-only chains for J4 nets. Board: mkcons.py -> rp2040_min.constraints.json, 40 fixed+locked entries, 60x62 mm, U1 centred, J3/J4 on left/right edges, J1 on top edge rot 180, flash rot 270 above QSPI pins. build_project(place_board=True, generate_pours=True, pour_thermal=False, auto_split=False).

Where tools did not follow: recognizers (usb_front_end, qspi_flash, rc_lowpass) declined my chains until `override:true`; first XIN/XOUT chain split XTAL_R until fixed; strict wire-on-pin refused first build; shipped sheet is A3, long J3/J4 GPIO nets got both wires and extra labels; R4/R5/QSPI label text overlaps near U1 left side and U4 label clutter remain (not fixed). Placer flagged 9 locked-courtyard collisions that I had to resolve by 4 coordinate revisions. First route ran without a .kicad_pro beside the input (built-in rules, bogus tiny vias, 122 via errors); discarded (attempt1/) and rerouted with the project rules. 22 min per `best` route.
Board quality: dense, hand-placed decoupling ring around U1 is crowded; large empty areas near headers; routed board has 10 open nets - NOT fab-ready. 
Time: ~2h20 wall (box loaded; builds 2-6 min, routes ~23 min each).
Assessment: the draw grammar gives real control of the sheet, but needs several rounds of reading declines; board control is complete but entirely manual geometry, no feedback besides legality notes; routing of 0.4 mm QFN with 2 layers did not complete.
