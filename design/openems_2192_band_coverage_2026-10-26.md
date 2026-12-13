# SR-2192 — band coverage as a result, then as the objective; what moves the series reactance

Written 2026-10-26 on `main` 091b7cc8 (after SR-2193, SR-2198, SR-2183, SR-2199, SR-2195
merged), following the plan on the issue. Evidence: the 2026-10-21 agent eval
(`antenna_eval/results/<case>/`, tracking SR-2201); the recorded sweeps the tests
pin are in `kicad_mcp/tests/fixtures/openems_2192/`.

## What was wrong, in the eval's numbers

| case | brief | what the tool said | what was true (hand DFT of `port_ut_1`/`port_it_1`) |
|---|---|---|---|
| E LoRa 915, 6-limb fold, 60 × 90 mm | 902–928 MHz at −10 dB | `converged`, "resonance and match both met", −10.21 dB at f0, `bw_10db_hz` 22.0 MHz | R = 94.6 Ω at the dip; −10 dB band 906.1–929.6 MHz; **902–906 MHz at −9.83 dB, uncovered**; the tap loop never ran |
| C LTE mid, 40 × 80 mm | 1.710–2.170 GHz at −6 dB | −12.54 dB at f0, `bw_10db_hz` 108.6 MHz; no −6 dB number anywhere | −6 dB band 1.8048–2.0885 GHz, **284 of 460 MHz**; −3.61 dB at 1.71 GHz |
| A BLE, 0.6 mm trace on 1.6 mm FR4, 20 × 35 mm | 2.400–2.4835 GHz at −10 dB | arm on f0, −9.66 dB, `bw_10db_hz` 0 | Z = 50 + j35 Ω at f0; `tune_tap` drove R 46 → 50 and left X at +35 |

Three defects: no way to ask for a band, `match_target_db` was a stop condition
on a window (26–96 Ω at −10 dB) rather than a target, and no lever on X.

## Part 1 — coverage as a result (shipped)

`kicad_mcp/openems/ifa_coverage.py::band_coverage(f, s11_db, bar_db, band_hz, f0_hz)`
is the one implementation, called from:

- `farfield._port_resonance` (every `simulate_ifa` solve; new kwargs
  `band_hz`, `s11_max_db` on `simulate_ifa`) → `resonance.coverage`;
- `antenna_gate.antenna_verdict` → `coverage` on the verdict and the gate
  report; the gate's `_bandwidth_at_bar_hz` is deleted and
  `s11.bandwidth_at_bar_hz` is now `coverage["bandwidth_at_bar_hz"]` (same
  meaning — the contiguous span at the bar around the in-band minimum — with
  `edges_at_bar_hz` beside it);
