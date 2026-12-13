# opamp_inverter — feedback wire vs label

## Circuit

Inverting amplifier. 5 parts:

- **U1** — LM358 (one half).
- **Rin** — input resistor, V_IN → −IN.
- **Rf** — feedback resistor, OUT → −IN.
- **Cvp, Cvn** — supply bypass on V+ / V-.

Gain = `−Rf / Rin = −10`.

## Algorithm gap exercised

**Feedback as wire, not label.** The Rf resistor is a 2-pin
net connecting U1.pin 1 (OUT) directly to U1.pin 2 (−IN).
Visually this should be a SHORT WIRE drawn above the op-amp,
making the feedback loop obvious at a glance:

```
        ┌───[ Rf ]───┐
        │            │
  Vin──[Rin]──┤−     ├──OUT
              │ U1   │
        GND──┤+      │
              └──────┘
```

The current emitter's give-up-to-label fallback can fire on this
path when the L-route briefly grazes U1's body bbox — even though
a clean wire IS available with a small offset. The result is
`OUT` and `NINV` as labels at each pin instead of a drawn wire,
hiding the feedback topology.

The hand-wired `hand_wired.kicad_sch` asserts:

1. **Rf drawn as a real wire**, not labels.
2. **Wire routed over the top of U1**, with the wire visible
   above the body.
3. **Rin perpendicular to Rf**, input flowing in from the left.
4. **Cvp / Cvn close to V+ / V- pins** with GND symbols pointing
   away from the chip.

## What I'd look for in the autoplacer's output

- `OUT` and `NINV` appearing as LABELS rather than a single wire
  → the give-up-to-label heuristic is over-aggressive on
  short-detour routes.
- Rf placed too far from U1 → the autoplacer didn't prefer the
  tight feedback topology.
- Cvp/Cvn far from V+/V- pins → standard decoupler-side
  failure.
