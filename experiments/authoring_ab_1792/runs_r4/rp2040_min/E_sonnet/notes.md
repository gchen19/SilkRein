# rp2040_min arm E (claude-sonnet-5-5)
Final: ERC 0 violations; DRC (--schematic-parity --refill-zones) errors: clearance 371, annular_width 145, hole_clearance 37, hole_to_hole 26, drill_out_of_range 24, via_diameter 24, courtyards_overlap 4, copper_edge 1; warnings ~17; unconnected 4; parity 0. Netlist partition OK (no merges/splits).
DRC is NOT clean: the router left a congested fan-out under/around U1 (2-layer, 40 parts on 60x62 mm) and the clamped DiffPair_USB class (via 0.3/0.56) produced via/annular/drill errors.

## How the layout was expressed
- Schematic: 36 `place` entries (every part except R4/R5, which use chains `U1.46/47 -> series -> label`), all with override:true (recognizers qspi_flash, rc_lowpass, usb_front_end otherwise declined the poses). U1 center; flash U2 left (mirror y, align U1.56=U2.1); J3/J4 right; two rows of bypass caps above U1; crystal group, USB block, LDO, LEDs in rows below. Single sheet (auto_split=False).
- Board: constraints.json fixed+lock for all 40 refs (hand-picked coordinates, 60x62 mm, headers on left/right edges, USB-C top), place_board=True, generate_pours=True, pour_thermal=False.
- Routing: route_serial.py ... best (engine krt).

## Where tools diverged / limits
- Recognizers declined my poses until override:true was added (first build: 9 declined).
- RP2040 symbol puts all GPIO on its right side, so I could not realise the 'GPIO0-15 left / 16-29 right' board split in the schematic; J3/J4 both ended right of U1, J4 pins collapsed (labels cramped).
- Placed parts' satellites (R6/R7/SW1, crystal caps, USB resistors) landed away from their pins; pose chains could not anchor on vertical (top/bottom) pins, so decoupling caps are a block of 'place' rows, not at power pins.
- Schematic remains partially illegible: U4 and J1 labels overlap, SWD J2 overlapped labels, RUN/SW2 and crystal region cramped.
- I never saw the PCB close up: render_pcb output uses a tiny board in a large page frame (unreadable at this scale); pad positions were guessed, so board placement is rough (C10/C15 initially overlapped; moved once). No iteration after seeing routing result.
- Time: roughly 2h wall, most in 50-295 s builds and a 435 s route.
## Assessment
Schematic placement via `place` works mechanically and ERC/netlist are clean, but a 40-part design needs many iterations to look good, and pin-side-aware placement (chains only on horizontal pins) is a poor fit for a QFN. PCB side: fixed coordinates without pad-position feedback gave a congested board with unresolved DRC; routing result is not shippable.
