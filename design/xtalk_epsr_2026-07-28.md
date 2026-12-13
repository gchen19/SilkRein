# SR-590 — the εr arm, and SR-648 renormalisation

**Outcome: the 50 Ω measurement appeared to refute the prediction; renormalising to the line impedance (SR-648) largely restored it. No εr term enrolled.**

2026-07-28. 14 openEMS points (~7 min), plus 12 follow-up runs testing the
confound. Data: `design/data/openems_xtalk_epsr_2026-07-28.json`.
Reproduce: `kicad_mcp/scripts/xtalk_epsr_study.py`.

Every coupling point ever measured in this repo — SR-91, the SR-590 width grid, the
SR-590 stripline grid — was FR4 at εr = 4.4, and neither shipped form carries an
εr term. This tests the assumption.

## The prediction, stated before the data

Recorded in the study script's docstring before it ran:

* **Stripline: k exactly independent of εr.** In a homogeneous medium both even-
  and odd-mode impedances scale as 1/√εr, so `C0 = (Ze−Zo)/(Ze+Zo)` cancels εr
  identically. The omission would not be an approximation — it would be correct.
  *(Holds over εr 3–10 once the ports are matched — see SR-648 below.)*
* **Microstrip: k depends on εr.** Fields split between air and substrate;
  raising εr shifts that balance.

This is the same homogeneous-vs-quasi-TEM reasoning that correctly predicted B
being width-independent for stripline and width-dependent for microstrip.

## The 50 Ω measurement appears to refute it

13 of 14 points trusted (microstrip εr = 6.0 discarded: reciprocity 4.47 dB
against the 1 dB bar). Every stripline point self-validated — εeff came back at
2.2003 / 3.0000 / 4.4006 / 5.9993 / 10.0006 against the εr it was built with.

| kind | k ∝ | spread, εr 2.2 → 10 | second geometry |
|---|---|---|---|
| microstrip (s/h = 1) | εr^−0.245 | 1.45× | 1.39× (s/h = 2) |
| stripline (s/b = 0.5) | εr^−0.298 | **1.58×** | 1.59× (s/b = 1) |

Stripline's k is *not* independent of εr as measured, and the effect is if
anything slightly **larger** than microstrip's. Both kinds reproduce across two
geometries, so it is not a one-geometry fluke. ⚠ This reading does not survive
SR-648 below — it is recorded because the confound, not the number, is the lesson.

## …but the measurement cannot attribute it

`k_fdtd = max_f |S21|` is referenced to **50 Ω ports**, and the theory that makes
that peak equal `C0` assumes *matched* terminations. For fixed geometry
`Z0 ∝ 1/√εr`, so **an εr sweep is unavoidably a Z0 sweep** — the stripline arm
ran Z0 from 60.0 to 28.5 Ω. Intrinsic coupling and port mismatch are structurally
inseparable in this experiment.

What *can* be said, from the trustworthy 50 Ω data alone:

| arm | Z0 span | k response |
|---|---|---|
| stripline width (εr = 4.4) | 57.8 → 28.4 Ω (2.03×) | **2.56×** |
| stripline εr (geometry fixed) | 60.0 → 28.5 Ω (2.11×) | **1.58×** |

Near-identical Z0 spans, very different k responses. So **k is not a function of
Z0 alone**, and the 50 Ω convention cannot explain either effect away entirely.
That bounds the problem without solving it: the εr numbers above are consistent
both with a real εr dependence *and* with stripline's C0 being εr-independent
while the measurement carries a Z0-dependent mismatch term.

## The obvious fix does not work

Normalising each port to its own line impedance (`CalcPort(ref_impedance=None)`)
was tried. It **fails the rig's own reciprocity gate** — 5.8 to 22.9 dB against
a 1 dB bar — and one geometry returned 0.0829 / 0.0692 / 0.0502 across three
runs. `Z_ref` is a frequency-dependent complex array; handing it to CalcPort as
a reference impedance is not a valid renormalisation.

The knob was removed and the finding left as a comment at the call site so it
does not get re-added. Worth noting the reciprocity check earned its keep here:
the bad numbers looked entirely plausible in isolation.

Proper renormalisation needs the **complex** S-matrix (the rig returns only
down-sampled dB magnitudes), a scalar real reference per port, and a
no-op validation at 50 Ω → 50 Ω. Filed as **SR-648**.

