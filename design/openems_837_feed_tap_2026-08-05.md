# SR-837 — the feed tap: a 2-D `(arm, tap)` search, and the ceiling it exposes

**2026-08-05.** `tune_ifa` turned one knob. SR-583 slice B lands −36.3 dB at
2.45 GHz that way, so the arm-only loop was never wrong — it was *incomplete*.
SR-744 then measured the incompleteness: **R at resonance of 2.5–4.5 Ω against a
50 Ω port in every 868 MHz run, straight arm included.** Lengthening the arm
moves the resonance onto f0; it does not raise `R_rad`.

This slice adds the tap as a second search variable, and — the part that turned
out to matter more than the search — makes the tap's *reachable ceiling* a
reported number, so an unmatchable antenna is diagnosed in one solve instead of
discovered by exhausting a budget.

## 1. Why it is one 2-D search and not two 1-D searches

`ifa_dimensions_mm`'s own docstring already carried the disproof of the
sequential plan (2.45 GHz, fixed 18.86 mm arm, tap swept alone):

| tap | dip freq | dip depth | −10 dB BW |
|---|---|---|---|
| 0.06 | 2.255 GHz | −12.6 dB | 125 MHz |
| 0.25 | 2.850 GHz | −11.6 dB | 315 MHz |

The tap moved the band centre **26 %** and the bandwidth **2.5×**. So "solve
the arm, freeze it, then trim the tap" cannot work: the trim detunes the thing
it was standing on.

The implementation is a **coordinate descent where each tap step is followed by
a fresh arm loop**, both steps taken on a law rather than a gradient:

* **arm** — `f_res·(L+H) = const` ⇒ `L_next = (L+H)·f_meas/f0 − H`. Unchanged
  from slice B; `_arm_loop` is that loop lifted out verbatim so the 2-D path
  reuses it rather than re-deriving it.
* **tap** — the tapped shorted resonator. Current is maximum at the short and
  zero at the open end, so a tap at electrical distance `ℓ` sees
  `R_in(ℓ) = R_ref·sin²(π/2 · ℓ/(L+H))`. One measured `(ℓ₀, R₀)` fixes `R_ref`;
  inverting for `R_in = 50 Ω` gives the next tap directly.

The arm loop is **warm-started** from the previous tap's converged arm, which
is what keeps the cost bounded: the first arm loop pays full price, later ones
start within a few percent.

Both laws are *reported and falsifiable*, which is the point of keeping the
history: `scaling_law` checks `f_res·(L+H)` is constant across visited arms
(the existing check), and the new `tap_law` checks `R_in/sin²(π/2·ℓ/(L+H))` is
constant across visited taps. A search that converged while its law failed
would be curve-fitting.

## 2. The bug this nearly shipped: −10 dB is a window, not a point

The first cut of `_tap_step` tested the reachable ceiling against **50 Ω** and
declared saturation below it. That is wrong, and wrong in the expensive
direction — it calls achievable matches impossible.

`|S11| = |R−50|/(R+50)`, so `|S11| ≤ −10 dB` on a purely real R is the interval

```
match_window_ohm(-10 dB) = 25.97 … 96.25 Ω        (a factor of 3.7)
```

A tap whose ceiling is **31.7 Ω** looks hopeless against "match to 50 Ω" and is
in fact a **−13.2 dB** match. `_tap_step` therefore aims at 50 Ω (the centre of
the window, and the best place to stand) but declares failure only against the
window's **lower edge**, and *clamps* to the tap bound in between. Applied to
SR-744's own measured numbers the distinction is the whole result:

| counterpoise | measured R @ tap 0.25 | `R_ref` | ceiling @ tap 0.85 | verdict |
|---|---:|---:|---:|---|
| 30 × 40 mm | 2.5 Ω | 19.8 Ω | **17.6 Ω** | **saturated** — under the 26 Ω edge; no tap matches it |
| 60 × 90 mm | 4.5 Ω | 35.6 Ω | **31.7 Ω** | clamped, and **−13.2 dB** — matchable |
| 2.45 GHz slice B | 48.6 Ω | 486 Ω | 383 Ω | vast headroom — which is why arm-only sufficed |

That table is a *prediction* from SR-744's numbers, made before spending a solve,
and it says the counterpoise decides whether the tap has anything to work with.
Which is exactly the issue's warning, arriving from the other direction.

## 3. The stated counterpoise, and what one solve costs

