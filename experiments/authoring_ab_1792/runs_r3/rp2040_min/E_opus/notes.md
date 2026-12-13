# rp2040_min — arm E (agent layout, MCP mechanics), model claude-opus-5-5

## Final numbers (project: `rp2040_min.kicad_pro/.kicad_sch/.kicad_pcb`, single sheet)
- **ERC** (`erc.json`, `--severity-all`): **0** violations (0 errors, 0 warnings).
- **DRC** (`drc.json`, `kicad-cli pcb drc --schematic-parity --refill-zones --severity-all`):
  - errors: **4**: 3 × `drill_out_of_range` (vias on USB_CONN_DP) and 1 × `annular_width` (a via on XIN). All four come from the router's "cooperative finish" (it rescued GND with a smaller-via sub-rule; the route result itself warns "not fab-clean, SR-1229").
  - warnings: 25 × `silk_overlap`, 2 × `via_dangling`, 1 × `track_dangling`.
  - **unconnected: 6**: XIN (Y1.1 stub), +1V1 at U1.23 (×2), GPIO21, GPIO22, GPIO27 (U1 → J4).
  - **schematic parity: 137 warnings, 0 errors**: 133 × `net_conflict` (on a single sheet the schematic names local nets `/XIN` and so on, while the pads carry `XIN`) and 4 × `footprint_symbol_field_mismatch`. `single_sheet_global_labels=True` would clear the net_conflicts. I built and rendered it (v7) and rejected it, because it turns every drawn wire into a global-label flag (`renders/sch_v7_global_labels_rejected.png`).
- Router: `route_serial.py … best` picked Freerouting: 115 vias, 1478 mm of track, 520 s route time and 1176 s wall. KRT scored 16 unconnected and 13 DRC errors on the same board.
- `build_project`: `lethal_wire_on_pin` 0, `visual_short` 0, `wire_on_body` 0, `net_merge` 0 in the final build.

