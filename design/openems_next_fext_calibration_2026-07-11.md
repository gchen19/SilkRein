# NEXT/FEXT calibration of the IPC-2141A coupling model against openEMS FDTD — 2026-07-11

**Issue:** SR-91 (the "one bounded slice" from the 2026-07-04 progress catalog).
**Question:** do the shipped IPC-2141A edge-coupled microstrip coupling terms
`k = A·e^(−B·s/h)` with **A=0.48, B=0.96**
(`kicad_mcp/analysis/impedance.py::coupled_microstrip_coupling`, feeding
`crosstalk_min_spacing` / `crosstalk_spacing_for_layer` / `differential_z0_microstrip`)
track full-wave NEXT — and can A,B be calibrated from the field solution?

## Setup

- **Solver:** openEMS v0.0.36-206 via `kicad_mcp.openems.run.simulate_coupled_lines`
  (the D4 4-port coupled-line path merged in PR SR-147): 4 FDTD excitations per
  point, MSL ports, 50 Ω reference, Gaussian excite to 10 GHz, λ/40 mesh,
  40 000 timesteps, end criteria 1e-4, n_freq=401 — the exact knobs of the
  long-passing `test_coupled_lines_fdtd_invariants`.
- **Fixture family:** `kicad_mcp.openems.xtalk.emit_coupled_pair_pcb` — two
  40 mm x-propagating F.Cu traces (nets DP/DN) over a solid B.Cu ground pour,
  FR4 εr=4.4, parametric (w, s, h). The shipped
  `examples/phase_7c_openems/coupled_lines_diff.kicad_pcb` is the
  w=s=h=0.2 mm member of this family.
- **Measurement mapping (theory):** for a matched symmetric coupled pair the
  near-end response is `S21(f) = j·C0·sinθ / (√(1−C0²)·cosθ + j·sinθ)`,
  `θ = βl`, whose maximum over frequency is exactly
  `C0 = (Ze−Zo)/(Ze+Zo)`; for weak coupling the IPC term
  `k = (Z0−Zodd)/Z0 ≈ C0`. So **k_fdtd := max_f |S21|** (search band
  0.2–10 GHz; first lobe of a 40 mm line ≈ 1 GHz). Microstrip is quasi-TEM and
  the ports are 50 Ω rather than √(Ze·Zo), so the identity is approximate —
  that approximation is part of what the study measures.
  **FEXT (`max_f |S41|`) has no counterpart in the single-k IPC form** (TEM
  FEXT is identically zero; microstrip FEXT is the even/odd velocity-mismatch
  term, growing with length × frequency) — reported as data, not fitted.
- **Grid (7 points):** s/h ∈ {0.5, 1, 2, 3} at w=h=0.2 mm, plus three
  model-form probes at constant s/h: 2× width (w 0.2→0.4 at s/h=1), 2× height
  (h 0.2→0.4 at s/h=1), and joint w+h scaling (s/h=0.5).
- **Reproduce:** `nice -n 10 .venv/bin/python scripts/xtalk_calibration_study.py
  --out design/data/openems_xtalk_calibration_2026-07-11.json` (resumable,
  waits for the box to be quiet before each solver launch). Raw per-point JSON
  is committed at that path.

## Results

Ran 2026-07-12 (box quiet-gated to load1 < 8, `nice -n 10`); raw data:
`design/data/openems_xtalk_calibration_2026-07-11.json`.

