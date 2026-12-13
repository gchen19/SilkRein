# SR-1183 — the Debye material realizes ~10 % more loss than it was given

**2026-08-26.** SR-593 measured the SR-744 antenna on three substrates and the two
**lossy** arms came back 4 points of η_rad apart — `constant_kappa` 0.8700 vs
`djordjevic` 0.8288 — with the obvious explanation carrying the wrong sign (at
the 884 MHz resonance `constant_kappa` presents 3.5 % *more* tan δ and measured
*less* lossy). SR-1183 asked whether that was the detuning confounder or the
model.

It is the model, and the cause is not in our code.

## 1. The premise that makes this decisive

All three loss models are constructed to match the datasheet `(Dk, Df)`
**exactly** at the fit frequency. Evaluated there, they are not merely close:

| model | ε_r(5 GHz) |
|---|---|
| `constant_kappa` | 4.400000 − j0.088000 |
| `debye` (1 pole) | 4.400000 − j0.088000 |
| `djordjevic` (8 poles) | 4.400000 − j0.088000 |

Identical to six digits. A linear medium's response at ω depends only on ε(ω),
so **at that frequency the three must give the same fields** — the dispersion
they differ by is a statement about *other* frequencies. Any spread the solver
shows at 5 GHz is the realization, not physics, and there is no modelling
judgement to make about it.

## 2. What the solver shows

α_d from the de-embedded |S21| deficit on a straight microstrip. No antenna, no
resonance, no detuning; port and mismatch terms are common-mode across arms (and
SR-593 separately showed the two-length differential agrees with this
single-length normalization to 1–2 points).

**It is a constant factor, not an offset** — 10× span of tan δ, 50 Ω coupon:

| tan δ | flat-tan δ closed form | `constant_kappa` | `debye` | debye/κ |
|---|---|---|---|---|
| 0.005 | 3.75 | 3.71 (−1.09 %) | 4.09 | **1.1010** |
| 0.020 | 15.02 | 14.81 (−1.35 %) | 16.31 | **1.1013** |
| 0.050 | 37.54 | 37.09 (−1.20 %) | 40.69 | **1.0971** |

**It is not the pole count, and it reproduces on another board** — a different
geometry *and* a different permittivity (`eps_th018_L30`, Dk 4.5, 30 mm line):

| model | α_d | vs `constant_kappa` |
|---|---|---|
| flat-tan δ closed form | 15.50 | — |
| `constant_kappa` | 15.40 (−0.63 %) | — |
| `debye` (1 pole) | 16.95 | **1.1006** |
| `djordjevic` (8 poles) | 16.95 | **1.1006** |

Single-pole and 8-pole agree with **each other** to 0.5 %: the split is bulk-κ
vs CSXCAD's `CSPropDebyeMaterial`, not one fit against the other. Across five
cases the factor is **1.1001, spread 0.4 %**.

**`constant_kappa` is the arm that is right.** It lands within ~1 % of the
closed form at every tan δ on both fixtures, and its α_d is frequency-flat as a
fixed conductivity requires. It has three independent consistency checks; the
Debye path has none.

**The multi-pole's *shape* is right — only its level is biased.** Dividing
SR-593's two-length djordjevic column by 1.100:

| f | flat-tan δ | djordjevic raw | ÷1.100 | err |
|---|---|---|---|---|
| 2 GHz | 6.01 | 6.67 | 6.07 | **+1.0 %** |
| 5 GHz | 15.02 | 16.12 | 14.66 | **−2.4 %** |
| 10 GHz | 30.03 | 31.73 | 28.84 | **−4.0 %** |

(1 GHz sits below the default fit band's 1.581 GHz low edge — that is the fit's
own droop, measured in SR-593, not this factor.)

## 3. Numerical or not: the mesh answers, and not the way I expected

If this were discretization error, refining the mesh would shrink it. It does
the opposite:

| mesh | res | Δt (relative) | `constant_kappa` vs closed form | debye/κ |
|---|---|---|---|---|
| λ/25 | 0.5717 mm | 1.000 | −2.17 % | **+9.2 %** |
| λ/50 | 0.2858 mm | 0.767 | −1.36 % | **+10.4 %** |
| λ/100 | 0.1429 mm | 0.465 | −0.49 % | **+12.6 %** |

