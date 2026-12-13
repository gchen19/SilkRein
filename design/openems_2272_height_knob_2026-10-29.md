# SR-2272 — the height knob: A/B of the tuner's third coordinate on two real boards

Written 2026-10-29 on branch `feat/2272-openems-openems-synthesize-ifa-gets-a`
(PR SR-2281, off `main` b9540f85), under tracking SR-2201. Follows
`design/openems_2192_band_coverage_2026-10-26.md`, whose X-knob sweep
(`design/openems_2192_x_sweep_A.json`) measured `height_mm` as the
series-reactance knob — X at the dip +44 → +32 → +15 → −4 → −20 Ω over
4 → 5 → 6 → 8 → 10 mm, about −11 Ω/mm at 2.44 GHz on 1.6 mm FR4, zero near
7.5 mm where the board read −24.9 dB and covered all of BLE unmatched (the 5 mm
control covered 51 %) — and `feed_frac` as a knob that moves X together with
R and cannot zero it.

## What shipped

`tune_ifa(tune_height=…, height_max_mm=…, height_min_mm=…, x_tol_ohm=…)` and
the same three (less the floor) on `openems_synthesize_ifa`, forwarded only
when set. The search (`ifa_tune._advance_search`) is a coordinate descent
over `(arm, feed_frac, height)`:

1. the arm loop puts the dip on f0 (unchanged);
2. while `|R − 50| > r_tol_ohm` the **tap** steps (unchanged, SR-837 / SR-2192);
3. once R is within tolerance — or the tap cannot move: saturated, at a
   bound, or its law broke on a straight arm — and `|X at the dip| >
   x_tol_ohm` (10 Ω), the **height** steps by `Δh = −X / slope`
   (`ifa_height.height_step`): the prior slope `−11 Ω/mm × f0 / 2.44 GHz`
   for the first step, the secant measured on this board over the last two
   distinct heights after that; each step capped at half the current height
   and clamped to `[height_min_mm, height_max_mm]` (1 mm and 2× the start
   unless the brief's allowance is passed). The arm is warm-started at
   `arm − Δh` (the quarter wave is on L + H).

The step is graded in flight (`grade_height_step`): a move that takes X the
wrong way stops the search ("height law broke"); a miss in size is re-fitted
by the next secant. `height_steps` records each step (X before, slope and
whether it was the prior or measured, Δh, cap/clamp, X measured after, law
ratio); `height_law` is the fitted slope beside `scaling_law` / `tap_law`
(dips only; the bar is every secant negative and the mean ≥ 2 Ω/mm — the
spread is reported, not graded, because the sweep's own law is concave);
every `history` row carries `height_mm`, `x_at_res_ohm` and the `knob` that
produced it; `best.control.checks` gains `series_reactance_zeroed_at_the_dip`
when the knob was on, and `height_hint` names the knob (and the series
element from `ifa_coverage.series_element_for_x`) when it was off and X is
what the tune could not fix. `resonance.x_at_res_ohm` is new beside
`r_at_res_ohm`: X is read **at the dip**, not at f0 (a detuned dip adds its
slope to X at f0).

## The A/B

`kicad_mcp/scripts/openems_2272_height_ab.py --out design/openems_2272_height_ab.json
--sim-dir <scratch> --max-iter 10`. Two boards, the 2-D tuner (arm + tap)
without the height step as the control and with it as the treatment, band
and bar declared, polish on (0.30 mm cell, 1.5 mm background, the gate's
mesher), `max_iter 10`, `tol_pct 1`, `r_tol_ohm 10`, `x_tol_ohm 10`; then
ONE SR-767 gate on the emitted board of each board's winner (more of the band
covered on the tuner's own `coverage`, then the shallower worst in-band
point; a tie goes to the control). The box flock
(`/tmp/silkroute-openems.lock`) is taken per solve and released between
solves; nothing started inside the nightly 13:00Z–17:30Z window.

| board | brief | geometry | height bounds |
|---|---|---|---|
| A | BLE 2.400–2.4835 GHz at −10 dB, f0 2.44175 GHz | the SR-2192 sweep's control: 0.6 mm trace on 1.6 mm FR4 εr 4.4 tan δ 0.02, σ 5.8e7, 20 × 35 mm counterpoise, height 5 mm, feed 0.25 | 1–10 mm (the sweep's range) |
| B | Wi-Fi 5 5.150–5.850 GHz at −10 dB, f0 5.5 GHz | SR-2184 run B: 0.6 mm trace on 1.0 mm FR4 εr 4.4 tan δ 0.02, σ 5.8e7, 30 × 50 mm, height 4 mm, feed 0.3 | 1–8 mm (2× the start) |

