# openEMS / antenna — what to do next

**2026-08-03.** The 2026-07-31 ladder (`openems_antenna_next_kickoff_2026-07-31.md`,
PR SR-746) is spent: its first item is closed, its second is half-shipped and its
third is built. This is the replacement map, written so the next session can
pick an item and start without re-deriving the landscape.

| item | PR | state | doc |
|---|---|---|---|
| SR-727 return-path sign flip | SR-772 | **CLOSED** | `openems_727_return_path_divergence_2026-07-31.md` |
| SR-712 slice 1 — fill-aware parse | SR-782 | merged | `openems_712_filled_polygon_2026-08-01.md` |
| SR-712 slice 2 — decimation study | SR-795 | merged | `openems_712_decimation_2026-08-01.md` |
| SR-744 meandered arm | SR-803 | merged, issue open | `openems_744_meander_2026-08-01.md` |

All four verified on `main` by symbol, not by merge badge.

---

## 1. Do this first: SR-835 — the solver tier still cannot run

**The lane added to end the silence is itself silent, and it has been for two
nights.** `openems-solver` (added by SR-772) failed 2026-08-02 and 2026-08-03 at
its first step:

```
##[error]openEMS bindings unavailable on this runner: No module named 'CSXCAD'
```

**That is the guard working.** Every test in the tier carries
`requires_openems`, so without the hard check the lane would have reported ~24
skips and a green tick — the precise failure SR-727 existed to end. But the
outcome is the same until it is fixed: nothing is watching the solver tier.

The cause is not subtle once seen: the bindings live in the **dev** venv
(`kicad_mcp/.venv`), while `setup-env` builds a **CI** venv at
`$HOME/.cache/silkroute-ci/venv/<sha256>` from `pyproject.toml` alone.
`CSXCAD` / `openEMS` are not on PyPI here — they are built from
`~/openEMS-Project/*/python` — so no declared dependency ever puts them there,
and a cache-key change would wipe a hand-install anyway.
`design/openems_provisioning.md` already documents both install routes; the
work is putting one of them inside the cached-venv step, keyed off the runner
that actually has the source trees (macOS and `wsl-runner` do not).

**Done means**: a green `openems-solver` run reporting **24 passed**, not
24 skipped. Verify the count, not the tick.

⚠ While you are in there: `nightly-heavy` is unhealthy beyond this lane.
`freerouting-bbox` has failed three consecutive nights (30694838929,
30742783826, 30809355543). `slow-regression` was cancelled at its 480-minute
cap on both recent nights, which SR-810/PR SR-813 has just sharded — check whether
that took.

---

## 2. Ranked after that

| # | work | why | cost |
|---|---|---|---|
| **SR-794** | flip `merge_close_lines`' span bound on by default | The mesher will silently collapse a dense line set to a single line — measured: **52 153 lines spanning 25.7 mm of a 27.3 mm board → one line**, no budget error, no warning. The bound exists and is opt-in; turning it on means re-validating SR-288's launch-fidelity lane and re-tuning `plan_region_mesh`'s ladder, because solar's region plans have been fitting their budget **by** the collapse. **Blocks SR-712's exporter half.** | large |
| **SR-712** | the exporter half — a forced-line policy for fills | Not blocked on decimation (that was measured dead: even at a **whole mesh cell** of tolerance solar_charger keeps 3 558 vertices). Blocked on not forcing a mesh line per fill vertex. Sketch + acceptance in the slice-2 doc §4. | large |
| **SR-837** | tune the feed tap, not just the arm | Blocks SR-744's antenna-level acceptance **and** SR-836. R at resonance is 2.5–4.5 Ω against a 50 Ω port in every 868 MHz run, straight arm included — the arm is not the impedance knob. Two-variable search: the tap moves band centre 26 % and bandwidth 2.5×. | medium |
| **SR-836** | a meander-aware correction term for `tune_ifa` | The quarter-wave law does not survive folding: arm **2.6×**, resonance **4 %**, product spread **58.2 %** vs the straight arm's 3.9 %. Wants SR-837 first, so the law is fitted to matched runs rather than to fallback-detector artefacts. | medium |
| **SR-745** | footprints record the substrate they were drawn for | The deeper cause of the asset tag's 14 % error. Slice C checks keepout geometry and is structurally silent about the stackup; SWRA117D §4.3 warns about exactly this and does not even print its own reference thickness. | medium |
| **SR-593** | multi-pole Djordjevic dielectric loss | Every efficiency number this arc reports is on a **lossless** substrate. SR-744 makes this sharper, not softer: a meander's higher Q concentrates current, so η_rad = 0.63 for the folded arm is an upper bound with more room under it than the straight arm's 0.88. | research |
| **SR-584** | chip antennas | SR-583's own caveat: for most products a vendor part plus its keepout beats a synthesized trace antenna. Slice C's rules already make that keepout checkable. | medium |