`constant_kappa` converges **toward** the closed form as Δt shrinks, as a
consistent scheme must. The Debye bias grows **away** from it, monotonically,
over a 2.1× reduction in Δt. **A consistent discretization cannot do that** —
this is the signature of an update that does not reduce to the requested
material in the Δt → 0 limit, not of a truncation error.

## 4. Where it is not

Ruled out on our side of the boundary:

* **The fit.** Our `(ε_∞, Δε, τ)` reproduce `(Dk, Df)` exactly, and the
  convention matches openEMS's own `CSXCAD/matlab/CalcDebyeMaterial.m`
  verbatim (`ε = ε_∞ − jκ/(2πfε₀) + Σ Δε_n/(1 + 2jπf·τ_n)`).
* **The plumbing.** `attach_debye_material` round-trips: reading
  `eps_delta`/`eps_relax` back off the `CSPropDebyeMaterial` returns the
  values we computed, bit for bit, and `GetDispersionOrder()` matches.
* **Dropped poles.** openEMS silently skips any pole with `τ < 2·Δt` (stderr
  warning only). It never fired in any run here — checked every log — but see
  §6, because it is a live trap for a wide multi-pole stack on a coarse rig.

⚠ **What I did not confirm.** openEMS's Debye branch
(`FDTD/extensions/operator_ext_lorentzmaterial.cpp`) builds its update
coefficient as `v_int = (2·Δt − τ)/τ`, which tends to **−1** as Δt → 0 rather
than to `exp(−Δt/τ) → +1`; the Lorentz branch beside it uses the trapezoidal
`(2L − Δt·R)/(2L + Δt·R)` form instead. That is consistent with both the sign
and the Δt-direction measured above, but reading unfamiliar C++ is not
confirming a defect in a widely-used engine. Treat §4's measurement as the
result and this paragraph as the lead.

## 5. The antenna, with the detuning confounder removed

SR-1183's step 1: re-run the three arms with the far field evaluated at each
arm's **own** measured resonance, port terms re-read there. Same geometry, same
rig as SR-593.

| arm | f_res | η_rad @ f0 | η_rad @ res | gain @ res | directivity @ res |
|---|---|---|---|---|---|
| lossless | 887.55 MHz | 0.9989 | 0.9881 | 1.659 dBi | 1.839 dBi |
| `constant_kappa` | 887.55 MHz | 0.8702 | 0.8634 | 1.135 dBi | 1.837 dBi |
| `djordjevic` (5 poles) | 883.89 MHz | 0.8290 | 0.8249 | 0.945 dBi | 1.831 dBi |

**The gap survives.** `constant_kappa` − `djordjevic` was **4.1 points** of
η_rad at a common f0 and is **3.9 points** at each arm's own resonance. The
detuning confounder — the thing SR-1183 was filed to test — accounts for 0.2
points of 4.1, i.e. **5 %**. It is not the cause.

⚠ **But the coupon factor does not fully account for it either.** Measured as
*added* dielectric loss against the lossless arm at resonance, `djordjevic`
dissipates **1.309×** what `constant_kappa` does. The coupon-measured bias
(1.100) combined with the tan δ the two materials actually present at 884 MHz
(dj 0.02001 vs ck 0.02070, ratio 0.9667) predicts **1.063×**. So the
characterized bias explains **~21 %** of the antenna excess and the remainder
is **unattributed**.

That residual is consistent with the bias being rig-dependent — §3 already
showed it is not a constant of the model — but it does not follow the coupon's
Δt trend either: the antenna rig's Δt is ~10× *coarser* than the coupon's, and
coarser Δt made the coupon bias *smaller*. So the antenna rig carries something
beyond Δt (a different pole set — 5 poles over a different band — and a
resonant structure with field concentrated in the substrate are the obvious
suspects). **Not chased here**; what matters practically is settled either way
by §6, and the direction and mechanism class are established.

## 6. What it means for the two open questions

