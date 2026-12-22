# Verdict — live-rail via fence: a GND ring through VCC anti-pads (issue #244)

> **Correction, 2026-12-21 (#529).** The controls below were diverging MUR runs,
> and 1.5x as long in physical time as the fenced runs. Re-solved like for like
> (see the last section), the main result stands: no mode is deleted. Two
> readings do not. The f10 shift is about −1.2 %, not −2.7 %, and the fence does
> **not** halve the peak height: it keeps 93-96 % of it.

Status: **DONE 2026-12-16.** The live-rail follow-on to the grounded via-fence
study (`openems_via_fence_2026-07-13.md`, SR-91), which this reuses wholesale:
same 50×30 mm plates, same 0.2 mm FR4 gap under the port, same 38-via ring
(0.6/0.3 mm, 4.0 mm pitch, 1.0 mm inset), same (Lx/6, Ly/6) probe, same
`openems/cavity.py` machinery.
Raw solver output: `kicad_mcp/examples/phase_7c_openems/fdtd_live_rail_fence_result.json`.
Harness gate:
`tests/test_openems_live_rail_fence.py::test_live_rail_fence_keeps_the_open_edge_fundamental`
(`-m openems`, two legs: 2L ~3.5 min and 4L ~10 min on a quiet box).

## Question

SR-91 showed that a λ/10 perimeter GND ring on a **grounded** plate pair is an
electric wall: the open-edge m·n = 0 ladder is deleted, and the first resonance
moves to 1.87× f10. A PDN cavity is not grounded. Its plates are VCC and GND, and
a GND ring can only pass **through** the VCC plane on anti-pads; it never touches
VCC. Does that ring still delete modes, and so is a perimeter fence worth
emitting on power-plane boards (`build_pcb(generate_stitching=True)`)?

## Closed form: what to expect

The cavity modes live in the field between VCC and GND. An electric wall needs
E_z = 0 at the VCC edge, which means a short **from VCC to GND** there. The ring
never touches VCC: each via is a GND post standing in a 0.9 mm hole in the VCC
plane. So the VCC edge stays an open (magnetic) wall, and the open-edge ladder
`f_mn = (c / 2√εr)·hypot(m/Lx, n/Ly)` should survive (f10 1.429, f01 2.382,
f11 2.778, f20 2.858 GHz). The posts and holes perturb the edge: a few-%
shift is expected, not a deletion. The PEC-ring answer for comparison is f11 at
the ring, 2.955 GHz, and the grounded FDTD reading was 2.666 GHz.

## Fixtures + method

`examples/phase_7c_openems/make_live_rail_fence.py` writes three boards:

| board | stack (top → bottom) | port |
|---|---|---|
| `live_rail_fence_2l` | VCC F.Cu / 0.2 / GND B.Cu, ring through VCC anti-pads | F.Cu→B.Cu |
| `live_rail_fence_4l` | GND F.Cu / 0.2 / GND In1 / 1.0 / VCC In2 / 0.2 / GND B.Cu, ring through the In2 anti-pads | In2→B.Cu |
| `live_rail_open_4l` | the same four-layer stack, no vias (the 4L control) | In2→B.Cu |

The 2-layer leg is the issue as written; its control is SR-91's own unfenced
`plane_pair.kicad_pcb`. The 4-layer leg is what `build_pcb(generate_stitching=True)`
pours on a four-layer power board: `assign_planes(4, want_power=True)` puts the
rail on In2.Cu, and stitching pours GND on every other layer. There the ring ties
the three GND planes together around the VCC plane.

**The anti-pad comes from the board rule.** `build_pcb` gives every pour
`(connect_pads (clearance resolve_design_rules(board).default_clearance_mm))`,
0.15 mm for a default board, so the hole round a 0.6 mm via pad is 0.9 mm across.
The zones carry no `filled_polygon`, so the exporter takes its outline path and
carves each anti-pad as a cylinder at pad radius + zone clearance
(`_via_antipads`; 38/38 carved on each fenced board).

Solver settings are SR-91's (MUR, f_max 4 GHz, n_freq 1001, 2 mm / 0.5 mm air
box, peaks searched in [1.0, 3.4] GHz), with one exception:

- **Controls:** λ/50, 60 000 timesteps, SR-91's validated control. The 2L control
  reproduces SR-91's recorded peaks to the last digit (1.2310 / 1.4338 / 2.1709 /
  2.3698 / 2.8066 / 2.9860 GHz).
- **Fenced:** λ/55, **180 000** timesteps (SR-91 used 120 000). The anti-pad
  annulus (0.15 mm) needs fine cells, so the excitation takes ~51.7 k timesteps.
  120 k is 2.3× that, and the engine-health ≥3× rule calls such a run
  `under_integrated`, which means discard. 180 k is 3.5×.

## Result — **the live-rail ring is not a wall: every open-edge mode survives, f10 moves −2.7 %**

Closed form vs the controls. Both re-pass it, the way SR-91's control did:

| mode | closed form (GHz) | 2L control | 4L control |
|------|------------------:|-----------:|-----------:|
| (1,0) | 1.4292 | 1.4338 (+0.3 %) | 1.4299 (+0.05 %) |
| (0,1) | 2.3820 | 2.3698 (−0.5 %) | 2.3737 (−0.3 %) |
| (1,1) | 2.7779 | 2.8066 (+1.0 %) | 2.8066 (+1.0 %) |

Fenced vs control, same probe site, 180 k timesteps:

| open-edge mode | 2L control | 2L fenced | shift | 4L control | 4L fenced | shift |
|----------------|-----------:|----------:|------:|-----------:|----------:|------:|
| (1,0) | 1.4338 | **1.3948** | −2.7 % | 1.4299 | **1.3948** | −2.5 % |
| (0,1) | 2.3698 | 2.3269 | −1.8 % | 2.3737 | 2.3347 | −1.6 % |
| (1,1) | 2.8066 | 2.7442 | −2.2 % | 2.8066 | 2.7481 | −2.1 % |

**No mode is deleted.** The first fenced resonance is the open-edge f10, at
**0.973× its control** (0.976× on 4L) and 0.976× the closed form. On the
grounded pair (SR-91) the same ring left nothing below **1.87× f10**.

Peak heights and Q at f10: controls 20.4 / 20.5 Ω with Q ≈ 16; fenced
11.3 Ω (2L) and 9.7 Ω (4L) with Q ≈ 8. (2,0) at 2.858 GHz is not resolved
as its own peak on any of the four runs; it sits under the (1,1) peak 50 MHz
away, as in SR-91.