**Counterpoise: 60 × 90 mm** (`gnd_len_mm=60, gnd_width_mm=90`), FR4 ε_r 4.4 /
0.8 mm, arm height 5 mm, trace 0.6 mm, board 90.0 × 66.3 mm. Stated, not tuned
away. SR-744 measured 30 × 40 → 60 × 90 buying **+7.1 dB** (straight) and
**+8.6 dB** (meandered) of realized gain, and at 868 MHz a 40 mm ground plane
is λ/8.6. §2's table says the same thing in impedance: the small counterpoise
is not tap-matchable at all.

One solve, measured on this box: **1 048 572 cells, 18.0 min wall**
(`time_one.py`, 4 OpenMP threads, box at load 30–76 from sibling lanes). The
2.45 GHz control is 312 800 cells — **3.35× the cells and ~2.8× the timesteps**,
which is why sub-GHz search cost is the binding constraint here and why a naive
2-D grid sweep was never on the table.

## 4. The calibration solve — and it reproduces SR-744 exactly

One solve at the synthesized arm (62.36 mm) and the default tap (0.25):

```
engine_health   decayed / healthy / reached_end_criteria: true / no dropped primitives
f_res           957.21 MHz   (from im_z_zero_crossing — the "does not work yet" detector)
R at resonance  4.374 Ω
Z at 868 MHz    1.99 − 22.16j Ω
|S11| at f0     −0.58 dB      (no −10 dB band anywhere)
detuning        +10.28 %
```

`Z at f0 = 1.99 − 22.16j` against SR-744's independently-measured **1.99 − 22.2j**
for the same geometry. The rig reproduces, so the numbers below are physics.

⚠ Read which detector fired: `im_z_zero_crossing`, and the sweep carries **three**
crossings — 479 MHz at 3853 Ω (anti-resonance), 957 MHz at 4.4 Ω (the series
resonance), 1128 MHz at 193 Ω. `argmin |S11|` would have said 1089 MHz. This is
the SR-744 trap intact: on an unmatched antenna the resonance must come from
`Im(Z)=0` with `Re(Z) > 0`, and quoting the dip would be a 14 % error.

**Feeding that measured 4.374 Ω into the tap law:**

```
R_ref     34.59 Ω          ceiling @ tap 0.85   30.86 Ω     →  −12.5 dB
```

So the tap *can* match this antenna, but only by going to its bound, and it
gets there with no margin to spare. That prediction cost zero extra solves — it
falls out of a number `_port_resonance` was already returning.

## 5. The 2.45 GHz non-regression, measured

SR-837 says do not buy generality by regressing the −36 dB result. Two
independent pieces of evidence, neither of them an assertion in prose:

1. **The slice B acceptance test, run against the engine on this branch:**
   `pytest -m openems tests/test_openems_ifa.py` → **1 passed in 398.65 s**.
   That test asserts convergence in ≤ 4 solves, `|S11| ≤ −10 dB`,
   `f_res_from == "s11_minimum"`, a −10 dB span covering 2.400–2.4835 GHz, the
   arm inside its synthesis bracket, `scaling_law.ok`, and `Prad > 0`.
2. **A pinned regression on the code path itself** —
   `test_arm_only_mode_is_untouched_by_the_two_d_search` drives `tune_ifa`
   against a synthetic antenna and asserts the tap never moves, the sim-dir
   names are still `<dir>_i<N>`, and the solve sequence is unchanged. It fails
   if a future edit routes the default through the 2-D loop.

The reason the default path *can* be left alone is visible in §2's table: at
2.45 GHz `R_ref` is **486 Ω** against a 50 Ω port. The tap has a factor of ten
of headroom there, so the arm alone lands the match. Sub-GHz has 34.6 Ω. The
arm-only loop was never wrong — it was operating in the regime where the second
knob does not bind.

## 6. The acceptance run — and it does not pass

`tune_ifa(f0_hz=868e6, tune_tap=True, max_iter=7, arm_iter_per_tap=3,
tol_pct=1.5, gnd_len_mm=60, gnd_width_mm=90)`, from the bracketed synthesis
start. **3 solves, 63.7 min wall, `converged: false`.** Every solve
`decayed / healthy / reached_end_criteria: true`, no dropped primitives.

| solve | arm | tap | f_res | detuning | R at res | \|S11\| @868 | −10 dB BW |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 62.36 mm | 0.25 | 957.2 MHz | +10.28 % | 4.374 Ω | −0.58 dB | 0 |
| 1 | 69.28 mm | 0.25 | 889.8 MHz | +2.51 % | 3.378 Ω | −0.90 dB | 0 |
| 2 | **71.15 mm** | 0.25 | **873.3 MHz** | **+0.61 %** | **3.147 Ω** | −1.01 dB | 0 |

