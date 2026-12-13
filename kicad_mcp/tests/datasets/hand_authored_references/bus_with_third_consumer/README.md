# bus_with_third_consumer — Scope E NEGATIVE / decoy

## Circuit
The signal_bus_crossing topology (MCU U1 → series-R termination R1–R4 → DAC U2,
4-bit bus D0–D3) **plus a debug header J1 that taps all four bus lines** before
termination. Each Di net therefore has three endpoints: U1 pin, R pin, and J1 pin.

## Problem class
Anti-Goodhart negative control for **Scope E** (coupled-system mirroring). E1's
detector requires each inter-cluster net to be point-to-point (one IC-A pin → one
IC-B pin, optionally via one series part, **no third consumer**). The J1 tap is the
third consumer, so E1 must **not** fire.

## What the reference asserts
Gold keeps the aligned/labeled bus (the P1 layout) — U1 is **not** merged+mirrored
onto U2. Proves E's trigger is strict, not "any pair of ICs joined by adjacent-pin
nets." If a future E implementation mirrors this fixture, the trigger is too loose.