| point          |  s/h | k_fdtd | k_ipc (0.48/0.96) | rel err | k_fit (0.2129/0.7237) | rel err | FEXT peak | wall |
|----------------|-----:|-------:|------------------:|--------:|----------------------:|--------:|----------:|-----:|
| w0.2_s0.1_h0.2 | 0.50 | 0.1672 | 0.2970 |  +78% | 0.1483 | −11% |  −4.9 dB | 33 s |
| w0.2_s0.2_h0.2 | 1.00 | 0.0984 | 0.1838 |  +87% | 0.1032 |  +5% |  −6.0 dB | 17 s |
| w0.2_s0.4_h0.2 | 2.00 | 0.0467 | 0.0704 |  +51% | 0.0501 |  +7% |  −8.6 dB | 22 s |
| w0.2_s0.6_h0.2 | 3.00 | 0.0266 | 0.0269 |   +1% | 0.0243 |  −9% | −11.6 dB | 17 s |
| w0.4_s0.2_h0.2 | 1.00 | 0.0728 | 0.1838 | +153% | 0.1032 | +42% |  −5.8 dB | 17 s |
| w0.2_s0.4_h0.4 | 1.00 | 0.1195 | 0.1838 |  +54% | 0.1032 | −14% |  −6.5 dB | 17 s |
| w0.4_s0.2_h0.4 | 0.50 | 0.1653 | 0.2970 |  +80% | 0.1483 | −10% |  −4.8 dB | 17 s |

Reciprocity check (S21 vs S12-equivalent excitation) held to ≤0.08 dB on the
spot-checked point — the 4-port extraction is self-consistent.

## Fit

Log-domain least squares of `ln k = ln A − B·(s/h)` over all 7 points:

- **A = 0.2129, B = 0.7237** (rms log-residual 0.163).
- Shipped terms: mean |rel err| **71.8%**, max **152.6%** — systematically
  **pessimistic** (over-predicts coupling) everywhere except the s/h=3 tail,
  which it nails by coincidence of the crossing point.
- Fitted terms: mean |rel err| **14.0%**, max **41.9%**.

The max residual is structural, not noise: the three s/h=1 points measured
k = 0.0728 / 0.0984 / 0.1195 (2× width, baseline, 2× height+spacing) — same
s/h, ~1.6× spread in measured coupling. **The width-blind `A·e^(−B·s/h)` form
cannot represent this**; wider traces (lower Z0, more self-capacitance) couple
relatively less. Any single-(A,B) fit carries ~±25–40% at w/h extremes.

## Verdict

1. **The shipped 0.48/0.96 pair is a Zdiff term, and as a crosstalk proxy it
   is ~72% pessimistic on average.** It stays authoritative in
   `differential_z0_microstrip` (that's what IPC-2141A published it for; this
   study did not measure Zdiff).
2. **Calibrated crosstalk terms A=0.2129, B=0.7237 landed** as
   `_MS_XTALK_A/_MS_XTALK_B` behind an explicit `calibrated=True` opt-in on
   `coupled_microstrip_coupling` / `crosstalk_min_spacing` /
   `crosstalk_spacing_for_layer` (default OFF → byte-identical consumers:
   `layout_rules.py`, crosstalk `.kicad_dru` emission). Default-ON is a
   separate enrollment decision: the uncalibrated terms are *conservative*
   for spacing rules, so flipping the default trades margin for board area
   and should be a deliberate change with its own regression pass.
3. **Stripline (0.347/2.9) is uncalibrated** — no study points; requesting
   `calibrated=True` for stripline raises (min-spacing) or falls back by
   layer kind (stackup path), documented in the docstrings.
4. **FEXT is reported, not fitted** — the single-k IPC form has no FEXT
   counterpart (TEM FEXT ≡ 0; microstrip FEXT is the velocity-mismatch term,
   length×frequency dependent). Peaks measured −4.8…−11.6 dB at the band
   edge; a usable FEXT model needs the even/odd-mode delay split — research,
   stays on SR-91.

## Runtime notes

17–33 s per point (94 770 cells, 40 000 timesteps, energy-decay early-out at
−54 dB typical) — dramatically cheaper than feared; the grid could be extended
10× if a width-aware model form is ever attempted. The quiet-gate mattered:
the same runs stalled indefinitely while two gate trains held load1 at
50–120. One process-management lesson: the first study launch was parented to
a subagent's shell and died silently with it — long solver runs must be
launched from a session-owned background task.
