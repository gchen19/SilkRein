# Should kicad_mcp pull in other open-source antenna / EM tools? (SR-3395)

Measured on 2026-12-08 on linux-box. Every number below is from a run
made today, or is an openEMS figure already committed in the repo (named where
it is used). **No openEMS solve was run for this study.** The box was loaded
throughout (load average 60–110 on 24 cores: CI runners, a gate train, router
benches), so every wall time here is an upper bound; CPU time is given where it
is the fairer number. All solvers ran under `nice -n 10` with at most 4 threads.

## 0. Verdict

| gap | tool | verdict | why, in one line |
|---|---|---|---|
| G3 — no second oracle | **EMerge** (FEM, Python) | **prototype → adopt** (SR-3410) | on 4 committed openEMS boards (0.83–5.2 GHz) the S11 minimum agrees to −0.08…−1.9 % (−0.08…−1.85 % at the finer mesh), the −10 dB band edges to ≤ 1.5 %, the swept \|S11\| to 0.55–2.4 dB rms |
| G2 — slow solves | **EMerge** | **prototype** (same issue) | the same answers in 0.6–3.1 min wall at λ/5 (2.8–8.1 min at λ/6.7) on a loaded box, against 4–39 min of openEMS engine time for the gate-mesh solve of the same board (6–17×) |
| G1 — only an IFA | **EMerge**, coarse mesh | **prototype** as the pre-search for new structure families (SR-3412) | it carries the substrate and a real impedance: 45 s at λ/3 lands within 1.3 % on the BLE fixture; it confirmed (and corrected) the NEC screen's LTE-low pick in 3.8 min |
| G1 | **NEC-2** (PyNEC) | **reject** | 1–20 s CPU per sweep and it orders resonances within a family correctly (Spearman 0.99–1.00), but no single dielectric factor maps it onto openEMS (k = 0.65–0.90, 8.7 % rms with one k) and its input R is 2–3× off — its top LTE-low pick, predicted 81 % covered behind an L match, read 27 % in EMerge with the FR4 |
| G2 | NEC-2 | reject | not faster than openEMS's own coarse tune rig at 2.4 GHz (4–8 s/solve, committed history rows), and its answer needs an openEMS-calibrated factor anyway |
| G2/G3 | **Palace** (FEM, Apache-2.0) | **reject for now** | the one-hour install time-box ran out mid-way through a ~60-package Spack source build; no Python API; revisit only for an HPC lane |
| — | Meep, gprMax, Elmer, OpenParEM | reject | §3 (assessed, not installed) |
| — | scikit-rf | not needed now | BSD-3, a Touchstone / fitting library, not a solver; numpy did everything this study needed |

