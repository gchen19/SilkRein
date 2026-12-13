# openEMS SR-836 — a meander-aware frequency correction for `tune_ifa`

Issue SR-836, branch `feat/836-ifa-meander-correction`. Parent: SR-744 (PR SR-803).
Spun out: **SR-991** (the feed tap misses a folded arm), which had to be fixed
first and which changes what SR-744 measured.

---

## 0. The short version

1. **SR-744's premise did not survive measurement.** Its headline — *"the arm
   grew 2.6× and the resonance moved 4 %"* — was produced by two iterates whose
   **feed tap was not connected to the radiator**. That is SR-991. Fixed here.
2. Once the feed connects, a folded arm's resonance is **not** exotic. It obeys
   the same quarter-wave law the straight arm does, applied to an **effective
   length** that discounts the fold's transverse copper.
3. The correction is therefore a **constant offset**, not a new law: subtract
   the copper the resonance cannot see, take the step you already trust, add it
   back. A straight arm hides nothing, so SR-583 slice B's path is arithmetically
   untouched.
4. The tuner is model-seeded, **secant-refined** and **bracket-guarded**, so a
   wrong η costs iterations, never convergence.

---

## 1. What SR-744 actually measured

SR-744 concluded that limb-to-limb coupling, *not* the copper walked, sets a
meander's frequency, and that `f_res × (L+H)` therefore spreads 58.2 % against
the straight arm's 3.9 %. Two independent defects produced that number.

### 1.1 The feed tap was not attached to the arm (SR-991)

`_ifa_layout` raised the feed tap to `y_arm + w/2` — correct for a straight
arm, whose copper is entirely on that baseline. A meander puts most of its
copper *above* it. Nothing checked that the two met.

Checking SR-744's own four iterates (868 MHz, 60 × 90 mm, `n_limbs=8`,
`amplitude=4 mm`, `feed_frac=0.25`):

| iter | arm (unfolded) | feed connected | reported `f_res` |
|---:|---:|:--|---:|
| 0 | 62.36 mm | **True** | 1.2152 GHz |
| 1 | 89.30 mm | **False** | 1.1632 GHz |
| 2 | 121.37 mm | **False** | 1.1605 GHz |
| 3 | 163.96 mm | **True** | 0.6344 GHz |

The two points that gave the study its headline are the two with **no feed
connection**. A floating arm's port impedance is set by the tap stub's own
stray capacitance, which barely moves when the arm grows — so *"the resonance
does not respond to the arm"* is a description of a disconnected feed, not of
meander physics.

Swept over arm lengths 60–170 mm at that fold, the tap connected on **375 of
1101 lengths = 34.1 %**. The tuner *walks the arm*, so it connected and
disconnected as it went.

Measured directly on the disconnected geometry (arm 100 mm, same fold):

```
feed_tap  x[26.000,26.600] y[60.000,65.300]    y_arm = 65.000
nearest arm copper over it: y[68.700,69.300]   -> 3.4 mm AIR GAP
Re(Z) 0.1-1.2 ohm and NEGATIVE in places, across 520-1480 MHz
reactance monotonically capacitive, -60j -> +13j
detector duly reports "series crossing at 1251 MHz, R = 0.04 ohm"
no_dropped_primitives: PASS      engine verdict: ringing
```

The same geometry, connected, resonates at **793.05 MHz**. The disconnected
reading was **58 % high**.

### 1.2 The first point was the search window's own edge

`f_res = 1.2152 GHz` is *exactly* the top of that run's 0.5208–1.2152 GHz
search window, and iterates 1 and 2 sat at 92 % of the span. With no dip and no
positive-resistance crossing inside the window, the detector could only return
`argmin |S11|`, which lands on an edge. That is a property of where we looked,
not of the antenna.

**Neither defect is visible in a result.** Both runs are clean, keep every
primitive, and return plausible impedances. That is why both now have explicit
grades (§3).

---

## 2. The law

### 2.1 Effective length

