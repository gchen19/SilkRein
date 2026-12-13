# Arm E — jetson_agx_thor_baseboard_usb_hub_blk0

## Final result
- **Netlist parity: exact.** check.py reports matched 3/3 multi-member nets (+1V15, +3V3, GND), extra 0. I also checked the 8 single-pin
  USB nets by hand in `build/*.net.xml`. Each one sits on the correct cap pin (C253.1=USBSS2.RX+, C253.2=USBSS_TX_P, and so on).
- **ERC: 0 errors.** The violations list is empty. There are not even any `pin_not_driven` errors.
- Every one of the 23 `place` entries engaged as `user_pose`, with no declines and `fell_back_to_generic: []`.

## The circuit
There are 23 capacitors and no IC:
- 10 decouplers on +1V15/GND. C311 is the 22u bulk cap; the other nine are 100n.
- 9 decouplers on +3V3/GND. C312 is the 22u bulk cap.
- 4 USB SuperSpeed AC-coupling caps (C253/C255/C254/C256). Each one bridges a hub-side net (`USBSS_*`) to a port-side net (`USBSS2.*`), and every
  one of those nets has a single pin on this sheet.

## How the layout is expressed
The layout uses only `place` entries (23 in total, all with `override: true` because the `decoupler` recognizer fires on every bypass cap):
- **+1V15 bank, top row.** C311 is placed at the sheet's left with `rotation: 90`, which puts pin 2 (the rail) up and GND down. Each
  following cap is placed `right` of the previous one with `gap_mm: 17.78` and `align: pin:prev.2=this.2`, which keeps the rail pins on one row.
  The order is bulk first: C311, C86, C88, C90, C92, C95, C97, C99, C358, C100.
- **+3V3 bank, second row.** C312 is placed `below` C311 (`gap_mm: 30.48`, column-aligned on pin 1), and the rest follow as a chain like the top row.
  The order is C312, C47, C85, C87, C89, C91, C94, C96, C98.
- **USB SS AC-coupling block, right-hand column.** C253 is placed `right` of the end of the +1V15 row (`gap_mm: 50.8`), and C255, C254 and C256 are stacked
  `below` it, column-aligned on pin 2. The stack is grouped as the TX pair (P, N) and then the RX pair (P, N), with a larger gap (12.7) between the pairs than
  within a pair (7.62). All four caps are vertical (`rotation: 90`), so the hub-side label sits on top and the port-side label on the bottom.

Supplies are up and ground is down on every cap. The tools drew each rail pin as its own power glyph, and did not tie the tops together with a rail wire.

## Where the tools did not do what the spec said, or I could not express it
1. **Horizontal AC-coupling caps get unreadable labels.** My first choice was the natural signal-flow drawing: caps lying horizontal, `USBSS_*`
   on the left and `USBSS2.*` on the right. The router puts the per-pin label on the LEFT pin as `(at … 180) (justify left)`, and
   kicad-cli renders that text running to the RIGHT, straight through the cap body and the other label. It happens with both rotation 0 and 180.
   I could not fix this from the spec, so I turned the caps vertical, where the top and bottom labels read cleanly. As a result the block does not
   read left to right.
2. **Chain `label` on a single-pin net is dropped, and it breaks ERC.** As a workaround for item 1, I tried adding chains like
   `{"anchor":"C253.2","chain":[{"gap_mm":2.54},{"label":true}]}`. The pose wires the net completely (it has one member), so the label step is dropped.
   Because the net is claimed, the router no longer labels it either. The result was 8 `pin_not_connected` ERC errors with bare stubs. I reverted.
3. **PWR_FLAG placement is not mine to choose.** The flag lands on the lexicographically first member: C100 for GND and C312 for +3V3.
   - On +3V3 the flag sits coincident on top of the +3V3 arrow at C312, so two glyphs overlap.
   - On GND at C100 the flag takes the pin and the GND glyph is jogged right on an L-wire. That pushed C100's Value caption away.
     - Mid-row, the caption floated between C99 and C100 and read as belonging to either. I moved C100 to the end of the row, where it now sits
       jammed against its reference ("C100C_100n_0402").
4. **Captions are the serializer's call.** The Value text starts right at the lower pin wire of every vertical cap, touching but not crossing it.
   The USB caps' Values land about 7 mm left of the body. `captions` exists only for chain poses, not for `place`.
5. **`mirror: "x"` on a vertical `place` flips the part top to bottom.** A cap placed with rotation 90 and `mirror: "x"` came out with GND up and
   the rail down, and the PWR_FLAG was drawn above the cap. So mirror is applied in the symbol frame, not the screen frame. I reverted.
6. **Row 1 GND glyphs jogged left when the rows were close.** With a 20.32 mm row gap (and 10.16 mm pitch), row 1 got L-wired GND glyphs sitting
   under the neighbouring cap and captions sitting on wires. A 30.48 mm row gap cleared it.
- There were no declined poses and no parts moved off their pose. The decoupler clean-up did not move anything, because `override` plus `place`
  froze everything.

## Iterations
11 builds in total: 1 baseline with no `draw`, then 10 with `draw`. Of those, 2 were reverted (the label-chain attempt and the mirror attempt), and
the last one was the final rebuild. Each build took 4-9 s; none hung.

## Honest assessment
The sheet is a clean, regular grid. There are two labelled decoupling banks, bulk cap first, rail up and ground down. Next to them is a tidy column of
the four AC-coupling caps grouped into TX and RX pairs. It is ERC-clean and netlist-exact, which is a large step up from the baseline, where the
placer scattered the caps with wires crossing between them.

It does not reach what a human would draw:
- **Power:** a shared rail wire with one +1V15/+3V3 symbol per bank would be better than 19 separate glyphs.
- **USB caps:** they should lie horizontal with the signal flowing left to right. The label-justification bug makes that unreadable, and single-pin
  nets cannot be relabelled through a chain.
- **Cosmetic defects:** a stacked PWR_FLAG on +3V3, the C100 caption jammed against its reference, and Value captions touching the pin wires.

For a sheet with no IC, `place` with `align` was all the vocabulary I needed. Chains are unusable here, because every anchor is either vertical or a
single-pin net.
