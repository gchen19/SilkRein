# mosfet_gate_drive — Scope B SECOND POSITIVE (active 3-terminal motif)

## Circuit
A low-side N-MOSFET gate-drive hung off one MCU GPIO pin: U1.GPIO → Rg → Q1 gate, with
Rpd pull-down on the gate; Q1 switches a load (Rs + D1) to GND. The anchor part is the
gate series-R Rg (a 2-pin R on one IC pin), but the chained companion is a **transistor**,
not an LED.

> **Symbol note:** Q1 is seeded as a 3-pin generic stand-in (`Connector_Generic:Conn_01x03`,
> the same repo convention used for the LM358-as-Conn_01x08 in opamp_inverter). Pins map
> G=1, S=2, D=3. **Swap Q1 to `Device:Q_NMOS_GSD` when hand-authoring the gold.**

## Problem class
Second positive for **Scope B**. The bq25622 STAT_DRV branch was the only B example —
and it's a series-R + LED. (That was its first wiring, with R3 on the STAT pin; the
corrected circuit has the LED on the pin and R3 at +3V3, which B does not detect.) This proves B generalizes "indicator motif" → "functional
motif anchored to one IC pin" rather than overfitting to series-R+LED.

## What the reference asserts
Gold fans the whole motif (Rg, Q1, Rpd, and the load) to the GPIO pin's side — gate fan
beside U1.GPIO, Q1 drain up to the load, source to GND — instead of stranding it. Measure
the win as a wire-tree-span drop on the GATE/GPIO net, no new lethal/HARD/wire-on-pin.