- `tune_ifa` → `result["coverage"]` (best's block + `objective` + `summary`),
  `history[*].covered_frac` / `worst_db`, `best_pick.covered_frac`.

The block: `{band_hz, bar_db, declared, covered, covered_frac,
covered_spans_hz, uncovered_spans_hz, worst_db, worst_f_hz, min_db, f_min_hz,
edges_at_bar_hz, bandwidth_at_bar_hz, n_points_in_band, sweep_hz,
band_clipped_by_sweep}`. Edges are **interpolated** between sweep points, not
snapped: on the tuner's default grid (0.4 % of f0, 9.8 MHz at 2.44 GHz)
snapping would mis-state a BLE edge by up to 5 MHz of an 83.5 MHz band. With
no band declared the block still carries the edges at −10 dB around f0 and
`covered_frac = None` — so `band_10db_hz` has interpolated edges now too.

Pinned on the recorded sweeps: E → uncovered `[902.0, 905.9] MHz`, 84.9 %
covered, worst −9.83 dB at 902 MHz (the eval's grid-snapped 906.1 is the same
edge on a 0.5 MHz grid); C at −6 dB → covered 1.8048–2.0885 GHz, 61.7 %.

## Part 2 — coverage as the objective (shipped)

`tune_ifa(band_hz=None, s11_max_db=None, r_tol_ohm=10.0)`; the same three on
`openems_synthesize_ifa`, forwarded only when set (SR-2183 parity test).

- **Ranking.** `_joint_cost(run, tol_pct, match_target_db, band_hz)` leads
  with `coverage_rank` = `(1 − covered_frac, worst_db)` when a band is
  declared; the SR-2193 match-at-f0 tuple breaks ties. On the E numbers a
  2 %-off solve that covers the band outranks the on-frequency −10.21 dB one;
  without a band the old order stands.
- **The tap loop continues past the bar.** `_match_objective(cand, run, …)`
  returns `{on_frequency, bar_met_at_f0, r_within_tol, band_covered, met,
  why}`; the loop breaks only on `met`. Replayed solve-for-solve, E now asks
  for a third solve at `feed_frac` 0.25 → 0.1797 (the sin² law from
  R = 94.6 Ω toward 50) — the eval's run stopped at two. Bounded as before by
  `max_iter` / `arm_iter_per_tap`; `r_tol_ohm=50` restores the two-solve stop.
- **`converged` keeps its pre-SR-2192 meaning when the loop runs out.** With the
  bar met at f0 and the budget spent (or a tap that cannot move, or a broken
  law), `converged` is still True and `stop_reason` + `match` say R stayed
  off — otherwise every existing fold test that ends on "tap step is below
  0.001" would flip red for a tolerance it never asked for. With a band
  declared, `converged` additionally requires `band_covered`; that meaning is
  new only for callers who pass `band_hz`.
- **`_tune_arm_and_tap` now passes `match_target_db` (and the band) to
  `_arm_loop`.** On `main` it did not, so a pass's `inner["best"]` was its
  nearest-to-f0 solve and the SR-2193 within-pass ranking only applied across
  passes. The SR-2193 replays (D run 2 → iterate 4, A run 4 → iterate 2) are
  unchanged by this; it is noted in the PR as a deviation from "no search
  change".
- The polish (`_polish_on_verdict_mesh`) carries the band through and reports
  `band_covered`.

The 10 Ω default: on a purely real Z, R = 60 Ω is −20.8 dB, well inside any
bar a brief states, so a loop that reaches it stops; the window edge (96 Ω at
−10 dB) is where E stopped.

## Part 3 — what moves the series reactance (measured by a queued sweep)

**The arithmetic lever is exact and shipped.** An ideal series element at the
port adds `1/(jωC)` or `jωL` to the measured `Z(f)`, so
`ifa_coverage.series_element_for_x(f, X)` gives the element that cancels X at
one frequency and `with_series_element` the sweep after it. On the A board's
recorded sweep: +j34.6 Ω at 2.44 GHz is a **1.88 pF** series C, after which
|S11| at f0 is −45.7 dB and BLE at −10 dB goes from 0 % to 100 % covered
(worst −15.2 dB). That is a test, not a simulation: the element is ideal and
in series with a port whose reference plane is on the feed line.

**The geometric knobs were measured by `kicad_mcp/scripts/openems_2192_x_sweep.py`**,
run behind the nightly solver lane (13:00Z–17:30Z) and the box flock, in the
order heights 5 (control), 3, 4, 6, 8, 10 mm at `feed_frac` 0.25, then feeds
0.10, 0.15, 0.20, 0.30, 0.35, 0.45 at height 5 — each point re-tuned onto f0 by
the arm-only loop (`max_iter 3`, `tol_pct 1`) on the eval's rig (0.6 mm cell,
tan δ 0.02, σ 5.8e7) so the X read is the residual at resonance. ~36 solves of
~210 k cells, 1–2 h of engine time. Results are written after every point to
`<out>.json`; `--report` prints the tables.

How to read it when it lands (`python kicad_mcp/scripts/openems_2192_x_sweep.py
--out <json> --report`):

- Per knob, a table of `Z at f0`, `X at res`, `|S11| f0`, BLE coverage, the
  series element that cancels X and the coverage after it, and the line
  `X at f0 moved a → b Ω over knob v0 → v1: ±k Ω per unit (monotonic | NOT)`.