Split the arm into copper that runs *along* the antenna and copper that runs
*across* it:

```
span = arm − n_limbs × amplitude          (along — counts in full)
limb = n_limbs × amplitude                (across — counts partly)

L_eff = span + η · limb  =  arm − (1 − η) · limb
```

η is the **limb participation factor**: the fraction of transverse copper the
resonance sees. The fold's limbs are pairs of anti-parallel conductors a
fraction of a millimetre apart, so their contributions partly cancel; η
measures how much survives. η = 1 recovers the unfolded quarter-wave law
exactly; η = 0 says only the span resonates.

The resonance condition keeps its old form and its old constant:

```
f_res × (L_eff + H) = C
```

### 2.2 Why this is cheap

`limb = n_limbs × amplitude` **does not depend on the arm** — growing the arm
grows the *span*, never the limbs. So `L_eff` is the arm minus a **constant
offset**, the law is linear with slope 1, and its inversion is exact:

```
hidden  = (1 − η) · n_limbs · amplitude
T       = arm − hidden + H                     ("effective total")
T_next  = T · f_meas / f0
arm_next = T_next − H + hidden
```

For a straight arm `hidden = 0` and this **is** the SR-583 expression,
`L_next = (L+H)·f_meas/f0 − H`, float for float. The generalisation cost the
straight-arm path nothing, which is the property SR-837 asked for and this keeps.

---

## 3. Method, and the grades that make it evidence

Solves are serial, ~3–7 min each on the 60 × 90 mm rig at 1.0 GHz
(1.15 M cells). Every run is graded before its physics is read:

| grade | what it catches | why it is not optional |
|---|---|---|
| `feed_and_short_touch_the_radiator` | SR-991 | a floating arm returns a plausible `Zin` |
| `passive_ok` (`|S11| ≤ 0 dB`) | rig failure | a passive port cannot return gain |
| `resonance_in_window` | §1.2 | `argmin` on an edge measures the window |
| `f_res_from = im_z_series_crossing` | wrong mode | an anti-resonance obeys a different law |
| engine verdict `decayed` | truncation | a marginal run is not a run |

### 3.1 The detector now distinguishes the two modes

A **series** resonance has `Im(Z)` *rising* through zero with a small `Re(Z)`;
an **anti**-resonance falls through zero with a large one. The old rule took
the crossing nearest `f0` regardless — which is how SR-744's 606 MHz / **290 Ω**
crossing was read as the antenna's resonance. The slope is an exact
discriminator and needs no threshold, so each crossing now carries `kind`, and
`f_res_from` distinguishes `im_z_series_crossing` from `im_z_anti_crossing`.

### 3.2 One variable at a time

SR-744's sweep grew the arm with `n_limbs` and `amplitude` fixed, which moves the
span — and therefore the compression ratio *and* the pitch — simultaneously.
Three series here, sharing one hub point so they are mutually calibrated, at a
**fixed** `f0_hz = 1.0 GHz` so the mesh, excitation and air margin are
identical throughout:

* **A — length.** `arm` varies at fixed fold. The axis the tuner steps on.
* **B — fold depth.** `amplitude` varies at fixed `arm`/`n_limbs`; unfolded
  copper constant, so anything that moves is the fold. `amplitude = 0` is the
  straight-arm control that pins `C`.
* **C — fold count at constant compression.** `n_limbs` varies with
  `n_limbs × amplitude` held at 32 mm, so `span` — and hence compression — is
  *identical* across the series while pitch changes 3×.

Series C is worth its cost for a reason that only appears on inspection: with
`span` fixed, `pitch/amplitude = span/(n·amplitude)` is **independent of n**.
So C holds the fold's *shape ratio* exactly constant and scales the fold, which
separates "η depends on shape" from "η depends on electrical size".

Data: `design/data/openems_836_meander_sweep.json` (full swept `|S11|` and
`Z(f)` curves included, so the fit can be redone without re-solving).

---

## 4. Result

