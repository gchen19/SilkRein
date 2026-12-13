# signal_chain_3block — 3-block R12 flow-order fixture (spec-only)

A **spec-only** fixture (added 2026-06-01) — there is **no `hand_wired.kicad_sch`
gold** and it is **not in `test_sch_gd_scorecard._FIXTURES`**. It exists to exercise
the R12 flow-order machinery on a topology distinct from the corpus's two 2-block
fixtures (`signal_bus_crossing`, `dual_ldo_power_tree`), without the cost/risk of
hand-authoring a third gold. Tests live in `test_sch_gd_scaffold.py`
(`test_flow_ordered_block_order_signal_chain`, `..._no_hard`,
`..._no_wire_through_cap_body`).

## Topology

A 3-stage analog acquisition chain, one subsystem per stage:

```
  sensor (U1) --SIG--> gain (U2) --SIG_AMP--> adc (U3)
```

- **sensor**: U1 (source, drives `SIG`), Csen (decap), Cbulk (input bulk).
- **gain**:   U2 (drives `SIG_AMP` from `SIG`), Cgain (decap).
- **adc**:    U3 (sink, reads `SIG_AMP`), Cadc (decap).

`SIG` is driven by `U1/3`, `SIG_AMP` by `U2/4`, so the flow DAG is
`sensor -> gain -> adc`.

## Why it's a strong R12 test

The default block order is **alphabetical**: `adc < gain < sensor`. The flow order
`sensor -> gain -> adc` is the **exact reverse**, so R12 must move *every* block — a
sharper check than the 2-block fixtures (where only one swap is possible).

`VCC` is a 7-node cap chain spanning all three blocks (with Cbulk + Csen sharing the
sensor VCC node), to stress the cap-body-aware routing + the Task C own-body-aware
connectivity repair (no wire may thread a decap's body to reach its own pin).
