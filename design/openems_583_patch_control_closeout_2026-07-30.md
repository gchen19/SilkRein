# SR-583 slice A — the patch control passes

**Status: CLOSED.** `test_patch_control_reproduces_a_textbook_patch` is no
longer `xfail`. The far-field oracle is now validated on a bare radiator in
vacuum **and** on a grounded, substrate-loaded one. Slice B (the IFA generator)
has its foundation.

Closes out `design/openems_583_patch_control_kickoff_2026-07-30.md`. **That
doc's leading hypothesis was wrong** — see §2. Read this one instead.

---

## 1. Result

`simulate_patch_farfield()` at its defaults — 2.45 GHz, Rogers 5880 (εr 2.2,
h 1.575 mm), 378 k cells, ~25 s, engine `decayed`:

| check | measured | bar |
|---|---|---|
| `no_dropped_primitives` | none | none |
| `directivity_in_patch_band` | **7.96 dBi** | 6.0–8.5 |
| `broadside_is_the_peak` | θ = 2°, 0.00 dB down | ≥ −1.0 dB |
| `radiates_forward_not_backward` | **17.9 dB** F/B | ≥ 5 |
| `radiation_efficiency_high_on_lossless_substrate` | **η_rad 0.955** | ≥ 0.70 |

Resonance 2.352 GHz — the cavity-model synthesis lands **4 % low** once
discretised. Slice B must iterate arm length on the *measured* resonance, not
the closed form. `|S11|` at f0 is only −2.1 dB (the cavity-model inset is a
starting point, not a match), which costs realized gain (3.62 dBi) but not
directivity or η_rad.

**Converged, not tuned.** The knobs that would expose a fitted answer move it by
thousandths of a dB:

| arm | cells | directivity |
|---|---|---|
| default (λ/30, margin 0.25 λ) | 378 k | 7.96 dBi |
| air margin 0.6 λ | 741 k | 7.963 dBi |
| λ/40 | 597 k | 7.959 dBi |
| εr 4.4, h 1.6 mm (lossless) | 340 k | 6.90 dBi (passes) |

⚠ That last arm is a **lossless** εr 4.4 substrate, not FR4. The rig sets
`epsilon` only and never a loss tangent — which is precisely why η_rad has a
known answer. Real laminate loss is SR-593; no efficiency number from this
function includes it.

---

## 2. What the kickoff doc got wrong

Its §4 named the **2-D metal thirds rule** as the leading hypothesis: that
`_mesh_patch` used raw `AddLine` on the patch edges where upstream's
`Simple_Patch_Antenna.m` uses `DetectEdges`' `2D_Metal_Edge_Res`, and that the
repo already shipped the right helper (`mesh.add_edge`) unused.

**Tested and refuted.** Rewriting `_mesh_patch` to straddle every patch edge by
the thirds rule left the warning exactly where it was:

```
A_baseline  cells=448,437  unused: ['... property: patch!']
B_thirds    cells=425,040  unused: ['... property: patch!']    <- no change
C_thick     cells=570,738  unused: NONE                        <- 35 um patch
D_upstream  cells=141,075  unused: NONE                        <- tutorial, 2-D
```

The reasoning was sound and the asymmetry it explained was real; it just was
not the cause. Two things made this cheap to settle, and both are worth reusing:

* **`fdtd.Run(path, setup_only=True)`** builds the operator, prints the warning
  and exits — **seconds, not minutes**. Any "does the engine accept my
  geometry" question should be asked this way, never by running a solve.
* **Arm D**: translating the upstream MATLAB tutorial to Python directly. It
  has a zero-thickness patch too, and it worked — which killed "openEMS cannot
  do 2-D metal" outright and pointed the search back at our own construction.

---

## 3. Root cause 1 — a femtometre of mesh drift

`SmoothMeshLines` returns a line it was given at `z = 1.575` as
`1.5750000000000028`. CSXCAD's `CSPrimBox::IsInside` is an **exact** comparison,
so a zero-thickness sheet at `z = h` is "inside" only for coordinates that *are*
`h`. Drifted line ⇒ the sheet catches no E-field edge ⇒ openEMS discards it.

Verified by changing that one number and nothing else:

```
drift +2.887e-15 mm : unused: ['... patch!']   PEC edges 17,694
snapped to exact h  : unused: NONE             PEC edges 18,796   (+1,102 = the patch)
```

The kickoff doc recorded the z edge as "delta 0.0 … verified after all
smoothing". It was 2.9e-15, and printing it with `%g` rather than `repr` is
enough to hide that.