---

## 3. What the last three items actually established

Worth carrying, because two of them contradict what their own issues assumed.

**A passive structure reporting gain is the cheapest rig tripwire there is —
wire it to the assertion, not to a log.** SR-727's −10.4 dB was never an inverted
comparison: the slot and bridged solves *diverged*, reporting S21 = +16 dB.
`health_verdict` said `trusted: false` on both arms, into a `warnings` list
nobody read. The sibling test (`test_openems_stub_notch`) had already adopted
the passivity assert for the same board class.

**Check the fixtures before believing an issue's blast radius.** SR-712 predicted
all 19 openEMS test files would move; an exact coordinate comparison showed
**zero** of them do — every `phase_7c_openems` fill is byte-identical to its
outline. Two minutes of measurement changed the shape of the whole slice.

**A number that comes out better than expected is a bug report.** Fill geometry
yielding *fewer* mesh lines than outline geometry was the tell that found SR-794.
The tempting reading was "the merge is doing a great job".

**An upper bound is not a gate.** Ten high-speed nets on solar_charger read
`coverage = 1.0000` from the zone outline; on real copper one of them has
**zero** reference plane under it. When a check's own docstring says "coverage
is an upper bound", that is a defect report, not a caveat.

**Verify the parse before believing the finding.** SR-712's island and vertex
counts were reconciled against the raw file (43 / 35 981) *before* the coverage
drop was trusted — a parse keeping only the first island would have produced
the same alarming number for an entirely wrong reason.

**A deselected marker with no CI lane is not a test.** `openems` was the fourth
marker `pyproject.toml` deselects and the only one with no lane anywhere. That
is how a red sat on `main` for 17 days. Grep the workflows for every marker
`addopts` removes.

---

## 4. Traps carried forward

The 07-31 list still stands (clean solves prove nothing; `argmin |S11|` is not
a resonance detector; negative `Prad` means inverted normals; `setup_only=True`
is the cheap probe; a lumped port is not a probe you can drop anywhere; shared
edges rounded once; a pour outline is not its copper; more clearance is not
safer). Added since:

* **`729325da` has now caused two separate defects** — SR-727 (a 7 µm mesh-line
  move tipped an already-marginal MUR run into divergence) and SR-794 (its
  transitive chain is unbounded, falsifying its own commit message's
  "line moves ≤ tol/2" by six orders of magnitude). If a third turns up, read
  the whole commit rather than the symptom.
* **A marginal run is not a run.** The SR-91 study's own numbers came from a run
  whose late-time energy rose **+52.8 dB** and which never reached its end
  criteria. Check `reached_end_criteria` before quoting any study.
* **A silent collapse is worse than a budget error.** The mesher has no lower
  guard — it will happily build 23 lines for a board that needs thousands.
* **The counterpoise outranks the antenna at sub-GHz.** 30 × 40 → 60 × 90 mm
  bought +7.1 dB (straight) and +8.6 dB (meandered) at 868 MHz. No feed network
  fixes a λ/8.6 ground plane.
* **Don't ship the primitive before the caller.** SR-712 slice 2 measured RDP
  thoroughly and deliberately did **not** ship it — unused API is how
  `export.py` accumulated four overlapping clearance reconstructions.

---

## 5. Entry points

| path | what |
|---|---|
| `kicad_mcp/openems/mesh.py` | `merge_close_lines(..., max_span_mm=)` — SR-794 lives here |
| `kicad_mcp/openems/export.py` | pours still exported from their **outline**; the module docstring says why — SR-712's exporter half |
| `kicad_mcp/analysis/pdn.py` | `_Zone.fills`, `zone_copper_polygons`, `detect_stale_fills`, `analyze_reference_plane_continuity(geometry_source=…)` |
| `kicad_mcp/openems/ifa.py` | `meander_arm_mm` (measured non-transfer table in its docstring), `tune_ifa`, `_ifa_layout` → `arm_rects` |
| `kicad_mcp/openems/sparams.py` | `health_verdict` — the trust rule; gate on it before reading any S-parameter |
| `kicad_mcp/openems/return_path.py` | `run_two_port(boundary=…)` — PML_8 for any cut reference plane |
| `.github/workflows/nightly-heavy.yml` | the `openems-solver` lane (SR-835) |
| `design/openems_provisioning.md` | how to give a fresh venv the bindings (SR-835's fix) |

Solver tier: `pytest -m openems` — **24 tests, ~60 min** (the return-path A/B/C
set is now three PML runs at 200 k timesteps and takes ~31 min of that). It was
24/24 green on `main` at the time of PR SR-803.
