# regulator_with_fb_and_indicator — P2 COMPOSITION (B × C × E)

## Circuit
An adjustable regulator U1 (1=VIN, 2=GND, 3=EN, 4=FB, 5=PG, 6=VOUT) with **three
competing placement pressures on the same right edge**:
- input cap bank C1/C2 (VIN) + output cap bank C3/C4 (VOUT) — must fan out, not pile (**C**);
- a feedback divider Rfb1/Rfb2 tapping FB — a functional motif anchored to one IC pin (**B**);
- a power-good indicator Rpg + D1 off PG — a series-R + LED motif (**B**).

## Problem class
The composition / interaction case the scope docs only ever see **accidentally** on
bq25622. The cap fan-out (C) and the two functional fans (B) all want outboard lanes on
the same side, so the **lex-monotone gate is tested under genuine competition**: does
fanning the cap bank shove the FB divider into a wire crossing?

## What the reference asserts
Gold: input caps left of VIN, output caps fanned right of VOUT, FB divider stacked at the
FB pin, PG indicator below — all non-overlapping (bodies **and** captions), no wire-on-body,
no crossing. Run B+C together and re-measure this fixture as one unit (the doc's bq
instruction). If any single-scope fix regresses another here, the composition is unsafe.
