# #515: at 1.94 GHz a taller IFA raises X at the dip, so the 2.44 GHz prior is not used there

Measured 2026-12-22. Data: `openems_515_dxdh_lte_mid.json` (round 10's board)
and `openems_515_dxdh_round9.json`. Script:
`kicad_mcp/scripts/openems_515_dxdh_lte_mid.py` (`--report` prints every table).

## Result

On the LTE mid board X at the dip **rises** with height, by **+4.0 to
+6.1 Ω/mm** in every pair solved. The tuner's prior there was −8.74 Ω/mm
(−11 Ω/mm at 2.44 GHz scaled by frequency): wrong in sign, not only in size.

The prior is now stepped on at **2.4–2.5 GHz only**, the band it was measured
in. Elsewhere the tuner takes no X-driven height step, and its stop reason names
the series element that cancels X.

## The sweep

Round 10 C's board: 40 × 65 mm counterpoise, 1.5 mm trace, 1.6 mm FR4
(4.4 / 0.02), `feed_frac` 0.25, starting from its 12 mm height and 28.40 mm arm.

- **held**: the arm stays at 28.40 mm.
- **comp**: the arm is `28.40 − Δh`, which is the step the tuner takes.
- **coarse** is the mesh the tuner steps on, **verdict** the polish/gate mesh.
  The verdict 12 mm row is round 10's archived polish solve, not a new one.

| rig | height | arm | mode | dip (MHz) | R (Ω) | X at the dip (Ω) | X at 1.94 GHz (Ω) |
|---|---|---|---|---|---|---|---|
| coarse | 10 | 30.40 | comp | 1885.6 | 43.8 | +9.6 | +6.9 |
| coarse | 10 | 28.40 | held | 1942.4 | 46.8 | +9.2 | +9.2 |
| coarse | 12 | 28.40 | start | 1928.4 | 41.3 | +19.8 | +18.5 |
| coarse | 13 | 27.40 | comp | 1945.7 | 39.8 | +23.9 | +24.5 |
| coarse | 13 | 28.40 | held | 1920.5 | 38.4 | +23.8 | +22.4 |
| verdict | 10 | 30.40 | comp | 1887.1 | 46.2 | +8.7 | +6.9 |
| verdict | 10 | 28.40 | held | 1949.5 | 48.8 | +7.3 | +8.0 |
| verdict | 12 | 28.40 | start (archived) | 1932.2 | 43.8 | +18.8 | +18.3 |
| verdict | 13 | 27.40 | comp | 1947.4 | 43.6 | +24.0 | +24.6 |
| verdict | 13 | 28.40 | held | 1921.1 | 41.2 | +23.2 | +22.5 |

X at the dip is the value the tuner reads, at the |S11| minimum on its sweep
grid (7.8 MHz steps). The dip frequency is interpolated, except on the
archived row, which keeps its scalars only.

Slope in Ω/mm:

| rig | mode | at the dip, 10→12 | at the dip, 12→13 | at the dip, 10→13 | at 1.94 GHz, 10→13 |
|---|---|---|---|---|---|
| coarse | comp | +5.09 | +4.07 | +4.75 | +5.88 |
| coarse | held | +5.31 | +4.00 | +4.87 | +4.39 |
| verdict | comp | +5.07 | +5.19 | +5.11 | +5.90 |
| verdict | held | +5.76 | +4.44 | +5.32 | +4.83 |

- **The setup is round 10's.** The coarse 12 and 13 mm comp solves return its
  recorded X exactly (+19.82, +23.89 Ω).
- **The arm change was not the cause.** At 13 mm, held and compensated X differ
  by 0.1 Ω (coarse) and 0.8 Ω (verdict).
- **The mesh does not explain it.** The coarse set on 1.2 and 1.0 mm cells keeps
  every 10→13 slope within 0.15 Ω/mm of the 1.5 mm cell's. The noisiest pair,
  comp 12→13, reads +4.07 / +4.73 / +4.91 on the grid and +4.60 / +4.58 / +4.79
  with the dip interpolated, so most of its spread is the sweep grid.
- **The sign depends on where X is read.** With the arm held, X at a fixed
  1.85 GHz, below the dip, does not move with height (−0.05 Ω/mm coarse,
  +0.06 verdict). The tuner reads the dip.
- **Every run rang down:** end criterion met (−50 dB or lower), excitation
  covered, passive, no dropped primitives.

## Round 9's −1.22 Ω/mm does not reproduce

Round 9 C is the same board with a 1.0 mm trace. Its step (10 → 11.24 mm, arm
28.89 → 27.65 mm), solved again on today's code on three cells:

| cell (mm) | X at 10 mm | X at 11.24 mm | slope (Ω/mm) |
|---|---|---|---|
| 1.0 (round 9's) | +10.73 | +18.27 | +6.08 |
| 0.8 | +11.22 | +17.74 | +5.25 |
| 0.65 | +10.02 | +17.63 | +6.13 |
| round 9's record | +10.85 | +9.33 | −1.22 |

Only round 9's 11.24 mm solve disagrees (R 63.8 Ω there, 44.6 Ω now). Its own
polish of that geometry read X +16.8 Ω, close to today's coarse solves. The rig
has changed since: the mesh has more cells, the counterpoise is inset 0.5 mm and
the runs are longer. Which of these moved that solve was not traced.

Two earlier rounds' LTE mid steps, on a 2.0 mm trace, also rose: +5.78 Ω/mm
(12 → 13 mm) and +4.18 Ω/mm (11 → 12.375 mm).

## Why no scaling law, and no positive prior

- At 2.44 GHz the sweep of `openems_2192_x_sweep_A.json` and three later BLE
  tunes all fell with height. That board is also smaller (20 × 35 mm
  counterpoise) and was swept at 4–10 mm. Frequency, counterpoise and height
  differ together, so these two boards cannot say which one flips the sign.
- A +5 Ω/mm prior would lower the arm to cancel X, from 12 to about 8 mm here.
  LTE mid needs the height for bandwidth, and nothing was solved below 10 mm.

## What changes in the tuner

- `X_PER_MM_PRIOR_RANGE_HZ = (2.4e9, 2.5e9)`. Inside it nothing changes.
- Outside it `height_step` returns no step, with `slope_from: "none"`, and
  `height_hint` suggests no height. A slope measured on the board itself is
  still used at any frequency, and the coverage step is unchanged.
- **5 GHz and sub-GHz briefs lose the X-driven step too.** No such step has
  been measured there: the Wi-Fi 5 board in
  `openems_2272_height_knob_2026-10-29.md` never took one. Widening the range
  needs a sweep like this one on that band's board.
