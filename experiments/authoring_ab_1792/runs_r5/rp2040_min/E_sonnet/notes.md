# rp2040_min / E_sonnet (agent layout, MCP mechanics)

Final: ERC 0 violations (erc.json). DRC (--schematic-parity --refill-zones): 0 errors, 24 warnings (22 silk_overlap, 2 via_dangling),
**34 unconnected items** (Freerouting left 34 unrouted; mostly the J3/J4 GPIO nets), 0 parity items. Placement legal, netlist partition ok, 0 renamed nets.
Files: rp2040_min.kicad_{pro,sch,pcb} (routed), unrouted.kicad_pcb, constraints.json, draw.json, gen.py, renders/sch_final.png, renders/pcb.png.

## How the layout was expressed
- Schematic: 36 `place` entries (all with override:true) relative to U1/each other (J3 right of U1 aligned U1.2=J3.1, J4 below J3, U2 mirrored left of U1,
  USB block J1/U4 above U2, decap rows above U1 aligned to pins 45, LDO + power LED top, crystal block lower left, SWD below U2) plus 5 chains
  (R1, R4, R5 series+label; SWCLK/SWDIO label). 0 declined, drift {} in the final build.
- Board: constraints.json with a locked "fixed" entry for all 40 parts on a 60x64 mm board (USB-C top edge rot 180, J3/J4 headers on the side edges,
  decaps in a ring around U1), place_board=True, generate_pours=True, autoroute via route_serial (best).

## Where the tools did not do what I said
- Biggest time sink: build_project preserve_edits=True reuses the old lock file, so after failed/different builds parts "drifted" 100-230 mm from the posed positions
  and diagonal wires appeared. Deleting the old outputs and passing preserve_edits=False fixed it (drift {}).
- Without override:true, recognizers (qspi_flash, usb_front_end, rc_lowpass) declined my places of R6/R7/SW1/R2/R3/C2.
- J2 aligned to U1.24 (or mirrored with pins facing U1) tripped the strict wire-on-pin LETHAL gate; fixed by placing it below U2 with no align.
- Relative `place` entries do not know about each other's overlaps (J2 collided with U2 once). Board constraints: first set had locked courtyard overlaps (SW1/R6, SW2/R8/J2), fixed by hand.
- Board layout was done blind (no footprint pin map for QFN orientation); routing then left 34 unrouted. Not iterated further.
- Cap rows above U1 are legible but crowded (power glyph text overlaps), USB labels overlap near U4.

## Time
~14 builds; builds took 2-17 min each on a box at load ~60; autoroute 11 min (62 min wall incl. lock wait). Run interrupted by a usage limit (see run_meta.json).

## Assessment
Placement vocabulary works once the stale-lock trap and recognizer override are understood: the schematic came out ERC-clean, parity-clean, and mostly legible.
But the agent cannot see results quickly (slow builds), declines/drift are only discoverable from the result dict, and the board half is open-loop
(constraints are pure coordinates). Routing completion (34 unrouted) is the weak point; schematic is decent, PCB is mediocre.
