# Verdict — `ac_pdn` plane-cap vs cavity-resonance openEMS validation (issue SR-91)

Status: **DONE 2026-07-13.** The most bounded of SR-91's residual field
validations. Session plan: `openems_ac_pdn_cavity_session_plan_2026-07-13.md`.
Raw solver output: `kicad_mcp/examples/phase_7c_openems/fdtd_cavity_result.json`.

## Question

`analysis.ac_pdn.analyze_ac_pdn` models a power/ground plane pair as a **single
lumped `plane_capacitance = ε·A/d`** (`ac_pdn.py:94`) wired as one near-ideal
R‑L‑C branch. That is a quasi-static approximation. A real plane pair is a 2‑D
resonant cavity whose modal impedance peaks the lumped model cannot see. Two
things to settle with the openEMS oracle:

1. **Oracle check** — does the general FDTD mesh reproduce the *closed-form*
   cavity-mode frequencies of a bare plane pair? (Validates the plane-pair
   meshing path.)
2. **Validity ceiling** — up to what frequency is the lumped plane-cap branch a
   faithful stand-in for the full-wave behaviour?

Framing (per SR-91): openEMS is the ground-truth **anchor**, not an in-loop tool.
Nothing here is wired into `analyze_ac_pdn`; no cavity modes were added to the
lumped model. The deliverable is a *number* and a *verdict*.

## Fixture + method

Bare plane pair (`examples/phase_7c_openems/make_plane_pair.py`): full VCC pour
on F.Cu over full GND pour on B.Cu, **Lx=50 × Ly=30 mm, d=0.20 mm FR4 (εr=4.4)**,
lossless. Rectangular so the modes are non-degenerate. Closed-form rectangular
cavity (magnetic side walls): `f_mn = (c/2√εr)·hypot(m/Lx, n/Ly)`.

- **Port:** one vertical lumped port (F.Cu→B.Cu) at the asymmetric interior site
  **(Lx/6, Ly/6) = (8.33, 5.0) mm**. Coupling ∝ `cos(mπ/6)·cos(nπ/6)` =
  0.87/0.87/0.75/0.50 for (1,0)/(0,1)/(1,1)/(2,0) — none nulled. *Note:* the
  obvious (Lx/4, Ly/4) sits on the (2,0) x-node (`cos(2π·¼)=0`) and silently
  nulls that mode; (Lx/3, Ly/3) excites all four but only weakly (0.5).
- **Sweep:** `simulate_ports`, f_max 4 GHz, n_freq 1001, MUR ABC, 60 000
  timesteps. Mesh **87×59×8 = 41 064 cells** (λ/50 in-plane ≈ 0.71 mm, 4 z-lines
  across the 0.2 mm gap by default). **Runtime ≈ 11 s** on a quiet box.
- **Peak search band [1.0 GHz, 3.1 GHz]** on `z_in_freq_ohm` = `Z_in = U_tot/I_tot`.
  A vertical port sees a large **capacitive** `|Z_in|` below the first mode
  (∝1/ωC of the *local* area) and a rising absorbing-boundary artifact near
  f_max; both carry local maxima larger than the modal peaks, so the search is
  bounded to where the modes live (below f10 there are none). Peak *frequencies*
  are what we compare — the lumped-port vertical discontinuity offsets `|Z_in|`
  magnitude, not the pole locations.

## Result 1 — oracle check: **PASS** (first 4 modes ≤ 4.5 %, three ≤ 1 %)

| mode | closed-form (GHz) | FDTD peak (GHz) | error |
|------|------------------:|----------------:|------:|
| (1,0) | 1.4292 | 1.4338 | **0.32 %** |
| (0,1) | 2.3820 | 2.3698 | **0.51 %** |
| (1,1) | 2.7779 | 2.8066 | **1.03 %** |
| (2,0) | 2.8584 | 2.9860 | **4.46 %** |

The general FDTD mesh reproduces the closed-form plane-pair cavity modes. The
(1,1)/(2,0) pair is only 80 MHz apart at this aspect ratio and is the hardest to
separate — (2,0) is the weakest-coupled mode (0.50) and lands at 4.46 %, still
inside the ±5 % bar. **The plane-pair meshing path is validated.** This is now a
reproducible nightly gate (`test_fdtd_reproduces_cavity_modes`, `-m openems`).