### Results

Raw: `design/openems_2272_height_ab.json` (`--report` renders the tables; the run-1 B failures are kept in `rows_run1_failed`);
run 1 2026-10-30 (board A, both arms, gate on the winner) started behind the
nightly heavy run's `openems-solver` job (completed 20:58Z) and waited 1.5 h
for the flock; run 2 2026-10-31 04:39Z (board B both arms on the merged tree
`3ce7a46e`, the B winner's gate, the A control's gate) with box load 60–70 on
24 cores from other agents' test runs — wall times here are contaminated by
that load, the physics is not.

**A — BLE control board** (band 2.400–2.4835 GHz at −10 dB; tuner rig
0.6 mm cell ~213 k cells, polish 0.30 mm cell ~2.0 M cells)

| arm | solves | height (mm) | arm (mm) | feed | f_res (MHz) | det % | Z at f0 (Ω) | R, X at dip (Ω) | \|S11\| f0 (dB) | covered | worst in band (dB) | converged | stop |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **on** | 7 | **7.50** | 17.96 | 0.250 | 2432.0 | −0.40 | 48.4 − 6.2j | 46.4, **−5.1** | −23.78 | **100 %** | **−17.67** | True | resonance and match both met |
| off | 8 | 5.00 | 20.29 | 0.250 | 2461.3 | +0.80 | 44.9 + 24.8j | 52.2, **+26.9** | −11.75 | 100 % (polish row only) | −10.65 | True | tap step below 0.001 of the arm |

Per solve (on): #0 start h 5 arm 18.945 → f 2578.5 R 55.0 X +18.8 (cov 32 %);
#1 arm 20.286 → 2490.6, X +32.4 (51 %); #2 arm 21.085 → 2402.7, R 46.0 X
+37.2 (0 %); **#3 height 5 → 7.5** (arm carried to 18.585) → 2412.4, R 50.8
**X +3.3 (100 %, worst −15.96)**; #4 arm 18.272 → 2441.8 (0.0 %), R 48.5 X
−1.7, −32.9 dB at f0; #5–6 polish on the 0.30 mm cell → 2432.0, R 46.4 X
−5.1, −23.8 dB, covered, worst −17.67 dB. No tap step was taken: R was
within 10 Ω at the first on-frequency pass, so the knob decision went
straight to the height.

Per solve (off): the same first three solves; then **four tap steps**
(0.25 → 0.261 → 0.264 → 0.262 → 0.261) chasing R 46 → 49 → 53 → 51 → 50 Ω
while X at the dip sat at +34.5 / +37.2 / +37.8 / +39.2 Ω and the band stayed
0 % covered; the tap stopped on a step below 0.001; the polish of the
best-ranked coarse solve (iter 1, arm 20.286) read 2461.3 MHz, X +26.9 Ω,
−11.75 dB at f0, and covered BLE with 0.65 dB of margin (worst −10.65 dB at
2.4027 GHz). `height_hint`: "X at the dip is +26.9 Ω … height_mm is the
knob … suggested 7.45 mm, or 2.42 pF in series".

**The height step on A**: one step, prior slope −11 Ω/mm, asked for
5 + 37.2/11 = 8.38 mm, capped at half the height to **7.5 mm**, predicted
X +9.7 Ω; measured **−1.7 Ω** (law ratio 1.41). The secant measured on this
board is **−15.5 Ω/mm** (37.2 → −1.7 over 5 → 7.5 mm); the SR-2192 sweep's
secant over the same interval was −14.5 Ω/mm (+32.4 at 5, −4.2 at 8:
−12.2 Ω/mm over 5 → 8). `height_law.ok` True, `series_reactance_zeroed_at_
the_dip` PASS (|X| 5.1 ≤ 10), `control.passed` True on the polished best.