10 solves, all admissible: every one decayed, stayed passive, found its
resonance **inside** the window via the **series** detector, and had a
connected feed. ~3–6 min each, 1.15–1.19 M cells.

### 4.1 The constant is not quite a constant

The two straight controls disagree, and by more than noise:

| control | arm | `f_res` | `C = f_res × (L+H)` |
|---|---:|---:|---:|
| `L070_n8_a0` | 70 mm | 883.2 MHz | 66 241 mm·MHz |
| `L100_n8_a0` | 100 mm | 676.0 MHz | 70 977 mm·MHz |

**C drifts 7.1 % across a 30 mm change in arm length**, with no fold involved
at all — the quarter-wave law's own constant is mildly length-dependent on this
rig (the longer arm sees a slightly different share of the dielectric and the
counterpoise). SR-583's straight-arm sweep quoted 3.9 % over a 75 % length change
at 2.45 GHz; this is the same effect, larger at sub-GHz.

**This matters for the fit and is easy to get wrong.** Extracting η against a
single `C` charges the fold for a drift the fold did not cause. Everything
below therefore uses `C(L) = 66 241 + 157.87·(L − 70)`, evaluated
self-consistently at `L_eff` rather than at the physical arm.

### 4.2 η, point by point

| id | arm | span | limb | n | amp | pitch | gap | f_res | L_eff | η |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `L085_n8_a4` | 85 | 53 | 32 | 8 | 4.00 | 6.62 | 6.03 | 903.9 | 67.92 | **0.466** |
| `L100_n8_a2` | 100 | 84 | 16 | 8 | 2.00 | 10.50 | 9.90 | 742.7 | 88.01 | **0.251** |
| `L100_n8_a4` | 100 | 68 | 32 | 8 | 4.00 | 8.50 | 7.90 | 793.0 | 80.65 | **0.395** |
| `L100_n8_a6` | 100 | 52 | 48 | 8 | 6.00 | 6.50 | 5.90 | 840.9 | 74.64 | **0.472** |
| `L115_n8_a4` | 115 | 83 | 32 | 8 | 4.00 | 10.38 | 9.78 | 700.3 | 95.30 | **0.384** |
| `L130_n8_a4` | 130 | 98 | 32 | 8 | 4.00 | 12.25 | 11.65 | 624.8 | 111.51 | **0.422** |
| `L100_n12_a2667` | 100 | 68 | 32 | 12 | 2.67 | 5.67 | 5.07 | 771.1 | 83.72 | **0.491** |
| `L100_n4_a8` | 100 | 68 | 32 | 4 | 8.00 | 17.00 | 16.40 | 666.4 | 101.98 | **1.062** |

Least squares over the seven `n_limbs ≥ 8` points gives

> **η = 0.448** — rms **1.47 %**, worst **2.58 %** in predicted frequency.

### 4.3 Against the law it replaces

| id | measured | unfolded law | err | η = 0.448 | err |
|---|---:|---:|---:|---:|---:|
| `L085_n8_a4` | 903.9 | 762.3 | −15.7 % | 909.9 | **+0.7 %** |
| `L100_n8_a2` | 742.7 | 676.0 | −9.0 % | 723.6 | **−2.6 %** |
| `L100_n8_a4` | 793.0 | 676.0 | −14.8 % | 780.8 | **−1.5 %** |
| `L100_n8_a6` | 840.9 | 676.0 | −19.6 % | 850.8 | **+1.2 %** |
| `L115_n8_a4` | 700.3 | 611.2 | −12.7 % | 689.5 | **−1.5 %** |
| `L130_n8_a4` | 624.8 | 560.8 | −10.2 % | 621.5 | **−0.5 %** |
| `L100_n12_a2667` | 771.1 | 676.0 | −12.3 % | 780.8 | **+1.3 %** |
| `L100_n4_a8` ⚠ **out of envelope** | 666.4 | 676.0 | **+1.4 %** | 780.8 | +17.2 % |