> **Superseded rig (#431, 2026-12-21).** The table above was read off a
> solve that diverged: under MUR in the 2 mm / 0.5 mm box the engine energy
> left the excitation peak between timestep 25k and 43k and reached ~10^8 x
> that peak by 58k (same peaks to the last digit on re-run, with or without
> FR4 loss). The (2,0) "match" at 2.986 GHz was not resolvable from the
> (1,1) in a 60k-step window anyway. The gate now solves a closed PEC box,
> 2 mm above and below, 150k steps (~40 s): stable on every solve, and
> (1,0) 1.4611 GHz 2.23 %, (0,1) 2.4166 GHz 1.45 %, (1,1) 2.7676 GHz 0.37 %,
> (2,0) 2.8378 GHz 0.72 %. A taller PEC box (6 mm, 143k cells, ~110 s) moves
> (1,0) to 1.14 %; a 0.5 mm lower lid to 3.05 %.

> **Mode labels (#523, 2026-12-21).** Two of the #431 figures above are
> wrong labels. The PEC box rings undamped to the end of its window, and
> the transform of the cut-off ring has sidelobes ~1/T apart around every
> mode: at 150k steps (T = 19.5 ns) 2.338 GHz is a sidelobe of the (0,1)
> and 2.767 GHz one of the (1,1). Nearest-peak matching took 2.767 for the
> (1,1) and the (1,1) itself (2.838 GHz) for the (2,0). The gate now places
> voltage probes at the port's three mirror images about the plate's centre
> lines and sums them with the four sign patterns: each sum holds only the
> modes of one parity ((-1)^m, (-1)^n), so the (1,1) and (2,0) fall in
> different sums. The sums are read at s = 3/T + jω, which drops the
> sidelobes under ~0.13 of their mode. Same at 150k and 450k steps:
>
> | mode | closed form (GHz) | FDTD (GHz) | error |
> |------|------------------:|-----------:|------:|
> | (1,0) | 1.4292 | 1.4611 | 2.23 % |
> | (0,1) | 2.3820 | 2.4127 | 1.29 % |
> | (1,1) | 2.7779 | 2.8378 | 2.16 % |
> | (2,0) | 2.8584 | 2.8963 | 1.33 % |
>
> The four modes sit 1.3-2.2 % above the closed form; with the 6 mm lids
> (1,0) was 1.14 % above, so part of the offset is the 2 mm lids.

## Result 2 — validity ceiling: **f10 = 1.43 GHz**, and the lumped model is a *bulk* abstraction

Spot `|Z(f)|`, lumped `analyze_ac_pdn` (whole-plane 292 pF, no caps, default 2 nH
VRM stub) vs FDTD one-port:

| freq | FDTD `|Z_in|` (point port) | lumped `|Z|` (whole-plane) |
|-----:|---------------------------:|---------------------------:|
| 100 MHz | 6.63 Ω | 1.64 Ω |
| 200 MHz | 3.70 Ω | **34.06 Ω** ← lumped anti-resonance |
| 500 MHz | 0.47 Ω | 1.28 Ω |
| 1.00 GHz | 1.15 Ω | 0.53 Ω |
| 1.43 GHz | **20.32 Ω** ← first cavity mode | 0.35 Ω |

Two honest findings:

- **The lumped plane-cap branch is valid only below the first cavity mode,
  f10 = 1.43 GHz** (for this geometry). Above f10 the plane is a distributed 2‑D
  cavity whose modal peaks (validated above) the single-C model *structurally*
  cannot represent — it shows its impedance *minimum* (0.35 Ω) exactly where the
  field solution *peaks* (20.3 Ω). The ceiling is the first-mode frequency,
  `f10 = (c/2√εr)/Lx`.
- **The naive magnitude overlay is not apples-to-apples**, so no "tracks within
  2 dB up to f10/N" number is reported. The lumped model collapses the *whole*
  plane to one node (total C = 292 pF); the FDTD one-port measures a *point*
  input impedance (local spreading L + tiny local C). They differ across the
  band: the lumped model's only feature — a ~200 MHz anti-resonance (plane‑C ↔
  2 nH VRM‑stub) — is a **lumping artifact** absent from the field solution
  (3.7 Ω and falling there). The lumped branch is the right tool for grading
  **bulk PDN decoupling** (its intent: plane C as one term among VRM + bulk +
  ceramic caps, seen by an IC drawing transient current), **not** a spatial /
  point-impedance or plane-resonance predictor.

## Takeaways

- `simulate_ports` gained an additive `z_in_freq_ohm` (full-resolution `Z_in(f)`)
  — the enabler; the array was already computed and discarded.
- `openems/cavity.py` holds the reusable study helpers (`cavity_z_peaks`,
  `compare_modes`, `lumped_vs_fdtd_ceiling`, `run_cavity_point`).
- Port placement matters: score modal coupling `cos(mπx/Lx)·cos(nπy/Ly)` before
  choosing a probe site, and band-limit the peak search away from the capacitive
  tail and the near-f_max ABC artifact.

## Scope / follow-ons (not this session)

- Wiring FDTD into `ac_pdn` or adding cavity modes to the lumped model (a
  separate enrollment decision, like the NEXT/FEXT `calibrated=True` opt-in).
- Via-stitched plane pair (stitching damps/shifts the modes) — scaffolded as
  `make_via_fence.py` + a skipped `@openems` skeleton.
- Return-path / slotted-plane field validation — scaffolded as
  `make_return_path.py` + a skipped `@openems` skeleton.
- Real-board (solar_charger) plane extraction — bare fixture only here.
