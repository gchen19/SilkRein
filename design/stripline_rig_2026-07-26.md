# SR-609 — the coupled-stripline rig

2026-07-26, stacked on SR-590 step 1 (`design/xtalk_calibration_oracle_2026-07-26.md`).

SR-590 work item 2 reads like a parameter change ("stripline study points"). It is
not: there was no rig that could take a stripline point at all. This builds one.

**Status: built and VALIDATED against the engine.** The acceptance control
passes; a floor control and a microstrip/stripline contrast were run alongside
it. Numbers in the "Results" section below.

## What was microstrip-specific

Three things, all reused wholesale for everything else:

| where | microstrip | stripline |
|---|---|---|
| `ports.py` BC | `[PML_8, PML_8, MUR, MUR, PEC, MUR]` — ground *is* the z-min boundary, air above | `STRIPLINE_BC` = `[…, PEC, PEC]` — both planes are boundaries, no air |
| `run.py` substrate + z mesh | box `0→h`, air line at `h + max(10h, 2)` | box `0→b`, lines through both halves with one **on** the strip plane |
| port | `AddMSLPort`, box spans trace→ground | `AddStripLinePort`, box **flat** at `z_strip`, `height=b` |

The 4-excitation loop, S-matrix assembly, reciprocity/passivity checks and
`mixed_mode_transform` are geometry-agnostic and untouched.

Worth knowing: the ports **draw the metal** (`metal_prop.AddBox` inside the Port
constructor), near ports spanning x0→xc and far ports x1→xc. Neither rig draws a
trace or a ground plane itself — the emitted board's segments and pours feed
geometry *extraction*, not the CSX model.

## Kind is read from the stackup, never passed

A signal layer with copper above **and** below is stripline. `_stripline_gap`
then returns `(εr, b, z_strip)` where *b* is the sum of every dielectric between
the nearest plane each way.

This is deliberately not a caller flag, because of a trap sitting right next to
it: **`_dielectric_gap` returns the *thinnest* dielectric**, which on a
symmetric stripline board is `b/2`. Handing that to a model expecting the
plane-to-plane separation is a silent 2× error in `s/b` — the independent
variable of the entire calibration. Detection from geometry makes the mistake
unavailable rather than merely documented. `test_dielectric_gap_would_halve_b_the_trap_609_avoids`
pins it.

Downstream consequences, all handled: `run_calibration_point` selects
`coupled_stripline_coupling` (and reports `k_analytic_calibrated: None`, since no
stripline calibration exists), and the result's `analytic.zdiff_ohm` uses
`differential_z0_stripline`. Grading a stripline measurement against a
microstrip formula would be a category error that still produces a plausible
number.

## The acceptance control (why stripline gets a stronger one than microstrip)

Stripline is **homogeneous** — no partial air filling — so two things are true
exactly, not approximately:

1. **εeff = εr.** An identity, not a fitted formula. Microstrip has no such
   check; its εeff *is* a fit, so a wrong mesh can hide inside it. Newly
   extracted via `result["line"]`: re-running `CalcPort` without a 50 Ω
   reference gives the port's own `Z_ref` and `beta`, and `εeff = (β·c/ω)²` —
   the same extraction `simulate_microstrip` validates against.
2. **FEXT ≈ 0.** Far-end coupling comes from even/odd-mode velocity mismatch,
   which vanishes in a homogeneous medium. ⚠ Assert this on `fext_excess_db`,
   **not** on raw |S41| — see "FEXT: the raw peak was nearly a false pass"
   below, where the naive version passed by 0.02 dB and would have passed on a
   broken rig too.

Point 2 is also the deliverable for SR-590 work item 3: it turns "the single-k
form cannot carry FEXT" from an assertion into a demonstrated boundary.

## A third test tier

Between the pure-math tests and the ~30–90 s solver test there is now a
**setup-only** tier: `@requires_openems` without `@pytest.mark.openems`. It
builds the CSX, mesh and all four `StripLinePort`s and never calls `FDTD.Run`.

This exists because the two ways to get this port wrong are both invisible
without the bindings:

- `AddStripLinePort(port_nr, metal, start, stop, prop_dir, exc_dir, height, …)`
  puts `height` **after** the two direction strings, unlike anything else in the
  file. (Caught exactly this while writing it — the first draft passed `b`
  before `prop_dir`.)
- the constructor rejects a `start`/`stop` that differ in the height axis, which
  is precisely how an MSL port's box is shaped.

It also asserts a mesh line lands **on** the strip plane: the field is symmetric
about it, so a cell straddling `z_strip` smears the discontinuity the port
integrates across.

Verified passing against the real bindings (main venv, `nice -19`, no solve).

## Results

### The εeff identity holds to 0.02 %

| s/b | εeff (exact 4.4) | Z0 Ω | NEXT dB | passive |
|---|---|---|---|---|
| 0.25 | 4.400 | 41.4 | −20.32 | ✓ |
| 0.50 | 4.401 | 42.5 | −27.78 | ✓ |
| 1.00 | 4.401 | 42.6 | −41.01 | ✓ |
| 3.00 | 4.401 | 42.7 | −91.14 | ✓ |