The real G1 gap is **structure generators with their own laws and brackets**
(SR-2200's own scope), not a solver. A tool does not close it; a cheap
full-wave screen with the substrate (EMerge at a coarse mesh) makes the search
for the next family cheaper — NEC's free-space screen does not, because it
gets the match wrong. EMerge is the one tool worth bringing in:
a second, *different-method* oracle that is also an order of magnitude
faster on exactly the boards the gate is slowest on.

## 1. Experiment 1 — NEC-2 as a fast screen

### 1.1 The model

`kicad_mcp/scripts/antenna_nec_model.py` rebuilds the copper that
`ifa_geometry._ifa_layout` describes — the same `best.layout` dict every
`*.ifa_result.json` records — as a planar NEC-2 wire model and solves it with
PyNEC 2.4.1 (`pip install PyNEC`, a wheel, 7 s):

* counterpoise = wire grid at the declared ground rectangle, pitch λ/40
  (floor 2.5 mm), wire radius pitch/2π (equal-area rule) capped at 1 mm, grid
  lines forced through the short's and the tap's x so both join the ground at a
  node;
* short, arm (straight, or the `meander_arm_mm` serpentine), tap = wires of
  radius w/4 in the same plane (the 0.8–1.6 mm substrate offset is ignored);
* delta-gap source on the tap at the ground edge, de-embedded to openEMS's port
  (half-way down the 50 Ω feed microstrip) through an ideal line with the
  strip's Hammerstad Z0 / ε_eff;
* **no dielectric** (NEC-2 has none). `k = f_openems / f_nec` is the frequency
  scale a constant ε_eff = 1/k² would be.

Resonance is read the way the openEMS row recorded it (`s11_minimum` or
`im_z_series_crossing`). Mesh convergence on the reference arm (22.71 mm,
111 points): grid pitch 5 → 2.5 → 1.25 mm moves the S11 minimum
3.46 → 3.38 → 3.34 GHz and the series crossing 2.696 → 2.675 → 2.647 GHz
(169 → 470 → 1706 segments, 2.7 → 26 → 1028 s wall) — ~1–2 % per halving, so
NEC's own discretisation is a 1–2 % effect.

Cost on this box: 0.03–0.3 s CPU per frequency point, so a 72-point broadband
sweep is **1.1–20.7 s CPU** (median ≈ 3 s) on 160–580 segments. PyNEC
accumulates results inside one context and slows quadratically (40 points
3.4 s vs 20 points 0.4 s), so the script builds a fresh context per frequency.

### 1.2 Against every committed openEMS answer

`antenna_nec_vs_openems.py` re-solves three committed datasets (32 cases solved,
3 refused by NEC — see 1.4):

* **583** — the July SR-583 rig (FR4 0.8 mm, H 5 mm, 40 × 30 mm, tap 0.25 × arm):
  arm sweep 16 / 20 / 24 / 28 mm and the tuned 22.71 mm reference
  (`design/openems_583_ifa_generator_2026-07-31.md`), and the tap sweep on an
  18.86 mm arm (`ifa_dimensions_mm` docstring);
* **836** — the ten sub-GHz straight / meander runs on 60 × 90 mm
  (`design/data/openems_836_meander_sweep.json`);
* **best** — the kept solve of every committed `*.ifa_result.json`
  (`tests/fixtures/openems_*`, `evals/examples`), 820 MHz – 5.5 GHz.

| family | n | f_openems | k = f_oe / f_nec | ε_eff = 1/k² |
|---|---|---|---|---|
| 583 arm sweep (FR4 0.8, w 0.6) | 5 | 2.12–3.30 GHz | 0.717–0.778 | 1.65–1.95 |
| 583 tap sweep | 3 | 2.42–2.85 GHz | 0.707–0.735 | 1.85–2.00 |
| 836 sub-GHz, FR4 0.8, 60 × 90 | 10 | 625–904 MHz | 0.781–0.837 | 1.43–1.64 |
| best: BLE / Wi-Fi 2.4 (h 1.0–1.6) | 3 | 2.42–2.47 GHz | 0.653–0.724 | 1.91–2.34 |
| best: Wi-Fi 5 (h 1.0) | 2 | 5.21–5.35 GHz | 0.673–0.678 | 2.18–2.21 |
| best: LTE mid (h 1.6, w 2.0) | 3 | 1.93–1.96 GHz | 0.800–0.823 | 1.48–1.56 |
| best: LoRa / LTE low folds | 6 | 818–930 MHz | 0.755–0.899 | 1.24–1.76 |

Can one ε_eff predict the openEMS resonance? (`antenna_nec_fit.py`, all 32):

| predictor of f_openems from f_nec | rms error | max error |
|---|---|---|
| (a) k from the 22.71 mm reference alone (0.720) | 10.6 % | 19.9 % |
| (b) one global mean k (0.779) | 8.7 % | 19.3 % |
| (c) leave-one-out linear k ~ h/w | 9.8 % | 21.8 % |
| (c) leave-one-out linear k ~ h/λ | 6.4 % | 11.3 % |
| (c) leave-one-out k ~ h/w + folded | 6.7 % | 14.5 % |
| (c) leave-one-out k ~ h/w + h/λ + folded | 6.3 % | 14.2 % |
| (d) k = mean of the **rest of the same family** (one openEMS solve per family calibrates it) | **2.8 %** | 6.0 % |

Within a family the ordering is right: Spearman ρ(f_openems, f_nec) = 1.000
on the 583 arm and tap sweeps and 0.988 on the 836 set. So:

* **No constant ε_eff works** — k moves from 0.65 (thick FR4, 5 GHz, thin
  trace) to 0.90 (sub-GHz folds on 1.6 mm), and the simple substrate
  corrections tried leave 6 % rms. The IFA tuner wants 1 %.
* **Calibrated per family, NEC predicts a family's sweep to 2.8 % rms** and
  ranks it correctly — good enough to *screen*, not to tune.
* **The impedance does not transfer.** At the resonance openEMS reads, NEC's R
  is 2–3× off: BLE 47–52 Ω (openEMS) vs 15–20 Ω (NEC); LTE mid 46–49 Ω vs
  68–76 Ω; the 836 folds 1.5–8.7 Ω vs 4.6–21.8 Ω. The feed tap and the match
  — the knobs SR-2200 says broke — are exactly what NEC cannot see (the tap's
  coupling runs through the substrate it leaves out).

### 1.3 Screening structures the synthesizer cannot build

`antenna_nec_screen.py` (PyNEC, 3 processes):

**LTE low band, 698–960 MHz at −6 dB on 50 × 100 mm** (ground 50 × 80 mm, a
20 mm antenna region, 1 mm edge gap, w 1.0 mm) — 160 candidates in three
families: `mifa` (the synthesizer's own meandered IFA, swept over height 3/6/9,
fold amplitude 4/7/10, 6–18 limbs, two taps), `mono` (meandered monopole, no
short) and `mifa+par` (the IFA plus a grounded 20 mm parasitic from the far
corner). Every candidate graded bare and behind the best ideal two-element
L match (the SR-2415 `lumped_match` idea, swept over 13 centre frequencies).
k = 0.87 (the h = 1.6 mm sub-GHz folds above), re-run at 0.84 and 0.90 to see
whether the ranking survives the k uncertainty.

| k | solved | wall | CPU | best bare (family) | best behind an L match |
|---|---|---|---|---|---|
| 0.84 | 122 / 160 | 95 s | 250 s | 67 % (`mifa` H 9, a 4, 10 limbs) | 93 % (`mifa` H 9, a 7, 6 limbs, tap 3.5 mm) |
| 0.87 | 122 / 160 | 91 s | 254 s | 56 % (`mifa` / `mono`) | 81 % (same candidate) |
| 0.90 | 122 / 160 | 98 s | 263 s | 48 % (`mono`) | 67 % (same candidate, ± the parasitic) |

The top candidate is the same at every k: a 6-limb, 7 mm fold at 9 mm height
(89 mm unfolded) behind an L match. The parasitic did not help and the
monopole never beat the IFA bare. Since NEC's R is 2–3× off (1.2), the matched
figure is the least trustworthy number in the table; the candidate was taken
to EMerge for a confirmation **with** the substrate (§2.3) — and it did not
survive it (81 % predicted, 27 % confirmed).

**Dual-band 2.4 / 5 GHz on the wifi_dual eval board** (ground 50 × 30, FR4
1.0 mm) — a two-arm IFA (long arm at H1 = 5 mm, a 5 GHz arm off the tap at
H2 = 2–3 mm), 64 candidates, k24 = 0.724 (the wifi_dual board itself) and
k5 = 0.675 (the two Wi-Fi 5 boards):

| L1 grid | candidates | wall / CPU | any 2.4 GHz coverage at −10 dB | best 5 GHz coverage |
|---|---|---|---|---|
| 16–22 mm | 64 | 224 s / 597 s | **0 of 64** (best in-band worst point −8.6 dB) | 50 % (L1 20, L2 8, H2 3 mm) |
| 24–30 mm | 64 | 265 s / 604 s | **0 of 64** (best in-band worst point −3.8 dB) | 71 % (L1 26, L2 8, H2 2 mm) |

NEC found no dual-band candidate on 128 tries — and that null result is **not
evidence**: the same NEC model reads the openEMS-verified boards as
mismatched. The BLE fixture (openEMS −21.3 dB at R = 47 Ω) reads −4.9 dB in
NEC and the BLE eval board (−20 dB class, R = 52 Ω) −6.5 dB; the single-arm
wifi_dual board itself reads −11.0 dB. A screen whose impedance is 2–3× off
cannot grade a match bar; it can only place resonances.

### 1.4 NEC's sharp edges, measured

* 3 of 35 committed geometries raise PyNEC's `Unknown exception` in
  `geometry_complete` (a tap 1.13 mm from the short; the 4-limb LoRa fold; the
  lte_low_r6 fold), as do 22 of 160 screen candidates. Two causes were found
  and fixed — a grid radius > 1 mm, a grid segment shorter than its radius —
  the rest were not chased.
* The answer depends on modelling choices openEMS does not have: capping the
  grid radius at 1 mm moved the LoRa a8 board's k from 0.775 to 0.823 (6 %).
* NEC-2 is GPL (PyNEC / necpp: GPL-3.0-only per their wheels' metadata;
  nec2c GPL-3.0). It would ride as an optional extra, never vendored.

## 2. Experiment 2 — a second oracle

### 2.1 EMerge (FEM, pip)

`pip install emerge` in a fresh venv: 2 min 35 s, 2.0 GB (VTK, gmsh, MKL,
pyvista), EMerge 3.0.10, no compiler, no system packages. Headless works (a
"bad X server connection" warning from VTK, harmless). The repo ships a PCB
IFA demo (`examples/demo21_inverted_F_antenna.py`, TI AN043) that was the
template.

`kicad_mcp/scripts/antenna_emerge_ifa.py` reads a committed
`*.ifa_result.json`, builds `best.layout` exactly — PEC sheets on an FR4 block
with the solve's ε_r and tan δ, a PEC box for the short's via wall, a lumped
port across the substrate at `layout.port_at` with the feed strip's width, a
first-order absorbing boundary λ/4 out (openEMS used PML_8 at λ/4) — sweeps 11
points and fits the response (EMerge's `model_S`). Copper is PEC; the openEMS
solves used a 5.8e7 S/m ConductingSheet (SR-1345 measured the conductor model
~8× smaller an effect than the laminate).

**Mesh ladder on the BLE 2442 fixture** (`tests/fixtures/openems_2442`,
2.44 GHz, FR4 1.6 mm, 35 × 20 mm, H 7.48 mm). openEMS gate mesh: 2,069,250
cells, **1,957 s engine**, S11 min 2.471 GHz at −21.31 dB, Z 47.13 − 7.88j Ω,
−10 dB band 2.354–2.618 GHz.

| EMerge mesh | tets | S11 min | Δf vs openEMS | \|S11\| min | Z at min (Ω) | −10 dB band (GHz) | rms Δ\|S11\| | wall | peak RSS |
|---|---|---|---|---|---|---|---|---|---|
| λ/3, 2 mm on copper | 4,289 | 2.438 GHz | −1.34 % | −15.6 dB | 42.6 − 13.6j | 2.320–2.609 | 1.81 dB | 45 s | 1.0 GB |
| λ/4, 1 mm | 7,122 | 2.440 GHz | −1.26 % | −16.4 dB | 43.6 − 12.7j | 2.320–2.611 | 1.61 dB | 52 s | 1.4 GB |
| λ/3 + 4 AMR passes | 7,267 | 2.493 GHz | +0.89 % | −17.0 dB | 43.8 − 11.9j | 2.370–2.667 | 1.63 dB | 45 s | 1.5 GB |
| λ/5, 0.5 mm | 13,743 | 2.457 GHz | −0.57 % | −16.1 dB | 43.5 − 13.3j | 2.337–2.630 | 1.46 dB | 110 s | 2.4 GB |
| λ/6.7, 0.3 mm (Sparta) | 26,482 | 2.473 GHz | **+0.08 %** | −17.2 dB | 44.5 − 12.0j | 2.351–2.646 | 1.18 dB | 151 s | 4.3 GB |
| λ/6.7, 0.3 mm (Pardiso) | 26,496 | 2.469 GHz | **−0.08 %** | −16.4 dB | 43.8 − 13.0j | 2.348–2.645 | 1.38 dB | 116 s | 3.9 GB |

The resonance converges onto openEMS's (−1.3 % → ±0.1 %); the dip depth does
not (−16 to −17 dB vs −21.3): EMerge reads X ≈ −12…−13 Ω where openEMS reads
−7.9 Ω at the same frequency. A ~5 Ω reactance disagreement at the feed is the
size of the tuner-vs-gate offset SR-2763 measured (0.9 − 4.1j Ω) and of the
±2.5 Ω `robustness.gain_min` envelope — so the cross-check is sharp enough to
see the class of error G3 is about, and not yet sharp enough to say which side
is right (port model, conductor model, ABC vs PML are all candidates).

**Other committed boards** (λ/5, 0.5 mm on copper, 11 points):

| board (fixture) | f0 | openEMS gate-mesh solve | EMerge | Δ S11-min freq | \|S11\| min oe / EM | −10 dB band oe / EM | rms Δ\|S11\| | openEMS engine | EMerge wall |
|---|---|---|---|---|---|---|---|---|---|
| BLE 2442 (`openems_2442`) | 2.44 GHz | 2.07 M cells | 13.7 k tets | −0.57 % | −21.3 / −16.1 dB | 2.354–2.618 / 2.337–2.630 | 1.46 dB | 1,957 s | 110 s |
| LTE mid r6 (`openems_2763`) | 1.94 GHz | 4.01 M cells | 29.9 k tets | −1.00 % | −14.5 / −16.2 dB | 1.862–2.041 / 1.841–2.021 | 0.86 dB | 1,441 s | 158 s |
| Wi-Fi 5 r7 (`openems_2775`) | 5.5 GHz | 1.65 M cells | 11.9 k tets | −0.39 % | −8.97 / −9.88 dB | — | 0.55 dB | 244 s | 35 s |
| LTE low r6, 10-limb fold (`openems_2763`) | 829 MHz | 2.02 M cells | 47.8 k tets | −1.93 % | −22.6 / −19.6 dB | 862–932 / 848–915 MHz | 2.43 dB | 2,319 s | 189 s |
| LTE mid r6, finer (λ/6.7, 0.3 mm) | 1.94 GHz | 4.01 M cells | 54.4 k tets | **−0.54 %** | −14.5 / −16.3 dB | 1.862–2.041 / 1.849–2.031 | 0.64 dB | 1,441 s | 170 s |
| LTE low r6, finer (λ/6.7, 0.3 mm) | 829 MHz | 2.02 M cells | 95.6 k tets | −1.85 % | −22.6 / −24.5 dB | 862–932 / 848–916 MHz | 2.69 dB | 2,319 s | 486 s |

Refinement converges LTE mid onto openEMS (−1.00 → −0.54 %) but **not** the
sub-GHz fold: LTE low stays −1.9 → −1.85 % low while its impedance at the dip
agrees (45.6 − 3.6j vs 43.7 − 2.9j Ω). A converged 1.8 % disagreement on a
fold is the size of the rig ladder SR-2189 / SR-1127 measured inside openEMS
(+1.6 … +2.3 %) — exactly the class of question a second, different-method
oracle exists to raise. Which solver is right is not settled here.

Speed: **6–17× less wall** (at λ/5; 5–8× at λ/6.7) than the openEMS engine time of the same board's
gate-mesh solve (which is the cheaper number: the gate adds its static rules,
the export and the nf2ff). The openEMS engine times are the committed
`history[].engine_s` of those solves, taken on this box under unrecorded load,
so the ratio is indicative, not a benchmark. On LTE mid — the band whose 80-minute gate is the
reason G2 exists — EMerge reads the board in 2.6 min. The default direct
solver is Sparta; Pardiso (MKL) gives the same answer at the same speed
(7–9 s per point on 26.5 k tets); SciPy's SuperLU is ~15× slower (127–133 s
per point, stopped after 4 points).

### 2.2 Palace (FEM, AWS, Apache-2.0)

Palace has no wheel, no conda package and no official container; the
documented routes are Spack, a Spack-generated container, or a CMake source
build that pulls MFEM, hypre, PETSc/SLEPc, SuperLU-dist, MUMPS, METIS/ParMETIS
and an MPI. Time-boxed to one hour: `spack install -j 4 palace` (Spack
`releases/v1.2`, gcc 13.3, `nice 10`) concretised to ~60 packages from source
— including its own Python 3.14, Perl, OpenSSL, OpenMPI 5, OpenBLAS, PETSc
3.25, SLEPc, SUNDIALS, SuperLU-dist and MFEM 4.9 — and had built
53 of them when the hour ran out (`timeout 3600` exit 124 at 21:43:33 while compiling OpenMPI 5.0.10; OpenBLAS, METIS/ParMETIS, hypre, PETSc, SLEPc, SuperLU-dist, SUNDIALS, MFEM and Palace itself — the whole numerical stack — had not started; 1.3 GB on disk). No Palace
solve ran. The only prebuilt image found is a third-party GHCR Apptainer image
(a gds2palace project, Palace 0.16) that was not used: unverified provenance.
Even installed, Palace is driven by a JSON config plus an external mesh (gmsh),
over MPI, with no Python API — an exporter is a geometry→gmsh→JSON chain, more
work than EMerge's in-process geometry. Its licence (Apache-2.0) is the
cleanest of everything here; that, and GPU/MPI scale, are the reasons to look
again if a cloud solve lane is ever wanted.

### 2.3 NEC → EMerge: confirming the screened LTE candidate

`antenna_emerge_planar.py` rebuilds a screen candidate as PEC strips on
FR4 (1.6 mm, ε_r 4.4, tan δ 0.02) with a coplanar ground and an in-plane
lumped port across a 0.5 mm slot at the ground edge (the NEC delta gap moved
onto copper), λ/5 mesh, Pardiso, 25 points over 550–1150 MHz, ABC λ/4 out.

| | NEC screen (k = 0.87) | EMerge with the FR4 |
|---|---|---|
| S11 minimum | 830 MHz, −8.3 dB | **790 MHz, −22.0 dB** |
| −6 dB span | (broad, shallow) | 766–814 MHz |
| 698–960 MHz covered at −6 dB, bare | 19 % | **22 %** |
| … behind the best ideal L match | **81 %** | **27 %** |
| cost | 2.3 s CPU | 3.8 min wall, 39.9 k tets |

The resonance landed within NEC's family error (−4.8 %); the bandwidth did
not exist. NEC saw a shallow, broad response an L match could spread across
the band; with the substrate the antenna is a sharp, well-matched, narrow
resonance. This is the one confirmation a screen is worth running, and it says
the screen should have been EMerge from the start: 3.8 min per candidate at
λ/5 (≈ 45 s at λ/3) is affordable for tens of candidates, and it grades the
match. No openEMS confirmation was run (none allowed); SR-3412 names that solve.

## 3. Per-tool record

| tool | method | licence | install (measured) | Python API | headless | KiCad board in | accuracy vs openEMS (this study) | wall time (this study) | verdict |
|---|---|---|---|---|---|---|---|---|---|
| **EMerge** 3.0.10 | 3-D FEM (frequency domain) | GPL-2.0 (GitHub); default solver Sparta is **AGPL-3.0**, gmsh GPL-2+; MKL (Pardiso) Intel Simplified Software License | `pip install emerge`, 2 min 35 s, 2.0 GB | yes, in-process, idiomatic (geometry, materials, ports, sweeps, far field) | yes | builds from geometry in Python (an exporter from `export_to_csxcad`'s primitives is a direct map); also reads Gerber/Excellon and ODB++ | S11-min freq −0.08 … −1.93 % on 4 boards; band edges ≤ 1.5 %; \|S11\| 0.55–2.43 dB rms; X ≈ 5 Ω more capacitive on BLE | 35 s – 8.1 min per 11-point sweep (λ/5 – λ/6.7) | **prototype → adopt** (G3, G2); prototype as the G1 screen (SR-3412) |
| **NEC-2** (PyNEC / necpp 2.4.1) | wire MoM, free space | GPL-3.0-only (wheels); nec2c GPL-3.0 | `pip install PyNEC`, 7 s, wheels | SWIG, card-level (EX/FR/XQ), workable | yes | wire model from `_ifa_layout` (this study's 200-line script); no dielectric, so not from an arbitrary board | f_res needs k = 0.65–0.90; one k: 8.7 % rms; per-family k: 2.8 % rms; R 2–3× off; screened LTE candidate 81 % → 27 % | 1–21 s CPU per 72-point sweep | **reject** (G1, G2); scripts kept for research |
| **Palace** | 3-D FEM, MPI/GPU | Apache-2.0 | Spack source build, did not finish in 1 h | none (JSON config + mesh) | yes | geometry → gmsh → JSON chain to write | not measured | not measured | reject for now |
| Meep | FDTD | GPL-2.0 | conda-forge (`pymeep`) only; no conda on this box — not installed | yes | yes | from geometry | not measured | not measured | reject: same method as openEMS — no speed gain, and a second FDTD shares FDTD's staircase / mesh failure modes, so it is a weaker cross-check than FEM |
| gprMax | FDTD (GPR) | GPL-3.0 | pip/source + CUDA optional | input files | yes | no | not measured | not measured | reject: built for ground-penetrating radar |
| Elmer | FEM (VectorHelmholtz) | GPL-2.0 solver, LGPL libs | distro packages / source | none (SIF files) | yes | gmsh chain | not measured | not measured | reject: EMerge gives FEM with a Python API |
| OpenParEM3D | FEM | GPL-3.0 | source build on PETSc/SLEPc/MFEM (Palace-class friction) | none | yes | no | not measured | not measured | reject |
| scikit-rf | network analysis | BSD-3 | pip | yes | yes | n/a | n/a | n/a | not needed now (would be the natural Touchstone/fit layer if oracle comparison grows) |
| HFSS (pyaedt), CST, Sonnet | FEM / FIT / MoM | proprietary | licensed installs | pyaedt: yes | partly | yes (ODB++/ECAD import) | — | — | out of scope: cannot be distributed or required by an Apache-2.0 MCP server |

**Licences.** The repo is Apache-2.0 and distributes an MCP server. openEMS
itself is GPL-3.0 and is already handled as an optional engine the user
installs, loaded lazily (`OpenEMSBackend.available()`); Freerouting (GPL) is a
subprocess. EMerge and NEC fit the same pattern — an optional extra, never
vendored, never a hard dependency — and the cleaner boundary is a subprocess
worker (the solve runs out of process anyway, for the MCP idle clock). One
trap: EMerge's automatic solver pick is **Sparta, AGPL-3.0**, whose network
clause is the one licence here that could reach an MCP server offered over a
network. Pin `em.solvers.Pardiso` (measured: same answer, same speed) and do
not install `sparta-solver` in the extra.

## 4. Recommendation per gap

* **G1 — structures.** *EMerge at a coarse mesh: prototype* as the
  pre-search for the next structure family (SR-3412). *NEC-2: reject* — it
  ranks a family's resonances correctly in seconds, but its frequency needs a
  per-family full-wave calibration (2.8 % rms after it, 8.7 % without) and its
  impedance is 2–3× off, so it mis-grades exactly the match / bandwidth G1 is
  about: its best LTE-low pick fell from 81 % to 27 % covered when the FR4 was
  put back, and it rated openEMS-matched boards at −5 dB. The structure
  families themselves (SR-2200: branched IFA, loaded monopole) still need their
  own laws and brackets — that is generator work, not a tool.
* **G2 — speed.** *EMerge: prototype* as an advisory pre-gate preview and as
  a polish rig: 6–17× less wall than the gate-mesh openEMS solve, inside the
  MCP's 30-minute idle clock on every board measured. The gate stays openEMS
  until the cross-check below has a track record. *NEC: reject* for G2.
* **G3 — second oracle.** *EMerge: prototype, then adopt* as a cross-check on
  the gate's verdict: a different method (FEM vs FDTD), different mesh, port
  and boundary, agreeing on resonance to ≤ 2 % on every board tried and
  disagreeing on the feed reactance by about the margin the SR-2763 robustness
  check already budgets. Follow-up: SR-3410.
* **Palace: reject for now** (install friction, no Python API); revisit for a
  cloud/GPU lane. **Meep, gprMax, Elmer, OpenParEM: reject.**

## 5. Experiments that did not run, and why

* **No new openEMS solve** — by instruction; every openEMS figure is a
  committed one. The screened LTE candidate therefore has an EMerge
  confirmation only; SR-3412 names the one openEMS solve.
* **EMerge confirmation of a dual-band candidate** — NEC produced none worth
  confirming (0 of 128 cover 2.4 GHz), and its null is not evidence (§1.3).
* **Palace** — never solved anything: the install did not finish inside the
  one-hour time-box (§2.2).
* **Meep, gprMax, Elmer, OpenParEM** — assessed from licence/docs only; no
  installs (no conda on the box for Meep; the others are Palace-class source
  builds with no Python API).
* **The reference IFA itself (22.71 mm, 2.45 GHz) in EMerge** — its July
  result has no committed layout or sweep (`design/openems_583_*.md` records
  the figures only, on a pre-SR-2189 coarse rig), so the BLE 2442 fixture, which
  has both, was used as the EMerge reference; NEC did model the 22.71 mm arm
  (k = 0.720).
* **NEC on 3 committed geometries** — PyNEC refused them (§1.4).

## 6. Reproduce

The raw outputs behind every table are in
`design/data/antenna_external_tools_2026-12-08/` (NEC rows + fit, screens,
EMerge runs, the Palace time-box log).

Scratch venvs only (never the repo venv); all scripts run from
`kicad_mcp/scripts/`:

```bash
python3 -m venv venv && venv/bin/pip install PyNEC numpy
python3 -m venv venv_emerge && venv_emerge/bin/pip install emerge
export OMP_NUM_THREADS=4 MKL_NUM_THREADS=4
# experiment 1: NEC vs the committed openEMS answers (~10 min CPU) and the fit
for s in 583 836 best; do
  nice -n 10 venv/bin/python antenna_nec_vs_openems.py --sets $s --out nec_$s.json \
      --pitch-frac 40 --pitch-min 2.5 --n-f 41; done
venv/bin/python antenna_nec_fit.py nec_836.json nec_583.json nec_best.json
# experiment 1b: screens
nice -n 10 venv/bin/python antenna_nec_screen.py lte --k 0.87 --procs 3 --out screen_lte.json
nice -n 10 venv/bin/python antenna_nec_screen.py dual --k24 0.724 --k5 0.675 --procs 3 --out screen_dual.json
# experiment 2: EMerge on a committed board (BLE 2442 shown; λ/6.7, 0.3 mm row)
nice -n 10 venv_emerge/bin/python -I antenna_emerge_ifa.py \
    --result ../tests/fixtures/openems_2442/ble_ifa.ifa_result.json --out emerge_ble.json \
    --npts 11 --resolution 0.15 --copper-size-mm 0.3 --solver Pardiso
# NEC candidate -> EMerge with the substrate
nice -n 10 venv_emerge/bin/python -I antenna_emerge_planar.py --screen screen_lte.json \
    --rank 0 --mode lte --h-mm 1.6 --out emerge_lte_top0.json
```
