# i2c_bidir_ports — Scope D SECOND POSITIVE (bidirectional + port classes)

## Circuit
An I²C peripheral U1 with pull-ups: VDD (power in), GND, SDA + SCL (bidirectional, each
pulled to +3V3), and INT (open-drain output, pulled to +3V3). SDA/SCL/INT/+3V3 are the
external-interface nets that leave the sheet.

## Problem class
Second positive for **Scope D** (port-intent labels). opamp_inverter has clean OUT-vs-IN
direction; this fixture stresses the ambiguous cases D3 must get right: SDA/SCL are
**bidirectional** (must emit a bidir port shape, not a guessed in/out), INT is an
**output**, and VDD/+3V3 is a **power** port (a different class from a signal port).

## What the reference asserts
Gold emits SDA, SCL, INT, and the supply as readable boundary ports de-crowded off the
IC pins, each with the correct **direction** (bidir / out) and **class** (signal vs
power) derived from pin electrical type — none dropped. Proves D distinguishes port
direction AND class, not just in-vs-out on a clean opamp.
