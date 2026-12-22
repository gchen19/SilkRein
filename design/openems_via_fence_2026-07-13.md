# Verdict — edge via-fence cavity suppression openEMS validation (issue SR-91)

Status: **DONE 2026-07-14.** Gate re-run at 180 k timesteps under the
run-health rule on 2026-12-16 (issue #289, section below). The fenced follow-on to the ac_pdn plane-cavity
study (`openems_ac_pdn_cavity_2026-07-13.md`), which this reuses wholesale:
same 50×30 mm / 0.2 mm FR4 plate pair, same `openems/cavity.py` machinery,
same (Lx/6, Ly/6) probe site.
Raw solver output: `kicad_mcp/examples/phase_7c_openems/fdtd_via_fence_result.json`.
Harness gate: `tests/test_openems_via_fence.py::test_via_fence_fdtd_shifts_modes`
(`-m openems`).

## Question

`LIMITATIONS.md` flags the **edge via-fence (λ/10 perimeter ring)** as a
deferred stitching flavour "needing openEMS cavity validation". The design
rule it rests on: an open-edge plate pair is a **magnetic-side-wall** cavity
with modes `f_mn = (c/2√εr)·hypot(m/Lx, n/Ly)` — all of `(1,0)/(0,1)/(1,1)/
(2,0)` allowed; a perimeter GND via ring at pitch ≤ λ_g/10 turns the edges
toward **electric** walls. PEC and PMC rectangular cavities share the same
`f_mn` formula — what changes is the *selection rule*: electric walls forbid
`m` or `n` = 0. So a working fence doesn't "shift the modes a bit"; it
**deletes the entire m·n = 0 ladder** (f10 = 1.43 GHz, f01 = 2.38 GHz,
f20 = 2.86 GHz) and the first surviving resonance is the f11-class mode
(~2.8–3.0 GHz depending on where the effective wall sits: 2.78 GHz for walls
at the plate edge, 2.95 GHz for walls at the 1 mm-inset via ring).

There is **no clean closed form** for a leaky (finite-pitch) fence, so the
FDTD run is graded *against the open-edge baseline* recorded in
`expected_via_fence.json` — a comparison, not a ±5 % match. Framing (per
SR-91): openEMS is the ground-truth **anchor**, not an in-loop tool; nothing
here is wired into stitching/DFM code.

## Fixture + method

`examples/phase_7c_openems/make_via_fence.py`: **grounded** plate pair (GND
pours on F.Cu *and* B.Cu — the ring can short the plates without shorting a
live rail) + **38 GND through-vias** (0.6 mm pad / 0.3 mm drill) ringing the
perimeter at **4.0 mm pitch, 1.0 mm inset** — pitch/λ_g = **0.084 ≤ 1/10** at
the 3 GHz design frequency. Control = the *unfenced* `plane_pair.kicad_pcb`
(same plates, VCC over GND) — a direct A/B at the same probe site.

Both legs: one vertical lumped port (F.Cu→B.Cu) at **(Lx/6, Ly/6) =
(8.33, 5.0) mm** (off every baseline nodal line — the ac_pdn lesson), MUR ABC,
f_max **4 GHz**, n_freq 1001, `|Z_in(f)|` peak search band-limited above the
capacitive tail / below the near-f_max ABC artifact:

- **Control**: the exact ac_pdn-validated configuration — λ/50 mesh
  (87×59×8 = 41k cells), 60 000 timesteps, band [1.0, 3.1] GHz. ~11 s.
- **Fenced**: λ/55 mesh (281×176×8 = 396k cells — the 38 via barrels+pads
  drive it ~10× the control's), **120 000 timesteps** (52k-TS pulse at the
  via-fine 2.75e-14 s timestep + 2.3× ring-down), band [1.0, 3.4] GHz.
  **~102 s** on a quiet box. Why not λ/50 and 60k TS — see "operational
  lessons": λ/50's thirds-rule straddles collide on this via geometry and
  collapse the CFL timestep; the via-fine mesh then needs >60k TS just to
  play the excitation pulse.

## Result — **PASS: the fence acts as an electric wall; the m·n = 0 mode ladder is deleted**

Control (open edge), vs the closed form — the oracle re-passes:

| mode | closed-form (GHz) | FDTD peak (GHz) | error |
|------|------------------:|----------------:|------:|
| (1,0) | 1.4292 | 1.4338 | 0.32 % |
| (0,1) | 2.3820 | 2.3698 | 0.51 % |
| (1,1) | 2.7779 | 2.8066 | 1.03 % |
| (2,0) | 2.8584 | 2.9860 | 4.46 % |

Fenced, same probe site — the open-edge ladder vs what the fence leaves:

| open-edge mode | f_mn (GHz) | fenced outcome |
|----------------|-----------:|----------------|
| (1,0) | 1.4292 | **GONE** — no fenced peak anywhere below 2.67 GHz |
| (0,1) | 2.3820 | **GONE** — ″ |
| (1,1) | 2.7779 | survives as the fenced **fundamental**: **2.6662 GHz** (−4.0 %) |
| (2,0) | 2.8584 | **GONE** (m·n = 0 — forbidden by electric walls) |

Fenced peaks found in [1.0, 3.4] GHz: **2.6662 GHz** (3.6 Ω, Q≈6) and
3.1654 GHz (3.8 Ω, unresolved Q — unassigned; it sits at 0.79·f_max, right at
the ABC-artifact onset the ac_pdn study bounded against, so treat it as
band-edge, not a claimed mode).

Reading:

- **The whole m·n = 0 ladder is deleted, not shifted.** The control resolves
  f10/f01/(1,1)/(2,0) sharply at this exact probe site; the fenced board has
  *no resonance at all* until 2.67 GHz. That is the electric-wall selection
  rule doing exactly what the λ/10 design rule promises through the 3 GHz
  design band: **first fenced resonance = 1.87× the open-edge fundamental**.
- **The fenced fundamental is the f11-class mode, pulled −4 % below ideal
  PEC** (2.666 vs 2.778 GHz for walls at the plate edge; walls at the 1 mm
  via ring would sit at 2.955). A finite-pitch via wall is slightly
  inductive/leaky, so landing a few % *below* the ideal-short prediction is
  the physically consistent direction. No closed form is claimed — the
  numbers grade against the recorded baseline.
- **Peak magnitude/Q honesty:** the fenced peaks are much weaker than the
  control's (3.6 Ω / Q≈6 vs 20–28 Ω / Q 17–32). Direction is right (a port
  couples to f11 at (Lx/6, Ly/6) with ∝ sin·sin ≈ 0.20 vs 0.87 for f10, and
  the fence removes edge-radiation coupling), but the fenced run's shorter
  usable ring-down (2.3× vs 5.3× excitation) widens its FFT window, so the
  apparent Q values are window-limited — report them as qualitative, not as
  a measured damping factor. The load-bearing verdict is mode deletion +
  upward shift, which window length cannot fake.

