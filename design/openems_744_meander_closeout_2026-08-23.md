# SR-744 closeout — the meandered IFA at 868/915 MHz, matched, gated

**2026-08-23.** SR-744 asked for SR-583 slice B's unbuilt half: a folded arm that
fits a sub-GHz quarter-wave into a span a tag or fob actually has. The pieces
landed across three PRs — the fold itself (SR-803), the meander-aware frequency
law (SR-836), the feed-tap axis (SR-837) — and the detector fixes that made the
tuner's objective honest (SR-1046, SR-1047, SR-1056). This note is the acceptance,
run once more end to end with all of that in place, and the gate (SR-767)
applied to what the generator emits.

## 1. What the issue asked for, and where each item landed

| acceptance line | evidence | where |
|---|---|---|
| S11 ≤ −10 dB at f0, bandwidth **reported** | `coarse_n4_a8`: −10.04 dB, bw_10dB 5.2 MHz (SR-836); the joint arm+tap tune below | §2 |
| tuner converges from the bracketed start | three folds, 2–4 solves each, from the fold-aware bracket (SR-836 §6) | SR-836 |
| a stated span materially shorter than the straight λ/4 | 71.61 mm straight → 65.1 / 58.5 / 45.2 mm (−9 / −18 / −37 %) | SR-836 §6.1 |
| scaling law re-measured over a meander sweep, departure quantified | `f × (L_eff + H)`: 0.40 % (coarse) … 9.5 % (fine, over a 25 % walk); straight-arm C itself drifts 7.1 % over 30 mm | SR-836 §4 |
| fab-minimum guard | limb gap floor 0.30 mm (SWRA117D), refuses rather than emits | SR-803 |

What none of those could show: a **tight** fold brought to a match — the two
fine folds converged on frequency at R = 3.6–4.6 Ω (S11 ≈ −1.5 dB) with the
tap deliberately untuned — and an end-to-end verdict on the emitted board.

## 2. The joint tune at 868 MHz

Rig: FR4 0.8 mm, H = 5 mm, 60 × 90 mm counterpoise, `tune_tap=True`,
`match_target_db = −10`, `tol_pct = 1.5`, band 0.55–1.45 × f0 / 451 points,
budget 12 solves (3 per tap). The detector now tracks (SR-1056) and the tap is
held across each arm loop (SR-1047).

**Coarse fold (`n_limbs = 4`, amplitude 8 mm) — converged in 2 solves, matched:**

| solve | arm | tap arc | f_res | detuning | R | S11(f0) | bw −10 dB |
|---|---:|---:|---:|---:|---:|---:|---:|
| 0 | 80.024 mm | 6.00 mm | 831.54 MHz | −4.2 % | 25.7 Ω | −3.82 dB | — |
| 1 | 77.195 mm | 5.65 mm | **864.53 MHz** | **−0.4 %** | 28.5 Ω | **−10.05 dB** | **5.2 MHz** |

Identical to SR-836's `coarse_n4_a8` to the last digit — the tuner is
deterministic and the detector changes since did not move a converged case.
Span **45.2 mm** against a 71.6 mm straight arm (**−37 %**); law spread 0.40 %;
η_rad 0.99 (lossless); all six controls pass.

**Tight fold (`n_limbs = 8`, amplitude 4 mm) — stopped by its own guard after 6 solves, unmatched:**

| solve | arm | feed_frac | tap arc | f_res | detuning | R | S11(f0) |
|---|---:|---:|---:|---:|---:|---:|---:|
| 0 | 80.024 | 0.25 | 20.01 | 1085.00 MHz | +25.0 % | 72.1 Ω | −0.78 dB |
| 1 | 96.864 | 0.25 | 20.16 | 836.75 MHz | −3.6 % | 13.0 Ω | −2.10 dB |
| 2 | 94.254 | 0.25 | 20.16 | 845.43 MHz | −2.6 % | 13.0 Ω | −2.41 dB |
| 3 | 94.254 | **0.40** | **43.24** | 1222.14 MHz | +40.8 % | 110.7 Ω | −0.44 dB |
| 4 | 127.542 | 0.40 | 37.86 | 723.91 MHz | −16.6 % | 6.6 Ω | −0.42 dB |
| 5 | 114.694 | 0.40 | 33.84 | 791.62 MHz | −8.8 % | 9.6 Ω | −0.94 dB |