**Gates on A** (SR-767, the emitted board, 0.30 mm cell, the brief's band):

| arm | verdict | in-band worst (dB) | at f0 (dB) | min (dB) at | covered | wall |
|---|---|---|---|---|---|---|
| on (h 7.5) | **PASSED** | **−16.02** | −23.66 | −27.34 at 2.4229 GHz | 100 % | 1048 s |
| off (h 5.0) | **PASSED** | **-10.57** at 2.4009 GHz | -11.23 | -11.23 at 2.4449 GHz | 100 % | 858 s |

**B — Wi-Fi 5 board** (band 5.150–5.850 GHz at −10 dB; tuner rig 0.6 mm
cell, polish 0.30 mm cell 1.63 M cells; run 2 on `3ce7a46e` with the tap-gap
clamp — run 1 on `1488a95f` died in BOTH arms at the same point, see below)

| arm | solves | height (mm) | arm (mm) | feed | f_res (MHz) | det % | Z at f0 (Ω) | R, X at dip (Ω) | \|S11\| f0 (dB) | covered | worst in band (dB) | converged | stop |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| on | 10 | **4.00 (never moved)** | 8.15 | 0.300 | 5346.0 | −2.8 | 110.2 − 9.7j | **108.9, −2.5** | −8.41 | 0 % | −7.72 | False | tap law broke (predicted R 50, measured 5.3 Ω, 9.4×) |
| off | 10 | 4.00 | 8.15 | 0.300 | 5346.0 | −2.8 | 110.2 − 9.7j | 108.9, −2.5 | −8.41 | 0 % | −7.72 | False | tap law broke (predicted R 50, measured 5.5 Ω, 9.0×) |

Per solve (on): #0 start h 4 arm 6.631 → f 6600 (+20 %) R 30 X −20; #1 arm
8.757 → 5148 (−6.4 %) R 85 X +26; #2 arm 8.152 → 5302 (−3.6 %) **R 101.1
X +17.4**; #3 tap 0.3 → 0.209 ("to lift R 101 → 50") → 4950 (−10 %) R 66
X +44; #4 arm 6.937 → 5324 (−3.2 %) **R 123.0 X +3.3** (the tap law's
prediction missed 2.46×: on this board R RISES toward the short); #5 arm
6.435 → 6424 (+16.8 %, a different feature, R 48 X −42); #6 tap 0.209 →
0.133 → an `im_z_series_crossing` at 5048 MHz with **R 5.3 Ω** (the shorted
stub mode; law ratio 9.4); #7 arm → **6.099 mm = the new tap-gap floor**
(0.81 / 0.1328; run 1 asked 5.42 here and was refused) → the same 5 Ω
crossing; the tap law is graded broken and the search stops; #8–9 polish
of the best-ranked coarse solve (iter 2, arm 8.152, tap 0.3) → 5346 MHz,
R 108.9 X −2.5, −8.41 dB at f0, 0 % covered (worst −7.72 dB at 5.83 GHz).

**The height step never engaged on B, correctly.** R was never within
10 Ω of the port (85 → 101 → 123 → 5 Ω), so the knob decision stayed on
the tap until the tap law broke; at that point the pass's X at the dip was
−0.3 Ω (a crossing — X is zero there by definition) and the polished
best's is −2.5 Ω. `series_reactance_zeroed_at_the_dip` PASSES on B's best
(|X| 2.5 ≤ 10) while `matched_at_f0` fails: **X is not B's problem, R
is** — 109 Ω at the dip, and the only knob the tuner has for R walks it
the wrong way on this board (SR-2292 bounded the post-bar tap step; this
one is pre-bar). No slope could be measured on B (`height_law.ok` None),
so the brief's "slope reproducible across the two boards" has one board
of evidence, not two.


Per solve (off): the same first five moves to within a rounding of the
on arm (the two arms are the same search until a height step is taken, and
none was): #0–#2 as above; #3 tap 0.3 → 0.209 → 4928 MHz R 96.5; #4 arm
6.889 → 5368 R 116.7 X +32; #5 arm 6.554 → 5412 (−1.6 %) R 105.9 X −44.7;
#6 tap 0.209 → 0.143 → the 5.5 Ω crossing at 5017 MHz (law ratio 9.0); #7
arm → **5.657 mm = the tap-gap floor** (0.81 / 0.1432 — run 1 was refused
here at 5.24 mm); tap law broke; #8–9 polish of iter 2 → the **same
polished best as the on arm** (5346 MHz, 108.9 − 2.5j at the dip,
−8.41 dB, 0 % covered, worst −7.72 dB). Winner on the tuner's coverage:
a tie at 0 % / −7.72 dB → the control (`off`) by the tie rule; the gate
ran on it.

**Gates on B** (the emitted board, SR-2274's cell max(0.30 mm, λ0/420) =
0.30 mm at 5.5 GHz):

