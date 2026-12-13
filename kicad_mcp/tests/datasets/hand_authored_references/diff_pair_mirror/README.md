# diff_pair_mirror — Scope E SECOND POSITIVE (different mirror axis)

## Circuit
A differential driver U1 sources INP/INN, each through a series-R (R1/R2), into a
differential receiver U2. A genuine point-to-point coupled pair (no third consumer),
but a 2-net differential pair on top/bottom pins rather than a 4-bit column.

## Problem class
Second positive for **Scope E**. signal_bus_crossing is the only coupled-pair example
in the corpus — one instance is overfit. Here the natural gold mirror is across the
**horizontal** axis (driver over receiver, P over N) to keep the pair symmetric,
exercising E2's `half[]` recompute on the opposite axis from signal_bus.

## What the reference asserts
Gold places U1 and U2 adjacent with U1 **mirrored** so INP/INN face the receiver's
INP/INN directly; R1/R2 sit in the gap as a symmetric pair; no exposed net labels.
Proves the "one coupled system" call generalizes past a parallel bus and the mirror
works on both axes.
