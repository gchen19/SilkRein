# Arm E — royalblue54l_feather_debugger_sheet

## Final result
- Netlist parity: **22/22 matched, 0 extra** (exact).
- ERC: **0 errors** (`erc_errors: {}`), including no `pin_not_driven`.
- One deterministic `check.py` pass takes 13–25 s. The no-`draw` baseline took 115 s.
- All 29 `draw` entries engaged. Nothing was declined, and nothing fell back to the generic placer (`fell_back_to_generic: []`).

## How the layout is expressed (29 `draw` entries, all `override: true`)
The nRF52833 (U5) is the centre of the sheet, and every other part is placed relative to it.
- **USB input, top-left.** J3 sits left of U5 (`gap 63.5`), with its D- row aligned to U5.D- (`pin:U5.12=J3.A7`).
  - The TPD3E001 (U3) is right of J3 and mirrored, so its VBUS pin faces outward. Its IO2 is on J3's VBUS row.
  - TP6 is at J3's CC pins.
  - TP8, TP7 and TP5 sit in a row above J3.
- **Crystal, left of U5 at the XC rows.**
  - Y2 is aligned to XC2 (`pin:U5.29=Y2.3`).
  - C18 is a `shunt_down` off Y2.1.
  - The XC2 leg is a chain `U5.29 → gap → shunt_down C20 → to Y2.3`. It claims the net and draws it completely.
- **VBUS decoupling, above U5.** C7 is rotated 90° and aligned over VDDH. Its chain is `C7.1 → branch[[to U5.9],[to U5.10]]`, which claims the VBUS net and draws it over the top of the VDD/DCC pins.
- **nRF52_VDD bank.** C10, C15, C16, C17, R1 and TP9 form a row above-right of U5, at a 13.97 mm pitch so their rail labels don't collide.
- **DEC pins.** Four chains off U5's right side form a staircase: C23 on DECUSB at 5.08 mm, C22 on DEC4 at 12.7 mm (with `drop_mm 7.62` so it lands on the DEC6 row), C21 on DEC3 at 20.32 mm, and C19 on DEC1 at 27.94 mm. Each cap sits next to the pin it serves, and the GND glyphs step down.
- **Debugger's own SWD port.** J8 is right of U5, with its rows aligned to U5's SWD pins. TP10, TP11 and TP12 are in a row to J8's right.
- **Level shifter.** TXB0106 (U6) is below U5, aligned so its A-pin tips share a column with U5's left pin tips (`pin:U5.32=U6.7`).
  - U5 lists the TRG pins top-down in the reverse of U6's A-pin order. This placement turns that into a nested C-shape: the SWDCLK, SWDIO, TX and RX nets are drawn wires with **0 crossings**.
  - U6's B outputs (the sheet's target interface) face right.
  - C25 and C24 sit to the right of U6's top pins.
  - R8, the RESET pull-up, is left of U6 on the OE row.
- Every capacitor has `"role": "filter"`, which keeps the decoupler clean-up from re-spacing them.

## Where the tools did not do what the spec said
1. **Labels on left-facing pins render into the symbol body.** The serializer writes `(label … (at x y 180) (justify left))`, and the renderer draws that text to the right, across the pin and body. Affected: U5 D+/D-, the U3 IO pins, and J8's pins when it was mirrored. I laid parts out to avoid label-rendered nets on left-facing pins, and J8 is unmirrored for this reason.
2. **No wire reached a TestPoint.** Every TP net fell back to labels (`label_fallback_unroutable … OVERLAPS`): USB.CC2 (a 2-pin net) and the three J8 SWD nets. It didn't matter where I put the TP: on the wire row, beside it, or offset with its pin facing the wire. So the J8 and TP nets are all labels.
3. **Fanout above 3 always becomes labels.** This applies to D+/D- (5 members), USB.VBUS (6) and nRF52_VDD (15), whatever the placement.
4. **The TRG_~RESET net could not be drawn with R8 on it.** With U5's pin order, R8 cannot join the nested RESET lane without crossing at least 2 other lanes. Every attempt was demoted by the `crossing_trunk` cleaner (for example "6 crossings → 3 pin labels").
   - Final: RESET ships as labels. At U5.34 and U6.5 the label slide turned them vertical; the one at U5.34 runs over the no-connect X marks of pins 17–31.
   - An intermediate build (b2) was worse. The router drew RESET along U5's and U6's body edges, which read as false connectivity.
5. **The router's VBUS route was misleading until I posed it.** Unposed, the router joined VBUS (pin 10) and VDDH (pin 9) with a wire along the U5 body top edge, through the roots of the VDD and DCC pins. That looks like a short. The `C7` branch chain fixed it.
6. **The DEC4 and DEC6 pair.** When C22 was anchored on DEC6, the router joined DEC4 to it with a redundant closed loop. Anchoring on DEC4 with `drop_mm` gives a simple T instead.
7. **SWDCLK only stays a wire just under the span limit.** It is a wire only while its span stays below the 80 mm label threshold, which is why U6's gap to U5 is 5.08 mm. At a 10.16 mm gap it became labels.
8. **Things I could not express.** There is no way to place a label myself or choose its direction, and no way to position reference/value text for `place` entries: `captions` only applies to chains, so TP ref/value text sits where the serializer puts it. The "one `to` per target part" rule forced the XC2 chain to be anchored on U5 rather than on Y2. However, the two `to`s into U5 inside the *same* chain's `branch` did work.
9. **Remaining text overlap.** The nRF52_VDD label on U5.VDD runs across the DCC no-connect mark and the VDDH stub.

## Build iterations
7 builds in total: 1 baseline with no `draw`, then 6 with a `draw` list (b1–b6). There were also 2 diagnostic runs of `run_on_spec` to read the `wire_label`, `routing` and `crossing_trunk` records. No lever search, `refine_region` or `lever_budget` was used.

## Honest assessment
The layout reads as functional blocks:
- USB and ESD at top-left, with the crystal next to XC1/XC2.
- The VBUS cap drawn onto its pins.
- A tidy DEC-cap staircase on the right.
- A rail-cap bank above U5, with supplies up and grounds down.
- The SWD programming header on the right.
- The level shifter below U5, fed by four nested, crossing-free wires, with its target outputs exiting right.

Compared with the baseline, where every cap was turned sideways and scattered and U6, J8, Y2 and the TPs were dropped wherever, it is much more reviewable. It is ERC-clean and netlist-exact.

The weak spots are mostly tool limits:
- Fanout rules and the unroutable TestPoints force a lot of labels.
- Left-facing labels render into the symbol body (U5 D+/D-, U3).
- The RESET net is labels, and its vertical label crosses U5's no-connect marks.
- TP reference/value text is cluttered.
- A large blank area in the middle-right between U5 and J8 comes from keeping J8's labels clear.

An engineer would find the sheet understandable but label-heavy.

Cost: about 75 minutes of agent time and 6 layout builds of about 20 s each. Most of the effort went into learning what the router does rather than into placement itself: the TestPoint limit, the left-label rendering, and the crossing-trunk demotion are not documented in `draw_grammar.md`.
