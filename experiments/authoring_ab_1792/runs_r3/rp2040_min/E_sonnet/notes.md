# Arm E (sonnet-5-5): agent layout, MCP mechanics — rp2040_min

Run 09:07 -> ~12:15 wall. INTERRUPTION: an API rate limit stopped the session ~10:50 until ~12:10; files were intact and the
queued serialized Freerouting job finished meanwhile; resumed and finished (no layout decisions were changed by the interruption).
Active agent work roughly 2 h; ~13 min of that was the serialized Freerouting job, plus a long queue wait behind other arms.

## Final numbers (rp2040_min.kicad_pcb, `kicad-cli pcb drc --schematic-parity --refill-zones`; erc.json)
- ERC: 0 errors, 0 warnings (final build, single_sheet_global_labels=True).
- DRC: 7 errors (3 annular_width on QSPI_SCLK vias, 4 hole_clearance involving those vias), 30 silk_overlap warnings.
- Unconnected: 1 (QSPI_SD1: U1.55 <-> U2.2).
- Parity: 0 errors; 2 net_conflict + 8 footprint_symbol_field_mismatch warnings (parity was 133 net_conflict with default labels; single_sheet_global_labels=True cut it to 2).
- Board 46x66 mm, 2 layer, GND pours (generate_pours=True), all 40 footprints locked by constraints; loader honoured every pose exactly (0 moved).
- Route: `route_serial.py ... best` -> Freerouting left 4 unrouted, cooperative KRT stage closed some; result ok=false (1 unconnected, DRC as above). Not iterated (queue was ~10 jobs deep).

## How the layout was expressed
- Schematic (single flat sheet, spec `draw`, gen.py -> spec_draw.json / rp2040_min.spec_draw.json): `place` for J3 (right of U1, pin-aligned U1.2=J3.1 so GPIO0-15 are straight wires), J4 below J3, J1 far left, U4 right of J1 (mirror x, pin-aligned to J1.A7 with `to` wires), U2 left of U1 (CS row aligned, mirror y), SW1 above U2, J2 aligned to SWCLK, Y1 (rot 180, XIN aligned), U3 below U1, C4 below U3, two rows of decaps above U1 pin-aligned (C15,C5,C13 / C16,C14,C11) plus a bank of 100nF above. Chains: C1 shunt + `to` Y1.1; XTAL_R cluster (C2, R1, label) off Y1.3; R4/R5 with label; R2/R3 off J1 CC pins; RUN pull-up+SW2; R6 off SW1; R9+D1 off U1.37; C3 and R10+D2 off U3. `override:true` where recognizers had already posed the part.
- Board (rp2040_min.constraints.json): USB-C top edge (rot 180), J3 left header / J4 right header (rot 180, GPIO16 at bottom), U1 centre, QSPI flash top-left, decaps in a ring, crystal/SWD/LEDs bottom, LDO top-right.

## Where the tools did NOT do what the layout said
- Recognizers (qspi_flash, usb_front_end, rc_lowpass, decoupler) pre-posed R2-R7/SW1/C2 and declined my chains until `override` was added.
- Y1 (4-pin) cannot be a `series` part; had to `place` it and chain from its pins.
- Placed decaps (C15,C5,C14,C13,C11,C16,C6) drifted 1.3-2.5 mm after being frozen; C4 (placed near U3) was dragged ~140 mm to sit among U1's top decaps regardless of place/override/chain (a decoupler-style pass; legibility_refine=False did not stop it). It overlaps C5/C14 text.
- Chains that collide with foreign geometry declined loudly (R5 over SW1, R3 over U4) — fixed by re-spacing.
- J4 (GPIO16-29) cannot be row-aligned with U1 while J3 occupies the same column: L-wires with 5 pins falling back to labels over the connector strip.
- Baseline (no draw) build also has ERC pin_to_pin (PWR_FLAG on +3V3 vs U3 VO) in the sch_gd-only runs; the final build has none.
- Silk overlap warnings unavoidable at these pitches; reference text cannot be moved via the API.

## Schematic legibility (diagnose lex, sch_gd frame, q12 pre-final): (4,34,49,105) vs no-draw baseline (4,82,47,60): fewer HARDs, more SOFT. Remaining: label clutter at U4/USB nets, J4 strip labels, +3V3 glyph clutter over U1 (C4/C5/C14), Y1 12.7 mm from U1. See render_schematic.png / render_pcb.png (+ per-layer).

## Honest assessment
Placement expression works well for the board (exact, deterministic, fast 5 s board-only builds) and reasonably for the schematic, but the schematic needed ~12 slow iterations (2-5 min each on a loaded box) fighting recognizers and post-passes; several poses are not honoured. Cost of the board: my ring of decaps around a 0.4 mm QFN made Freerouting leave 1 open net and via DRC errors; a second placement/route iteration (blocked by the shared FR queue) would likely fix that. Result is a working, ERC-clean, parity-clean, but not DRC-clean board.
