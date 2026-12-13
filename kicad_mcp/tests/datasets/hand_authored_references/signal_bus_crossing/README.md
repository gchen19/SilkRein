# signal_bus_crossing — bus visual at cluster boundary

## Circuit

4-bit data bus from an MCU GPIO output cluster to a DAC input
cluster, with series termination resistors near the receiver.
9 parts in 2 clusters (`mcu`, `dac`).

```
   ┌── mcu ──┐         ┌──────── dac ────────┐
   │         │         │                       │
   │     D0──1┤────────┤── D0 ──[R1]── D0_T ──1┤
   │     D1──2┤────────┤── D1 ──[R2]── D1_T ──2┤
   │     D2──3┤────────┤── D2 ──[R3]── D2_T ──3┤
   │     D3──4┤────────┤── D3 ──[R4]── D3_T ──4┤
   │         │         │                       │
   └─────────┘         └───────────────────────┘
```

## Algorithm gap exercised

**Port-edge alignment for a multi-net bus.** Four signals
(`D0`, `D1`, `D2`, `D3`) all cross the same cluster boundary —
they belong to a logical bus. Visually, the four labels should:

1. **Exit the MCU cluster at the same X edge** (the east edge).
2. **Be vertically adjacent** at sequential Y positions (one
   placement-grid apart, so they read top-to-bottom as a bus).
3. **Re-enter the DAC cluster at the matching X edge** (the
   west edge of `dac`).
4. **Y positions align across the gap** — `D0`'s exit Y from
   `mcu` matches `D0_T`'s entry Y in `dac`.

The current cluster_placer computes per-cluster perimeter ports
(Seam D's `_compute_cluster_ports`), but each port's Y comes
from its OWN pin's anchor — there's no coordination ACROSS the
cluster boundary. So if MCU's D0 exits at y=90, DAC's D0 might
enter at y=85 because R1 happens to sit there. The four labels
end up at random Ys on each side and the bus visual breaks.

The hand-wired `hand_wired.kicad_sch` asserts:

1. **MCU on the left**, DAC on the right, clusters horizontally
   adjacent.
2. **D0/D1/D2/D3 labels** at MCU's east edge stacked top-to-
   bottom in net order, separated by exactly one placement-grid
   (2.54 mm).
3. **The matching D0/D1/D2/D3 labels** at DAC's west edge stacked
   top-to-bottom at the SAME y values.
4. **R1-R4 (terminations) inside the DAC cluster**, vertical
   resistors stacked in the same y order as the bus, sitting at
   the DAC's left edge between the entering labels and U2's
   pins.

## What I'd look for in the autoplacer's output

- The four bus labels at scrambled Y values on each side (port
  Y comes from the source pin's anchor without bus awareness).
- R1-R4 not in net order (e.g., R3 between R1 and R2 in Y) —
  the placer didn't recognise the four nets as parallel.
- One or more bus signals fall through to longer/awkward
  routing because the cluster origins weren't aligned.

## What the fix would look like

Bus detection at the topology pass: if N nets (N ≥ 2) connect
the same pair of clusters AND share a common name prefix or
sequential numbering (D0, D1, D2…), tag them as a "bus" and
require their port-edge Ys to be sequential. Then the cluster
placer's perimeter-port computation respects the bus order
when assigning Ys.
