# SR-727 — the return-path A/B did not invert; the solve diverged

**2026-07-31.** `tests/test_openems_return_path.py::test_slot_degrades_and_bridge_recovers`
had been red on an unmodified tree since 2026-07-14, reporting
`slot_excess = −10.406 dB`: the slotted reference plane reading 10 dB *better*
than the solid control. This is the diagnosis, the commit, and the repair.

Verdict doc it corrects: `openems_return_path_2026-07-13.md`.

## 1. It is not the comparison and not the fixtures

Everything the issue suggested checking is clean:

* **Export is intact.** `pour_polys` 1 / 4 / 5 and `vias` 0 / 0 / 2 for
  solid / slot / bridged; `graphic_polys` 0 on all three. SR-651 is cleared —
  though not for the reason the kickoff gave: the fixtures *do* carry
  `gr_line`, four each, but on `Edge.Cuts`, which the exporter correctly
  ignores. "Zero `gr_line`" was wrong; "the graphic-copper path cannot have
  touched these boards" was right.
* **Nothing crops or stitches.** `run_two_port` passes no `region`, and
  `simulate_ports` neither crops nor adds crop-edge stitch vias unless asked
  (`crop_stitch_vias: 0` in the model summary). The kickoff's open question is
  closed.
* **The plane is still one conductor.** Mesh lines exist at
  x = 19.0 / 19.5 / 20.5 / 21.0 — the four coordinates that hold the y-margin
  patches to the two halves.
* **The control is unchanged since the study.** Solid S21 measures
  −0.007 / −0.011 / −0.033 / −0.05 / −0.069 / −0.093 dB at 1/2/4/6/8/10 GHz
  against the study's recorded −0.007 / −0.01 / −0.033 / −0.05 / −0.07 / −0.09.

**The two slotted solves diverge.** Slot-board engine energy decays to
1.45e-16 (−24 dB) by timestep 20 732, then climbs to **8.75e+04** by 58 692 —
21 orders of magnitude. The S-parameters are gain:

| board | S21 @1 GHz | S21 @10 GHz | S11 @10 GHz |
|---|---:|---:|---:|
| solid | −0.007 | −0.093 | −29.2 |
| **slot** | **+16.485** | **+10.313** | **+6.4** |
| **bridged** | −4.419 | −5.069 | −2.6 |

A passive two-port cannot have |S| > 0 dB. `control − discontinuity` over one
real spectrum and one divergent artefact is where −10.4 comes from. It is
deterministic because the divergence is deterministic.

## 2. The commit: `729325da`

`git bisect` over `kicad_mcp/kicad_mcp/openems`, good = `7c272284` (the study
verdict commit — it reproduces the study exactly: S21 @10 GHz = −24.286 vs
−24.29 recorded, mesh 175×103×15 = 270 375 cells, the recorded value), bad =
`origin/main` `08e3b2ad`. Four steps, ~13 min of solver:

> **`729325da` fix(openems): merge near-coincident forced mesh lines — sliver
> cells collapse the FDTD timestep** — 2026-07-14, the next openEMS commit
> after the study landed.

Every bad step returned an identical `+15.880 / +10.313 dB`, so nothing after
`729325da` contributes.

**The commit is not wrong.** `merge_close_lines` (tol = resolution/20) removes
a real failure class — a 1.4 µm sliver cell that collapsed the CFL timestep
~50× on the via-fence fixture. Its message even predicted this fixture would
move, and predicted the geometry correctly:

> `return_path_*` (1–5 lines) and `via_transition` (10) merge a few
> near-duplicates — line moves ≤ tol/2 ≈ 7 µm ≈ λ_g/2000 at 10 GHz; the
> nightly `-m openems` lane re-verifies those studies' loose assertions.

It costs the slot board exactly one y mesh line (103 → 102). What it could not
predict is that **the run was already numerically marginal, and on a marginal
run a 7 µm perturbation is not a small change to the answer.**

## 3. The deeper finding: the study's own run was not trustworthy either

Grading the study-commit run — reproduced here, byte-for-byte — with today's
`health_verdict`:

```
tail_slope_db: +52.82   verdict: rising   reached_end_criteria: false
trusted: false — "engine energy rising 52.82 dB over the tail (≥ 18.0 dB
measured-broken threshold) — a slow MUR instability is dominating the
late-time field"
```

The 2026-07-13 numbers came out of a MUR run whose late-time energy rises
52.8 dB. It stayed *passive* (max S = +0.112 dB) and monotone, which is why it
looked right and shipped. `729325da` did not turn a good run bad — it turned a
**marginal** run into an obviously broken one, which is the only reason anyone
found out.

So the citation in `analysis/rf_rules.py` (×2), `analysis/pdn.py` and
`tools/signal_integrity.py` needed **re-measuring, not restoring**.

## 4. Rig repair: PML_8 + a long enough window