```
scaling_law   product_spread 3.08 %  (bar <= 5 %)   -> ok
stop_reason   tap saturated: R_ref = 24.5 ohm ... the most the tap can reach
              at feed_frac=0.85 is 22.0 ohm — below the 26.0 ohm lower edge
              of the -10 dB window. This antenna is not tap-limited, it is
              RADIATION-RESISTANCE limited: a bigger counterpoise or more
              height, not more solves.
```

**The arm knob did its job perfectly.** Detuning +10.28 → +2.51 → +0.61 %, and
`f_res × (L+H)` held to **3.08 %** across the three arms — the quarter-wave law
transfers cleanly to a *straight* 868 MHz arm (contrast SR-744's folded arm:
58.2 %). At solve 2 the antenna is genuinely resonant on target:
`Z(868 MHz) = 2.92 − 1.88j Ω`, reactance essentially nulled.

It is 2.9 Ω. That is the entire problem, and no arm length fixes it.

### The finding: R *falls* as the arm is tuned onto f0

The pre-run prediction from the **untuned** geometry (§4) was `R_ref = 34.6 Ω`,
ceiling 30.9 Ω, i.e. a −12.5 dB match — matchable. The **tuned** geometry gives
`R_ref = 24.5 Ω`, ceiling 22.0 Ω — not matchable.

The difference is the third column of the table: `R` at resonance drops
**4.374 → 3.378 → 3.147 Ω (−28 %)** as the resonance is walked down from
957 MHz to 873 MHz. The tap fraction barely moved the referred value
(`sin²` went 0.1258 → 0.1287); the *radiator* got less resistive. It had to:
the counterpoise is a fixed 60 × 90 mm, so moving the resonance down 9 % makes
the whole structure electrically smaller, and radiation resistance falls with
it. **`R_ref` measured on an antenna that is not yet on frequency overstates
what you will have when it is** — a trap worth naming, because §4's cheap
one-solve prediction was optimistic by exactly this much and would have
justified spending the rest of the budget on an unreachable target.

### What the search got right

It spent **3 solves, not 7**. The saturation test fired the moment the tap
step was computed, so the budget was not burned discovering by exhaustion what
one closed-form inversion could say immediately. And it says the actionable
thing — *radiation-resistance limited, raise the counterpoise or the height* —
rather than `converged: false`.

That is the real deliverable of this slice. The 2-D loop is the mechanism; the
**reported ceiling** is what makes a failure diagnostic instead of mysterious.

## 7. Cost, honestly

| | solves | wall |
|---|---:|---:|
| arm-only @ 2.45 GHz (slice B, unchanged) | **2** | ~4 min |
| arm-only @ 2.45 GHz acceptance test, this branch | 2 | 6.6 min |
| one 868 MHz solve, 60 × 90 mm | 1 | **18–24 min** |
| **2-D search @ 868 MHz, to the saturation verdict** | **3** | **63.7 min** |

A sub-GHz solve is 3.35× the cells and ~2.8× the timesteps of the 2.45 GHz
control, so the search cost is dominated by the *frequency*, not by the extra
dimension. The 2-D loop's own overhead is one arm loop per tap step; had the
tap not saturated, the warm start makes later arm loops cheap (they begin
within a few percent). **No 2-D grid sweep was run and none should be** — at
~20 min a point, even a 4 × 4 grid is 5 hours for what two law inversions
answer.

## 8. Falsifying our own law — the most useful solve of the night

§6's verdict rested on an **extrapolation**: one point at `feed_frac = 0.25`
inverted to a ceiling at `feed_frac = 0.85`, a 3.4× move on a law fitted from a
single measurement. That is exactly the kind of step this repo has been burned
by, so it got one solve of scrutiny.

`simulate_ifa(arm_mm=71.1494, feed_frac=0.85, 60 × 90 mm)`, 11.5 min,
`decayed / healthy / reached_end_criteria: true`, no dropped primitives:

| tap | R_ref implied | predicted R | **measured R** | f_res |
|---|---:|---:|---:|---:|
| 0.25 | 24.45 Ω | — | 3.147 Ω | 873.3 MHz |
| 0.85 | **0.72 Ω** | 21.99 Ω | **0.644 Ω** | **1005.7 MHz** (+15.9 %) |

