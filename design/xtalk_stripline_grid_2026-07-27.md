# SR-590 work item 2 — the stripline grid

2026-07-27. 16 openEMS points on the SR-609 rig, ~5 min of solve.
Data: `design/data/openems_xtalk_stripline_2026-07-27.json`.
Reproduce: `kicad_mcp/scripts/xtalk_stripline_study.py`.

`LIMITATIONS.md` has said "stripline terms are uncalibrated (no study points)"
since SR-91. **These are the first stripline coupling points ever measured here.**
The verdict is not kind to the shipped terms.

## Every point validates itself

Stripline is homogeneous, so `εeff = εr` is an identity rather than a fit. All
16 points read **εeff = 4.4001–4.4006** against an exact 4.4 — max relative
error 0.014 %. Z0 tracks w/b sensibly (57.8 Ω at w/b = 0.25, 42.5 at 0.5, 28.4
at 1.0). `run_calibration_point` now carries this per point as `eps_eff_check`,
so a stripline measurement can no longer look clean while the geometry, mesh or
port is wrong.

## The shipped IPC stripline terms are wrong by 24–351 %

Measured k against `0.347·e^(−2.9·s/b)`:

| s/b | w/b=0.25 | w/b=0.5 | w/b=1.0 | measured/IPC |
|---|---|---|---|---|
| 0.25 | 0.135784 | 0.096361 | 0.051493 | 0.81 / 0.57 / 0.31 |
| 0.50 | 0.059525 | 0.040846 | 0.023278 | 0.73 / 0.50 / 0.29 |
| 1.00 | 0.012421 | 0.008909 | 0.005034 | 0.65 / 0.47 / 0.26 |
| 2.00 | 0.000567 | 0.000410 | 0.000233 | 0.54 / 0.39 / 0.22 |

Over-prediction everywhere, worsening with width — 1.24× at the narrowest
geometry, **4.5× at the widest**.

⚠ This **corrects the preliminary figure I posted from SR-609**, where a
four-point diagnostic at a single width suggested a uniform ~2×. That was an
artifact of sampling one width. It is exactly the failure mode the enrollment
gate's `width_span` check exists to catch, and it is why that diagnostic was
labelled "not a calibration".

## B is width-independent — a physical result, not a fitting choice

Fitting each width row separately:

| w/b | A | B |
|---|---|---|
| 0.25 | 0.2883 | 3.1218 |
| 0.50 | 0.2007 | 3.1022 |
| 1.00 | 0.1099 | 3.0795 |

**B spreads only 1.4 %** across the grid, against **23 %** for microstrip
(0.632–0.796). So in stripline the width enters as a *pure prefactor*, while in
microstrip it changes the decay rate too.

That contrast is the physics: a stripline is a homogeneous TEM medium, so the
decay is set by the geometry ratio alone. Microstrip is quasi-TEM — part field
in air, part in dielectric — and the width shifts that balance, coupling into
the decay as well. Two different functional forms are needed because the two
structures are genuinely different, not because the fits were tuned separately.

```
stripline:   k = 0.1143 · (w/b)^−0.6960 · exp(−3.1012 · s/b)
microstrip:  k = 0.2067 · (w/h)^−0.4817 · exp(−0.7141·(w/h)^−0.1666 · s/h)
```

The measured stripline decay rate 3.10 is within 7 % of IPC's 2.9 — essentially
all of the shipped error is in the prefactor (0.347 vs 0.114 at w/b = 1).

## Accuracy, including out of sample

| set | width-aware fit | shipped IPC |
|---|---|---|
| anchors (n=12) | **5.4 % / 11.5 %** | 145.8 % / 350.9 % |
| **held out (n=3)** | **2.2 % / 5.9 %** | 163.6 % / 216.1 % |

(mean / max absolute relative error.) Out-of-sample better than in-sample again,
on geometries at w/b = 0.75 and 0.35, s/b = 0.75/1.25/1.5 — none in the anchor
set.

Shipped as `impedance.coupled_stripline_coupling_width_aware(b, s, w)`,
**opt-in and wired nowhere**, same as its microstrip sibling.

## The enclosed rig resolves ~500× deeper

Floor control at s/b = 6: k = 7e−6 (**−103 dB**), with reciprocity 37.7 dB
announcing it as noise. Compare the microstrip floor of 3.5e−3 (−49 dB) — the
enclosed stripline box has no radiative path, so it resolves about 507× lower.

Consequence: the whole stripline grid is clean. The weakest real point
(k = 2.3e−4) sits 33× above the floor, and the worst reciprocity among real
points is 0.38 dB. Microstrip could not have measured s/b = 2-equivalent
coupling at all.

## FEXT is zero across the entire grid

`fext_excess_db` spans **+0.08 to +0.35 dB** over all 15 real points, against
+8.3 to +23.9 dB on the microstrip grid. SR-609 demonstrated this at one geometry;
it now holds everywhere, which closes the FEXT question rather than sampling it.

## Envelope

`CALIBRATED_ENVELOPES` is now keyed by kind, because the two spans genuinely
differ:

| kind | s/h (or s/b) | w/h (or w/b) |
|---|---|---|
| microstrip | 0.5 – 3.0 | 0.5 – 2.0 |
| stripline | 0.25 – 2.0 | 0.25 – 1.0 |

The stripline s/b ceiling of 2.0 is where the *instrument* stops being
trustworthy (at 3.0 reciprocity degrades past 1 dB), not where the physics
stops. An unrecognised kind is now reported as uncalibrated rather than silently
assumed safe.

## What is left on SR-590

Only **εr**. Every point ever taken — SR-91, the width grid, this grid — is FR4 at
εr = 4.4, and neither form carries an εr term. Two points at εr ≈ 3.0 and ≈ 4.8
on the baseline geometry would bound it, ~40 s of solve.

Enrolling either width-aware form into `crosstalk_min_spacing` and the router
rules remains gated on the full floor set — a decision about router behaviour,
not about physics.
