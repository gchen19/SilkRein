# Arm E notes — solar_charger_mcu_touch_display_gdey0213b74_t11_blk2

15-part STM32L451 MCU sheet: SWD header (J4) with four 22 Ω series resistors,
NRST reset network (C40, R32, SW1, R18), PC13 user button (R33 pull-up, SW2),
status LED (R31, D7), BOOT0 test point (TP8), 1 µF decoupler (C39).

## Final parity and ERC

- Netlist parity: **exact** — `matched 15 / total 15 / extra 0`.
- ERC: **no errors** (`erc_errors: {}`). The report `check.py` writes
  (`build/*.erc.json`) is run with `included_severities: ["error"]` and its
  violations list is empty; warnings (e.g. `pin_not_driven` on the off-sheet
  nets) are not captured in it, so I make no claim about them.
- Build: one deterministic pass, ~4 s (the no-`draw` baseline took ~30 s —
  posed nets skip the router).
- `layer2`: all 10 `draw` entries engaged, none declined, nothing fell back
  to the generic placer. Pose-owned refs: U1, J4, C39, TP8 (placements);
  C40/R18/R32/SW1 (MCU_RESET + Net-(R32-Pad1)); R33/SW2 (Net-(U1-PC13));
  D7/R31 (Net-(D7-K) + Net-(U1-PB2)); R20, R19, R21 (the three J4 nets).
- Spec invariants checked against the sealed original: `nets`,
  `_lib_symbols` and `parts` byte-identical except for `"role": "filter"`
  added on C39 and C40 (a hidden property; parity unaffected).

## How the layout is expressed (`draw`, 10 entries)

Every part's position is a decision in the spec; nothing is left to the
automatic placer.