## Re-run under the run-health rule (issue #289, 2026-12-16)

The fenced run above used 120 000 timesteps. The via-fine mesh stretches the
excitation to **52 153 timesteps**, so 120 k covers it only **2.3×**. The
engine-health rule wants at least 3× and calls such a run `under_integrated`,
which means discard. The gate never checked health, so it graded that run.

The gate now runs **180 000 timesteps** (3.45× the excitation, the budget the
live-rail study #244 used, so the three fences are read under one rule) and
grades the run's health before reading a peak. Settings are otherwise
unchanged (λ/55, f_max 4 GHz, MUR, 2 / 0.5 mm air box, band [1.0, 3.4] GHz).
Raw output: `fdtd_via_fence_result.json` → `fenced_180k`.

| | 120 k (SR-91) | 180 k (#289) |
|---|---|---|
| excitation covered | 2.3× (`under_integrated`) | **3.45×** (`excitation_covered: true`) |
| engine verdict | not recorded | `ringing`, `healthy: true` |
| `tail_slope_db` | not recorded | **−3.5 dB** (#244's identical solve read +1.82, `rising`: wall-clock sampling) |
| final energy | not recorded | −15.5 dB (min −16.5 dB); never reached the −40 dB end criterion |
| max S11 | not recorded | +0.59 dB (the lossless-resonator overshoot, see below) |
| engine time | ~102 s | 166 s (396k cells, 428 MC/s) |

Peaks (the gate's n_peaks = 6, [1.0, 3.4] GHz), identical to the last printed
digit to #244's grounded 180 k run:

| f (GHz) | \|Z\| (Ω) | ÷ tallest | reading |
|--------:|------:|------:|---|
| 1.9603 | 2.13 | 0.50 | weak — below 1.05·f01 |
| 2.1904 | 2.46 | 0.58 | weak — below 1.05·f01 |
| 2.4244 | 2.90 | 0.68 | weak — below 1.05·f01 |
| **2.6896** | **4.25** | 1.00 | **fenced fundamental (f11-class), 1.88× f10**, Q ≈ 13 |
| 3.0055 | 3.30 | 0.78 | unassigned |
| 3.3994 | 4.17 | 0.98 | band edge (0.85·f_max), the ABC-artifact onset |

**The physics holds:** the strongest resonance is the f11-class mode at
2.690 GHz (+0.9 % on SR-91's 2.666), and nothing near f10, f01 or (2,0) is
more than a seventh of the open-edge control's f10 peak (20.4 Ω).

**The old assertion does not.** `min(peaks) > 1.05·f01` (2.501 GHz) fails on
this run: the longer window resolves three weak peaks below f01 that the 120 k
window smeared out. Asking for more peaks (n_peaks = 12) shows they belong to
a ladder: 1.0126, 1.2505, 1.4884, 1.7263, 1.9603, 2.1904, 2.4244 GHz, spaced
0.230–0.238 GHz with heights rising steadily (1.10 → 2.90 Ω) toward the
fundamental. An evenly spaced ladder on a run whose energy is still at −15 dB
when the budget ends looks like the truncation ripple of lesson 1 below (a
spacing of about 1/T of the record), not like cavity modes. The gate does not
rely on that reading; it only needs them to be weak.

### Why the height floor is relative to the open-edge control

#244's gate admits a peak as modal if it is at least half the run's tallest
peak. On these spectra no ratio to the tallest peak separates the two cases:

| run (λ/55, 180 k unless noted) | strongest peak at or below 1.05·f01 | ÷ own tallest | ÷ control f10 (20.44 Ω) |
|---|---|---:|---:|
| grounded fence (#289) — modes deleted | 2.4244 GHz, 2.90 Ω (weak) | 0.68 | **0.142** |
| live-rail 2L fence (#244) — f10 survives | 1.3948 GHz, 11.32 Ω (f10) | 0.72 | **0.554** |
| live-rail 4L fence (#244) — f10 survives | 1.3948 GHz, 9.72 Ω (f10) | 0.69 | **0.476** |
| open-edge control (λ/50, 60 k) | 1.4338 GHz, 20.44 Ω (f10) | 0.73 | 1.000 |

A surviving f10 reads 0.69–0.73× its run's tallest peak (the tallest is (1,1)),
and the grounded run's weak peaks reach 0.68×. A floor at 0.5× fails the
grounded fence, and any floor above 0.73× passes the open-edge control.
Against the open-edge control's f10 height the gap is wide: 0.142 vs
0.476–0.554. The gate's floor is **0.25×** that height (5.11 Ω; the geometric
midpoint is 0.26).

### The gate after #289

`test_via_fence_fdtd_shifts_modes` now:

1. grades the run's health first: `run_health_misses` with the passivity
   ceiling set aside (a lossless closed cavity under MUR overshoots 0 dB at its
   poles, +0.59 dB here; a non-finite spectrum is still refused), the reading
   #283 adds to the shared helper as `resonator=True`;
2. requires the tallest peak above 1.05·f01;
3. requires that no peak at or below 1.05·f01 reaches 0.25× the recorded
   open-edge f10 height.

The fast tier runs the same grader on recorded spectra: SR-91's 120 k peaks and
the 180 k peaks pass; the open-edge control and #244's two live-rail legs fail.

## Operational lessons (both cost a full solver run)

1. **f_max is not a free knob under MUR.** At f_max 5 GHz the *control* run
   went numerically unstable (field energy grew to ~2e+06); the resulting
   |Z_in| carried an evenly spaced ~157 MHz "peak ladder" = 1/T_sim
   truncation ripple that *looks* like modes. 4 GHz (the ac_pdn-validated
   configuration) is stable and sufficient — the fenced fundamental sits at
   ~2.9 GHz, inside the sweep. Sanity-check any new sweep's energy trace
   before believing its peaks.
2. **λ/N resolution can collide with via geometry — sliver cells collapse
   CFL.** `build_general_mesh` straddles every metal edge with thirds-rule
   lines (±2res/3, ∓res/3) and `SmoothMeshLines` never merges near-duplicate
   lines. A via is *concentric* edges (barrel r = drill/2 + 25 µm plating,
   pad r = size/2), so whenever `2·res/3 ≈ r_barrel + r_pad` the barrel
   straddle lands on the pad edge: at λ/50 / 4 GHz, 2res/3 = 0.4764 mm vs
   r_b + r_p = 0.475 mm → a **1.4 µm** sliver → timestep ÷50 → the Gaussian
   pulse alone exceeds the timestep budget and openEMS silently truncates
   the excitation (zero ring-down → zero peaks). Inset/pitch don't matter
   (it's intra-via). Probe the forced-line min-gap before running
   (`scratchpad/probe_fence_mesh_gap.py` pattern); λ/55 clears this via
   (41.5 µm min gap). `run_cavity_point` now exposes `lambda_frac=`.
3. Corollary: **"no peaks found" is a rig symptom, not a physics result.**
   Both failure modes above yield an empty/false peak list from a run that
   *completed without error*. The control leg (a known answer) is what
   catches it — never run the fenced/novel leg alone.

## Scope / follow-ons (not this session)

- Live-rail PDN fence (VCC cavity with a GND ring + antipads) — the
  grounded-cavity result here validates the wall mechanism only.
- Wiring fence guidance into `generate_stitching` / DFM checks (a separate
  enrollment decision).
- Real-board (solar_charger) fence extraction — bare fixture only here.

## The open-edge control, re-solved (2026-12-21, #529)

The control used above was a diverging MUR run (its poles were right), and it
ran 1.6x as long in physical time as the 180k-step fenced run. On these
near-lossless boxes a peak's height grows with the run, so the two heights were
not comparable. It is re-solved in a closed PEC box (2 mm air above and below)
over the fenced run's window. The record in `fdtd_via_fence_result.json` is
replaced; the old one is in git history.

| run | strongest peak at or below 1.05·f01 | ÷ control f10 (12.50 Ω) |
|---|---|---:|
| grounded fence: modes deleted | 2.4244 GHz, 2.90 Ω (weak) | **0.232** |
| live-rail 2L fence: f10 survives | 1.3948 GHz, 11.32 Ω | **0.906** |
| live-rail 4L fence: f10 survives | 1.3948 GHz, 9.72 Ω | **0.778** |

- The gate's floor is now 0.4x the control's f10 height (geometric midpoint
  0.42). In ohms it hardly moves: 5.0 against 5.1. At the old 0.25x the new
  control would leave the grounded fence a 7 % margin.
- The verdict stands: the fence deletes the m·n = 0 ladder.
- The grounded fence itself, re-solved in the same PEC box, gives the same six
  peaks and heights as under MUR.
- Run on to 450k steps the control puts its four strong peaks at 1.4611,
  2.4127, 2.8378 and 2.9002 GHz, 1.3 to 2.2 % above closed form, ending at
  −21.5 dB. The table of 0.3 to 4.5 % errors above is the diverging run's.
