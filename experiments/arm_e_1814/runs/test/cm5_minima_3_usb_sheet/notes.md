# Arm E — cm5_minima_3_usb_sheet (agent layout, MCP mechanics)

## Final result

- Build: `build/cm5_minima_3_usb_sheet.kicad_sch`, render `build/cm5_minima_3_usb_sheet.png`
  (120 dpi, cropped), spec `cm5_minima_3_usb_sheet.spec.json`.
- Netlist parity: **8 / 8 matched, 0 extra** (exact).
- ERC: **no errors** (`erc_errors: {}`). The emitter auto-adds `PWR_FLAG`s
  (on +5V and on the single-member `VBUS_EN` input net), so even the
  expected `pin_not_driven` did not appear.
- All 10 `draw` entries engaged; none declined; nothing fell back to the
  generic placer. Build time 2.5 s.

## Circuit as read from the spec

USB-C port protected by a current-limited power switch: `+5V -> U701
(AP22653W6 IN/EN/OUT) -> VBUS_USB2.0 -> USB701 (A4/A9/B4/B9)`, with C701
(10u) decoupling IN, C703 (10u) + C702 (100uF polarized) on VBUS, R701
(15k) on ILIM to GND, CC1/CC2 pull-ups R703/R702 (22k) to +5V, and D701
(RCLAMP0502BA) ESD clamp on D+/D-. `VBUS_EN` and `nFault` leave the sheet.

## How I expressed the layout (10 `draw` entries)

Signal flow left -> right: +5V input and switch on the left, VBUS caps in the
middle, USB-C connector on the right; supplies up, grounds down.

| entry | what it says |
|---|---|
| `place USB701` relative to sheet, right | the connector is the right edge of the sheet |
| `place U701` left of USB701, gap 63.5, `align pin:USB701.1=U701.6` | the switch's OUT row sits on the EP (top) row, so the VBUS run and its caps live *above* the connector's data rows and never collide with D701 or the CC pull-ups |
| `place D701` left of USB701, gap 45.72, `align pin:USB701.A6=D701.1` | K1 on the D+ row, K2 two rows down; cathodes face the connector, anode/GND faces left |
| `U701.1` chain: gap 10.16, `shunt_down C701` | input decoupling hangs off IN, +5V glyph on top, GND below |
| `U701.5` chain: gap 5.08, `shunt_down R701` | ILIM set resistor straight down to GND next to the pin |
| `U701.6` chain: gap 22.86, `shunt_down C703`, gap 17.78, `shunt_down C702` | the two VBUS caps in order of size along the OUT row, spaced so the 100uF caption and the net labels fit |
| `D701.1` / `D701.2` chains: gap 5.08, `label` | force D+/D- to label rendering (see below: without this the router drew the net THROUGH the connector body) |
| `USB701.A5` chain: gap 0, `series R703`, `captions: true` | CC1 pull-up lying on the A5 row; gap 0 + captions were found by experiment (see below) |
| `USB701.B5` chain: gap 15.24, `series R702` | CC2 pull-up on the B5 row, +5V glyph at the far end |

VBUS_USB2.0 (7 members, four of them connector pins on both sides) and
USB2P.D_P/D_N (3 members each, both connector sides) cannot be wired
completely by a pose, so they are label nets by construction; `+5V` and `GND`
are glyph nets.

## Where the tools did NOT do what the spec said

1. **A pose cannot draw a wire on a net it does not wire completely.** My
   `U701.6 -> C703 -> C702` chain placed the caps exactly where asked, but the
   wire from OUT to the caps was *not* drawn: the net is the router's, and the
   router renders it as a label on every pin (OUT, C703.1, C702.1, and the four
   connector pins). The `label` step I had at the end of that chain was
   silently a no-op (the router labels every pin anyway). There is no way in
   this vocabulary to say "draw the local part of this net as a wire and label
   the remote pins" — a `to USB701.A4` would still leave 3 of 7 members
   unwired, and only ONE `to` per target part is allowed anyway.
2. **The router drew D+ through the connector body.** With no chain on D701,
   the router wired `D701.1 -> USB701.A6 -> (inside the body) -> USB701.B6`.
   The same happened in every `to USB701.A6` experiment. Ending the D701
   chains on `label` forces label rendering and removes the body-crossing
   wire; it costs a label pair on each diode pin and each connector pin.
3. **Left-facing pin labels render INTO the body.** Every router-placed label
   on a left-facing connector pin (A4, A6, A7, A9) and on `U701.3 (VBUS_EN)`
   is emitted at the pin tip as `(at x y 180) (justify left)`. The emitter's
   model assumes a 180° label extends its text to the left, but kicad-cli
   draws it to the RIGHT, over the pin and the pin name (visible at 300 dpi:
   `VBUS_USB2.0` over `VBUS`, `USB2P.D_P` over `D+`, `VBUS_EN` over `EN` with
   the auto `PWR_FLAG` on top). Right-facing labels (B side, D701 cathodes)
   are fine. Nothing in the spec reaches this: `label` chains on those pins
   engaged but changed nothing, and `override` on the USB701 place changed
   nothing. The one left-facing label that came out right was A6 in an
   experiment where the resolver happened to push it out on a 15 mm stub.
4. **A label next to a row carrying a posed resistor turned vertical and
   crossed its wire.** With R703 at gap 15.24 on the A5 row, the A6 label was
   rotated 90° on a stub and ran straight through the R703 wire; the collision
   was with the serializer's `22k` caption, not the wire. Fixed by `gap 0` plus
   `captions: true` on that chain (two experiments found it; `shunt_up`
   variants moved the problem to A7/A9 instead).
5. **`series` + GND at the far pad draws a sideways GND glyph.** R701 as a
   `series` step off ILIM got a 90°-rotated GND glyph that visually ran into
   C703's column; switched to `shunt_down`.
6. **Power pass joins nearby GND pads with a wire.** `U701.2 (GND)` was wired
   with a jog to C701's bottom pad instead of getting its own glyph. Harmless,
   left as is.
7. **The auto `PWR_FLAG` on `VBUS_EN`** sits on top of the label text. Tool
   choice, not expressible in the spec.
8. The decoupling clean-up did NOT move my caps (`role: filter` was not
   needed); all posed refs shipped where drawn.

## Iterations

- 4 main builds (`build/`), each rendered and eyeballed.
- 13 single-change experiments in `scratch/build_*` (variant helper
  `scratch/variant.py`), used to find the R703 label fix and to reject the
  `to USB701.A6` and `shunt_up` ideas. 17 builds in total, ~2.5 s each.

## Honest assessment

The block structure is right and every part is where I put it: switch and its
decoupling on the left, ILIM resistor beside its pin, VBUS caps in a row on
the output rail above the connector, ESD clamp facing the data pins, CC
pull-ups lying on their own rows with +5V at the far ends, supplies up and
grounds down, no part moved by a later pass. The mechanics are also exact:
parity 8/8, ERC clean, 2.5 s per build. What a reviewer will dislike is all
label work the tools own and the spec cannot reach: the VBUS rail from the
switch to the caps is three labels instead of a wire (so the "switch feeds
caps feeds port" story is told by name, not by line), and the four left-facing
connector labels plus VBUS_EN are drawn into the symbol body — a visible,
systematic defect that is the emitter's 180°-label convention disagreeing with
the renderer, not a layout decision. Fixing that one convention would turn
this from "clearly machine-made" into a sheet I would sign off.