**Fix:** `mesh.snap_lines_to(mesh, axis, values)` — snap lines back onto exact
geometry coordinates after smoothing, with a 1 pm tolerance that is ~10⁶× the
real drift and ~10⁶× below any board feature, so it can never move real
geometry. Raises `UnmeshedCoordinateError` if a coordinate has no line at all
(a different failure, equally fatal for a 2-D sheet).

**Scope, honestly: this is not a repo-wide bug.** The board exporter extrudes
copper over `layer.thickness_mm`, and a 3-D box owns interior coordinates, so a
femtometre on a boundary changes nothing. `build_general_mesh` does not call the
new helper. It is for hand-built rigs with 2-D sheets.

---

## 4. Root cause 2 — a phase centre in mm passed to a metres parameter

With the patch back, `|S11|` grew a real resonance and the pattern became a
textbook broadside patch with 26 dB front-to-back — and `Prad` was still
**negative**, directivity still `-inf`.

Integrating the returned pattern by hand settled it: the correct answer was
sitting in the data the whole time.

| run | `Prad` reported | ∫ pattern dΩ |
|---|---|---|
| default | −3.4454e-25 | **+3.4465e-25** |
| margin 0.6 λ | −3.0471e-25 | +3.5621e-25 |
| margin 0.9 λ | −2.6830e-25 | +3.4716e-25 |

Same magnitude, opposite sign. Not physics — a normal direction.
`nf2ff_calc.cpp:369`:

```cpp
if (lines[ny][0] >= m_centerCoord[ny])  normDir[ny] =  1;
else                                    normDir[ny] = -1;
```

Each recording face's **outward normal** is chosen by comparing it to the phase
centre. The mesh lines are in **metres**; `simulate_patch_farfield` passed
`center=[0, 0, h_mm/2]` = `[0, 0, 0.7875]`, i.e. 787.5 mm — outside the domain
entirely. Every face therefore compared "below centre", all six normals
inverted, the equivalent currents were built inward, and the surface integral
came back negated.

Confirmed by re-running `CalcNF2FF` on the **identical recorded fields**,
varying only `center`:

| center | Prad | Dmax |
|---|---|---|
| `[0, 0, 0.7875]` (shipped, mm) | −3.4454e-25 | −8.40 → −inf dBi |
| `[0, 0, 0]` | +3.6013e-25 | +6.25 → **+7.96 dBi** |
| `[0, 0, 0.7875e-3]` (metres) | +3.6013e-25 | **+7.96 dBi** |

**This is why the dipole control never caught it.** The dipole is centred on the
origin and passes `center=[0, 0, 0]` — zero is zero in any unit. A control that
happens to sit at the origin cannot detect a unit error in a coordinate.

**Fix:** `farfield.MM_TO_M`, applied at the one call site, with the mechanism
recorded on the constant.

---

## 5. What to take away

* **Both bugs left a plausible pattern.** Bug 1: a smooth pattern with 15–17 dB
  F/B while radiating nothing. Bug 2: a *correct* pattern shape — broadside
  peak, 26 dB F/B, sensible cuts — attached to a negative radiated power. The
  SR-91 lesson holds with force: **a far-field pattern always looks like
  something**, and neither of these is catchable by eye.
* **Negative `Prad` means inverted normals, not weak radiation.** Check the
  phase-centre units first. It is now asserted directly in the test rather than
  through the scalars it corrupts.
* **Integrate the pattern when a scalar looks wrong.** `Dmax`/`Prad` come from
  the near-field surface integral; the per-angle `P_rad` is independent. When
  they disagree, the disagreement itself is the diagnosis.
* **`setup_only=True` is the right tool for geometry questions.** Four
  hypotheses were excluded in about a minute of compute.
* **`engine_health.dropped_primitives`** now surfaces "openEMS discarded your
  geometry" from the log. Reported, not gated — an exported board can drop a
  primitive benignly — but the antenna controls gate on it, because there it
  means the radiator is gone.

## 6. Not done here

* `min_air_margin_mm` is unchanged. The kickoff doc's §6 finding (λ/4 is
  necessary but not sufficient against an 8-cell PML) stands and is still the
  reason it takes `resolution_mm` — but the margin was **not** implicated in
  either bug, and directivity is flat to 0.003 dB from 0.25 λ to 0.6 λ. Whether
  the two terms should be additive rather than `max()` is a real open question
  and deliberately left alone rather than churned on no evidence.
* The −2.1 dB match at f0. Directivity and η_rad do not depend on it, and the
  control asserts those. Fixing it means tuning the inset, which is slice B's
  job on a real radiator.
* Slice B (IFA generator) and slice C (antenna keepout rules) — both still open
  under SR-583.
