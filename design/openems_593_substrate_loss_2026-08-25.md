# SR-593 — substrate loss: what the single pole was carrying, in dB

**2026-08-25.** PR SR-1087 made the multi-pole Djordjević–Sarkar fit *reachable*
(`dielectric_model="djordjevic"`) and unit-tested the fit. Two halves stayed
open on the issue, and this is both of them:

1. **the FDTD coupon A/B** — run every model through the solver and say, in dB,
   what error the default was carrying;
2. **the default's 1/f roll-off, explicit at call sites** — not in a docstring
   in three modules and in no result.

Plus the thing the kickoff named as the physics gap: **the antenna path had no
loss knob at all**. `simulate_ifa` built `csx.AddMaterial("substrate",
epsilon=eps_r)` unconditionally, and `simulate_ports` — which is what the SR-767
antenna gate solves through — never forwarded `export_to_csxcad`'s loss
parameters. Every η_rad and every gate verdict was measured on a lossless
laminate, and the gate's own caveat said "lossless substrate *unless the run
declared loss*" when no run could declare it.

## 1. The measurement

**Rig.** The shipped 50 Ω coupon
(`examples/phase_7c_openems/microstrip_50ohm.kicad_pcb`): 40 mm of line, FR4
Dk 4.4 / Df 0.02, h 0.2 mm, w 0.33 mm; 0–10 GHz, λ/50, 30 k timesteps.
**Dielectric loss only** — copper stays PEC, so nothing dilutes the model
difference with an α_c that all three arms would share.

α_d comes from the |S21| deficit against a lossless reference solve, over the
**de-embedded** span. `add_msl_port_pair` puts each measurement plane
`half_len/3` in from its end, so that span is (2/3)·L = 26.667 mm, not 40 mm.

**That de-embedding is measured, not assumed**, two ways:

* a 20 mm twin of the same cross-section: the two-length differential
  `α = (deficit₄₀ − deficit₂₀)/(L_eff(40) − L_eff(20))` — which cancels every
  length-independent term (launch discontinuity, port mismatch, de-embedding
  residue) — agrees with the single-length normalization to **1–2 points at
  every spot frequency**;
* the `constant_kappa` arm is a known answer in its own right: a fixed κ gives
  a frequency-**flat** α_d equal to the closed form at the fit frequency, and
  it lands at **−1 %** of it at 5 GHz on both the 40 mm coupon and the
  independent `eps_th018_L30` fixture.

⚠ **`eps_th018_L10` cannot be used for this.** A 10 mm line puts the two MSL
ports' de-embedding planes on top of each other and |S21| comes back at
**+27 dB** — an active two-port. Both its arms are void; the first two-length
attempt of this session was built on it and produced α_d of 214 dB/m before the
sign of the nonsense was spotted.

**α_d in dB/m — flat-tan δ closed form (Pozar 4e Eq 3.199) vs each model:**

| f | flat-tan δ | `constant_kappa` | `debye` (1 pole) | `djordjevic` (8 poles) |
|---|---|---|---|---|
| 1 GHz | 3.00 | **14.40 (+380 %)** | 1.12 (−62 %) | 2.48 (−18 %) |
| 2 GHz | 6.01 | 14.78 (+146 %) | 4.58 (−24 %) | 6.68 (+11 %) |
| 5 GHz | 15.02 | 14.70 (−2 %) | 16.20 (+8 %) | 16.13 (+7 %) |
| 10 GHz | 30.03 | **14.70 (−51 %)** | 25.95 (−14 %) | 31.73 (+6 %) |

Raw, over the coupon's de-embedded 26.667 mm — the loss a reader would actually
see on this board: at 10 GHz `constant_kappa` costs **0.40 dB** where the flat
laminate costs **0.86 dB**.

### What the numbers say

* **`constant_kappa` is the wrong *shape*, not a small error.** Holding κ fixed
  makes α_d frequency-independent: 14.4 → 14.7 dB/m from 1 to 10 GHz, dead flat,
  against a closed form that rises 10× over that decade. It over-predicts loss
  by 4.9× at the bottom and under-predicts by 2× at the top, and it is exact at
  exactly one frequency. "Pick f0 near the band centre" is not a mitigation for
  this over any band wider than a few tens of percent.