`simulate_ports` defaults to MUR because "the exporter draws full-board copper
that reaches the air-box walls and PML is unstable where metal crosses it".
That reasoning does not apply to these fixtures: 40×20 mm of copper inside a
50×30 mm air box. Measured on the slot board at `origin/main`:

| rig | verdict | tail slope | S21 @10 GHz | trusted |
|---|---|---:|---:|---|
| MUR, 60 k (shipped) | rising | +9.3 dB | **+10.313** | no — gain |
| PML_8, 60 k, air 5 mm | ringing | −4.48 dB | −13.710 | no — +0.59 dB ripple |
| PML_8, 60 k, air 15 mm | ringing | −2.26 dB | −13.701 | no — +0.59 dB ripple |
| **PML_8, 200 k, air 5 mm** | **decayed** | −4.53 dB | **−14.531** | **yes** |

Two independent confirmations that this is physics and not another artefact:
the answer is **air-margin invariant** (−13.710 vs −13.701 at 3× the margin),
and at 200 k timesteps the slot arm **reaches the −40 dB end criteria** at
timestep 180 894 rather than being truncated. 60 k is not enough for this
board — the residual ripple breaks passivity (+0.59 dB) on a structure that
cannot gain.

Re-measured A/B/C (all three arms `health_verdict`-trusted, max |S| ≤ 0.024 dB):

| freq | solid | slot | **slot excess** | bridged excess |
|-----:|------:|-----:|----------------:|---------------:|
| 1 GHz | −0.010 | −0.013 | 0.00 | −0.02 |
| 2 GHz | −0.010 | −0.048 | 0.04 | 0.02 |
| 4 GHz | −0.007 | −0.240 | 0.23 | 0.24 |
| 6 GHz | −0.016 | −0.607 | 0.59 | 0.30 |
| 8 GHz | −0.010 | −1.803 | 1.79 | 0.75 |
| 10 GHz | −0.018 | −14.531 | **14.51** | **2.39** |

**SR-91's conclusions hold in direction and mechanism; the magnitude roughly
halves.** A reference-plane slot is a real, large, frequency-growing
insertion-loss defect, and a bridge + stitch vias recover most of it —
12.1 dB of the 14.5, not the ~20 dB of the 24 the old record claimed.

The repaired rig also resolves something the polluted one hid: a **narrow
~3.3 GHz resonance** on the slot board (S21 dips to −7…−9 dB in one 160 MHz
sample; neighbours ≈ −0.2 dB), reproducing across three independent solves.
Its depth is not converged, so the test grades the 10 GHz spot rather than the
band `worst` — otherwise the gate measures the sampling grid.

## 5. Why nobody saw it for 17 days

**No workflow ran `-m openems`.** It is the fourth marker `pyproject.toml`
deselects by default, and unlike `freerouting`, `bbox` and `slow` it had no
lane in `nightly-heavy.yml`, none in `nightly.yml`, none in PR CI. The safety
net `729325da` named in its own commit message did not exist.

This PR adds the `openems-solver` job to `nightly-heavy.yml`, with a hard
bindings-importable check first — a tier of 23 tests that all carry
`requires_openems` reports 23 skips and a green tick on a runner without the
bindings, which is the same class of silence.

## 6. Changes

* `openems/return_path.py` — `run_two_port(boundary=…)`, defaulting to `MUR`
  so the stub-notch study's validated rig is untouched, with the measured
  MUR-on-a-slotted-plane instability in the docstring.
* `tests/test_openems_return_path.py` — grade the *run* with `health_verdict`
  before grading the physics; PML_8 + 200 k timesteps; assert on the 10 GHz
  spot.
* `examples/phase_7c_openems/fdtd_return_path_result.json` — re-recorded,
  carrying `engine_health` and `trust` per arm this time.
* Citations updated: `analysis/rf_rules.py` (prose + `CITATIONS`),
  `analysis/pdn.py`, `tools/signal_integrity.py`,
  `design/openems_return_path_2026-07-13.md`, `LIMITATIONS.md`.
* `.github/workflows/nightly-heavy.yml` — the `openems-solver` lane.

## 7. Carried forward

* **A passive structure that reports gain is the cheapest rig tripwire there
  is, and it must be wired to the assertion, not the log.** `health_verdict`
  existed, was correct, and said "not trusted" on both bad arms — into a
  `warnings` list nobody read. `test_openems_stub_notch.py` had already
  adopted the passivity assert for this exact board class; the return-path
  test had not.
* **"Rising is a flag, not a conviction" is right, and cuts both ways.** The
  flag was raised on the study's own run in July and nothing consumed it.
* **A marginal run is not a run.** Numbers from a rig that never reached its
  end criteria are hostage to any perturbation, including a deliberate 7 µm
  improvement. Check `reached_end_criteria` before quoting a study.
* **A deselected marker with no lane is not a test.** Grep the workflows for
  every marker `addopts` removes, and make the absence of a lane loud.
