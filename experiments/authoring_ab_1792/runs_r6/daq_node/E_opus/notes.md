# Arm E (claude-opus-5-5): the agent decides the layout, kicad_mcp does the mechanics. Circuit: daq_node

## Final numbers
- **ERC** (`kicad-cli sch erc --severity-all`): **0** violations (`erc.json`).
- **DRC** (`kicad-cli pcb drc --schematic-parity --refill-zones --severity-all`, `drc.json`): **0 errors**, 48 warnings (45 silk_overlap, 2 track_dangling, 1 silk_edge_clearance).
- **Unconnected: 1.** U1 pad 50 to pad 23 on +1V1 (DVDD). Freerouting left it open.
- **Schematic parity: 0.**
- netlist_partition from build_project: exact. 81/81 nets, 330 pins, nothing merged, split or renamed.
- Lethal scans on the shipped sheet:
  - wire_on_pin 0
  - visual_short 0
  - wire_on_body 8: all are "wire rides MCP6004 body edge", the router's FB return under each op-amp triangle.
- draw report: 77 entries, 77 posed, 0 declined, 0 drift, 0 anomalies.

## How the layout was expressed
- **Schematic** (`sch_layout.py` writes `spec["draw"]`). One flat sheet: multi-unit U6 refuses hierarchy (SR-229). There are 77 entries, and every one of the 93 symbol instances (U6 expanded into 5 units) is named by a `place` or a chain.
  - U1 is the root.
  - J3 sits right of U1 with `align pin:U1.2=J3.1`, so GPIO0-15 run as straight wires.
  - The QSPI flash U2 is mirrored and aligned `U1.56=U2.1`, so six straight QSPI wires.
  - Decoupling caps form one row above U1.
  - The buck and the LDO are a row of `place` entries above J1. VIN uses a chain with a `branch` to EN plus `to J5.1`. The FB divider is a branch (R21 down, R20 up).
  - USB R4/R5 and the CC resistors are series chains ending on `label`.
  - The crystal is `place Y1` aligned on XOUT, with the R1 → C2 → `to Y1.3` chain.
  - The analog front end is four stacked op-amp units. Each one has:
    - an output branch: R_out → C → label, plus R_fb hanging down;
    - R_gnd shunted down from the inverting input;
    - an input chain: C shunt, then R series, then label.

    The BAT54S clamps are placed above their filter caps. U7 and its pull-ups sit to the right.
- **Board** (`board_layout.py` writes `daq_node.constraints.json`). All 89 footprints have a hand-chosen x/y/rotation with `lock: true`. A courtyard-overlap checker runs before every build. The board is 72x57 mm.
  - J5 VIN and the buck are top-left; the LDO and the OR-diode are top-centre; USB-C is on the top edge.
  - The RP2040 is in the centre. Its decaps sit at the QFN corners plus a cluster to the upper right.
  - J3 runs along the bottom edge, J4 along the right edge, and J6 plus the analog block are on the left.
  - Build options: `place_board=True`, `generate_pours=True`, `pour_thermal=False`, `pour_power_planes=True`.
  - The build reported `placement.legal=True` with 0 overlaps. All 89 positions came out exactly as written; I checked them against the emitted pcb.
- **Routing:** `route_serial.py … best` (Freerouting). Result: 1 unconnected, 0 DRC errors.

## Where the tools did not do what the layout said
1. **v1 was refused outright** after 37 min: 12 lethal wire-on-pin errors. The build raised, so it returned no draw report. I needed a second 37-min non-strict build just to learn why. In that report 28/78 entries had declined because a recognizer had fired: qspi_flash, usb_front_end, opamp_noninverting and rc_lowpass. Without `"override": true` the agent's pose loses to the library's, even for a plain `place`. I then put `override` on every entry.
2. **Not all placements were honoured:**
   - **SW2.** A `place` next to the chain-posed R8 could not follow when R8 moved. Placed beside U1 instead, it was declined because its pin landed on U4.4 (that would have been a short). It took a third iteration to land.
   - **D3.** The chain was declined because the decap row covered a pin tip.
   - **C21/C23.** Declined on collisions with the recognizer's own copies of those parts.
3. **The router owns most nets anyway.** A chain claims a net only if it reaches every pin. So most chains only *placed* parts: AINx_F, FBx, RUN, VBUS and QSPI_SS were wired or labelled by the router. Most of the wiring on the sheet is still the tool's choice.
4. **Misaligned connector rows (J4).** GPIO26-29 are two rows off from J4's pins. When J4 was aligned to U1 (v3), the router jogged in U1's pin-stub band (4 lethal wire-on-pin) and J4's power glyphs overlapped the jogs. I could not express staggered jogs cleanly, so the final moves J4 below J3 and those nets are labelled.
5. **Global labels.** `single_sheet_global_labels="one"` (the default, kept for 0 parity errors) adds about 11 hexagon global labels. Several sit on top of the straight GPIO wires at J3 and on the QSPI rows. That is visual clutter my layout did not ask for.
6. **Local legibility I did not get right:**
   - U4 sits so close to J1 that its USB_CONN_DM label crosses J1's body.
   - The R4/R5 value text overlaps.
   - The clamp-diode labels collide with the AINx_F labels.
   - J4's bottom pins end up near the U6A output.
7. **Board escape.** The first board draft put decaps on all four sides of the QFN and a header on the right. A trial route left 6 unconnected, all U1 escapes. I moved the caps to the QFN corners and cleared the right band, and the final route left 1 unconnected.

## Cost
- Wall time: about 3h15m, over the 2-3 h budget. Most of it was waiting on builds and the router queue:
  - schematic builds took 37 / 37 / 16 / 12 / 11 min on a box at load ~140;
  - routing queue plus route took about 15-25 min each.
- Builds: 5 full schematic builds, two of them on the same v1 spec, plus about 3 board-only builds.
- Routes: 2 routes completed. A third one, a duplicate of the final board, was still queued at the end and writes only under `probe/`.

## Honest assessment
- **Board side: it worked well.** Locked constraints are honoured exactly, the agent can reason directly in mm, and a cheap 4 s board-only build gives fast iteration. Routing an agent-chosen floorplan reached 1 unconnected with 0 DRC errors and 0 parity errors.
- **Schematic side: it worked only partially.**
  - **Coarse placement is controllable.** `place` with `align`, `mirror` and `override` puts blocks where you ask, and straight-wire fan-outs (J3, QSPI) and the op-amp stack look intended.
  - **Fine wiring is not.** The claim rule means most nets stay with the router and the label promoter, and the slow loop (15-40 min per build, failures that come back with no report) limits iteration to about 4 passes.
  - **The result is legible but busy.** It is ERC-clean and netlist-exact, but not as clean as a human would draw it.
  - **The main friction:**
    - the recognizer gate silently beats the agent's poses unless you pass `override`;
    - strict refusal returns no draw report;
    - a hierarchy is unavailable with a multi-unit op-amp.
