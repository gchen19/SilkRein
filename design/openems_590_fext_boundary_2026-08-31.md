# SR-590 item 3 — FEXT cannot live in the single-k form, and the observable that measures it was reading noise

**2026-08-31.** Item 3 asked to "quantify or add the FEXT term", and said in
advance that a negative result — *the form cannot carry it, here is the
boundary* — was a perfectly good outcome, provided it cleared the same bar a
fitted term would: **established across ≥3 geometries, not one**.

It clears that bar. It also turned up a defect in the measuring instrument.

## 0. The data was already in the tree — this is the part that had not been done

`MODEL_CAVEATS` cited SR-609, which measured **one** microstrip fixture against
**one** stripline twin. But `design/data/openems_xtalk_width_2026-07-27.json`
(17 microstrip points, SR-590 item 4) and `openems_xtalk_stripline_2026-07-27.json`
(16 stripline points, item 2) *already carry* `peaks.fext_excess_db` on every
point. Nobody had read the FEXT column across them.

I re-ran a 10-point grid before noticing that, and it reproduced the recorded
values exactly — my s/h = 1.0 spread came out 5.10 dB against the recorded
5.10 dB; stripline +0.086/+0.090 against +0.086/+0.090. That run is kept as
`scratchpad/ab_590_fext_envelope.py` because an independent reproduction of a
33-point study is worth having, but it is a **control, not new data**, and the
conclusions below are drawn from the recorded grids.

## 1. The excess is not a function of s/h — so no single-k form can carry it

The shipped model is `k = A·e^(-B·s/h)`. Its **only** input is s/h. Group the
microstrip grid by s/h and the FEXT excess still spreads, monotonically in w/h:

| s/h | w/h = 0.5 | w/h = 1.0 | w/h = 2.0 | spread |
|---|---|---|---|---|
| 0.5 | +8.29 | +10.66 / +10.81 | +14.37 | **6.08 dB** |
| 1.0 | +11.97 | +14.21 | +17.07 | **5.10 dB** |
| 2.0 | +16.90 | +18.51 | +20.87 | **3.97 dB** |
| 3.0 | +19.57 | +20.84 | +22.85 | **3.28 dB** |

A function of s/h alone must return one number per row. The rows are 3.3–6.1 dB
wide. **This is a structural limit, not a precision one** — no choice of A and
B fixes it, which is exactly why item 3 should not be answered with a
coefficient.

Two points at s/h = 0.5 and w/h = 1.0 differ only in absolute scale (w0.2/h0.2
vs w0.4/h0.4) and read +10.66 and +10.81 dB — 0.15 dB apart. So the excess is a
well-defined function of the *ratios*; it is simply not a function of the one
ratio the form takes.

## 2. The mechanism, confirmed on 15 geometries rather than 1

Forward crosstalk comes from even/odd-mode velocity mismatch, which is
identically zero in a homogeneous medium. Every stripline point in the grid
reads **0.08–0.35 dB** — flat, across three w/b and four s/b. One geometry
could be a coincidence; fifteen is a control, and it is what licenses reading
the microstrip numbers as the velocity-mismatch term rather than as rig
artifacts.

## 3. What it means for the router — the term it does not model is the larger one

`build_project(crosstalk_rules=True)` sizes clearance from NEXT. Across the
seven microstrip geometries:

**FEXT ≥ NEXT at 7/7 points, by +10.7 to +19.9 dB** — and the margin *grows*
with separation (+10.7 dB at s/h = 0.5 → +19.9 dB at s/h = 3, reaching +23.9 dB
at s/h = 10). NEXT falls off fast with spacing; FEXT barely moves.

So the rule's only lever — widen the gap — walks the board *further* into the
regime where the unmodelled term dominates the modelled one. That is worth
stating plainly in the caveat an agent actually reads, and it now is.

## 4. ⚠ The instrument was returning a confident number from noise

The stripline grid's 16th point (`role: floor`, s/b = 6.0) records
**`fext_excess_db` = +23.119** — against 0.08–0.35 dB everywhere else on the
same rig, in a medium where the term is identically zero.

It is noise, and the proof is reproducibility:

| | recorded grid | re-run, same geometry |
|---|---|---|
| `fext_excess_db` | **+23.119 dB** | **+11.524 dB** |

An **11.6 dB swing** between two runs of identical input, where every
trustworthy quantity in this study reproduces to ≤0.01 dB (all seven microstrip
k values matched SR-91 to four decimals). Supporting evidence from the re-run:

* NEXT peaks at −102.9 dB — the stripline rig's floor is **−91 dB**, so the
  point sits four decades under it;
* across the band |S21| ranges −102.9 to **−139.3 dB**, and at the excess peak
  S21 = −124.8 dB, S41 = −113.3 dB — both deep in the mud;
* median sample-to-sample change is **3.5 dB** on the floor point against
  **0.015 dB** on a healthy one — a 233× raggedness ratio.

The cause is structural: the excess is a **difference of two small numbers**,
reduced by **`max`** — the worst possible reducer to point at noise, because it
seeks the single worst sample in the band. Below the floor it will always
return something large and positive.

⚠ **A hypothesis of mine did not survive**: I predicted the excess peak would
land at the weakest |S21| in the band. It does not (neither point). The
signature is the raggedness and the non-reproducibility, not the location.

### The test was already routing around it

`test_stripline_fext_is_zero_across_the_whole_grid` asserts the excess is
< 0.5 dB "across the whole grid" — while filtering `role in {anchor, holdout}`,
which drops exactly this point. The assertion was kept true by an exclusion
that no comment or code justified.

### The fix: refuse, do not flag

`next_fext_from_result` now returns `fext_excess_db = None` with
`fext_excess_floor_limited = True` and a reason when the NEXT peak is below the
rig floor. Flagging would repeat the mistake SR-590 already corrected once — the
envelope verdict that was "computed and then ignored" — so the number is
withheld rather than annotated. Raw NEXT/FEXT peaks still come back; it is the
*derived* quantity that is refused.

**The floor is per-rig, and that is load-bearing.** Microstrip floors at −49 dB
(a radiative box path under an open MUR boundary); stripline, enclosed by two
PEC planes, floors at **−91 dB** — a number that existed only in a prose note
and is now `MEASURED_NEXT_FLOOR_STRIPLINE_LIN`. One global floor would either
discard four decades of good stripline dynamic range or accept microstrip
noise; a test pins that a −60 dB reading is refused as microstrip and accepted
as stripline.

One trap found while wiring it: `next_peak_lin` is `round(..., 6)`, so anything
below about −120 dB rounds to exactly `0.0`. The floor comparison runs on the
unrounded magnitude — the first version of this gate divided by a rounded zero.

## What this does NOT do

No FEXT term is added, and none should be: §1 shows the form cannot hold one.
The router still sizes clearance from NEXT, and the default model is still
`ipc`. What changes is that the boundary is now measured across the full grids
instead of one fixture, it is stated in the caveat every crosstalk tool
attaches to its result, and the observable stops manufacturing numbers below
the floor.
