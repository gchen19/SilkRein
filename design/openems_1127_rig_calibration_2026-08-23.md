# SR-1127 — tuner rig vs verdict rig: the ~2.3 % is the background mesh

**2026-08-23.** SR-1095 made the gate's runs trustworthy, and the SR-744 boards'
verdicts then disagreed with the tuner that produced them by ~2.3 % in
resonance — at a ±1 % declared band, the whole verdict. This doc records the
attribution measurements and the fix (the `tune_ifa` **polish stage**).

## 1. What was actually different between the rigs

The issue guessed "boundary (`ANTENNA_BC` vs `PML_8`), air box, background
mesh, port". Measured from the stored SR-744/SR-767 results:

| knob | tuner (`simulate_ifa`) | gate (SR-651 recipe) |
|---|---|---|
| boundary | `PML_8` ×6 | `PML_8` ×6 — **identical** (`ANTENNA_BC` *is* PML_8) |
| air margin (868) | 115.1 mm (the 10-cell mesh floor) | 86.3 mm (λ0/4) |
| background mesh (868) | λ/30 = **11.5 mm** | **3.0 mm** |
| fine mesh | 0.6 mm (= trace width) | 0.6 mm (recipe) |
| geometry | synthetic zero-thickness sheets | exported board copper + pour |
| health | `decayed` −50 dB, excitation covered | `ringing`-healthy at 4× budget |

Under-integration was ruled out on **both** sides before anything else — the
tuner's runs decay to end-criteria with the excitation covered.

## 2. The attribution ladder (868 MHz n4/a8 board, exact tuned geometry)

One knob at a time on the tuner's own rig (arm 77.1946 mm, tap held at
5.649 mm, all solves `decayed`):

| rig | bg mesh | air | f_res | det. |
|---|---|---|---|---|
| T0 = tuner as shipped | 11.5 mm | 115.1 mm | 864.53 MHz | −0.4 % |
| T2 = gate mesh, tuner air | 3.0 mm | 115.1 mm | **847.17 MHz** | −2.40 % |
| T1 = gate mesh + gate air | 3.0 mm | 86.3 mm | **847.17 MHz** | −2.40 % |
| gate (exported board, SR-1095 budget) | 3.0 mm | 86.3 mm | 845.68 MHz | −2.57 % |

* **Mesh axis: −2.0 %** (T0 → T2). The λ/30 background is the disagreement.
* **Air axis: 0.00 %** (T2 → T1, identical to the sweep's resolution).
* **Geometry + port residual: −0.18 %** (T1 → gate) — the synthetic-sheet
  model and the exported board agree once the mesh matches.

## 3. The known answer (issue item 1)

Thin centre-fed dipole at 868 MHz (0.47 λ, r = λ/400, feed gap pinned at
3 mm so only the mesh varies), same PML_8 rig:

| bg mesh | f_res | det. from build f0 |
|---|---|---|
| 11.5 mm (λ/30, tuner convention) | 837.96 MHz | −3.46 % |
| 3.0 mm (gate convention) | 852.47 MHz | −1.79 % |
| 1.5 mm (λ/230) | 854.93 MHz | −1.51 % |

The ladder converges with shrinking steps (+1.73 %, then +0.29 %): the fine
background sits ~0.3 % from converged, λ/30 sits ~2 % off. **The verdict
rig's mesh is the trustworthy one.** (Air margin 115 → 86 mm on the same
dipole: +0.19 % — again the small knob.)

⚠ The **sign is geometry-dependent**: λ/30 reads *high* on the folded IFA,
*low* on the dipole, and the 2.45 GHz straight IFA measured the gate **+1.8 %
above** the tuner (it still passed — a BLE-wide −14 dB match absorbs 2 %;
sub-GHz bandwidths do not). So *no constant pre-compensates* — issue
option 2 is dead; option 1 (tune on the verdict rig) is the fix.

## 4. The fix: `tune_ifa(polish_res_bg_mm=3.0)`

Tuning entirely on the fine mesh would be ~30 min/solve × 8–12 solves. The
polish stage keeps the coarse loop (10–15 min/solve) and finishes on the
verdict mesh: after convergence, `_arm_loop` (same law, same step) re-runs at
`lambda_frac = λ0 / polish_res_bg_mm`, warm-started from the coarse best,
tap arc held, detector seeded with the coarse `f_res`. Typically 2 fine
solves: one re-measure (which *is* the rig disagreement, reported as
`polish["mesh_shift_pct"]`), one verify after the quarter-wave correction.
`best`/`dims`/`converged` become the fine-rig solve; the coarse trajectory
stays in `history` (`rig="polish"` tags the fine rows).

Manual walk of the same mechanism on both SR-744 boards (this session) —
the shift replicates and the correction converges:

| board | coarse f_res | fine re-measure (shift) | corrected arm | fine result |
|---|---|---|---|---|
| 868 n4/a8 | 864.53 | 847.17 (−2.0 %) | 77.19 → 75.22 → **75.83 mm** | **871.88 (+0.45 %)**, min −11.4 dB, bw10 19.1 MHz |
| 915 n4/a8 | 905.85 | 887.55 (−2.0 %) | 73.62 → **71.82 mm** | **922.63 (+0.83 %)**, @f0 −11.7 dB, bw10 40.3 MHz |

(868 took two fine steps because the first was hand-stepped on the full
L+H law, which ignores the fold's hidden-length discount — the in-code
``_arm_step`` applies it.)

**Gate verdicts on the emitted polished boards (2026-08-24, 4× measured
budget, both healthy `ringing`, passivity ≤ +0.01 dB):**

| board | verdict | resonance | in-band max (bar −6) | at f0 | bw at bar |
|---|---|---|---|---|---|
| 868 | **PASS** | 860.19 MHz (−0.9 %) | **−7.81 dB** | −9.50 dB | 44.6 MHz |
| 915 | **PASS** | 902.06 MHz (−1.41 %) | **−8.48 dB** | −11.08 dB | 60.0 MHz |

⚠ Residual note: on these new geometries the exported-board gate dip sits
~1.3 % below the synthetic fine rig (871.88 → 860.19; 922.63 → 902.06),
where the old-arm A/B measured only −0.18 %. The geometry/port axis is
small but not constant — which is why the polish targets the *mesh* (the
2 % systematic) and the bar's margin absorbs the rest, rather than chasing
exact centring. Both boards pass with ≥ 1.8 dB in-band margin.

## 5. Cost

| solve | cells | wall (loaded box) |
|---|---|---|
| tuner coarse sub-GHz | 1.17 M | 10–15 min |
| tuner fine (polish) sub-GHz | 3.0–4.5 M | ~30 min |
| gate verdict sub-GHz (4× budget) | 3.9 M | 2.4–3.1 h |

## 6. Traps

* `min_air_margin_mm` couples air to mesh: at λ/30 the 10-cell PML floor
  (115 mm) *exceeds* λ0/4 — you cannot hold air at 86 mm while coarse. The
  ladder had to pin air explicitly (T2) to separate the axes.
* The dipole control's feed gap defaults to one cell = the resolution — a
  mesh A/B that forgets to pin it also changes the *geometry* (~0.5 % at
  868 MHz).
* Never `rm -rf` a sim dir a probe already entered: the engine chdirs in and
  keeps writing deleted inodes; the run "finishes" and `CalcPort` finds
  nothing (cost one 30-min solve here).
