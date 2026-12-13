# Arm E: jetson_agx_thor_baseboard_dcdc_blk9 (SiC431 buck, 22 parts)

## Final result
- Netlist parity: **exact**. 13/13 partitions matched, 0 extra.
- ERC: `pin_not_connected` x2. One is the GL pins (10/11/28 are stacked on a net called
  `unconnected-…`; the no-draw baseline also had it). The other is P_GOOD (U75.14,
  single-pin net `~{VDDIN_PWR_BAD}`). See below: the chain's label on it is dropped,
  so the pin ends on a bare stub. With no chain on it, ERC goes back to 1, but the
  router's label then renders inside the IC body.
- Build: about 3–8 s per pass (the no-draw baseline took about 50–85 s).

## How the layout is expressed (`draw`, 19 entries; the generator is `mk_spec.py`)
- **U75** is left where the solver puts it. Every other part is posed relative to its pins.
- **Input bank** (C374 100n nearest, then C370–C373 22u): `place` entries in a row above
  the VIN pin (C374 is `above` U75 with its column aligned to U75.1, and each next cap is `left` of the one before).
  VCC and GND come out as glyphs, because VCC can never be claimed: VIN has four stacked pins.
- **Left control pins, a staircase.** Every down-hanging part sits beyond the ends of the rows below it, so
  nothing crosses:
  - VDRV → C376 at 20.32 mm;
  - VDD → C375 at 25.4 mm, then `to R309.2`;
  - MODE1 → R309 (`shunt_down`, `mirror x`, `drop 0`) spans MODE1 to VDD at 30.48 mm, then R310 at 35.56 mm;
  - EN → R75 `shunt_up` to VCC near the pin, with C6 and R251 at 40–46 mm.
  - All the origin-on-pad-1 passives needed `drop_mm` 5.08 (or 0 plus `mirror`) to land correctly.
- **MODE2** cannot be drawn inside the MODE1–R309–VDD loop, because the pins are 2.54 mm apart and R311's GND glyph
  has no room. So MODE2 ends on a label at the pin, and R311 is `place`d below the IC with its own label.
- **Right side:**
  - C377 is `place`d vertically on the PHASE row; PHASE uses `to`, and BOOT uses `to` with corner `vh`.
  - L8 is `series` on the SW row.
  - R312 is `place`d horizontally on the FB row. The FB chain drops R313, then `to R312.1`.
  - The OUT chain is anchored on VOUT (U75.18) and uses nested `branch`es:
    `to L8.2` (vertical up), `to R312.2` (down), then C378–C381 hanging down.
  - This claims OUT and FB outright.
- `role: filter` on every capacitor, to keep the decoupler clean-up away.

## Where the tools did not do what the spec said
1. **Left-facing net labels render into the IC body.** Labels at 180° are written with
   `justify left`, so the text runs back over the pin names. This hit MODE2 at U75.20,
   `~{VDDIN_PWR_BAD}` when the router labels it, and the SW label at L8.1, which overlaps
   the inductor. It is a serializer defect I could not avoid through the spec.
2. **A `label` on a single-pin net is dropped** (it is fully wired), so P_GOOD carries no name.
3. **SW and VCC can never be claimed**, because of the stacked pins (U75.5–9 and U75.1/2/22/26) and the rule that a `to`
   into the anchor's own part declines. The router drew SW as two labels instead of a wire.
4. **A drawn pose was silently re-routed.** Making the MODE2 resistor a horizontal `series` inside the loop, or
   widening either cap bank's pitch from 7.62 to 10.16 mm, made the fully claimed EN net ship as
   labels. One variant also had a router wire loop about 60 mm around the input bank. `layer2` still
   reported EN as owned and engaged, with no warning. Caveat: the orchestrator reported that a parallel arm
   overwrote a shared-scratchpad `run.sh` and at least one of its builds ran my spec. Some mid-run
   builds may therefore be confounded. The final build was re-run directly from this directory.
5. **Power glyphs of `place`d vertical caps** sometimes come out rotated sideways or upward (C370/C374
   GND glyphs), and the VIN pin's VCC glyph is cluttered. Glyph orientation cannot be expressed in the spec.
6. Value and reference text placement is the serializer's. With 14–28-character values there are still some
   overlaps (the input-bank values, R309/R310 refs). A wider pitch would fix them, but see item 4.
7. No entry was declined. `to` into `place`d parts (C377, R312) and into a chain-placed part (L8, R309)
   all engaged. With `override: true` on the OUT and VDD chains, none of them withdrew a net.

## Iterations
8 builds: 1 no-draw baseline and 7 with `draw`. The final spec is the first draw build's layout, reached again
after 3 unsuccessful variants.

## Honest assessment
The topology now reads like a buck-regulator drawing:
- input bank above VIN;
- a clean left-side staircase with every decoupler hanging to GND next to its pin row;
- BOOT cap across BOOT/PHASE;
- SW → L8 → an output rail with VOUT sense, the FB divider and 4 output caps, all drawn as wires.

That is far better than the no-draw baseline, where parts were scattered and nets were labels everywhere. The
remaining defects are mostly text:
- two labels render into the IC (MODE2 and the SW label on L8);
- some value strings overlap;
- awkward power glyphs around VIN and AGND/PGND.

Also, P_GOOD has lost its net name. Much of this is beyond what the grammar can express: label justification,
glyph orientation, and stacked pins blocking the claim. The pose system was fragile: changes that should have been
cosmetic, such as cap pitch, caused an unrelated drawn net to be re-routed without any diagnostic. Cost: about
75–85 minutes of agent time. Machine time was trivial, a few seconds per build.
