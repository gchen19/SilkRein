# Draft — COMMENT on existing issue SR-70 (NOT a new issue)

> SR-70 "Fine grid steps produce sub-cell pad-clearance DRC violations (obstacle
> expansion floors where pad clearance needs ceil)" already captures this.
> Below is a confirming data point + one new observation (the clearance margin
> flag doesn't compensate). Post as a comment on SR-70.

---

Confirming SR-70 on an independent board (dense 4-layer, 0.4 mm-pitch WQFN,
KRT v0.15.11), and adding one observation about `--routing-clearance-margin`.

**The sub-cell floor mechanism reproduces, and shrinks with the grid exactly as
predicted.** Routing at `--clearance 0.2 --track-width 0.2`, the pad-clearance
violations land just inside the rule by less than one cell, and the gap shrinks
as the grid gets finer:

| grid-step | representative pad-clearance actuals (rule 0.2 mm) | shortfall vs rule |
|---|---|---|
| 0.05 mm | 0.1875, 0.1945 | 0.0125 mm (≈ ¼ cell) |
| 0.025 mm | 0.1975 | 0.0025 mm (≈ ⅒ cell) |

Halving the grit step roughly quartered the encroachment — consistent with the
floor-vs-ceil under-blocking in `expansion_grid_by_layer` you flagged. (All on
`Track [GND]/[REGN] | Pad … of U1/C4`, the same class as your repro.)

**New observation: `--routing-clearance-margin` does not compensate.** I tried
bumping it from `0.01` to `0.06` (mm) hoping to inflate the obstacle expansion
past the floor and recover DRC-clean copper. The routed board came back with
**byte-identical clearance actuals** (0.1875 / 0.1945 unchanged) — so on this
path the margin isn't being added to the pad-obstacle expansion before the
floor (it looks like it only reaches the via/track expansions, not the pad
one). If the floor→`to_grid_dist_safe` ceil fix lands, that's moot; but if a
margin-based interim workaround was the plan, it doesn't currently work for pad
clearances.

Happy to share the board + exact command if a second repro fixture is useful.
