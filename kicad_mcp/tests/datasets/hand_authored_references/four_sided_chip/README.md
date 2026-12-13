# four_sided_chip — pins on all 4 sides, rotation handling

## Circuit

Synthetic 16-pin QFN with 4 pins per side (a 10 × 10 mm body
with pin tips at ±7.62 mm from the body centre). Each cardinal
side has one Vcc + one GND pin. 7 parts.

```
                  ┌─ Pin 10 (Vcc_T) ↑
         12 11 10  9     Pin 11 (Gnd_T) ↑
          │  │  │  │
        ┌─┴──┴──┴──┴─┐
   13 ──┤            ├── 8                ← Right side
   14 ──┤            ├── 7  Pin 6  (Vcc_R)
   15 ──┤    U1      ├── 6  Pin 7  (Gnd_R)
   16 ──┤            ├── 5
        └─┬──┬──┬──┬─┘
          │  │  │  │
          1  2  3  4
        Pin 3 (Vcc_B)
        Pin 2 (Gnd_B)
```

Plus four 100 nF decouplers, one per side, each rotated so pin 1
(positive) faces the chip's Vcc pin and pin 2 (GND triangle)
faces outward. Two pullup resistors on bottom-side IO pins.

## Algorithm gap exercised

**Rotation handling.** Today's `snap_decouplers_to_consumers`
sets `offset_x = consumer_half_w + dec_half_w + 6` and puts EVERY
decoupler east of the consumer regardless of which Vcc pin it
bypasses. With a 4-sided chip this means:

- The bottom-side decoupler (should rotate 0° and sit BELOW the
  chip on its Vcc_B pin) gets placed east instead, with
  rotation 0° — its top pin faces UP, away from the Vcc_B pin
  it should bypass.
- The right-side decoupler (placement east of chip is correct,
  but rotation should be 270° so the cap lies HORIZONTALLY
  with pin 1 facing the chip) keeps rotation 0° — the cap is
  vertical, taking up 5 mm of vertical space along the pin
  column.
- Top-side decoupler gets placed east with rotation 0°.
- Left-side decoupler same problem.

End result: 4 decouplers all stacked east of the chip in the
same vertical column, with the same rotation, and 3 of the 4 are
not actually next to their bypass pin.

The hand-wired `hand_wired.kicad_sch` asserts:

1. **C1 below the chip**, rotation 0°. Pin 1 ↑ to Vcc_B (U1.pin
   3); pin 2 ↓ with GND symbol.
2. **C2 right of the chip**, rotation 270° (horizontal). Pin 1 ←
   toward Vcc_R (U1.pin 6).
3. **C3 above the chip**, rotation 180° (vertical, inverted). Pin
   1 ↓ toward Vcc_T (U1.pin 10).
4. **C4 left of the chip**, rotation 90° (horizontal). Pin 1 →
   toward Vcc_L (U1.pin 15).
5. **Each cap's GND symbol points AWAY from the chip** (outward).
6. **R1, R2 on the bottom side** flanking C1 — placement
   consistent with their bottom-side pins.

## What I'd look for in the autoplacer's output

- All four decouplers east of the chip (current K11 default).
- All four decouplers with rotation 0° (the autoplacer's
  `_ROTATIONS_FOR_PASSIVES = (0, 90)` allows rotation but only
  via the `rotate` move, which is rarely picked).
- C2-C4 missing their intended pin attachment entirely (the
  cap is far from Vcc_R / Vcc_T / Vcc_L).

## What the fix would look like

`snap_decouplers_to_consumers` needs three pieces of information
for each decoupler:

1. **Which specific consumer pin this cap bypasses** (via the
   shared net's pin on the consumer).
2. **The pin's outward direction** in world coords (already
   computed by `pin_outward_unit`).
3. **The required cap rotation** so the cap's pin 1 (positive)
   aligns with the Vcc pin and pin 2 (GND triangle) faces
   outward.

With these, K11 places each cap at `pin_tip + outward × (cap
half + proximity)` and rotates the cap so it sits perpendicular
or parallel to the body edge as appropriate. The autoplacer's
rotate move then has a sensible starting point to refine from.

## Symbol note

The 16-pin QFN symbol is **synthetic** — generated programmatically
and embedded inline in `spec.json` under `_lib_symbols`. This
keeps the fixture self-contained (no dependency on a host KiCad
library installation). The symbol has the standard QFN
counter-clockwise pin numbering starting at the bottom-left.