* **The 8-pole Djordjević fit tracks the flat answer to ≤ 18 % across the whole
  decade**, and to ≤ 11 % from 2 GHz up. The residual −18 % at 1 GHz is the
  default band's low edge showing: `resolve_df_band` centres a decade on the
  fit frequency (1.581–15.81 GHz for a 5 GHz fit), so 1 GHz sits *below* the
  pole span and the fit droops there. Widen `df_band_hz` if the band matters,
  and remember `n_poles` has a floor (SR-1110).
* **The single pole rolls off below the target on both sides of its fit** —
  −62 % at 1 GHz, −14 % at 10 GHz — which is the documented behaviour, now
  measured through the solver.
* **The pure-math tan δ profile predicts every one of those FDTD errors to
  within a few points.** Predicted from `tan_delta_profile` alone:
  `constant_kappa` +400 % / −50 %, `debye` −62 % / −19 %, `djordjevic` flat
  within 5.8 %. Measured: +380 % / −51 %, −62 % / −14 %, +6…+11 %. That is what
  makes the profile a usable instrument rather than a decoration — a caller can
  read the error off the result without spending four solves.

## 2. The antenna path, threaded and re-measured

### What the laminate costs the SR-744 antenna

The SR-744 closeout reports its converged 915 MHz coarse fold as "realized gain
1.6 dBi, **η_rad 0.99 (lossless)**". That parenthesis is the whole issue.
Same converged geometry (arm 73.624 mm, tap arc 5.20 mm, n_limbs 4 /
amplitude 8 mm, ground 60 × 90 mm), same rig, three substrates:

| substrate | η_rad | directivity | realized gain | mismatch η | R at res | f_res | −10 dB BW |
|---|---|---|---|---|---|---|---|
| lossless | 0.9987 | 1.865 dBi | 0.827 dBi | 0.789 | 38.86 Ω | 887.55 MHz | 29.3 MHz |
| FR4 0.02 `constant_kappa` | **0.8700** | 1.863 dBi | **0.389 dBi** | 0.819 | 42.64 Ω | 887.55 MHz | 34.8 MHz |
| FR4 0.02 `djordjevic` (5 poles) | **0.8288** | — | **0.090 dBi** | — | — | 883.89 MHz | 34.8 MHz |

**FR4 costs this antenna 13 points of radiation efficiency** — 0.999 → 0.870,
so the lossless number was 15 % high — and **0.44 dB of realized gain**.
Directivity is untouched (1.865 → 1.863 dBi): loss does not reshape the
pattern, it just burns power, which is exactly why the efficiency chain is
reported term by term rather than collapsed into "gain".

⚠ **The two lossy models do NOT agree, and their tan δ does not explain the
gap.** They bracket the answer — FR4 costs this antenna **13 to 17 points of
η_rad** and **0.44 to 0.74 dB of realized gain** — but they differ from each
other by 4 points and 0.30 dB, and the obvious explanation is the wrong sign.
At the resonance (884 MHz) the two materials present:

| | tan δ | Re ε |
|---|---|---|
| `constant_kappa` | 0.02070 | 4.4000 (flat by construction) |
| `djordjevic` (5 poles) | 0.02001 | 4.3953 |

`constant_kappa` presents **3.5 % MORE** loss at the operating point, and it
measured **less** lossy. Re ε differs by −0.1 %. Neither term accounts for a
4-point efficiency difference.

One confounder is identified and one is not. **Identified:** every far-field
metric is computed at f0 = 915 MHz, while both lossy arms resonate ~30 MHz
below it, and the two resonances differ by 3.66 MHz — exactly 2 bins of the
451-point sweep. The arms are therefore compared at *different* detunings, off
resonance, where η_rad is sensitive. **Not identified:** whether the residual
is that detuning, or something in how CSXCAD's `CSPropDebyeMaterial` (5
auxiliary relaxation branches, integrated by ADE) dissipates versus a bulk κ.
Isolating it needs each arm re-tuned to its own resonance, which is a separate
measurement — filed as SR-1183.

**So do not read "the tan δ profiles nearly agree over an antenna's window" as
"the answers nearly agree".** The profile comparison is necessary and it is
measured (82 % worst-case for `constant_kappa` over ±45 %, against 400 % over a
decade); the inference to the far-field answer is what this arm refutes.
`constant_kappa` remains the antenna **default** for backward compatibility and
cost, not because the choice was shown not to matter.

