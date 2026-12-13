# mcu_quad_decoupling — Y-aware decoupler placement

## Circuit

9 parts: one 32-pin chip with 4 Vcc pins distributed at different
Y positions, one 100 nF decoupler PER Vcc pin, one bulk 10 µF, two
pullup resistors.

```
        U1 (32-pin chip — Vcc pins at lib-y 4, 12, 20, 28)
         ┌──────────────┐
   nRST─2┤              │
   VCC─ 4├── C1 ←── one cap PER Vcc pin
   VCC─12├── C2          AT its own Y
   VCC─20├── C3
   VCC─28├── C4
         │              │
         └──────────────┘
```

## Algorithm gap exercised

**`snap_decouplers_to_consumers` (K11) is Y-blind.** Today's
behaviour:

```python
positions[dref][0] = cx + offset_x
positions[dref][1] = cy + sib_idx * SIBLING_GAP   # cy = consumer.y
```

`cy` is the consumer's BODY Y, not the specific Vcc pin's Y.
Every decoupler on VDD ends up stacked vertically near the
consumer's CENTRE, regardless of which Vcc pin it's actually
bypassing. On bq25622_charger this didn't surface because all
the VBUS decouplers happen to share a single pin (pin 18). Here
the VDD net has FOUR consumer pins at Y=87.4, 107.7, 128.0,
148.3 (lib spacing 2.54 × multipliers), and K11 puts all four
caps at the same Y.

The hand-wired `hand_wired.kicad_sch` asserts:

1. **C1 at U1.pin 4's Y** (top of the chip).
2. **C2 at U1.pin 12's Y.**
3. **C3 at U1.pin 20's Y.**
4. **C4 at U1.pin 28's Y** (bottom).
5. **Each cap's wire to its Vcc pin is short and horizontal.**
6. **Cbulk grouped with one of the caps** (typically the
   top-most Vcc, conventionally where the regulator's output
   enters).
7. **GND symbols below each cap**, all on the same Y line where
   geometry allows.

## What I'd look for in the autoplacer's output

- All 4 caps stacked at one Y (the K11 stack-east-of-consumer
  failure).
- C1-C4 spread across X instead of being at the SAME X column
  next to U1 pin row (decouplers should be tight along the chip
  edge).
- Bulk cap at the same Y as one of the 100 nF caps (good) vs
  off in a corner (bad).

## What the fix would look like

K11 currently consumes only `consumer.x, consumer.y`. The Y-aware
version takes the SPECIFIC pin tip — for each decoupler ref,
look at which pin of the consumer this cap shares a net with,
and snap the cap's Y to that pin's world Y. This requires
threading pad info into `snap_decouplers_to_consumers` (currently
it only sees the consumer's ref).
