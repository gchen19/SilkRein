# crystal_load_caps — tight critical-placement grouping

## Circuit

Tiny MCU + 12 MHz crystal + two 22 pF load caps + VCC decoupler.
5 parts.

```
              ┌────[U1]────┐
              │  GENERIC   │
       VCC─C─1│            │
              │            │
      XTAL1─5 │            │8─GND
      XTAL2─6 │            │
              └────────────┘
                     │
              ┌─[Y1 12MHz]─┐
              │             │
      ┌──Cl1──┘             └──Cl2──┐
      │                              │
     GND                            GND
```

## Algorithm gap exercised

**Critical-placement: 3 components in a tight cluster.** The
crystal-with-load-caps motif is a classic PCB layout rule:
the crystal must sit RIGHT NEXT to the MCU's OSC pins, with
the load caps directly on each leg. On a real board this is a
millimetre-scale constraint (parasitic capacitance matters); on
the schematic, this 3-cap-1-xtal group must visually read as
one self-contained block.

The autoplacer's current acceptance gate optimises HPWL across
the whole cluster — so a move that takes Cl1 a few mm farther
from Y1 (but a few mm CLOSER to the VCC rail) might reduce HPWL
slightly and be accepted. Visually that breaks the
"oscillator cluster" pattern even though the lex tuple agrees.

The hand-wired `hand_wired.kicad_sch` asserts:

1. **Y1 right next to U1's OSC pins** — separated by one stub
   length, no more.
2. **Cl1 directly below Y1.pin1**, Cl2 directly below Y1.pin2.
   The three parts form a tight T or H shape.
3. **GND symbols on Cl1 and Cl2 pointing straight down** —
   parallel, aligned vertically.
4. **Cvcc visibly separated** from the oscillator cluster on the
   opposite side of U1, so the oscillator's tight grouping
   reads as intentional.

## What I'd look for in the autoplacer's output

- Y1 ANYWHERE other than touching U1's pin 5/6 area
  (regardless of how short the wire is).
- Cl1 and Cl2 at different Y positions (they should be at the
  SAME Y for a clean appearance).
- Cvcc accidentally grouped with the oscillator caps because
  they're all on the same cluster (Cvcc belongs separately —
  shouldn't be styled "next to a load cap").

## What the fix would look like

A "critical-placement-group" annotation per fixture would let
the placer know "these N parts MUST be within R mm of each
other". Or: heuristically detect the pattern (one passive
component bridging two pins of the same chip + two more
passives each from one pin to GND = oscillator) and tighten
those parts in the autoplacer's acceptance gate.

Without explicit critical-group support, the autoplacer needs
a way to recognise that "moving Y1 even 1 mm away from U1's
pin 5 is qualitatively worse than moving Rin 10 mm away from
U1's pin 2." HPWL doesn't capture this — the user's intent does.