**The law is wrong by 34×, and wrong in direction** — R *fell* where `sin²`
says it rises. `Z(868 MHz) = 0.32 − 15.34j Ω`, `|S11| = −0.10 dB`: worse than
where it started.

The mechanism is visible in the frequency column. `R_in ∝ sin²(π/2·ℓ/(L+H))`
assumes the feed is a **perturbation on a fixed current distribution**. At 80 %
of the arm it is not: the tap restructures the resonant mode (+15.9 %), the
10.7 mm stub beyond the tap stops being the radiator, and the referred `R_ref`
collapses from 24.5 Ω to 0.72 Ω. The law is a good *local* step and a bad
extrapolation.

Two changes fell out of that, both now in the code:

* **`_MAX_TAP_STEP_FRAC = 0.15`** — a single tap move is capped, so the search
  hops and re-measures rather than leaping across the arm on one inversion.
* **the tap law is graded during the search**, not only afterwards: a step whose
  measured R misses its prediction by more than 3× stops the search with
  `tap law broke`. `scaling_law` grades the arm's law after the fact; the tap's
  had to move earlier, because each wrong step costs 20 minutes.

**One asymmetry survives, and it is what keeps §6's refusal valid.** The
extrapolated ceiling was *optimistic* — 22.0 Ω predicted against 0.644 Ω
measured. So `saturated` (ceiling below the match window) is a **conservative**
verdict: the true ceiling is lower still, and refusing was right. The converse
does not hold. A ceiling *above* the window is not a promise of a match, only
the absence of a proof against one — and §4's cheerful one-solve "−12.5 dB,
matchable" prediction is the worked example of why.

## 9. What is not proven

**The acceptance bar is not met, and this doc does not claim it.** SR-837 asked
for `S11 ≤ −10 dB at 868 MHz on a stated counterpoise, with bandwidth reported,
from the bracketed start`. On 60 × 90 mm the best achieved is **−1.01 dB with
zero −10 dB bandwidth**, and §6 gives the measured reason: the antenna is
resonant on target (`Z = 2.92 − 1.88j Ω`, detuning +0.61 %) at **2.9 Ω**. It is
radiation-resistance limited, not tap limited. What is shipped is the second
knob, the law it steps on, the ceiling it reports, and the measurement that the
knob is *insufficient at this board size* — which is a different claim from the
one the issue hoped for, and is stated as such.

Specifically still open:

1. **A converged 2-D run against the solver.** The tap step never fired at
   868 MHz — the saturation test stopped the search first — so the *convergent*
   path (tap moves, arm re-converges, match closes) is demonstrated only against
   the synthetic antenna in the tests. The one real tap move made was §8's
   deliberate falsification, and it went the wrong way.
2. **The capped step and the in-flight law-break detector (§8) are unit-tested,
   not solver-tested.** They were written *from* the falsification, after the
   868 MHz run had already stopped.
3. **How `R_ref` scales with the counterpoise and with the arm height** is
   unmeasured. The saturation message recommends "a bigger counterpoise or more
   height" on physical grounds, not on a fitted law from this rig. A height
   sweep is the cheap one — height barely moves the cell count while the
   counterpoise does not — and is the natural next measurement.
4. **`R_ref` measured off-resonance is optimistic** (§6: 34.6 Ω untuned vs
   24.5 Ω tuned) and **extrapolated `R_ref` is optimistic again** (§8: 22.0 Ω vs
   0.644 Ω). Both errors point the same way, so the refusal is safe, but neither
   bias is quantified beyond these two points.
5. `η_rad = 0.989` on the best run is an **upper bound** — the substrate is
   modelled lossless (SR-593), and this arm is high-Q.
6. **The meander is untouched.** SR-836 wanted matched runs to fit its law on;
   this slice does not supply them at 868 MHz.

## 10. Next

1. **Measure the height lever** — a `height_mm` sweep at fixed 60 × 90 mm,
   reading `R_ref` at each. It is the cheapest knob in cells and the one §6's
   stop message names first. If `R_ref` clears 26 Ω the 2-D search finally has a
   convergent case to prove itself on.
2. **Then re-run the acceptance** on whatever geometry clears, and report the
   bandwidth the issue asked for.
3. **SR-836** still needs matched sub-GHz runs; it is blocked on (1) and (2), not
   on the tap search itself.
4. Consider whether `IFA_ETA_RAD_FLOOR`-style control checks should include a
   **`R_ref` floor** — a sub-GHz IFA that cannot reach its match window is a
   design error the generator could refuse at synthesis time, before any solve.

