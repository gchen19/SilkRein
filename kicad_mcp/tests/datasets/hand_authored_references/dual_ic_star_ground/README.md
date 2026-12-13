# dual_ic_star_ground — P2 centralized / star-ground return

## Circuit
Two ICs — U1 (analog front-end) and U2 (digital) — each with a decoupler, joined by a
SIG net (U1 → U2). All four GND returns (U1, U2, Cu1, Cu2) converge on **one star node**.

## Problem class
Exercises the `comb_centralized_gnd` work (and the precursor topology for the deferred
AGND/PGND split) on a **two-IC** layout, distinct from the single-IC decap fixtures the
centralized-GND comb was tuned on. The two ICs form one system around a shared return.

## What the reference asserts
Gold draws a single centralized GND meeting point (one glyph at the star), **not** four
scattered per-pin GND glyphs, with the analog and digital returns approaching the star
from their own sides so the eye reads a deliberate single-point ground. The eventual
AGND/PGND-split fixture grows from this one.