## How I expressed the layout
**Schematic** (`make_spec.py` generates the spec's `draw` list, 49 entries; every part is in `"sheet": "main"` and built with `auto_split=False`):
- U1 is the anchor. U2 (flash) goes left of U1, mirrored, with `align pin:U1.56=U2.1`, so all six QSPI nets are straight horizontal wires.
- J3 goes right of U1 with `align pin:U1.2=J3.1`, so GPIO0-15 are 16 straight wires. J4 and J2 are placed below J3 and mirrored so their name labels face outward. GPIO16-29 use `label` chains at U1.
- Crystal: Y1 is placed with `align U1.21=Y1.3`. One chain runs `U1.21 → R1 → C2 shunt → to Y1.3`, and a second runs `Y1.1 → C1 shunt → to U1.20 (vh)`. Together they give the classic "XIN wraps over the top" drawing, fully wired.
- QSPI_SS: the chain from U1.56 hangs R7 (pull-up) and R6 (BOOTSEL) up off the CS wire and ends `to U2.1`. SW1 is placed above U2 and wired by `SW1.1 → to R6.2 (hv)`.
- RUN: R8 shunt_up, then SW2 in series to GND. Status LED: `U1.37 → R9 → D1 → GND`.
- R4/R5 are placed left of U1, aligned to USB_DP/DM, so the U1 side is a drawn wire.
- USB block (J1, U4, R2/R3 as series chains off CC1/CC2) sits bottom-centre. The power block is U3 with C3 shunted on VIN. R10 is placed aligned to VOUT, then D2 below it, with the chain `U3.2 → C4 → to R10.1`.
- Decap bank: C5-C10 and C14-C17 run in a row leftwards from U1, and C11-C13 (1V1) run rightwards.

**Board** (`rp2040_min.constraints.json`, 40 `fixed`/`lock` entries; `board.size_mm` [64, 36]; `place_board=True`, `generate_pours=True`, `pour_thermal=False`):
- USB-C is on the left edge (rot 270, overhanging the edge line). J4 (GPIO16-29) runs along the top edge and J3 (GPIO0-15) along the bottom edge, both in U1's pin order.
- The RP2040 is centred and rotated 90°, so GPIO0-11 face J3, GPIO18-29 face J4, and QSPI/USB face the flash and USB on the left. XIN/XOUT and SWD/RUN face the crystal and SWD header on the right.
- Every decap is at its pin group. The flash is bottom-left and the LDO top-left. The buttons are SMD TL3342s near their nets.
- The placer honoured all 40 locks exactly (`locked_anchors`), and placement DRC was clean apart from silk.

## Where the tools did NOT do what my layout said
1. **The decap bank's vertical position was overridden.** `place C5 below U1` landed the whole row ABOVE U1, at U1.y − 48.26 mm. `place C5 relative_to sheet below` did the same. A later stage re-rows decaps level with the IC's top power pins, keeping my x positions but discarding my y. I worked around it by laying the bank out left and right, where that forced row is empty.
2. **C4** (LDO output cap, a `shunt_down` in my U3.2 chain) was pulled into the same decap row, so it ships stranded top-left, about 100 mm from U3.
3. **`place` relative to a chain-posed part is broken.** `place` resolves before Layer-2, so SW1 "left of R6" and D2 "below R10" went where R6/R10 were before the chains moved them (v1). I fixed this by anchoring to parts placed by `place`.
4. **Chains draw wires only on nets they fully claim.** RUN (J4.14 is never wired) and the CC/USB/J1 nets were re-rendered as labels. The pose's own wire was dropped, so SW2 floats with a RUN label instead of hanging off the wire I drew.
5. **Wrong label justification on left-facing pins (tool bug).** Every net label the router places on a left-facing pin (U1 USB/SWD/RUN, the U4 left pins, R4/R5 left ends, J3 VBUS) is emitted `(at … 180) (justify left)`, so the text runs back over the pin name or part body. `{"gap_mm": 12.7}, {"label": true}` chains on those pins changed nothing: the label still sat at the pin tip.
6. **One chain was absorbed rather than applied.** The `U4.6/U4.4 → R4/R5 → label` chains declined silently (2 fewer poses reported). I switched to `place` for R4/R5.
7. **Declines are hard to find.** `build_project`'s result does not list declined draw entries. I had to infer them by diffing the `layer2.engaged` `user_pose` count against my entry count (49 entries, 47 poses reported; the 2 "missing" are U2/Y1, which the `to` chains adopted).
8. **Board iteration 2 was rejected.** 70×40 mm with the decaps spread (`b2/`, constraints in `b2/make_constraints_b2.py`): `best` chose KRT at 19 unconnected / 0 errors, while Freerouting on that board had reached 1 unconnected but was fab-vetoed for 6 via errors. The arbiter prefers "0 errors, 19 opens" over "6 errors, 1 open", and I can't pick the engine under the rules. I reverted to the 64×36 board A, which routed to 6 unconnected / 4 errors.

## Iterations
Schematic: v1→v6 (6 builds of about 1.5-5 min each on a loaded box), plus v7 (global labels, rejected). Board: A (final) and B (rejected); 2 routes, each ~15-20 min plus queueing.
Renders I looked at are in `renders/`: `sch_v1..v6_final.png`, `sch_v7_global_labels_rejected.png`, `pcb_boardA_unrouted.png`, `pcb_boardB_unrouted_rejected.png`, `pcb_boardA_routed.png`. The final ones are also at `schematic_final.png`, `pcb_routed.png` and `pcb_routed_{F,B}_Cu.png`.

## Time
Start 09:07. **An API rate limit interrupted the run from about 10:05 to 12:12**, then it resumed at the coordinator's message. End 12:41. Active agent time was about 1h30m. The wall clock also includes ~50 min queued for the shared Freerouting lock.

## Honest assessment
- **Schematic: this works well where the grammar can say it.** QSPI to flash, GPIO0-15 to J3, the crystal network, the SS pull-up/BOOTSEL cluster and the LED leg all came out exactly as I designed them, ERC-clean with 0 lethal defects. They read like a hand drawing, and this is where the agent-decides-layout split pays off.
- **Where it falls down:**
  - Placement of decap-like parts is overridden by a stage I can't turn off from the spec.
  - Labels on left-facing pins are mis-justified, which makes the USB/SWD/RUN pins and U4 look messy.
  - Any net the pose does not wholly own reverts to per-pin labels.
  - The remaining ugliness is almost all mechanics, not layout decisions.
- **Board: my placement was honoured to the micron,** but a 2-layer RP2040 with two long headers is a hard autorouting problem. Freerouting left 6 opens, and its cooperative finish introduced 4 fab DRC errors. My one attempt to spread the parts made the arbiter's pick worse.
- **Overall:** "agent decides layout" produced a clearly intentional, legible core schematic and a sensible floorplan. "Tools do mechanics" was the weaker half here: a decap re-row stage, label justification and router completion. The result is not fab-ready without hand-finishing 6 nets and the 4 via errors.