Note the *sign*. The unfolded law is wrong in the **same direction every time**
— it always predicts a frequency below the measured one, so a tuner stepping on
it always asks for a longer arm, and asks again next iteration. That is the
runaway shape SR-744 saw. The correction removes the bias, not just the
magnitude: the residuals straddle zero.

### 4.4 Two regimes, and the loose one is not a failure of the model

`L100_n4_a8` is the interesting point. It shares `arm`, `span` and `limb`
copper **exactly** with `L100_n8_a4` and `L100_n12_a2667` — series C was built
so those three differ only in how the fold is subdivided — and yet:

| n_limbs | pitch | gap | `f_res` | η |
|---:|---:|---:|---:|---:|
| 4 | 17.00 | 16.40 | 666.4 MHz | **1.062** |
| 8 | 8.50 | 7.90 | 793.0 MHz | 0.395 |
| 12 | 5.67 | 5.07 | 771.1 MHz | 0.491 |

η is **not monotone in n**, and the n = 4 fold has η ≈ 1 — its limbs count in
full. That is the physically right answer rather than an outlier: at a 16.4 mm
gap the limbs are too far apart to cancel, so the structure is electrically the
unfolded arm that it geometrically is. The other two, at 5–8 mm gaps, are
coupled and hide roughly half their limb copper. Between them the behaviour
**saturates** — tripling the limb count from 4 to 12 moves `f_res` by 16 %, but
going 8 → 12 moves it by only 2.8 %.

⚠ **A law fitted before series C ran would have shipped wrong.** With only the
six `n = 8` points, `η·pitch` looked constant (≈4.26 mm, 8 % spread) and
`η = κ/(n·span)` fitted them to a few percent. Both forms carried their
`n`-dependence entirely on extrapolation, and both were falsified the moment a
second limb count was measured — `η = κ/(n·span)` predicted 851 MHz for
`L100_n12_a2667` against 771 MHz measured. **Held-out predictions were recorded
before those two solves ran**, which is the only reason the failure is legible
rather than absorbed into a refit.

---

## 5. The correction as implemented

`_arm_step` combines the issue's three candidate approaches rather than
choosing between them:

1. **The model seeds it** (candidate *b*). With one measured point, `L_eff`
   gives the step outright.
2. **The measurement refines it** (candidate *a*, locally). With two usable
   points the exponent `m` in `f ∝ T^-m` is *measured* rather than assumed to
   be 1, and the step is taken on the measured one. An error in η shows up as
   `m ≠ 1` and is walked out — the tuner does not inherit the fit's mistakes.
   `m` is clamped to [0.25, 4.0] so a dead axis is bounded, not divided by.
3. **The bracket guarantees it** (candidate *c*). `f_res` falls as the arm
   grows, so once two points straddle `f0` they bracket the answer; any step
   leaving the bracket is replaced by a bisection of it. This is the part that
   cannot fail, and it is why the tuner is safe on folds the sweep never
   visited.

Each step records `how`, `m`, `hidden_mm`, `bracket`, and — after the next
solve — `f_measured_hz` and `law_ratio`, so a law that breaks is *reported*
rather than silently stepped on again (SR-837's pattern, at
`_ARM_LAW_BREAK_RATIO = 1.5`).

`_scaling_law` now grades `f_res × (L_eff + H)`, drops artefact points instead
of averaging them in, and says how many it dropped.

---

## 6. Convergence evidence

868 MHz, FR4 0.8 mm, H = 5 mm, 60 x 90 mm counterpoise, `tol_pct = 1.5`,
budget 6 solves, all three started from the same fold-aware bracket
(80.02 mm, see 6.4). Traces: `design/data/openems_836_convergence.json`.

**All three converge, on three distinct folds.**

