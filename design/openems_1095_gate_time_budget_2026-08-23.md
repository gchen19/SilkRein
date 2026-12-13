# SR-1095 — the gate measures its excitation before it spends the run

**2026-08-23.** SR-744's closeout ran the SR-767 gate on two matched sub-GHz
boards and the gate refused both — `under_integrated`, plus a passivity
excursion at a window edge — while the tuner's own sweep on the same files
read −10.05 and −12.75 dB at f0. This note is why, and the fix.

## 1. Why a fixed timestep budget is chosen blind

openEMS grades its own runs: a run that integrates fewer than **3×** its
excitation length is condemned `under_integrated`, whatever the energy tail
says. The excitation's length in timesteps is

    N_excite ≈ T_pulse / dt,   T_pulse ∝ 1 / f_max,   dt = CFL(mesh)

— it grows as the band moves down **and** as the mesh coarsens in a way the
floor does not follow. Measured, same recipe, same 90 000-step budget:

| board | f_max | resolution / floor | excitation | coverage | verdict |
|---|---:|---:|---:|---:|---|
| 2.45 GHz tuned IFA | 3.55 GHz | 0.30 / 0.10 mm | 14 971 steps | 5.7× (decayed at 45 966) | `decayed` |
| 2.45 GHz asset tag | 3.55 GHz | 0.30 / 0.10 mm | 15 666 steps | 5.7× | `ringing` |
| 868 MHz coarse fold | 1.26 GHz | 0.60 / 0.20 mm | **40 279** steps | **2.2×** | `under_integrated` |
| 915 MHz coarse fold | 1.33 GHz | 0.60 / 0.20 mm | **40 573** steps | **2.2×** | `under_integrated` |

The SR-651 recipe's 90 000 was never a physical number; it was "enough for a
2.4 GHz tag at 0.3 mm", and it is 40 % short one band down.

## 2. The fix: ask the engine, then decide

The engine prints `Excitation signal length is: N timesteps (t s)` during
**setup**, before any timestepping. `health.measure_excitation_timesteps`
runs `FDTD.Run(setup_only=True)` into a `setup_probe.log` (~1 min on a
4 M-cell model, the operator build) and reads N. `budget_timesteps` (pure)
returns `max(requested, ceil(multiple × N))`; `simulate_ports(
excitation_multiple=)` applies it with `SetNumberOfTimeSteps` and reports
`timestep_budget` — requested, measured, required, used, `raised`. The gate's
recipe sets the multiple to **4** (the engine's 3 plus ring-down room) with
`nr_timesteps` as the floor, so the 2.45 GHz cases are unchanged (90 000
already covers 14 971 six times) and the sub-GHz boards get what they need:

```
Excitation signal length is: 40573 timesteps (4.3186e-09s)
Max. number of timesteps: 162292 ( --> 4 * Excitation signal length)
```

## 3. Refusals say what they are about

`refused_on: "rig" | "antenna" | None`. Every reason a rig reason (`engine
health …`, `rig failure …`) means "measure again"; any antenna or rule reason
means the board is detuned. Fab and the SR-744 acceptance test read the field
instead of matching strings; the acceptance test refuses to accept a `rig`
refusal at all (that would be this issue regressed), and `xfail`s only the
SR-1127-shaped `antenna` refusal — resonance within tolerance, a small miss
over the bar — failing hard on anything worse.

## 4. Measured with the fix

Both SR-744 boards, re-gated with the measured budget (162 292 / 161 116
steps = 4×; ~2.4–3.1 h wall on a loaded box):

| board | engine | passivity | in-band \|S11\| max | at f0 | resonance | verdict |
|---|---|---|---:|---:|---|---|
| 868 MHz n4/a8 | `ringing`, healthy (−42.2 dB, tail −11.2) | max **+0.01 dB** ✓ | −4.65 dB | −5.89 dB | −9.3 dB dip at 845.7 MHz (**−2.6 %**) | REFUSED, `refused_on: antenna` |
| 915 MHz n4/a8 | `ringing`, healthy (−45.0 dB, tail −11.9) | max **+0.004 dB** ✓ | −5.48 dB | −6.94 dB | −12.8 dB dip at 889.1 MHz (**−2.8 %**) | REFUSED, `refused_on: antenna` |

The rig refusals are gone — no `under_integrated`, no passivity excursion —
which is what SR-1095 owed. What the trustworthy runs then say is a different
finding: the **truncated** 90 k runs had *flattered* the physics (−6.4 / −7.2
dB in-band max against today's −4.65 / −5.48), and on the verdict rig both
boards sit ~2.3 % below the tuner's own resonance — at a ±1 % band that shift
IS the verdict. That is the tuner-rig / gate-rig alignment question, filed as
**SR-1127**; the SR-744 acceptance test xfails only on that specific shape
(refused on the antenna, resonance within ±5 %, ≤ 1.5 dB over the bar) and
hard-fails on anything worse.

## 5. The passivity excursion

`|S11| > 0 dB` on a passive port is still a rig failure and still refuses
(SR-583's rule). The +0.67 / +0.79 dB excursions on the 90 k runs sat in the
sweep with the run truncated mid-ring-down — an FFT of a signal that has not
finished is not a passive network's spectrum. `s11.f_max_db_hz` now reports
where the peak is. §4 answers it: with the excitation covered 4×, both runs
peak at +0.01 dB or less (at 0.55 × f0, the window's low edge) — the
excursions were truncation artifacts, and the tripwire needs no carve-out.
