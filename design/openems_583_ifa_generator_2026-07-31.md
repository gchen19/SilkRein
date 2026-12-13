# SR-583 slice B — the IFA generator

**Status: SHIPPED.** `openems/ifa.py` + `openems_synthesize_ifa`. Slice A
(`design/openems_583_patch_control_closeout_2026-07-30.md`) is the foundation
and had to land first — this slice depends on both of its bug fixes.

---

## 1. Result

`tune_ifa()` at its defaults — FR4 (ε_r 4.4, 0.8 mm), 5 mm arm height,
40 × 30 mm counterpoise, 310 k cells, ~2 min per solve:

| | measured | SR-583 slice B bar |
|---|---|---|
| iterations to converge | **2** | — |
| arm | 18.87 → **22.71 mm** | inside the synthesis bracket |
| \|S11\| at 2.45 GHz | −5.3 → **−36.3 dB** | ≤ −10 dB |
| Zin at f0 | **48.6 − 0.5j Ω** | — |
| −10 dB bandwidth | **294 MHz** (2.321–2.615 GHz) | "reported" |
| directivity | **2.20 dBi** | physical for a finite counterpoise |
| η_rad (lossless substrate) | **0.987** | — |
| front-to-back | 1.0 dB | omnidirectional, as a board-edge IFA should be |

The −10 dB span covers all of 2.400–2.4835 GHz ISM, which the acceptance test
asserts directly rather than trusting the centre frequency.

**The quarter-wave law is validated over a real sweep**, not just the tuner's
own two points — arms 16 / 20 / 24 / 28 mm:

| arm (mm) | L+H | f_res (GHz) | product |
|---|---|---|---|
| 16 | 21 | 3.304 | 69.39 |
| 20 | 25 | 2.689 | 67.22 |
| 24 | 29 | 2.367 | 68.65 |
| 28 | 33 | 2.119 | 69.94 |

`f_res × (L+H)` holds to **3.9 %** across a 75 % change in length. That is the
physics the tuner exploits, measured rather than assumed — and `tune_ifa`
re-checks it on its own iterates every run (`scaling_law`), so a run that
converged onto a *different* mode (a higher harmonic, the feed line, the
counterpoise) would be caught rather than shipped.

## 2. Why the closed form is a bracket, not a number

SR-583 said it: *"the closed forms for IFAs are crude and ground-plane
dependent."* So `ifa_dimensions_mm` returns `arm_min` / `arm` / `arm_max` from
the two defensible limits on ε_eff — 1 (no loading) and (ε_r+1)/2 (fully
loaded) — and nothing in between is claimed.

The Hammerstad microstrip ε_eff is **wrong here by construction**: an IFA's
keepout exists precisely so there is *no reference plane under the radiator*,
and Hammerstad assumes one. Using it would size the arm for a wave that is
never that slow.

Making it a bracket is what makes the model falsifiable. A point estimate can
only be "close"; a bracket can be *missed*, and `arm_within_synthesis_bracket`
is a real check that would fail loudly. The tuned 22.71 mm sits inside
[13.62, 25.59].

## 3. Two silent geometry bugs, and what they looked like

Both cost solves before the physics was even reachable. Both are now
regression-tested in `tests/test_openems_ifa.py`.

### 3.1 The feed strip past the port — an open shunt stub

The feed microstrip originally ran from the arm all the way to the board edge.
The port sits partway along it, so **everything below the port was an
open-circuited stub** — ~80° of line at 2.45 GHz, i.e. −j9 Ω straight across
the feed.

Measured effect: input impedance at resonance **0.58 Ω**. The diagnosis that
this invites is "the antenna is a dead short" or "the tap is hopeless". Both
wrong: the antenna was resonating at 2.560 GHz, **4.5 % from target**, i.e. the
synthesis was already good. Fixing the stub took Zin at resonance from 0.58 Ω
to 10.3 Ω and produced a real −13.2 dB dip.

**Lesson:** a lumped port is not a probe you can drop anywhere on a trace. Any
copper beyond it is part of the circuit under test.

### 3.2 One un-rounded shared edge — a 19 nm sliver

The port's `x − w/2` and the feed rectangle's `x1` are the *same edge*. One was
rounded, the other was not, so they differed by **19 nm**. `SmoothMeshLines`
then graded a 92-cell chain out of that sliver and the CFL timestep collapsed
to **5.6e-17 s** — five orders below the physics, i.e. a run that never
finishes.

