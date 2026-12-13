# Arm E — tinytapeout_demo_root_blk3 (10 parts)

## Final parity and ERC

- Netlist parity: **matched 6 / total 6, extra 0** — exact (build2.log).
- ERC error kinds: **{}** (none). No `pin_not_driven` even though +5V/+1V8/+3V3/GND
  are driven elsewhere in the full design — the emitter added `PWR_FLAG`s, and it
  put a no-connect on X1 pin 1 (Tri-State), which is in no net.
- Build time: 1.6 s (one deterministic pass). No hang.
- `layer2`: all 10 `user_pose` entries engaged, `fell_back_to_generic: []`,
  nothing declined. Two library recognizers fired but neither re-placed a posed
  part, so no `override` was needed.

## How the layout was expressed

The sheet is two functional blocks: a 20 MHz oscillator with its decoupler, and
four LED indicator legs (three rail indicators on +5V / +3V3 / +1V8 and one
gpio-driven LED). Every part is positioned by a top-level `place` entry (10
entries, one per ref); no chains, no per-part `rotation_deg` / `role`.

- `X1` — `relative_to: sheet`, `side: left`, rotation 0. Pin 4 (VDD) is up,
  pin 2 (GND) down, OUT (pin 3, `xclk`) faces right, so the one signal leaves
  the block left-to-right.
- `C28` — left of X1, gap 10.16, rotation 180 so pin 2 (+3V3) is up and pin 1
  (GND) is down, mirroring X1's own VDD/GND orientation. Decoupler sits beside
  the part it serves.
- `D1..D4` — a row to the right of X1 (gaps 15.24 / 15.24 / 15.24 / 20.32),
  rotation 90 so the anode (pin 2) is up and the cathode (pin 1) down; each
  aligned on the previous LED's cathode row (`align: pin:Dn.1=Dn+1.1`).
- `R15/R17/R18/R19` — each `above` its LED with gap 5.08 and
  `align: pin:Dn.2=Rx.2` so resistor pin 2 and LED anode share a column; the
  router draws the two-member net as a straight vertical wire. Pin 1 (the rail)
  is natively up, so the supply glyph lands on top.

Result: rail glyph at top → R → LED (pointing down) → GND glyph (or the `gpio`
label on D4) at the bottom, four parallel columns; the gpio LED gets a wider gap
to read as its own block.

## Where the tools did not do what the spec said / could not express

- Nothing was declined and nothing moved. The decoupling-cap clean-up did not
  disturb C28 (no `role` needed on this sheet).
- **X1's Value caption "20MHz"** is placed hard against the no-connect pin 1,
  reading almost like a net name on the Tri-State input. There is no per-part
  caption field (`captions` exists only on chain entries; the only per-part keys
  the authoring layer reads are `rotation_deg`, `mirror`, `role`), so this is
  the serializer's decision and not expressible from the spec.
- **D4's Value "Yellow"** cannot go below D4 because the `gpio` label takes that
  slot; the serializer puts it to the LED's left. At a 15.24 gap it sat between
  D3 and D4 and read as D3's value — fixed by widening the D3→D4 gap to 20.32,
  but that is a work-around, not control of the caption.
- PWR_FLAG glyphs appear on +5V, +1V8 and on X1's +3V3/GND pins with short
  stub wires. Correct for ERC, slightly noisy; not controllable from the spec.
- The `place` `gap_mm` is between ink boxes including pin tips, so the visual
  X1→D1 distance is larger than the number suggests (pin 3 + `xclk` label).

## Build iterations

2 builds (build1.log, build2.log). Build 1 was already parity-exact and
ERC-clean; build 2 only changed two gaps (D1 20.32→15.24, D4 15.24→20.32) for
caption legibility.

## Honest assessment

For a sheet this simple the `place` vocabulary was enough to dictate the entire
layout in one pass: every pose engaged, nothing drifted, and the router drew
every wire I wanted (the four R→LED stubs) and labelled/glyphed the rest. The
mechanics cost about 2 s per build; the human cost was ~20 minutes, most of it
checking the pin-geometry conventions (which LED pin is the anode, which way
`rotation: 90` turns it) from the render rather than from documentation. The
drawing is what an engineer would expect — supplies up, grounds down, columns
of R+LED, oscillator block separate with its decoupler — but the layer I could
not reach is captions: two of the three residual legibility nits (20MHz on the
NC pin, Yellow displaced by the gpio label) are text placement, and the spec
has no handle for it. If the judges mark captions, those are the points this
arm loses.