---

## 11. Update, 2026-08-06 — the height lever measured, and the cap's own premise falsified

Two more solves landed after §10 was written. They close §9 items 2 and 3 and
**overturn** §9 item 4. Both are `decayed / healthy / reached_end_criteria:
true` with no dropped primitives.

### 11.1 The height sweep (§10 item 1) — 6 solves, `height_mm=10`, 60 × 90 mm

Run pre-cap, so it also shows what the uncapped search does:

| it | arm mm | tap | f_res MHz | detuning | R at res | S11@868 |
|---:|---:|---:|---:|---:|---:|---:|
| 0 | 57.36 | 0.25 | 1099.1 | +26.6 % | 60.27 Ω | −0.81 dB |
| 1 | 75.29 | 0.25 | 836.9 | −3.6 % | 5.80 Ω | −3.56 dB |
| 2 | 72.24 | 0.25 | 847.1 | −2.4 % | 5.997 Ω | −2.93 dB |
| 3 | 72.24 | **0.85** | 1068.4 | +23.1 % | 1.61 Ω | −0.19 dB |
| 4 | 91.23 | 0.85 | 1055.1 | +21.6 % | 2.36 Ω | −0.25 dB |
| 5 | 113.06 | 0.85 | 1138.2 | +31.1 % | 93.59 Ω | −0.46 dB |

**The height lever is real but insufficient on its own**: doubling height 5 → 10 mm
roughly doubles R at resonance on target (3.15 → 6.00 Ω at ≈ −2.4 % detuning).
Linear extrapolation to the 26 Ω window edge asks for ~43 mm of height, which is
not a board antenna. §6's "radiation-resistance limited" reading survives *for
the arm-tuned, tap-0.25 geometry*.

It also stopped with the same `saturated` refusal — but computed **from iteration
3's collapsed 1.6 Ω**, i.e. from the far side of an uncapped 0.60 tap jump.

### 11.2 The capped step, run deliberately — §9 item 2 is now solver-tested, and it fails

The cap (`_MAX_TAP_STEP_FRAC = 0.15`) was justified by "the law is LOCAL". That
is now measured, at the anchor 11.1 refused from (`height 10 mm`, arm 72.2421,
tap 0.25 → 0.40 — exactly one capped step):

| tap | predicted R | measured R | f_res | miss |
|---:|---:|---:|---:|---:|
| 0.25 | — | 5.997 Ω | 847.1 MHz | — |
| **0.40** | **14.15 Ω** | **80.244 Ω** | **1128.4 MHz** | **5.7× HIGH** |
| 0.85 | 21.99 Ω (at h=5) | 0.644 Ω (h=5) | 1005.7 MHz | 34× low |

**The law is wrong at the capped scale too, and in the opposite direction.** So
capping does not keep the step "inside the regime where it is a law"; it only
bounds how far a wrong guess travels. Every tap step is a probe to re-measure.
The in-flight grader (§8, >3× ⇒ `tap law broke`) fires on this point — the
shipped search flags rather than silently walking on.

### 11.3 What this overturns: `saturated` is **not** a conservative verdict

§9 item 4 argued both `R_ref` biases point the same way, so refusing is safe.
The counter-example is 11.1 vs 11.2 on the *same geometry*: the search declared
a 2.4 Ω ceiling and stopped, while one capped step from its own anchor measures
**80 Ω** — comfortably inside the 26–96 Ω window. A refusal that reads as a fact
is how a matchable antenna gets abandoned.

`_tap_step`'s message now says the ceiling is an extrapolation from one point,
names both measured failure directions, and tells the caller to re-measure one
capped step away before believing it. Two tests pin that it cannot silently
return to over-claiming.

### 11.4 What is still open (revised)

- **Still no converged 2-D acceptance run at 868 MHz.** 11.2 is one solve, not a
  search: it lands a genuine **−11.73 dB match with 58.6 MHz of −10 dB
  bandwidth** — but at **1128 MHz**, because the same tap step moved f_res
  +33 %. The structure *can* match; co-solving `(arm, tap)` back onto 868 MHz is
  the unfinished work, and 11.2 says the arm loop will have to travel far.
- The tap's authority is **much larger than the law credits** (6 → 80 Ω for
  Δtap = 0.15). Any future fit should be to measured `(tap, R, f_res)` triples,
  not to `sin²`.
- η_rad and the meander items (§9.5, §9.6) are unchanged.