| part(s) | entry |
|---|---|
| U1 | `place` relative to the sheet, **`mirror: "y"`** (see below for why) |
| J4 | `place` left of U1, gap 38.1, `align pin:U1.34=J4.2` (SWDIO rows level), native orientation so its pins face the MCU |
| C39 | `place` above U1, gap 15.24, `align pin:U1.9=C39.1` (VDDA's column, directly over the VDD cluster) |
| TP8 | `place` right of U1, gap 2.54, `align pin:U1.44=TP8.1`, rotation 270 (pin points at PH3/BOOT0) |
| C40, R18, R32, SW1 | chain on `U1.7` (NRST): gap 15.24 → `shunt_up R18` (to the header's ~RESET net) → `shunt_down C40` (to GND) → `series R32` → `series SW1` (to GND) |
| R33, SW2 | chain on `U1.2` (PC13): gap 10.16 → `shunt_up R33` (pull-up to +3V0) → gap 55.88 → `shunt_down SW2` (button to GND) |
| R31, D7 | chain on `U1.20` (PB2): gap 22.86 → `series R31` → `series D7` (anode to +3V0) |
| R20, R19, R21 | chains on `J4.2` / `J4.4` / `J4.6`: `series R` → `label` (SWDIO / SWCLK / SWO); gaps staggered 11.43 / 3.81 / 3.81 so the three value captions have room |

Intent: MCU centre, debug header on the left (signal flow left → right into
the MCU), all MCU-side sub-circuits on the right bank next to the pin they
hang off, supplies up (R18 and R33 point up, C39 above the VDD pins) and
grounds down (C40, SW1, SW2, the VSS pins).

## Where the tools did NOT do what the spec said

1. **Left-facing pin labels are broken in this checkout — the single
   biggest effect on the sheet, and the reason U1 is mirrored.** Measured
   on three builds (no-`draw` baseline, U1 pinned at the sheet's left edge,
   and my iteration 1): the router emits labels on pins that face −X as
   `(at x y 180) (justify left)`, which KiCad draws extending *right*, into
   the symbol body over the pin names; where its own occupancy model sees a
   collision it falls back to a stub plus a vertical (`rot 90`) label, and
   these stagger and overlap each other. Pins facing +X get correct
   `rot 0 / justify left` labels. Nothing in the `draw` vocabulary fixes
   this; it can only be *confined*. So I mirrored U1 through `place` so the
   bank that carries every sub-circuit on this sheet (PB/NRST/PC13/PH3) faces
   right and is clean, and the label-only PA bank (16 off-sheet nets,
   SWDIO/SWCLK among them) takes the damage on the left. That bank is the
   obvious defect in the final render: a mix of vertical staggered labels
   (PA0–PA5, PA8–PA10, PA13–PA15) and labels drawn into the body
   (PA6/PA7 TPS61235P_*, PA11/PA12 TPS25810_FAULT_N/LD_DET_N).
2. **The per-part `mirror` field on U1 was ignored** (experiment A: same
   orientation as unmirrored). Only `place … "mirror": "y"` took effect.
3. **MCU_RESET with R18 off the chain got four labels.** In iteration 1,
   R18 lived on the J4 side (`J4.10 → R18 → label`), so MCU_RESET was only
   *touched* by the NRST chain; the router kept my wires but sprinkled
   MCU_RESET labels on the wire (two), on the NRST pin tip (vertical) and at
   R18. Moving R18 onto the NRST chain as `shunt_up` made the net fully
   posed and the labels vanished; the price is the auto-named
   `Net-(J4-~{RESET})` label at R18's top and at J4.10.
4. **`label` steps on a −X axis come out vertical.** Iteration 1 had J4
   mirrored on the right with chains running left; the chain-end labels
   SWDIO/SWCLK/SWO/MCU_RESET were all emitted `rot 90` (reading upward
   beside the resistors). Same root cause as (1). Flipping the block so the
   chains run +X fixed it.
5. **Power-glyph orientation is the power pass's, not mine.** The GND glyph
   at SW1's far end and the +3V0 glyph at D7's anode are drawn sideways
   (horizontal series ends). Legible, but not what I would draw.
6. **Caption placement is the serializer's.** R32's value "22" sits beside
   C40 rather than under R32; R21's "22" sits ~9 mm below its body; the U1
   reference text lands on the PB2 pin. Staggering the SWD resistor gaps
   recovered R19/R20's captions; the rest I could not express.
7. Nothing was moved by the decoupling clean-up (C39/C40 carry
   `role: filter`), and no pose drifted: every entry reports engaged with its
   own refs.

Things I chose not to do: wire SWDIO with the one permitted `to U1.34`
(iteration 2 did; it worked, but the vertical PA13–PA15 labels then ran
across the wire, so iteration 3 uses a label like its siblings); wire
SWCLK as well (a second `to` into U1 withdraws the first; and SWCLK/SWDIO
are in opposite order on U1 and J4, so straight wires would cross).

## Build iterations

3 real builds of the fixture spec (plus one no-`draw` baseline and two
diagnostic builds, `exp_a` mirrored-field and `exp_b` sheet-left, used only
to learn the label behaviour; all scratch is inside this directory —
`baseline/`, `exp_a/`, `exp_b/`, `build_iter*.log`, `build/iter*_hi.png`,
and `set_draw.py`, the injector that writes the `draw` list into the spec).

1. U1 unmirrored, J4 mirrored on the right, R18 on the J4 chain → parity
   exact, ERC clean, all engaged; render: left bank garbled, four MCU_RESET
   labels, vertical chain-end labels.
2. U1 mirrored via `place`, J4 native on the left, R18 on the NRST chain,
   SWDIO via `to` → clean right bank; SW2's GND glyph collided with the
   LED's +3V0 glyph (both ~52 mm out, PC13→PB2 pitch = 15.24 mm = SW2 span +
   glyph); SWD captions shoved away.
3. SW2 pushed to 66 mm, SWD gaps staggered, SWDIO → label → final.

## Honest assessment

The right two-thirds of the sheet is what I wanted: three recognisable
blocks (reset, button, LED) hanging off the pins they serve, pull-ups up,
grounds down, no overlapping text on that side, a header block on the left
whose resistors point at the MCU, and the decoupler over the VDD pins. ERC
and parity are exact, nothing declined, and the build is fast because every
posed net skipped the router. The sheet is nevertheless not one I would
hand to a reviewer as finished, because of the PA bank: sixteen off-sheet
labels on left-facing pins are rendered by the tool layer either into the
symbol body or as overlapping vertical text, and the `draw` grammar has no
word for "put a horizontal label on this pin". The layout decision that
mattered most (mirroring U1) was made *around* that defect rather than for
the circuit's sake. Smaller residuals — sideways power glyphs, a few
captions placed away from their bodies, the auto-named `Net-(J4-~{RESET})`
label — are also the tool's, not the spec's. Cost: about 45 minutes, three
spec iterations plus three diagnostic builds, each build well under 30 s.
