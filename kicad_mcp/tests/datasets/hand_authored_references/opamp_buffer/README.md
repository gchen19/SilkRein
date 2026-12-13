# opamp_buffer — op-amp voltage follower (unity-gain buffer)

## Circuit

A unity-gain buffer built on a REAL dual op-amp
(`Amplifier_Operational:LM358` — multi-unit + derived, `(extends "LM2904")`):

- **U1** — LM358 gate A (unit 1: pin 1=OUT, 2=−IN, 3=+IN) + its shared V±
  supply (unit 3: pin 8=V+, 4=V−). Declared ONCE in the spec; the pipeline
  emits the supply unit coincident.
- **Cvp / Cvn** — V+ / V− supply bypass caps.

Topology: **OUT shorted straight to −IN** (net `VOUT` carries both U1.1 and
U1.2, no passive in the feedback slot); the signal drives **+IN** (net `VIN`).

## What this fixture exercises

1. **Multi-unit + derived symbol emission** through the full sch_gd pipeline —
   the gate unit AND the shared V± supply unit both render (pins 4/8 present),
   the unused gate B (unit 2) does not, and the production scorer sees ONE op-amp
   body (not a coincident pile). This is the cross-cutting `multi_unit_symbol_emit`
   prerequisite the op-amp/comparator family depends on.
2. **The W1 wire-vs-label decision** — the OUT≡−IN feedback is a 2-pin short that
   the `opamp_buffer` Primitive draws as a real WIRE (a ⊔ under the body) and
   claims in `handled_nets`, instead of letting Layer 1 give up to a pair of
   `VOUT` labels.
3. **Pin-role resolution** — OUT/−IN/+IN/V±/are resolved from the catalog's
   `pin_name`/`pin_type`, never pad numbers (LM358 OUT=1 vs LM741 OUT=6).
4. **ERC closure on real symbols** — `PWR_FLAG`s on V+, V−, and the +IN signal
   net satisfy `power_pin_not_driven` / `pin_not_driven`; the only remaining ERC
   messages are the expected unused-gate-B warnings.

Specced in `design/greenfield/motif_library/research/opamp_circuits.md` (Rank 1).