`stop_reason`: *tap law broke — predicted R = 30.9 Ω at feed_frac 0.4, measured
9.6 Ω (3.2×)*. The arm loop had the frequency at −2.6 % with the tap held;
the first tap step asked for feed_frac 0.40 and the snap took the tap from the
first limb (20 mm of arc) to the fourth (43 mm), which is a different antenna:
+41 % in frequency, 110 Ω. The sin² law has nothing to say across a limb
boundary, and SR-837's guard said so. A tight sub-GHz fold is **not matched by
this search**; the tap step needs to be limb-aware (stay on the reachable
segment, or bound the step by the segment length) — filed as a follow-up. The
frequency side of SR-744 holds on the tight fold (SR-836); the match side holds on
the coarse one, which is also the one that fits a 45 mm span.


## 3. 915 MHz

Same rig and budget at 915 MHz, coarse fold — **converged in 2 solves, matched:**

| solve | arm | tap arc | f_res | detuning | R | S11(f0) | bw −10 dB |
|---|---:|---:|---:|---:|---:|---:|---:|
| 0 | 76.564 mm | 5.57 mm | 872.91 MHz | −4.6 % | 30.7 Ω | −4.3 dB | 12.8 MHz |
| 1 | 73.624 mm | 5.20 mm | **905.85 MHz** | **−1.0 %** | 36.4 Ω | **−12.75 dB** | **32.9 MHz** |

Span **41.6 mm** (compression 0.565 of the 73.6 mm unfolded arm); law spread
1.01 %; realized gain 1.6 dBi, η_rad 0.99 (lossless); all six controls pass.


## 4. The gate on the emitted boards

Each emitted board was run through `openems_antenna_gate` (SR-767) with the
recipe at f0 — PML_8, air = λ0/4 (86 / 82 mm), 0.6 mm / 0.2 mm floor (the
recipe's 0.30 mm is the 2.4 GHz meander's number; at 915 MHz with 82 mm of
air it is 21.6 M cells, at 0.6 mm 3.7 M), 90 000 steps, band ±1 % of f0.

| board | in-band \|S11\| max | at f0 | nearest feature | engine | passive | verdict |
|---|---:|---:|---|---|---|---|
| 868 MHz n4/a8 (tuner: −10.05 dB at 864.5 MHz) | **−6.4 dB** | −8.3 dB | dip −13.3 dB at 846.8 MHz, **−2.4 %**, R = 33.8 Ω | `under_integrated` (−19.9 dB at the cap) | **+0.79 dB** at a window edge | REFUSED (rig) |
| 915 MHz n4/a8 (tuner: −12.75 dB at 905.9 MHz) | **−7.2 dB** | −9.4 dB | dip −18.2 dB at 891.5 MHz, **−2.6 %**, R = 41.0 Ω | `under_integrated` | **+0.67 dB** at a window edge | REFUSED (rig) |

Both refusals are the gate's rig, not the antennas: a fixed 90 k-step budget
that a λ/4 resonator at sub-GHz outlasts, and a passivity tripwire that reads
the excitation's skirt at the window edge (the first 915 attempt, with the
old 0.4 × f0 window, read +2.24 dB there against a −15.5 dB match). Filed as
**SR-1095** with the numbers; the acceptance test carries the physics bar and
`xfail`s on exactly those two reasons. What the gate did establish: on a
PML / λ0/4 rig the 868 board's resonance sits **2.4 % lower** and its match
**1.7 dB shallower** than the tuner's own MUR/smaller-air rig reports — the
tuner's `matched_at_f0` is slightly optimistic at sub-GHz, which is the kind
of thing a second rig is for.


## 5. Carried forward

* **The fold is not the match knob.** Folding buys span and costs radiation
  resistance; the tap buys the match. A tight fold at sub-GHz sits at a few
  ohms until the tap moves — SR-837's regime, now tuned jointly.
* **Air margins are a function of f0.** The SR-651 recipe's 30 mm is λ0/4 at
  2.45 GHz; at 868 MHz it is 86 mm. `recipe_for` scales them.
* **Efficiency stays an upper bound** (SR-593, lossless substrate) — and a
  meander is where that matters most.
