# Verdict — edge via-fence cavity suppression openEMS validation (issue SR-91)

Status: **DONE 2026-07-14.** The fenced follow-on to the ac_pdn plane-cavity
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
