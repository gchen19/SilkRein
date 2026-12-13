# SR-590 step 1 — the crosstalk calibration oracle, wired

2026-07-26. First slice of issue SR-590, taken per
`design/research_grade_next_kickoff_2026-07-26.md`. Scope: **make the oracle
reachable and publish what it knows.** No new solver points were taken, and no
shipped coefficient was changed.

## Why this was the first move

`build_project(crosstalk_rules=True)` turns the coupling model
`k = A·e^(−B·s/h)` into `.kicad_dru` clearance rules that both `kicad-cli pcb
drc` and Freerouting obey. So the model steers real routing. Meanwhile the
harness built to grade it — `kicad_mcp/openems/xtalk.py`, from the SR-91 field
validation — was registered in **no** MCP server: `openems/server.py` exposed
nine tools and crosstalk was not among them. A model with unquantified error
writing constraints, and its measuring instrument unreachable, is the wrong way
round.

## What shipped

Three tools on the openEMS surface, one loop (emit → measure → fit):

| tool | solver? | what it does |
|---|---|---|
| `openems_emit_coupled_pair` | no | writes the deterministic parametric coupled-microstrip fixture (DP/DN over a B.Cu pour), reports both shipped models' k and an envelope verdict |
| `openems_measure_crosstalk` | yes (4 runs, ~30–90 s) | 4-port FDTD → NEXT/FEXT peaks, `k_fdtd = max_f|S21|`, signed error vs both shipped term pairs |
| `openems_fit_crosstalk_model` | no | re-fits A,B; scores fitted / IPC / calibrated on the same points; leave-one-out cross-validation; enrollment gate |

Supporting pure-math additions in `xtalk.py`: `envelope_check`,
`crosstalk_calibration_report`, `MODEL_CAVEATS`, `CALIBRATED_ENVELOPE`.

### The envelope is now published, not implied

`CALIBRATED_ENVELOPE` is the **extremes of the points the SR-91 study actually
solved** — microstrip only, s/h ∈ [0.5, 3.0], w/h ∈ [0.5, 2.0] — not a
theoretical validity claim. Every crosstalk tool result carries an `envelope`
block saying whether the geometry in hand is inside it, plus `caveats`. This is
deliberate: for a model that writes router constraints, an *unqualified* k is
the dangerous output, not a missing one.

Work item 4 asked to "add width dependence **or** publish the validity envelope
and refuse outside it". This is the publish half. Refusal is not wired into
`crosstalk_spacing_for_layer` yet — that would change router behaviour and is a
separate, gated decision.

## The finding: the shipped fit's advertised accuracy is in-sample

Feeding the checked-in study measurements
(`design/data/openems_xtalk_calibration_2026-07-11.json`) back through the new
report reproduces the published calibration **exactly** — A=0.2129, B=0.7237,
the residual vector, and both before/after error figures. That is the
known-answer control (locked in as `test_report_reproduces_the_iss91_study`), and
it is what makes the report trustworthy on new data.

Scoring the same fit **out-of-sample** does not agree with its headline:

| metric | value |
|---|---|
| in-sample mean \|rel err\| (the 14 % quoted in `LIMITATIONS.md` / `impedance.py`) | **0.1400** |
| leave-one-out mean \|rel err\| | **0.2026** |
| leave-one-out max \|rel err\| | **0.5159** |
| shipped IPC terms, in-sample (for scale) | 0.7178 mean / 1.5256 max |

The 6-point gap is the width-blindness residual made visible: drop one geometry
from seven and the refit moves enough to mispredict the dropped point by 20 % on
average. The calibrated terms are still a large improvement on the IPC ones
(0.20 vs 0.72) — nothing here argues for reverting them. What it corrects is the
*claim*: 14 % is how well the fit describes the points it was built from, not
how well it predicts a geometry nobody measured.

Consequence for the gate: `crosstalk_calibration_report(loo_mean_max=...)`
defaults to **0.2026**, the incumbent's own out-of-sample score, not 0.14.
Comparing a candidate's held-out error against the incumbent's in-sample error
would be the wrong comparison, and would set a bar the incumbent itself fails.
`SHIPPED_FIT_LOO_MEAN_ABS_REL_ERR` is pinned by a test that recomputes it from
the study JSON, so the bar cannot drift off the data.

## The enrollment gate

`enrollment.ready` requires all three:

1. **≥ 3 distinct s/h** — the SR-375 failure mode was a term fit to one geometry,
   shipped, then proven an artifact (SR-477, reverted in SR-479).
2. **leave-one-out mean ≤ `loo_mean_max`** — must generalize at least as well as
   the model it replaces, measured the same way.
3. **≥ 2 distinct w/h** — a single-width study structurally cannot see the
   width-blindness that is this form's known residual. Omitting `w_over_h`
   reports this check as **not passing**: unknown coverage is not coverage.

`ready=True` is necessary, never sufficient — a default-ON flip still gates on
the full floor set (`validate_levers_over_full_floor_set`).

Note check 2 rejects a 2-point fit even at zero residual: two points determine
A and B exactly, so in-sample residual carries no information there. That is the
whole reason the gate is out-of-sample.

## Not done (SR-590 work items 2–4 remain open)

- **Stripline study points.** Untouched, and it is not a parameter change: the
  fixture emitter and `simulate_coupled_lines` both assume microstrip (one
  dielectric, ground at the bottom). A stripline rig means a buried trace
  between two planes — a new emitter and a new extraction path, not a flag.
  `envelope_check(kind="stripline")` currently reports "outside, never
  calibrated", which is the honest interim answer.
- **The FEXT question.** Reported everywhere, fitted nowhere. The negative
  result the kickoff sanctions ("the single-k form cannot carry FEXT, here is
  the boundary") is now stated in `MODEL_CAVEATS` but not yet backed by
  microstrip-vs-stripline measurements.
- **Bounding the w/h error.** The envelope is published; a width term is not
  added, and `crosstalk_spacing_for_layer` does not yet refuse outside the
  envelope.

## Trap worth keeping

The in-sample/out-of-sample confusion here was only visible because the study
JSON was checked in. Any future calibration should keep its per-point
measurements in the repo, not just the fitted coefficients — the coefficients
alone cannot be re-graded.