| case | n_limbs | amplitude | solves | final arm | `f_res` | detuning | `R` at res | `S11(f0)` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `fine_n8_a4` | 8 | 4.00 mm | 4 | 90.481 mm | 855.32 MHz | **-1.46 %** | 4.62 Ω | -1.90 dB |
| `fine_n12_a2667` | 12 | 2.67 mm | 3 | 97.112 mm | 865.71 MHz | **-0.26 %** | 3.57 Ω | -1.27 dB |
| `coarse_n4_a8` | 4 | 8.00 mm | 2 | 77.195 mm | 864.53 MHz | **-0.40 %** | 28.48 Ω | **-10.04 dB** |

Every solve: engine `decayed`, feed and short connected, resonance inside the
window from `im_z_series_crossing` or a genuine `s11_minimum`. The step's own
predictions were graded in flight and held throughout (`law_ratio` 1.004-1.077).

Traces:

```
fine_n8_a4        80.024 -> 1085.00 MHz (+25.00 %)   quarter-wave law
                  96.864 ->  806.30 MHz ( -7.11 %)   exponent fitted over 2 pts, m=1.330
                  92.324 ->  840.51 MHz ( -3.17 %)   exponent fitted over 3 pts, m=1.375
                  90.481 ->  855.32 MHz ( -1.46 %)   converged

fine_n12_a2667    80.024 -> 1038.13 MHz (+19.60 %)   quarter-wave law
                  93.226 ->  900.98 MHz ( +3.80 %)   exponent fitted over 2 pts, m=0.792
                  97.112 ->  865.71 MHz ( -0.26 %)   converged

coarse_n4_a8      80.024 ->  831.54 MHz ( -4.20 %)   quarter-wave law
                  77.195 ->  864.53 MHz ( -0.40 %)   converged
```

### 6.1 What the fold bought

A straight arm resonating at 868 MHz on this rig needs **71.61 mm** of linear
span (solving `f x (L+H) = C(L)` with the measured length-dependent `C`).
Against that:

| case | span | vs straight |
|---|---:|---:|
| `fine_n12_a2667` | 65.11 mm | **-9.1 %** |
| `fine_n8_a4` | 58.48 mm | **-18.3 %** |
| `coarse_n4_a8` | 45.20 mm | **-36.9 %** |

which is the whole point of folding, and it is monotone in how aggressively the
arm is folded.

### 6.2 The match is a separate axis, and the coarse fold shows why

The two tight folds converge on **frequency** and stay unmatched (`R` = 3.6 and
4.6 Ω against a 50 Ω port, `S11` about -1.5 dB) — the sub-GHz
radiation-resistance regime SR-837 documented, where the arm moves the resonance
without raising `R_rad`. The tap (`tune_tap=True`) is the knob for that, and it
is deliberately not turned in these runs: they are evidence about frequency.

`coarse_n4_a8` is the exception and it is instructive: its limbs are 16 mm
apart, too far to cancel, so it radiates like the near-straight arm it
electrically is — `R` = **28.5 Ω**, `S11` = **-10.04 dB**, and **every control
check passes**. A loose fold buys less span reduction per millimetre but keeps
far more radiation resistance. That trade is worth knowing before choosing a
fold, and nothing in SR-744 could have shown it.

### 6.3 The guards, validated on the solver and not just in tests

Two of the three cases only converge *because* of guards this issue added, and
each was earned by a real failure:

* **The runaway guard.** Run from the *straight-arm* start, `coarse_n4_a8`
  produced SR-744's runaway from the tool built to prevent it — 62.36 -> 74.29 ->
  163.03 -> **634.43 mm**, with every point above `f0` (so no bracket could
  form) and a negative fitted exponent clamped into a huge extrapolation. With
  `_MAX_ARM_STEP_FRAC = 0.5` and `_MIN_USABLE_EXPONENT = 0.05` the same run
  stopped after 2 solves with `arm axis inverted` and a diagnosis. From the
  fold-aware start it does not enter that regime at all and converges in 2.
* **The anti-resonance guard.** `fine_n12_a2667` from the straight-arm start
  found only an `im_z_anti_crossing` at 616 MHz inside its window; the step
  refused to tune on it and stopped after one solve. Pre-SR-836 that would have
  been reported as the resonance at -29 % detuning and chased. Widening the
  window to the excitation's full support did **not** help — the series mode
  genuinely is not there at that arm length.