| arm | verdict | in-band worst (dB) | at f0 (dB) | min (dB) at | covered | wall |
|---|---|---|---|---|---|---|
| off (h 4.0, the tie's control) | **REFUSED** | **-7.8** at 5.8465 GHz | -8.58 | -8.96 at 5.3091 GHz | 0 % (the gate reproduces SR-2184's −7.81 dB) | 1023 s |

### Reading

- **The height knob does on A exactly what the sweep predicted.** One
  step — the prior −11 Ω/mm, capped at half the height — took the eval's
  BLE board from +37 Ω at the dip to −1.7 Ω, the arm re-landed on f0 in one
  solve, the polish held it (X −5.1 Ω, −23.8 dB at f0), BLE went from 0 %
  covered on the coarse rig (51 % at best in the sweep's control) to 100 %
  with **7.0 dB of margin** (worst −17.67 dB), and the gate on the emitted
  board PASSED at −16.02 dB in band — against the control's −10.57 dB,
  a PASS by 0.57 dB. The control arm spent four tap steps
  moving R by ±4 Ω while X sat at +35–39 Ω; it covers BLE only on its
  polish row and only by 0.65 dB. Seven solves against eight.
- **The measured slope on A is −15.5 Ω/mm**, 1.4× the prior (the sweep's
  secant over 5 → 8 mm was −12.2 Ω/mm; the law is concave and the step
  from 5 to 7.5 mm sits on its steep side). The prior over-asks by that
  factor, and the half-height cap is what kept the first step from
  overshooting to 8.4 mm — which the sweep says would have read X ≈ −8 Ω
  and R 48, still inside tolerance. Keep both: the prior as the first
  guess, the cap as the guard, the secant from the second height on.
- **On B the knob never engaged, and that is the right behaviour.** B's
  residual is R (101–123 Ω at the dip), not X (−2.5 Ω on the polished
  best; `series_reactance_zeroed_at_the_dip` passes while `matched_at_f0`
  fails). The tap is the R knob, and on this board the sin² law has the
  WRONG SIGN: R rises as the tap moves toward the short (101 → 123 Ω over
  0.30 → 0.21), the second step walks into the shorted-stub mode (R 5 Ω),
  and the law is graded broken. So **no slope was measured on B** — the
  brief's reproducibility test has one board of evidence — and on the
  brief's rule (ON only if the height arm wins on BOTH boards) **the
  default stays OFF**. B's fix is a separate lane: a tap law that reads
  the sign of dR/dℓ from its first two points (or the SR-2292 probe applied
  pre-bar), filed as a follow-up under SR-2201.
- **What run 1 found instead of a measurement.** Both B arms died at the
  second tap pass: the arm law, fitted on the 5 Ω crossing, asked for a
  5.2–5.4 mm arm whose tap sits 0.13–0.17 mm from the short, `_ifa_layout`
  refused it, and the tune returned `ok: False` with six good solves in
  it. `_min_buildable_arm_mm` now floors a straight arm at
  `(w + 0.2 + 0.01) / feed_frac` (both run-2 arms clamped at exactly that
  floor, 6.099 and 5.657 mm, and finished); `main`'s own tuner survived the
  same path by 6 µm (feed 0.1432 → gap 0.206 mm).
  **Superseded on merge (2026-11-01):** SR-2321 (PR SR-2324) landed the same
  floor on `main` first, as `openems/ifa_tap_floor.py` — the identical
  `(w + 0.2 + 0.01) / feed_frac` for the arm step (`_min_arm_for`), plus a
  tap-step floor and a stop when a clamped arm repeats a solve. This PR's
  `_min_buildable_arm_mm(feed_frac=)` clamp was dropped for it; the height
  step's arm carry is held at SR-2321's `arm_floor_mm` too. Run 2's B numbers
  above were measured with this PR's clamp (same arm floor, no tap-step
  floor, no repeat-stop), and were not re-solved under SR-2321's.
- **Default decision: `tune_height=False` stays the default.** The knob is
  on the MCP surface (`tune_height`, `height_max_mm`, `x_tol_ohm`), the
  result names it (`height_hint`: on A's control, "+26.9 Ω … suggested
  7.45 mm, or 2.42 pF in series"), and the antenna workflow says when to
  turn it on: a band declared, R within tolerance, |X at the dip| > 10 Ω.
  Flip the default when a second board with an X residual has been
  measured through it.

## Not in scope

The height as a bandwidth knob in its own right (the Q drops with the gap —
the sweep's 8 mm row covers BLE at −24.9 dB); a second resonator (SR-2200); the
chip-antenna fallback (SR-2190).
