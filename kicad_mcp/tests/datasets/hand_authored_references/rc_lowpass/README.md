# rc_lowpass

First-order RC low-pass filter — the canonical ADC anti-alias / signal-conditioning
network and the Wave-1 keystone motif. A series `Device:R` (R1) on the signal path
`V_IN -> AIN`, with a shunt `Device:C` (C1) hanging from the `AIN` node down to GND.
`U1` is a downstream ADC consumer (interface stand-in) whose input pin sits on
`AIN`, making the signal-flow direction unambiguous.

Visual convention the motif asserts (the textbook drawing): R horizontal on the
L->R signal path, the shunt C dropped vertically to a GND power symbol below the
`IN->R->AIN` node, output continuing right to the consumer:

```
   V_IN --[ R1 ]--+-- AIN -> U1
                  |
                 === C1
                  |
                 GND
```

Exercises: the `rc_lowpass` Tier-A Primitive's recognize-then-draw path — net-role
pin resolution (no hardcoded pads), `handled_nets={AIN}` only (GND handed to the
power-symbol router, never claimed), and the shunt-leg-to-GND geometry shared with
the rest of the RC/RLC filter family. Specced in
`design/greenfield/motif_library/research/rc_rlc_filters.md` §2.
