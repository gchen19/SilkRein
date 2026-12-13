# indicator_not_anchored — Scope B NEGATIVE / decoy

## Circuit
A generic logic IC (U1) with its decoupler, plus a **power-rail indicator**:
R1 from +3V3 → LED D1 → GND. The indicator is the same series-R + LED *shape* Scope B
fans out on bq25622's STAT_DRV branch, but here neither end of R1 touches an IC pin.

## Problem class
Anti-Goodhart negative control for **Scope B** (functional sub-cluster fan-out). B's
pin_anchor trigger fires on a 2-pin R whose net joins exactly one ≥3-pin IC pin. The
indicator's R1 sits between two power nets (+3V3, LED_A) — no IC pin — so B must **not**
anchor it to U1.

## What the reference asserts
Gold places the rail indicator at the +3V3 rail (top, near the supply entry), **not**
fanned to any U1 pin. Proves B anchors on a real IC-pin motif, not on any series-R+LED.
