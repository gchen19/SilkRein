# opamp_inverting

Inverting op-amp amplifier (research note
`design/greenfield/motif_library/research/opamp_circuits.md` Rank 2 — "the W1
anchor case").

**Circuit:** a real `Amplifier_Operational:LM358` dual op-amp wired as a
single-stage inverting amplifier. `Rin` carries the signal `V_IN` into the
inverting input (`-IN`, the virtual-ground node `NINV`); `Rf` bridges `OUT` back
to `-IN` (the feedback); `+IN` is tied to `GND` (the reference). `V+`/`V-` come
from the shared supply unit (unit 3) with `Cvp`/`Cvn` bypass caps. Gain
`= -Rf/Rin = -10`.

**Problem class — the W1 wire-vs-label decision.** The `Rf` feedback path from
`OUT` to `-IN` is a short loop the generic router is tempted to "give up to a
label", grazing the op-amp body. This motif instead OWNS the `OUT`/`NINV` nets
(`handled_nets`) and DRAWS them as wires.

**Visual convention the motif asserts:**
- The gate is **vertically mirrored** (`mirror="x"`): KiCad draws op-amps
  `+IN`-up / `-IN`-down, so the mirror puts `-IN` on top where the feedback
  belongs.
- `Rf` sits **above** the body, drawn as a `⊓` wire from `OUT` (right) up, over,
  and back down to `-IN` (top-left).
- `Rin` flows **left-to-right** into `-IN` on the upper input row; `V_IN` enters
  from the far left.
- `+IN` drops to a `GND` glyph below-left; `OUT` exits right.

Pins are resolved by ROLE (`pin_name`/`pin_type`), never pad number. `GND`, `V+`
and `V-` are never claimed — they are left to the power-symbol router (claiming
`GND` would regress ERC `power_pin_not_driven`).