This is the SR-288 sliver class, reached by a different road: not colliding
thirds-rule straddles, just a missing `round()`. `_ifa_layout` now rounds every
coordinate once, in one place, and `_build_ifa` additionally runs
`merge_close_lines` before smoothing as defence in depth. dt recovered to
5.8e-13 s and the cell count fell 657 k → 310 k.

**Lesson:** `fdtd.Run(setup_only=True)` prints the smallest timestep. Read it
before launching a solve — it is free and it catches this class instantly.

## 4. The resonance detector — right answer depends on the question

This slice broke `argmin |S11|` and then broke its replacement, so both
failures are now encoded in `farfield._port_resonance`.

* **Unmatched antenna** (|S11| ≈ 1 everywhere): `argmin |S11|` is meaningless.
  It reported **3.395 GHz** on a structure resonating at **2.560 GHz** — a
  38 % error that did not exist. A wide sweep showed why: the deep dips in
  that model (down to −27 dB above 5 GHz) belonged to the **counterpoise and
  feed line**, not the antenna. Only `Im(Z) = 0` means anything here.
* **Matched antenna**: `Im(Z) = 0` becomes the wrong one. The same IFA tuned
  to a **−14.9 dB dip at 2.420 GHz** — a working antenna with 240 MHz of
  bandwidth — had no `Im(Z)` crossing until 3.37 GHz, because a matched IFA's
  reactance skims zero without crossing. Picking the crossing would have
  reported +38 % detuning on an antenna sitting on target.

Resolution: use the `|S11|` minimum when it is a genuine dip (≤ −6 dB and not
against a window edge), else fall back to `Im(Z) = 0` nearest f0 with
`Re(Z) > 0`. **`f_res_from` always reports which**, and it is diagnostic in
itself: a result whose resonance came from the fallback is describing an
antenna that does not yet work. The acceptance test asserts
`f_res_from == "s11_minimum"` for exactly that reason.

## 5. The feed tap is not an impedance-only trim

The textbook picture — `R_in ∝ sin²(βℓ)`, rising from the short to the open
end, frequency untouched — does not survive measurement. Sweeping the tap
alone on a fixed 18.86 mm arm:

| tap | dip freq | depth | −10 dB BW |
|---|---|---|---|
| 0.06 | 2.255 GHz | −12.6 dB | 125 MHz |
| 0.12 | 2.420 GHz | −14.9 dB | 240 MHz |
| 0.18 | 2.585 GHz | −13.2 dB | 295 MHz |
| 0.25 | 2.850 GHz | −11.6 dB | 315 MHz |

The tap moved the band centre **26 %** and the bandwidth **2.5×**. Both knobs
move frequency; only the arm has an exact law behind it, which is why the tuner
turns the arm and *reports* the match rather than chasing it. The docstring
carries this table so nobody re-derives it from the textbook.

## 6. Honest scope

* **The substrate is lossless** (`epsilon` only, no loss tangent). η_rad 0.987
  is an upper bound that excludes laminate loss; on FR4 at 2.4 GHz that is not
  a rounding error. SR-593.
* **It is a control, not a board.** The counterpoise is a bare rectangle. A
  real design has a battery, a shield can, a connector and a hand next to the
  antenna, every one of which detunes it. The output is a starting geometry
  plus a tuning method.
* **The emitted board carries a real `copperpour not_allowed` keepout**,
  because SR-662 measured what happens without one: the pour refills over the
  radiator and shorts it, in the model *and* on the board.
* **Emitted == simulated.** `_ifa_layout` is the single source of both, and a
  test asserts every rectangle in the simulated layout appears in the emitted
  file. A generator whose two halves can drift is worse than none.
* **Not done:** the meandered monopole for 868/915 MHz (SR-583 slice B's second
  half — a straight λ/4 is 82 mm and rarely fits), and reproducing TI's
  SWRA117D meander parametrically. SWRA117D informed this geometry (its ground
  pad is a **thru_hole**, i.e. the short is a via to the plane — which is how
  this rig feeds) but its 53-point meander is not synthesized.
* **Slice C** (antenna keepout rules, shared predicate with SR-516) is untouched.

## 7. Eyeball

`kicad_mcp/renders/pcb/2026-07-31/ifa_2p45ghz/` (gitignored, local). F.Cu shows
the arm, the short with its via at the plane edge, and the two-width feed;
B.Cu shows the counterpoise stopping exactly at the keepout with the radiator
entirely outside it. That is the check that the emitted file is the structure
that was simulated, and it is not substitutable by a passing test.
