# rc_highpass

First-order RC high-pass / AC-coupling filter — the symmetric twin of `rc_lowpass`
with R and C swapped. A series `Device:C` (C1) on the signal path `V_IN -> AC_OUT`,
with a shunt `Device:R` (R1) hanging from the `AC_OUT` node down to GND (sets the
DC operating point / input bias to ground). `U1` is a downstream consumer
(comparator/amp input stand-in) whose input pin sits on `AC_OUT`, making the
signal-flow direction unambiguous.

Visual convention the motif asserts (the textbook drawing): C horizontal on the
L->R signal path, the shunt R dropped vertically to a GND power symbol below the
`IN->C->AC_OUT` node, output continuing right to the consumer:

```
   V_IN --[ C1 ]--+-- AC_OUT -> U1
                  |
                [ R1 ]
                  |
                 GND
```

Exercises: the `rc_highpass` Tier-A Primitive's recognize-then-draw path — net-role
pin resolution (no hardcoded pads), `handled_nets={AC_OUT}` only (GND handed to the
power-symbol router, never claimed), and the series-cap / shunt-leg-to-GND geometry
shared with the rest of the RC/RLC filter family. The key recognizer separator from
a decap is that the series C must straddle TWO signal nets (a cap with a pin on a
rail/GND is a decoupler's job). Specced in
`design/greenfield/motif_library/research/rc_rlc_filters.md` §3.