Weak peaks nobody claims (2.3-5.5 Ω, about a quarter of the modal ones): 1.23 /
2.17 GHz on both controls (SR-91 recorded the same pair) and 2.56 GHz on the
4L control; 1.07 / 1.96-1.98 / 3.28 GHz on both fenced legs. None sits on an
open-edge or PEC-ring mode of this plate. They are read as air-box and port
artefacts (#103 found the MUR box adds peaks of its own), not as cavity modes.

**The grounded ring, re-run at 180 k.** SR-91's `via_fence.kicad_pcb` was
re-solved at the same 180 k timesteps (3.5× its excitation, where SR-91 used
120 k = 2.3×), so all three fences are compared under one integration rule.
The SR-91 result holds: nothing resonates near f10, f01 or (2,0), and the
strongest peak is the f11-class fundamental at **2.6896 GHz** (4.25 Ω, Q ≈ 13).
That is 0.9 % above SR-91's 2.6662 and **1.88× the control's f10**. Like the
live-rail legs, it also carries weak artefact peaks (2.1-2.9 Ω): 1.960, 2.190,
2.424, 3.006 and 3.399 GHz.

| fence | plates the ring shorts | first modal resonance | ÷ control f10 |
|---|---|---:|---:|
| grounded (SR-91, re-run 180 k) | GND to GND | 2.6896 GHz (f11-class) | **1.88×** |
| live rail, 2L | none (GND post in a VCC hole) | 1.3948 GHz (f10) | **0.973×** |
| live rail, 4L | GND to GND around VCC | 1.3948 GHz (f10) | **0.976×** |

The 120 k fenced runs (2.3× the excitation, `under_integrated`) read f10
1.3948 / 1.3909 GHz as well. Their (0,1) and (1,1) sat 0.7-2.5 % lower and
broader, which is the shorter window, so they are recorded but not used.

## Reading

- **Nothing is deleted.** The m·n = 0 modes, which the grounded ring removed,
  are all present on both live-rail legs at the same probe site. The first
  resonance stays the open-edge f10, 0.973× its control. On the grounded pair it
  moved to 1.87× f10. Same ring, same site: the only difference is that the
  plate the ring passes through is VCC.
- **The shift is a few % down, not up.** The posts and holes along the VCC edge
  add fringing capacitance there. They do not short it, so they pull the modes
  slightly down instead of raising the fundamental to f11.
- **The 4-layer stack behaves like the 2-layer one.** Tying three GND planes
  around the VCC plane encloses the VCC plane in GND, but the VCC/GND cavity's
  boundary is still the VCC plane's own open edge. The ring contains the
  GND-to-GND parallel-plate field (which is what a fence does in a stripline
  stack); it does not reach the power cavity.
- **Peak height drops.** The fenced |Z| peaks are about half the control's.
  That direction is consistent with the posts loading the edge region, but the
  fenced run's FFT window is still shorter in physical time than the
  control's (the fenced timestep is ~4.6× smaller), so read Q and height as
  qualitative, as SR-91 did.

## Recommendation for `build_pcb`

**Do not emit a perimeter GND fence to tame a power-plane cavity.** On a
VCC/GND cavity the ring leaves every mode in place and moves the fundamental
by ~3 %. What moves power-cavity resonances is something that ties VCC to
GND at the edge at RF: decoupling capacitors along the edge, or a lossy edge
termination (series RC). A plane pulled back from the board edge changes where
the open edge sits; it does not delete modes either.

A GND fence keeps a role on multilayer boards, but it is a different one: it
contains GND-to-GND parallel-plate fields and the edge radiation fed from a
VCC plane between two GND planes. This study does not measure radiation (it
reads `|Z_in|` at the PDN port), so it says nothing for or against that use.
`generate_stitching` today emits a uniform interior grid with no perimeter ring
and keeps only vias that join two same-net pours. On a 2-layer VCC/GND board
that rule drops every stitch, which is correct: those vias would be dangling
GND posts like the 2L leg here.

## Health of every run

`tail_slope_db` is recorded for each leg, because the cavity tails were never
recorded before (#283 notes the 18 dB tail rule could flip them).

`tail_slope_db` for each leg. The controls run in about 12 s, so they get only a
few wall-clock energy samples, and their tail slope moves with load: the 4L
control read +2.0 dB on one run and +58 dB on an identical one.

| run | verdict | tail_slope_db | final energy | max S11 | `run_health_misses` |
|-----|---------|--------------:|-------------:|--------:|---------------------|
| 2L control (60 k) | rising | +30.0 | −0.0 dB | +1.03 dB | non-passive; ended at peak |
| 4L control (60 k) | rising | +58.0 (+2.0 on an earlier identical run) | −0.0 dB | +1.12 dB | non-passive; ended at peak |
| 2L fenced (180 k) | ringing | −1.95 | −8.1 dB | +0.97 dB | non-passive |
| 4L fenced (180 k) | ringing | +0.40 | −3.9 dB | +0.99 dB | non-passive |
| grounded fenced (SR-91 board, 180 k) | rising | +1.82 | −10.2 dB | +0.59 dB | non-passive |
| 2L fenced (120 k) | under_integrated | +0.68 | −5.1 dB | — | (discarded) |
| 4L fenced (120 k) | under_integrated | +4.56 | −3.7 dB | — | (discarded) |

Read it this way:

- **Both controls fail today's gate rule twice over:** S11 above +0.5 dB, and
  energy ending at its peak with a tail above 18 dB. Yet their poles sit within
  1 % of the closed form, and identical runs reproduce them to the last printed
  digit. This is SR-91's own control configuration, so **the grounded study's
  control has always been a diverging MUR run whose poles happen to be right.**
  Under #283's resonator mode (no passivity ceiling, no ended-at-peak refusal)
  the passivity and ended-at-peak reasons go. The 18 dB tail rule would still
  flip the controls, exactly as #283 warns.
- **The fenced legs are healthy apart from passivity.** Their tails are flat
  (`ringing`, −2.0 / +0.4 dB), so the 18 dB rule passes them. S11 at +1 dB is
  the lossless-resonator signature, and the gate test sets that one reason aside
  (see the test docstring).

## Operational notes

0. **SR-91's own gate would fail on a properly integrated run.**
   `test_via_fence_fdtd_shifts_modes` asserts `min(peaks) > 1.05·f01`
   (2.50 GHz). The 180 k grounded run passes the physics: no modal peak below
   2.69 GHz. But its peak list includes the weak 1.960 GHz artefact, which every
   fenced run here carries (1.96-1.98 GHz on all three) and which the shorter
   120 k window smears out. The gate holds today because its run is
   under-integrated. Peak lists need a height floor (this note's gate uses
   "at least half the tallest peak") before a min-frequency assertion means
   anything.

1. **Long MUR runs on a lossless cavity diverge.** The 2L control at the fenced
   settings (λ/55, 120 k) diverged: tail +133 dB, `rising`, and the peak list
   collapsed to one peak that moved between two identical runs (1.21 GHz, then
   2.28 GHz). The control stays at SR-91's 60 k. A cavity solve's peak list is
   trusted only beside its health record.
2. **`run_cavity_point(sim_dir=…)` fails.** openEMS raises "Current working
   directory is different from `sim_path`" when a `sim_dir` is passed. The runs
   here use the default temporary directory.
3. **Box load.** The 120 k runs shared the box with other agents' pytest runs
   (load 10-83 on 24 cores), and wall times varied 2.5× for the same cell count.
   The 180 k runs were serialised behind a shared solve lock on a mostly quiet
   box. Load changes wall time, not the physics.

## Re-solved like for like (2026-12-21, #529)

All five boards in one closed PEC box (2 mm air above and below), with each
control cut to the physical time of the 180k-step fenced runs (3.45 to 3.48
excitation lengths). The controls stay at λ/50 and the fences at λ/55; the 2L
control at λ/55 reads the same f10 and 11.65 Ω.

| mode | 2L control | 2L fenced | shift | 4L control | 4L fenced | shift |
|---|---:|---:|---:|---:|---:|---:|
| (1,0) GHz | 1.4377 | 1.4182 | −1.4 % | 1.4104 | 1.3948 | −1.1 % |
| (0,1) GHz | 2.3893 | 2.3542 | −1.5 % | 2.3503 | 2.3308 | −0.8 % |
| (1,1) GHz | 2.8651 | 2.7988 | −2.3 % | 2.8183 | 2.7481 | −2.5 % |
| f10 height Ω | 12.50 | 11.95 | 0.96x | 10.40 | 9.71 | 0.93x |

- **No mode is deleted**, as before.
- **The shifts are near the limit of the method.** Changing only the box (MUR
  2/0.5 mm to PEC 2/2 mm) moves the 2L control's f10 by 1.6 %. Read "a percent
  or two down", not a figure.
- **The peak height is a run-length reading.** The 2L control's f10 peak reads
  12.5, 20.5, 76.7 and 818 Ω at 38k, 60k, 150k and 450k steps. The "half the
  control's height" above compared two different run lengths.
- **Health.** The fenced runs end at −2.4 and −4.4 dB (2L, 4L), flat tails, no
  misses. The control windows are 5 s solves with one or two energy samples;
  run on to 450k steps the same solves end at −21.5 and −12.7 dB.

The recommendation is unchanged. The old control records are replaced in
`fdtd_live_rail_fence_result.json` (they are in git history); the new fenced
runs are the `*_180k_pec` entries. Weak peaks move with the box and the run
length too, which fits their reading as artefacts.
