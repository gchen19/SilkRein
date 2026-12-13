# SR-590 work item 4 — the width grid

2026-07-27. 17 openEMS points, ~6 min of solve.
Data: `design/data/openems_xtalk_width_2026-07-27.json`.
Reproduce: `kicad_mcp/scripts/xtalk_width_study.py`.

The SR-91 study is a **cross, not a grid** — four s/h points at w/h = 1.0 plus two
lone off-width points, both at s/h = 1.0. A width term cannot be fit from that
shape, and SR-590's leave-one-out analysis put the worst residual squarely on the
w/h = 2.0 point. This completes it to 3 w/h × 4 s/h, adds three **held-out**
geometries at ratios absent from the anchor set, and a far-separation **floor
control**.

## 1. The rig reproduces — with a repeatability floor of ~2 %

Six of the seven SR-91 points come back **bit-identical to six decimal places**.
One (w=s=h=0.2) differs by +1.71 % at the *same* peak frequency, so it is not an
argmax jump between lobes — the FDTD run itself landed slightly differently.

Treat ~2 % as the instrument's repeatability. It is small against the model
errors below, but it is not zero, and a future study should not read more than
two significant figures off a single point.

## 2. The instrument has a floor at −49 dB, and nobody had measured it

The control at s/h = 10, where the model predicts k = 3.0e−5:

| | value |
|---|---|
| model prediction | 0.000030 |
| **measured** | **0.003549 (−49 dB)** |
| ratio | **118×** |

That is not coupling. It is the rig's own floor — presumably the radiative/box
path that an open MUR boundary above the trace allows. The stripline rig from
SR-609, fully enclosed by two PEC planes, has no such path and resolved cleanly to
−91 dB.

**This changes how the wide end of the SR-91 sweep should be read.** Its s/h = 3
points sit only **6.5–7.8× above the floor**, so their k is inflated by
somewhere between ~1 % (floor adding in power) and ~15 % (coherently). s/h ≤ 2 is
≥10× clear. The SR-91 grid carried no floor control, so this was invisible.

Now operationalised: `run_calibration_point` returns a `floor` block with the
ratio and an `above_floor` verdict, and `MEASURED_NEXT_FLOOR_LIN` /
`NEXT_FLOOR_MIN_RATIO` are module constants pinned by test. A weakly-coupled
microstrip point can otherwise look like a measurement while being ~100× the
truth.

## 3. Width matters, and the effect fades with separation

| s/h | w/h=0.5 | w/h=1.0 | w/h=2.0 | ratio 0.5/2.0 |
|---|---|---|---|---|
| 0.5 | 0.205779 | 0.165291 | 0.112980 | **1.82** |
| 1.0 | 0.119454 | 0.100081 | 0.072770 | **1.64** |
| 2.0 | 0.051773 | 0.046693 | 0.037558 | **1.38** |
| 3.0 | 0.027714 | 0.026620 | 0.022959 | **1.21** |

Monotone in width at every separation — a narrow trace couples more — and the
spread *shrinks* as the traces move apart. The 1.6× figure quoted in
`LIMITATIONS.md` is the s/h = 1 row; it is 1.8× at tight spacing.

Fitting each width row separately shows **both** coefficients move:

| w/h | A | B |
|---|---|---|
| 0.5 | 0.2808 | 0.7957 |
| 1.0 | 0.2185 | 0.7244 |
| 2.0 | 0.1440 | 0.6316 |

Both are clean power laws in w/h:

```
A(w/h) = 0.2067 · (w/h)^−0.4817
B(w/h) = 0.7141 · (w/h)^−0.1666
```

That A *and* B both vary is why a single multiplicative width correction would
not have worked. (A center-to-center normalisation — swapping s/h for (s+w)/h —
was tried first and collapses the data *worse* than s/h alone: at (s+w)/h = 2.5
it puts 0.1130 and 0.0518 on the same abscissa.)

## 4. The width-aware form validates out of sample

`impedance.coupled_microstrip_coupling_width_aware(h, s, w)`, fitted on the 13
anchors only:

| set | width-aware | shipped calibrated | shipped IPC |
|---|---|---|---|
| anchors (n=13) | **7.8 % / 13.5 %** | 16.2 % / 41.9 % | 65.4 % / 162.9 % |
| **held out (n=3)** | **4.6 % / 9.9 %** | 16.0 % / 26.4 % | 81.8 % / 124.1 % |

(mean / max absolute relative error)

Out-of-sample error **lower than in-sample** — the form is not overfitted — and
~3.5× better than the width-blind terms it could replace. The held-out points
sit at w/h = 1.5 and 0.7, s/h = 0.75/1.5/2.5, none of which appear in the anchor
set. This is the SR-590 success bar met: ≥3 geometries, reproduces points it was
not anchored on.

**Shipped opt-in, wired nowhere.** `crosstalk_min_spacing` and
`build_project(crosstalk_rules=True)` still run the width-blind terms. Flipping
that gates on the full floor set (`validate_levers_over_full_floor_set`), which
is a separate decision.

## 5. The s/h-only refit independently confirms SR-91

Refitting the width-blind form on all 16 non-floor points gives **A = 0.2042,
B = 0.7162** against the shipped 0.2129 / 0.7237 — within 4 % and 1 %. A grid
more than twice the size, spanning five widths, lands on the same coefficients.
The shipped calibration is sound *as an s/h-only model*; its residual is
precisely the width blindness.

That refit now passes the enrollment gate (`ready=True`: 7 distinct s/h, 5
distinct w/h, leave-one-out 17.7 % ≤ the incumbent's 20.3 %) — but it is not
worth shipping, because it moves the coefficients by less than the noise while
the width-aware form removes 3.5× more error.

## 6. FEXT dominance grows with separation

`fext_excess_db` at w/h = 1.0:

| s/h | 0.5 | 1.0 | 2.0 | 3.0 | 10 |
|---|---|---|---|---|---|
| excess | +10.7 | +14.2 | +18.5 | +20.8 | +23.9 |

NEXT falls off with separation far faster than FEXT does, so **the further apart
the traces, the more the forward term dominates the near-end term the model
carries.** A clearance rule that widens spacing to hit a NEXT target is walking
into the regime where the effect it cannot see is 20 dB above the one it can.

That is the sharpest form of SR-590's `priority:high` argument, and it is now
measured rather than argued.

## What is left

- **Work item 2 (stripline grid).** Rig validated in SR-609; the four points taken
  there share one width and fail `width_span` by construction. The same 3×4
  shape is needed, capped near s/b = 2 (measured usable range).
- **Enrolling the width term.** Needs the floor-set gate, not more physics.
- **εr.** Every point here is FR4 εr = 4.4; the form omits εr entirely, and that
  is now the only untested blind spot of the four.
