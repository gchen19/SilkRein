# The cavity gates' energy tails (#284 item 7)

Measured 2026-12-21, one solve at a time under the solver lock. The machine
was not idle (load 5 to 42 on 24 cores); load changes when energy is sampled,
not the solution. "Final" is the last energy sample relative to the run's peak.

## As the gates stood

| gate | box | steps | tail dB | final dB | gate | sound? |
|---|---|---|---|---|---|---|
| region crop | MUR, 6/6 mm | 60k, 3 runs | +2.0, +1.1, +2.2 | 0.0 | passed | **no** |
| region crop | MUR, 6/6 mm | 180k | +0.3 | 0.0 | passed | **no** |
| via fence | MUR, 2/0.5 mm | 180k (the gate) | -1.9 | -15.5 | passed | yes |
| via fence | MUR, 2/0.5 mm | 540k | +72.4 | 0.0 | failed | diverged |
| live-rail fence, 2 layers | MUR, 2/0.5 mm | 180k (the gate) | -4.1 | -8.4 | passed | yes |
| live-rail fence, 4 layers | MUR, 2/0.5 mm | 180k (the gate) | +0.8 | -2.9 | passed | yes |

The ac_pdn plane pair diverged under MUR and was moved to a closed PEC box in
#431, which recorded its tails. One more solve here: -4.1 dB, final -13.6 dB.

**Region crop.** The pulse ends at step 16.5k and the energy then only grows:
5.9e-13 at 22k, 2.2e-12 at 55k, 5.3e-12 at 104k, 1.0e-11 at 176k. The growth
is close to linear in time (r2 0.99), not exponential, so it is not the #431
blow-up, but a passive structure cannot gain energy at all. The poles stayed
within 1.4 % of closed form, which is why the gate never noticed.

**Via fence.** An exponentially growing mode is present, with an e-folding time
of 6,450 steps (r2 0.9997 over 320k to 500k). Extrapolated back to the gate's
180k steps it holds about 1e-6 of the energy, so the gate's reading stands. It
overtakes the real field near 270k. **Do not lengthen this gate under MUR.**
The live-rail legs use the same rig; their long-run behaviour was not measured.

## Why the health rule missed the crop

- The tail compares the last few samples, taken on a wall-clock cadence. Slow
  growth reads as a dB or two.
- `resonator=True` waived `ended_at_peak`, which does see it.

## What changed

1. The crop gate solves a closed PEC box (2/2 mm) for 450k steps, about 1 min:

   | steps | tail dB | final dB | peaks GHz |
   |---|---|---|---|
   | 150k | -4.2 | -12.5 | 2.011, 2.081, 2.346, 2.424, 3.220 |
   | 300k, 3 runs | +2.6, -6.2, +5.4 | -19.3, -25.4, -24.5 | 1.992, 2.081, 2.421, 2.479, 3.216 |
   | **450k, 3 runs** | -3.9, -3.2, -8.2 | -36.3, -30.7, -34.9 | **2.081, 2.421, 3.216** |

   At 450k there is one peak per mode, 1.9 %, 1.6 % and 2.5 % from closed form
   (bar 5 %). That is further off than MUR's: the lid loads the open edges.
   The tight 2/0.5 mm box under MUR diverged outright (+138 dB by 95k steps).
2. `resonator=True` now waives only the passivity ceiling. A run that ends at
   its peak energy is refused for every gate. Against the runs above the rule
   refuses all four MUR crop runs and the 540k fence run, and passes the rest.
   The two #242 plane-spreading gates were re-solved and pass.
3. The 18 dB tail line was calibrated with the MUR crop as its benign example.
   The comments now say so; the number is unchanged.

A truly lossless box with a port that barely loads it could end within 0.5 dB
of its peak without gaining energy, and would now be refused. No gate does.

## Left open

The recorded open-edge controls of the live-rail study (`2l_control`,
`4l_control`) diverged: tails +30 and +58 dB, final 0.0 dB. The via-fence gate
reads its reference peak height from a similar open-edge MUR control whose
health was not recorded. Re-solving those controls in a PEC box is not done
here.

## The fence gates in a PEC box (#522)

Measured 2026-12-21 under the same solve lock, on a loaded box (load 7 to 54
on 24 cores). Energy figures are from the engine's own samples: "after / exc"
is the largest sample after the pulse ends against the running peak at the
last sample inside it (a lower bound on the excitation peak, so a few tenths
of a dB over 0 is the pulse's own tail, not growth); "slope" is a straight-line
fit of 10·log10(energy) over the second half of the run.

| gate | box | steps | after / exc dB | final / exc dB | slope dB/10k | gate reading |
|---|---|---|---:|---:|---:|---|
| via fence | MUR 2/0.5 | 180k, 2 runs | -7.8, -8.0 | -11.0, -11.0 | +0.08, +0.16 | pass |
| via fence | MUR 2/0.5 | 540k, 2 runs | +172.4, +172.4 | +172.4, +172.4 | +6.7, +6.7 | refused (tail +79, +85 dB) |
| via fence | PEC 2/2 | 180k | -8.0 | -10.9 | -0.10 | pass, same six peaks as MUR |
| via fence | PEC 2/2 | 540k | -7.8 | -15.3 | -0.06 | pass |
| live-rail 2L | MUR 2/0.5 | 180k | +3.1 | -3.8 | -0.45 | pass |
| live-rail 2L | MUR 2/0.5 | 540k | +245.8 | +245.8 | +8.1 | refused (tail +82 dB) |
| live-rail 2L | PEC 2/2 | 180k | +0.5 | -3.0 | -0.18 | pass, f10 1.4182 GHz 11.95 ohm |
| live-rail 2L | PEC 2/2 | 540k | +0.5 | -7.6 | -0.13 | pass, f10 1.4377 GHz 52.1 ohm |
| live-rail 4L | PEC 2/2 | 180k | +0.4 | -3.9 | -0.17 | pass, f10 1.3948 GHz 9.71 ohm |
| live-rail 4L | PEC 2/2 | 540k | +0.4 | -7.6 | -0.12 | pass, f10 1.4182 GHz 41.4 ohm |

The MUR 2L run is bounded over the gate's 180k and starts to run away near
230k; the via fence near 270k. The MUR 4L figure at 180k is the table
above (+0.8 / -2.9 dB, #284); 4L under MUR was not run at 3x.

**Sidelobes.** A lossless box rings for the whole window, so every peak
carries sinc sidelobes about 1/T apart (T = 4.9 ns at 180k, 14.8 ns at 540k).
On the grounded fence all the weak peaks under the 2.69 GHz fundamental
(1.49, 1.73, 1.96, 2.19, 2.43 GHz, 234 MHz apart, 1.6-2.9 ohm) are that comb;
at 540k they close up to 70 MHz and the fundamental reads 2.746 GHz. The gate
reads the tallest peak and a height floor, so a sidelobe cannot pass it. On
the live-rail legs the peak each gate reads near f10 is a real mode (9.7-12
ohm at 180k against 2.3-3.3 ohm sidelobes); the 1.07-1.11 and 1.96-2.04 GHz
weak peaks are sidelobes. The f10 peak moves between 180k and 540k as the
sidelobes stop pulling it: 1.418 to 1.438 GHz on 2L, 1.395 to 1.418 GHz on 4L.

**Default.** `run_cavity_point` now defaults to `boundary="PEC"`; MUR is
opt-in. All four callers pass `"PEC"` explicitly as well.