## RESOLVED by SR-648 — the prediction was largely right after all

The renormalisation was built (`openems.run.renormalize_sparams`, via the
impedance matrix) and the εr arm re-run through it. It validates: exact against
the one-port closed form `S11 = (ZL−Z0)/(ZL+Z0)` for real *and* reactive loads,
a no-op at 50→50, round-trips, preserves reciprocity and passivity — and on real
solver data reciprocity stays **0.06–0.86 dB**, against 5.8–22.9 dB for the
naive route.

The picture inverts:

| | 50 Ω referenced | line referenced |
|---|---|---|
| **stripline** (theory: exactly flat) | 1.577× | 1.413× overall — but **1.068× over εr 3.0–10.0** |
| **microstrip** (theory: should vary) | 1.455× (εr^−0.246) | **2.304× (εr^−0.533)** |

So over εr 3.0–10.0 the stripline coupling is **flat to 6.8 %** once the ports
are matched, against 41 % in the 50 Ω data — most of the apparent dependence was
the measurement convention, exactly as the homogeneous-medium argument said. And
microstrip's dependence does not wash out; it roughly **doubles**, which is the
other half of the same prediction.

Read plainly: the original prediction was right in substance, and the
"refutation" was an artifact of a 50 Ω convention that a fixed-geometry εr sweep
necessarily confounds.

### The εr = 2.2 corner is not settled

That one stripline point stays high — 0.0618 line-referenced against ~0.046 for
the rest. It is partly mesh: at λ/40 it reads 0.0618, at λ/70 0.0589. But at
λ/70, with the εeff control passing (2.1998 vs 2.2), it is still **29 % above**
the εr = 4.4 point measured at the same λ/70. So it is not purely
under-resolution, and εr ≲ 3 stays an open corner rather than a clean law.

⚠ λ/100 was also tried and **fails the εeff control** (2.568 against 2.2, a 17 %
miss) while reciprocity reads a perfectly healthy 0.007 dB. A reminder that
reciprocity alone is not sufficient — the per-point known-answer control caught a
run that the other gate called clean.

### Both conventions are legitimate; they answer different questions

The 50 Ω-referenced k is what a 50 Ω-controlled-impedance system actually sees,
which is the operationally relevant number for a router clearance rule. The
line-referenced k is the intrinsic coupler property. **The existing width and
stripline calibrations are not invalidated** — they are consistently 50 Ω
referenced, which suits their use. The convention does inject variance wherever
Z0 strays from 50 Ω, which the grids do (28–58 Ω), and that is now quantified
rather than assumed away.

## Decision: measured, published, NOT enrolled

Still no εr term, but for a sharper reason than before. Post-SR-648 the microstrip
dependence is real, cleaner and larger (εr^−0.533, two geometries agreeing at
2.30× and 2.13×) — and stripline's has largely evaporated, so a *shared* εr term
would be wrong for one of the two kinds.

What blocks enrolling the microstrip one is this project's own bar: ≥3 geometries
with held-out points that the fit was not anchored on. The εr arm has **two**
geometries per kind and no held-out set. Adding it would be a coefficient fitted
to less evidence than the width term it sits beside. The measurement is banked;
the fit waits for a proper grid.

What *is* shipped: the data, the script, and a `MODEL_CAVEATS` entry stating the
measured magnitude and the unresolved attribution, so nobody re-derives this
from scratch or assumes εr-independence was ever verified.

## Method note

Two predictions were made from the same physical reasoning during this arc: B
being width-independent for stripline, and k being εr-independent for stripline.
The first was confirmed immediately. The second read as refuted for a full
measurement cycle before renormalisation restored it.

Stating the prediction before the data is what made that recoverable. "k varies
with εr, 1.58×" is a perfectly clean-looking result; nothing in the numbers or
the health gates flags it. Only the conflict with a prediction made in advance
marked it as a puzzle worth spending another arc on — and the puzzle turned out
to be a measurement convention sitting under every calibration in this arc.

The corollary is uncomfortable and worth keeping: a result that *agrees* with
expectation gets no such scrutiny. The 50 Ω convention was equally present in
the width and stripline grids, where it produced no contradiction and so went
unexamined.
