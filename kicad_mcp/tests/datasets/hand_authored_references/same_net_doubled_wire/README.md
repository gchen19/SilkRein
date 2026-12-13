# same_net_doubled_wire — Scope A POSITIVE CONTROL (must stay cosmetic)

## Circuit
One IC (U1) plus three caps (C1, C2, C3) all on VCC/GND and an input pull-up R1, giving
a VCC rail with four collinear nodes. A deliberately wire-rich rail so a redundant
same-net wire and an own-body-graze wire are natural to draw.

## Problem class
Anti-Goodhart positive control for **Scope A** (lethal wire hardening). A promotes
wire-on-body and **different-net** wire-on-wire crossing to LETHAL, but explicitly
**exempts** (a) a wire through its **own** connected body and (b) a **same-net** doubled
wire. This fixture pins down the over-flag failure mode.

## What the reference asserts
HAND-AUTHOR the gold to deliberately include (1) a doubled same-net VCC wire across the
collinear rail and (2) a wire grazing a cap's own body — then assert A scores **both
cosmetic, not lethal**. If A flags either, its lethal promotion is over-eager and would
make the gate unusable on legitimate layouts.