- The verdict is the larger |slope| that is monotonic. My expectation from the
  structure (the issue's): height and the shunt-stub length set the series
  reactance; width mostly sets the mesh. If neither knob is monotonic across
  its range or moves X by less than ~10 Ω, the documented answer is "none —
  use a series C at the feed", which the control row already quantifies.
- Copy the two tables and the slope lines into this note under "Results",
  add one sentence to `LIMITATIONS.md` "openEMS IFA band coverage …"
  replacing "being measured", and close the issue.

### Results (run 2026-10-26 17:31–20:21Z, 12 points, 33 solves, box load ~50)

Raw: `design/openems_2192_x_sweep_A.json` (`--report` renders the tables).
A board: f0 2.44175 GHz, 0.6 mm trace on 1.6 mm FR4 εr 4.4, 20 × 35 mm
counterpoise, tan δ 0.02, σ 5.8e7, tuner rig (0.6 mm cell, ~210 k cells,
54–221 s per point), arm-only `max_iter 3`, `tol_pct 1`, band 2.400–2.4835 GHz
at −10 dB. Every solve reached the end criteria (`decayed`).

**height_mm** (feed_frac 0.25)

| value | arm (mm) | f_res (MHz) | det % | Z at f0 (Ω) | X at res (Ω) | \|S11\| f0 (dB) | BLE covered | series cancel | covered after | \|S11\| f0 after | solves |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 3 | 20.95 | 2269.3 | -7.06 | 20.4 +30.7j | -0.5 (crossing, R 9.6) | -5.11 | 0 % | 2.12 pF | 0 % | -7.53 | 3 |
| 4 | 21.09 | 2471.1 | 1.20 | 33.6 +37.1j | 44.1 | -7.06 | 0 % | 1.76 pF | 89 % | -14.14 | 3 |
| 5 (control) | 20.29 | 2490.6 | 2.00 | 37.9 +26.3j | 32.4 | -10.02 | 51 % | 2.48 pF | 100 % | -17.26 | 3 |
| 6 | 19.29 | 2490.6 | 2.00 | 40.4 +14.2j | 15.0 | -14.52 | 100 % | 4.58 pF | 100 % | -19.43 | 3 |
| 8 | 17.58 | 2432.0 | -0.40 | 48.3 -5.3j | -4.2 | -24.94 | 100 % | 0.346 nH | 100 % | -35.12 | 3 |
| 10 | 14.23 | 2461.3 | 0.80 | 30.4 -18.8j | -19.9 | -9.65 | 0 % | 1.23 nH | 100 % | -12.25 | 2 |

**feed_frac** (height 5)

| value | arm (mm) | f_res (MHz) | det % | Z at f0 (Ω) | X at res (Ω) | \|S11\| f0 (dB) | BLE covered | series cancel | covered after | \|S11\| f0 after | solves |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0.10 | 18.95 | 2226.9 | -8.80 | 197.3 +29.1j | 14.4 | -4.39 | 0 % | 2.24 pF | 0 % | -4.50 | 3 |
| 0.15 | 17.35 | 2451.5 | 0.40 | 43.4 +11.6j | 12.9 | -16.96 | 100 % | 5.61 pF | 100 % | -23.03 | 3 |
| 0.20 | 18.95 | 2451.5 | 0.40 | 43.6 +21.5j | 22.7 | -12.64 | 100 % | 3.04 pF | 100 % | -23.27 | 1 |
| 0.25 (control) | 20.29 | 2490.6 | 2.00 | 37.9 +26.3j | 32.4 | -10.02 | 51 % | 2.48 pF | 100 % | -17.26 | 3 |
| 0.30 | 21.44 | 2539.4 | 4.00 | 30.6 +24.1j | 34.2 | -8.70 | 0 % | 2.71 pF | 79 % | -12.38 | 3 |
| 0.35 | 23.54 | 2519.9 | 3.20 | 33.0 +35.7j | 48.1 | -7.18 | 0 % | 1.82 pF | 87 % | -13.79 | 3 |
| 0.45 | 22.81 | 2437.7 | -0.16 | 9.0 +0.3j | 0.3 (crossing, R 9.0) | -3.15 | 0 % | 218 pF | 0 % | -3.15 | 3 |

Control (height 5, feed 0.25): Z at f0 37.9 + 26.3j Ω; a series 2.48 pF at
the port would read −17.26 dB at f0 and cover 100 % of BLE at −10 dB (worst
−11.28 dB).

### Reading

- **Read `X at res`, not `Z at f0`.** Half the rows stopped 1–9 % off f0
  (three solves at `tol_pct 1`), and at f0 a detuned dip adds its slope to the
  residual; the reactance at the dip is the quantity the arm cannot fix. The
  script's slope line uses X at f0 and says "NOT monotonic" for both knobs;
  at resonance both ARE monotonic over their usable range.
- **`height_mm` is the series-reactance knob.** X at the dip falls
  +44 → +32 → +15 → −4 → −20 Ω over 4 → 5 → 6 → 8 → 10 mm: about **−11 Ω per
  mm** of height at 2.44 GHz on 1.6 mm FR4, crossing zero near 7.5 mm, where
  R is 48 Ω and the board reads −24.9 dB and covers all of BLE unmatched.
  Below 4 mm the dip disappears (3 mm: a 9.6 Ω series crossing, −5 dB); above
  8 mm X goes capacitive and R falls (10 mm: 30 − 19j, back to 0 % covered).
  The issue's expectation ("height and the shunt-stub length set the series
  reactance; width mostly sets the mesh") is confirmed on the height axis.
- **`feed_frac` moves X too, the other way, with R.** At the dip X rises
  +13 → +23 → +32 → +34 → +48 Ω over 0.15 → 0.35 (≈ +175 Ω per unit of arm),
  while R goes 46 → 61 Ω; at 0.45 the mode changes (9 Ω crossing). So the tap
  loop's walk toward R = 50 from above (E's 94.6 Ω case) also lowers X — the
  SR-2192 part-2 change helps the band for that reason as well — but a tap at
  R = 50 does not put X at 0: on this board the best tap (0.15) still leaves
  +13 Ω and only clears the band because 43 + 12j is −17 dB.