εeff is flat at 4.400–4.401 against an exact 4.4 across every geometry. That is
the strongest single statement available about this rig: in a homogeneous medium
εeff *is* εr, an identity rather than a fit, so geometry, mesh and port all have
to be right for it to land.

### The floor control: it is coupling, not a cavity background

The parallel-plate risk was real enough to test. NEXT falls **−20.3 → −91.1 dB**
over the sweep — 70 dB of clean dynamic range. A cavity or numerical floor would
not move. The plane-pair mode is not contaminating these measurements.

(At s/b = 3 reciprocity degrades to 1.63 dB, above the 1 dB bar — expected at
−91 dB coupling, and the honest edge of the instrument. A real study should
treat `reciprocal_lt_1dB` as the usable-range gate.)

### FEXT: the raw peak was nearly a false pass

The first acceptance run reported NEXT 0.0408 and FEXT 0.0408. The assertion
`fext_peak < next_peak` passed — by 0.02 dB. Dumping the curves showed why, and
it matters:

| f GHz | microstrip S21−S41 | stripline S21−S41 |
|---|---|---|
| 0.10 | 0.002 | −0.002 |
| 2.74 | −5.03 | −0.007 |
| 5.38 | −9.65 | −0.003 |
| 10.00 | **−14.13** | **−0.025** |

At low frequency the pair is electrically short, so the coupled wave reaches
both ends of the victim at the same magnitude and |S41| = |S21| **by
construction — in both kinds**. The validated microstrip fixture reads 0.002 dB
there too. So comparing raw peaks is nearly degenerate and would pass on a
broken rig.

The physical forward term is the **excess above that baseline**, now computed as
`peaks["fext_excess_db"]`:

- **microstrip w=s=h=0.2: +14.14 dB**, rising monotonically with frequency —
  the even/odd velocity-mismatch signature;
- **stripline w=s=0.2, b=0.4: +0.086 dB**, flat over 0.1–10 GHz.

This is **SR-590 work item 3's deliverable**, and it is a *demonstrated* negative
result rather than an assertion: FEXT is identically zero in a homogeneous
medium and large in an inhomogeneous one, so a single-k form fitted to NEXT
cannot represent it. On the microstrip fixture FEXT *exceeds* the NEXT the model
does carry, by 14 dB at 10 GHz. The two solver tests now bracket the claim from
both sides.

Corollary for the microstrip THRU: S31 droops to −1.28 dB at 10 GHz on
microstrip and stays at 0.00 dB on stripline — consistent, the microstrip
through-line is losing that energy into the forward-coupled victim.

### Preliminary stripline coupling — NOT a calibration

Falling out of the floor control, measured NEXT vs the never-validated IPC
stripline terms (A=0.347, B=2.9):

| s/b | k_IPC | k_measured | ratio |
|---|---|---|---|
| 0.25 | 0.16806 | 0.09636 | 0.57 |
| 0.50 | 0.08140 | 0.04085 | 0.50 |
| 1.00 | 0.01909 | 0.00891 | 0.47 |
| 3.00 | 0.000058 | 0.000028 | 0.48 |

The IPC stripline form over-predicts measured near-end coupling by roughly **2×**,
consistently across 70 dB — the same *character* as the microstrip finding
(shipped terms 72 % pessimistic), which is reassuring for the method.

**This is explicitly not a calibration and nothing was changed on the strength
of it.** All four points share one width (w/b = 0.5), so they fail
`crosstalk_calibration_report`'s `width_span` check by construction — a
single-width study cannot see the width-blindness that is this form's known
residual. Treat it as the first evidence that a stripline study is worth
running, not as its result.

## Known risk, tested

Two PEC z faces make the model a **parallel-plate waveguide** supporting
plane-pair cavity modes, with PML only on x and MUR on y. Measured outcome: not
a problem at these geometries — passive at all four points, reciprocity 0.03 dB
except at the −91 dB extreme, and the 70 dB NEXT decay rules out a cavity
background. The acceptance test still asserts `validation.passive` first, since
the SR-477 arc measured small boards going non-passive by +35 dB with no other
symptom; a denser or larger stripline board could still hit it.

## Next

The rig is validated, so the remaining work is the study itself: a 2-D grid in
(s/b, w/b). The four points above are one width and cannot fit a width term.

`s/b` should top out around 1.5–2 rather than microstrip's 3: measured coupling
at s/b = 3 is −91 dB, where reciprocity has already degraded past the 1 dB bar.
That is the usable edge of the instrument, and it is now measured rather than
guessed.

One methodology note carried over from SR-590: `k_fdtd = max_f |S21|` reads NEXT
at whatever frequency happens to peak. On stripline that is harmless — |S21| is
flat to 0.1 dB across the band — but on microstrip the peak lands at the top of
the band in 6 of the 7 SR-91 points, which is worth settling before spending a
microstrip grid.