⚠ **And the match gets BETTER.** Loss adds series resistance, so R at
resonance walks 38.9 → 42.6 Ω — *toward* the 50 Ω port on an antenna that was
under-matched — mismatch efficiency rises 0.789 → 0.819, |S11| at f0 deepens
−6.75 → −7.42 dB and the −10 dB bandwidth widens 19 %. So a **lossless gate is
not uniformly optimistic**: it is optimistic about efficiency and *pessimistic*
about match. On an under-matched antenna, adding the real laminate can flip a
REFUSED to a PASS, and the |S11| bar the SR-767 gate grades is precisely the
quantity loss flatters. Do not treat "lossless is the conservative choice" as
true in either direction without checking which side of 50 Ω the antenna sits.

### The wiring

`simulate_ifa` now takes `loss_tangent` / `dielectric_model` / `df_band_hz` /
`n_poles`, pinned at **f0** rather than a 5 GHz default, and reports a
`loss_model` block; `metrics.lossless_substrate` marks the far-field numbers.
`simulate_ports` forwards the same set into `export_to_csxcad`, which is what
makes them reachable from `antenna_gate(recipe={...})`.

**`constant_kappa` stays the default on the antenna rig** — the ±45 % window
is where its 1/f roll-off is least damaging (82 % worst-case tan δ error there
against 400 % over a decade, 1.82× at the low edge and 0.69× at the high) and
all three models match exactly at f0, which is where the verdict is graded.
But the three-arm measurement above says that is **not** the same as the
models agreeing on the answer, so this is a compatibility-and-cost default,
not a measured no-op. Declare `dielectric_model="djordjevic"` when an
efficiency number is going to be quoted.

## 3. The default is now loud

Every lossy solve carries `loss_model.tan_delta_profile`: the tan δ the model
actually presented at the band edges and spot frequencies, the worst-case error
against the flat datasheet Df, and a one-line caveat naming it. The caveat is
echoed into `simulate_ports`' `warnings`, so it reaches the antenna gate's
report without anybody opting in.

A **lossless** solve is equally loud. `antenna_gate`'s caveat used to read
"lossless substrate unless the run declared loss (SR-593)" on every verdict —
true, and useless, since it left the reader to work out which case they were
in on the one axis where the answer is an upper bound. It is now derived from
`sim["loss_model"]` and says either

> LOSSLESS substrate (no loss_tangent in the recipe, SR-593): efficiency and
> bandwidth are UPPER BOUNDS, and the |S11| dip is deeper than a real laminate
> would give

or the model and the tan δ it actually held.

## 4. Sharp edges

* ⚠ **A short coupon is not a small coupon.** `eps_th018_L10` de-embeds to
  +27 dB |S21|. Before normalizing any deficit by a length, check the lossless
  arm's |S21| is ≈ 0 dB — an "active" two-port is the tell.
* ⚠ **The de-embedded span is (2/3)·L**, not L — `half_len/3` per end. Using L
  scales every α_d by 0.67 and would have made `constant_kappa` look 30 % low
  at its own fit frequency, which is the check that catches it.
* ⚠ **`n_poles` costs wall clock, superlinearly in practice**: the 8-pole arm
  ran 40 s where the lossless arm ran 9 s on the same 106 k-cell coupon (the
  engine drops to fewer threads with the dispersive update). Budget for it in a
  sweep.
* ⚠ **The Djordjević band is a decade centred on the fit frequency by
  default.** Points outside it droop; that is the fit's edge, not a bug. Name
  `df_band_hz` when the band you care about is wider or off-centre.
* ⚠ **Loss is not one-signed at the gate.** It costs efficiency and it
  *improves* the match of an under-matched antenna (measured above: η_rad
  −13 points, |S11| at f0 0.67 dB deeper, BW +19 %). A lossy re-gate of a
  marginal board can flip either way. The verdict sidecar now records
  `loss_model`, so a stored verdict says which laminate it was measured on —
  do not compare a lossy verdict against a lossless baseline without saying
  so.

## 5. Entry points

| path | what |
|---|---|
| `kicad_mcp/openems/debye.py` | `tan_delta_profile` (the new instrument), the fits, `MAX_POLE_SPACING_DECADES` |
| `kicad_mcp/openems/run.py` | `_band_centre_hz`, `_prepare_sim`/`simulate_ports` loss threading, `simulate_microstrip`'s `loss_model` |
| `kicad_mcp/openems/ifa.py` | `_substrate_material`, `simulate_ifa`'s loss knobs + `loss_model` |
| `kicad_mcp/openems/antenna_gate.py` | `_loss_caveat` — the verdict's caveat, derived |
| `kicad_mcp/tests/test_openems_593_loss_models.py` | the profile contrast + the solver-tier coupon A/B |