- **The series element is exact and cheap, and height is what it stands in
  for.** The cancel element restores 100 % coverage at every height ≥ 4 mm
  (89 % at 4) and every feed ≤ 0.20 — one 0402 — but it cancels X at one
  frequency only; raising the height widens the band itself (the Q drops
  with the gap: 8 mm covers BLE at −24.9 dB with nothing added).
- **What the tuner should do with it (follow-up, not shipped).** When a band
  is declared, `covered_frac < 1` and R is within tolerance, the knob to turn
  is `height_mm`, by ΔX / (−11 Ω/mm) at this frequency scale (the slope should
  itself be measured per board — one extra solve, same as the tap law), up to
  the keepout the packaging allows; when height is pinned, report the series
  element from `coverage`'s arithmetic as the fix. Today `height_mm` is a
  packaging input the tuner holds fixed; a third coordinate in the descent
  is the natural extension of SR-837's tap loop. Filed as the next item under
  SR-2201 rather than widened into this PR.
- **On SR-2192's claim that f_res-first tuning leaves the band uncovered:**
  confirmed and quantified. The control (the eval's run 1 geometry) on the
  tuner's rig covers 51 % at best and the eval's on-f0 solve covered 0 %; the
  same copper at 6 mm height covers 100 %, at 8 mm with 15 dB of margin. A
  resonance on f0 says nothing about the band unless X at the dip is near
  zero, and the arm cannot make it so.
- **Caveat on the band ranking with nothing covered.** With `band_hz` set,
  arm-only `best` ranks `(1 − covered_frac, worst_db)` first; at 0 % covered
  the worst in-band point decides, and the feed 0.10 row shows it picking a
  −8.8 % solve (197 + j29 Ω) over the on-frequency one. That is the
  objective as specified, but `best_pick.reason` must be read when
  `covered_frac` is 0 (noted in LIMITATIONS).
- All numbers are the tuner's rig (0.6 mm cell, λ/30 background), not the
  gate's; SR-2189 puts the gate 2 % above this rig at 2.44 GHz, which moves
  every f_res, not the X-vs-height slope.

## Not in scope

A second resonator for dual-band (SR-2200); the chip-antenna fallback (SR-2190).
Coverage is graded on the tuner's own sweep grid and mesh (SR-2189); the gate on
the emitted board remains the oracle for a shipped edge.