### 6.4 The third fix the acceptance run forced: start a folded arm from a folded bracket

`ifa_dimensions_mm` brackets the **effective** length. For a straight arm the
arm *is* that length; a fold needs extra unfolded copper to reach it, exactly
the amount it hides. Starting a meander at the straight-arm estimate begins the
search a whole hidden length short — **62.36 mm instead of 80.02 mm** at
868 MHz.

That is not a slow start but a wrong one: it is what put `fine_n12_a2667`'s
series mode outside the usable excitation band and `coarse_n4_a8` into the
inverted-sensitivity regime. `tune_ifa` now offsets a synthesized start by the
hidden length whenever a meander is present — the same fold-awareness already
applied to the `arm_within_synthesis_bracket` check.

⚠ `scaling_law` reports **9.51 %** / 4.42 % / 0.40 % against its <= 5 % bar.
The bar was set on a straight arm walking a few percent; `fine_n8_a4`'s trace
spans a **25 %** detuning from its first point, and the product tightens to
~1 % over its last two solves. Read it as a spread over the visited range, not
as a verdict on the converged geometry.

## 7. Validity envelope

**η = 0.448 is validated over, and only over:**

| axis | range measured | notes |
|---|---|---|
| `n_limbs` | **8 – 12** | 4 is outside; see §4.4 |
| `amplitude_mm` | 2 – 6 | 8 mm is outside |
| limb-to-limb gap | 5.07 – 11.65 mm | 16.4 mm is outside |
| compression `span/arm` | 0.52 – 0.84 | |
| unfolded arm | 85 – 130 mm | |
| `f_res` | 625 – 904 MHz | one board, one mesh |
| substrate / height | FR4 ε_r 4.4, 0.8 mm, H = 5 mm | lossless model |
| counterpoise | 60 × 90 mm | |

**Outside it, prefer the unfolded law.** A fold whose limbs do not couple is
electrically the arm it is drawn as: at `n_limbs = 4` / gap 16.4 mm the
unfolded law was within 1.4 % and this correction was 17.2 % out. The regime
boundary was **not** located — one loose fold was measured, so all that can be
said is that it lies between an 11.65 mm and a 16.4 mm gap. `gap/amplitude`
does *not* separate the regimes (the loose point's 2.05 sits inside the coupled
points' 0.98–4.95), so absolute gap or absolute amplitude is the likelier
marker. Locating it needs a dedicated gap sweep at fixed `n_limbs`.

**One board.** Every number here is from one counterpoise, one substrate and
one height. η is a coupling coefficient between neighbouring limbs, so it
should be substrate- and pitch-driven rather than board-driven — but that is an
expectation, not a measurement, and nothing here tests it.

**Why a mediocre η is still safe.** The correction is a *seed*. From the second
solve the step rides a measured exponent, and from the moment two points
straddle `f0` the bracket owns the answer. Being out of envelope costs
iterations, not convergence — which is why shipping a fitted constant with an
honest envelope beats shipping a three-parameter law fitted to eight points.

---

## 8. What this does not settle

* **The tap law on a folded arm.** `_tap_step`'s `sin²(βℓ)` now reads the
  tap's *achieved arc length* (SR-991 can move it), but the interaction between
  the fold and the tap law is unmeasured. SR-837 already established the sin² law
  is a local probe wrong in both directions by 5.7× and 34×; nothing here
  improves that.
* **SR-744's cost table.** The ~6.6 dB realized-gain fold cost and the
  η_rad 0.877 → 0.626 drop were measured on the same geometry family as the
  broken sweep and should be re-taken. A disconnected radiator radiates poorly,
  which is indistinguishable from a lossy fold in those numbers.
* **Loss.** The substrate is still modelled lossless (SR-593), and a meander's
  higher Q concentrates current, so efficiency remains an upper bound with more
  room under it than the straight arm's.