**Which model should the antenna path default to?** `constant_kappa` — which is
what ships, now on measurement rather than assertion. Over an antenna's ±45 %
window all models coincide at f0, so the *level* is what matters and the shape
does not; `constant_kappa` gets the level right to ~1 % and the dispersive ones
carry the +10 %. The reasoning in SR-593's docstrings (narrow band ⇒ the models
agree) was withdrawn as wrong; this is the correct reason for the same default.

**Use `djordjevic` when the SHAPE across a band is the question** — an
insertion-loss budget, an S21 slope, anything spanning more than a few tens of
percent — and read its level as **~10 % pessimistic**. `constant_kappa` cannot
answer those at all: its α_d is flat where the real one rises 10× per decade.

## 7. Sharp edges

* ⚠ **The bias is mesh-dependent**, 9.2 % → 12.6 % over λ/25 → λ/100. Any
  correction factor is a property of the rig, not a constant of the model —
  which is why nothing here divides it out. Do not "fix" a result by scaling.
* ⚠ **openEMS silently skips a Debye pole with `τ < 2·Δt`** — one line on
  stderr, then a material less lossy than the one you asked for, reported as a
  successful solve. A multi-pole stack spans decades of τ because the flat-tan δ
  band is guard-widened by a decade on each side, so it is always the fastest
  pole at risk, and the margins are **not** generous:

  | fit frequency | band | fastest τ | needs Δt < | rig Δt | margin |
  |---|---|---|---|---|---|
  | 5 GHz | 1.581–15.81 GHz | 1.007 ps | 5.03e-13 s | coupon λ/50, 9.7e-14 s | 5.2× |
  | 5 GHz | as above | 1.007 ps | 5.03e-13 s | coupon λ/25, 1.26e-13 s | 4.0× |
  | 2.45 GHz | 0.775–7.75 GHz | 2.054 ps | 1.03e-12 s | IFA rig, ~6.5e-13 s | **1.6×** |
  | 915 MHz | 0.289–2.89 GHz | 5.500 ps | 2.75e-12 s | sub-GHz rig, ~1e-12 s | 2.8× |

  Nothing here tripped it — every log was checked — but a 1.6× margin on the
  2.45 GHz IFA rig is one mesh coarsening away, and `min_poles_for_band` knows
  nothing about Δt. `debye.max_timestep_for_poles(params)` now computes the
  floor and `tan_delta_profile` reports it as `max_timestep_s`, in the caveat
  that already reaches `warnings`.
* ⚠ **Two materials with identical ε(ω) at a frequency must agree there.** That
  is the check that turns "which model do I believe" from a judgement into a
  measurement — reach for it before arguing about physics.
* ⚠ **Evaluating a far field at f0 on a detuned antenna is a different
  question from evaluating it on resonance** — on the lossless arm here it is
  worth **0.83 dB** of realized gain (0.828 at f0 vs 1.659 at its 887.55 MHz
  resonance). It happened not to be what SR-1183 was chasing, but it is a real
  reporting hazard, which is why `farfield_at` now ships on every result.
* ⚠ **The bias is bigger on the antenna rig than on the coupon** (1.309× vs a
  predicted 1.063×) and the extra is unattributed — so do not port the coupon's
  1.100 to another rig as if it were a constant. Measure it where you are.

## 8. What shipped

* `farfield.port_terms_at(port, path, f_hz)` — `(|S11|, P_inc)` at one
  frequency, so a resonance-point pattern is divided by the accepted power **at
  that point** instead of f0's.
* `simulate_ifa(farfield_at_resonance=True)` → `metrics_at_resonance`, and
  `farfield_at` on every result saying which frequency the pattern came from
  and how far that is from resonance. Opt-in: the NF2FF transform is the cost
  and the tuner runs it 5–8 times.
* `debye.max_timestep_for_poles(params)` — the pole-skip floor, and
  `tan_delta_profile` now carries it as `max_timestep_s` plus a caveat naming
  both this and the ~10 % realized-loss bias, so a `djordjevic` result says
  what it is carrying instead of leaving it in a design doc.
* `tests/test_openems_1183_debye_realization.py` — the identical-ε premise as a
  unit assertion, the pole-skip margins pinned per rig, and a solver-tier
  tripwire on the ratio so that if openEMS changes, we find out rather than
  silently inheriting a different answer.
