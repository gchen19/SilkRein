# openEMS / antenna — what to do next

**2026-08-21.** Replaces `openems_next_kickoff_2026-08-12.md`, whose entire
ranked list has been consumed: **SR-794, SR-872, SR-836, SR-837, SR-745, SR-835 are all
closed and on `main`**. Verified by symbol and commit, not by merge badge:

| item | landed as | commit |
|---|---|---|
| SR-835 solver lane cannot run | SR-841 | on `main`, lane ran 24/24 for six nights |
| SR-794 unbounded merge chain | SR-906 | `8ad7533d` |
| SR-872 CFL floor silent collapse | SR-964 | `b8dcde30` |
| SR-723 corridor density the sliver merge cannot carry | SR-983 | `efdca830` |
| SR-836 meander-aware `tune_ifa` correction | SR-996 | `81b5027b` |
| SR-942 `FDTD.Run` never restored the CWD | SR-947 | `2fb35a89` |

That is a good arc. It also broke the oracle, which is where you start.

---

## 1. START HERE — the solver lane is red, and it is this arc's own oracle

`openems-solver` was green six nights running at `24 passed` when the last
kickoff was written. It has now been **red three consecutive nights**:

| run | result | wall |
|---|---|---|
| 32233490935 | 2 failed, 23 passed | 45 min |
| 32349804439 | 1 failed, 24 passed | 33 min |
| 32464274664 | 2 failed, 23 passed | 35 min |

Both failures trace to `_port_resonance` in `farfield.py`, the function
**shared** by `simulate_patch_farfield` (`farfield.py:958`) and `tune_ifa`
(`ifa.py:829`) — so it is simultaneously the objective the tuner optimises and
the oracle every control is graded against.

### SR-1046 — the patch oracle is inverted (deterministic, 3 of 3 nights)

`test_patch_control_reproduces_a_textbook_patch`:

```
f_res_hz  : 2714505586   f_res_from: im_z_series_crossing   r_at_res_ohm: 0.912
crossings : [{f: 2338659657, r: 161.706, kind: anti},
             {f: 2714505586, r:   0.925, kind: series}]
```

f0 is 2.4 GHz, so the reported resonance is **+13.1 %** and blows the ±10 %
gate. **The physical resonance is in the same list** — the anti-crossing at
2.3387 GHz, **−2.55 %**, which is exactly the "cavity model lands ~4 % low once
discretised" the test's own docstring predicts.

`81b5027b` (SR-836) added the preference that picks the wrong one:

```python
series = [c for c in crossings if c["kind"] == "series"]
elif series: pick = min(series, key=lambda c: abs(c["f_hz"] - f0_hz))
```

The rule is *correct for the structure it was measured on* — SR-744's meander and
SR-837's straight arm, series-fed, where every real resonance sat at 2.5-4.5 Ω and
the 290 Ω crossing was the impostor. An **edge-fed patch is the opposite case**:
it radiates on the parallel mode, Im(Z) falling through zero with a large Re(Z),
which is the whole reason inset feeds exist. So the rule chose **0.93 Ω over
161.7 Ω**, and 0.9 Ω on a patch is not a mode, it is nearly a short.

⚠ **Do not widen the ±10 % gate and do not revert the preference.** The physical
answer is inside the gate, and SR-836 earned the rule on the IFA. The discriminator
has to become conditional on the structure (the caller knows which antenna it
built) or keyed on something observable — radiated power, or a Re(Z) consistent
with the feed geometry — rather than on slope alone. Whatever it becomes, the
dipole control, the patch control, SR-837's straight arm and SR-744's meander all
have to pass under it, and `f_res_from` must keep naming the rule that fired.

### SR-1047 — the folded-arm tuner fits its law across TWO taps (fixed on PR SR-1057)

`test_the_tuner_converges_on_a_folded_arm`, 2 of 3 nights on an unchanged head:

```
(23.2806 mm, 2.3324 GHz)  quarter-wave law            tap built at 1.91 mm
(22.1351 mm, 2.5066 GHz)  exponent fitted over 2 pts   tap built at 9.30 mm
(22.4923 mm, 2.3726 GHz)  bisected                     tap built at 9.43 mm
(22.3137 mm, 2.3986 GHz)  bisected                     tap built at 1.79 mm
```

⚠ **The first version of this section was wrong, and the issue as filed
with it.** The test targets **2.45 GHz**, not 2.4, so the final solve is
**−2.10 %** against `tol_pct=2.0` — outside tolerance. The tuner's "did not
converge" was honest and the exit criterion must not be touched.

The real mechanism, measured from `_ifa_layout` alone: on this 4-limb fold
the requested tap `0.25 × arm ≈ 5.62 mm` lands on a vertical limb
**equidistant (±3.81 mm) from the two reachable segments**, and `snap_tap`'s
nearest-wins flips on rounding — 22.49 → 1.81 mm, 22.495 → 9.44 mm, 22.50 →
1.81 mm. The arm law was fitted across taps 7.5 mm apart, which is why the
fitted exponent kept leaving its own bracket. Locally the identical tune
converged in 3 because its bisected arm came out 22.4918 instead of 22.4923.

**PR SR-1057**: `simulate_ifa(feed_arc_mm=)` requests an arc and `_arm_loop`
re-requests the arc the previous solve *built* on a folded arm, so every solve
sits on the first solve's segment. Straight arm untouched. The assertion
prints `(arm, f_res, det %, rule, R, tap arc)` per solve. With the tap held
the trajectory is deterministic and converges at solve 5 (−4.8, −3.3, +37.7,
+3.6, +1.8 %); the test budget went 4 → 6.

⚠ **Which detector rule fired is readable from the digits**: a grid-aligned
`f_res` (a multiple of the band step) is `s11_minimum`; a fractional one is
an interpolated Im(Z) crossing. Solves 1/4 above were dips, 2/3 crossings.

### SR-1056 — the tuner's objective is discontinuous in the match (FIXED: the loop tracks)

The +37.7 % point in the held-tap trajectory: at arm 19.86 mm the sweep has a
**real −5.47 dB dip at 2.788 GHz (+13.8 %)**, rejected only because the dip
threshold is −6 dB, so the rule fell through to a series crossing at
3.37 GHz — and `_usable_points` fitted it. On the unmodified tuner the same
solve's argmin sat on the window's top edge (3.55 GHz, a higher mode) and
Im(Z) *skimmed* zero around the fundamental, so which crossing existed was
FP noise; the nightly's 2.3726 GHz vs local 2.4921 GHz at the same tap and a
line-for-line identical mesh is that. Wants an arm-loop observable that does
not depend on the match (a local |S11| minimum with prominence is X = 0 for
any R). ⚠ Not a `tol_pct`/`max_iter` problem; SR-744's 290 Ω anti-crossing must
still be rejected under whatever replaces the threshold.

**Fix (SR-1056's PR):** `_port_resonance(track_hz=)` — the ladder stays a
cold-start rule; from the second solve `_arm_loop` passes where its own law
predicted the resonance and the detector returns the nearest *candidate*
(an interior |S11| minimum with ≥ 0.5 dB prominence, or a crossing of the
declared mode — never the other mode's). `candidates`/`tracked` are in the
result and in the tuner history. MEASURED: the held-tap trajectory is now
−4.8, −3.3, **+13.8** (the dip, kept), +3.6, **0.0 %**, every solve on the
same observable. ⚠ The IFA's fundamental is not the same *kind* at every
tap — a dip at X ≈ −20 Ω with no crossing near the short, a clean series
crossing with no dip far from it — so no slope rule is right at both taps;
tracking is what makes the tuner continuous, not a better threshold. And in
a lossless model every accepted watt radiates, so Prad cannot discriminate
modes either.

⚠ 2-of-3 was a **rate**. SR-1047's acceptance (5 nightly greens) still stands —
PR SR-1057 is night 0.

---

## 2. Ranked after the lane is honest again

| # | work | why now | cost |
|---|---|---|---|
| **SR-744** | the meandered monopole for 868/915 MHz | **CLOSED OUT** (`design/openems_744_meander_closeout_2026-08-23.md`): coarse fold (n4/a8) matched in 2 solves at both 868 MHz (−10.05 dB, −0.4 %, span −37 %) and 915 MHz (−12.75 dB, −1.0 %, 32.9 MHz bw), gated by SR-767; the TIGHT fold (n8/a4) converges on frequency (SR-836) but the joint search cannot match it — the tap step jumps limbs (+41 %) and SR-837's guard stops it → follow-up issue. ⚠ the gate's air margins now scale to λ0/4 at f0 and its window is the tuner's 0.55–1.45 × f0. | done |
| **SR-712** | the exporter half — pours from their FILL | **SHIPPED** (`design/openems_712_fill_export_2026-08-22.md`): `export_to_csxcad(pour_geometry="auto")` draws the fill islands, keeps the OUTLINE path's forced-line set, drops the carve/anti-pad/keepout reconstructions; stale fills (now incl. a VIA check — every `phase_7c` fixture fill is synthetic) fall back to the outline loudly. ⚠ solar_charger's fill was stale since SR-559 — transplanted, not refilled (K10 refill rewrites the file format). | done |
| **SR-585** | `min_core_cells` cap is blunt — keys on core-z, lowers the GLOBAL in-plane resolution | ⚠ **Re-measure before starting.** The issue is from 07-31 and three mesh changes have landed since (SR-794, SR-872, SR-723). `region.py:356` still carries the knob, but whether it still misbehaves the way the issue describes is unverified. | medium |
| **SR-593** | multi-pole Djordjevic dielectric loss | Every efficiency number in this arc — including SR-744's — sits on a **lossless** substrate. A meander's higher Q concentrates current, so η_rad = 0.63 for the folded arm is an upper bound with more room under it than the straight arm's 0.88. | research |
| **SR-767** | end-to-end antenna gate: rules → openEMS sweep → verdict, REFUSE at fab | **SHIPPED** (`design/openems_767_antenna_gate_2026-08-22.md`): `openems_antenna_gate` grades the in-band \|S11\| against a DECLARED bar plus the nearest resonance feature of any kind against a tolerance; recorded in `<board>.antenna_verdict.json` with the board's SHA-256; `export_fab_package(antennas=…)` warns on missing/stale, ERRORS on REFUSED; `build_project` runs the static stage from `spec.rf.antennas`. ⚠ the verdict is the MATCH, not 'the resonance' (feed-dependent kind, SR-1056; Prad = Pacc lossless). | done |
| **SR-584** | chip antennas (tracking) | SR-583's own caveat: for most products a vendor part plus its keepout beats a synthesized trace antenna. | medium |
| SR-562 | evals scenario `rf_filter_2g4` | Deferred: needs a hand-authored S-parameter reference. Not this arc. | small |

---

## 3. Facts established since 08-12 — do not re-derive

* **`_port_resonance` grew a mode discriminator** (SR-836) **and the caller
  declares the mode** (SR-1046, PR SR-1057): `mode="series"` for a series-fed
  IFA/monopole/dipole, `mode="anti"` for a probe/edge-fed patch. `kind` on each crossing
  is the exact slope test; `f_res_from` names which rule fired. Read it before
  touching anything that consumes a resonance — it is shared by the patch, the
  far-field runs and the tuner.
* **The CFL floor no longer trades resolution away silently** (SR-872), and the
  corridor planner now **rejects a density the sliver merge cannot carry** and
  counts keep-line survival (SR-723). Between them, the "a guarantee can depend on
  a bug" trap from the last arc is closed at both call sites.
* **`FDTD.Run` restores the caller's CWD**, and the workdir cleanup happens after
  the restore (SR-942). Before that, any process that solved without an explicit
  `sim_dir` was left standing in an unlinked directory once SR-867's cleanup ran —
  which broke every relative path in that process and every subprocess it
  spawned. If you see `FileNotFoundError` from `os.getcwd()` again, it is not
  this; read SR-931.
* **The tier is 25 tests now**, not 24, and runs **33-45 min** on the CI runner —
  up from the 22 min the last kickoff recorded. Budget accordingly.

---

## 4. Traps that have each cost real time

* ⚠ **Run the solver tier serially and never against another openEMS user.**
  Wall time on a loaded dev box is contention, not cost (2:09:57 measured
  against ~30 other pytest processes).
* ⚠ **Grade the run before the physics.** `health_verdict` first, then
  `passive_ok` — `|S11| > 0 dB` on a passive port is a rig failure that voids
  everything under it. `resonance_in_window` is the point to drop from any fit:
  `argmin |S11|` against a band edge is a property of the window, not the
  antenna.
* ⚠ **`729325da` has caused two separate defects** (SR-727 divergence, SR-794
  unbounded chain). A third means read the whole commit, not the symptom.
* ⚠ **A script file in a scratchpad measures the wrong checkout.** `python
  /tmp/probe.py` puts the script's directory on `sys.path[0]`, the shared venv's
  editable install wins, and `import kicad_mcp` resolves to a sibling checkout on
  an unrelated branch. Print `module.__file__` in any cross-tree probe; use a
  heredoc or pytest, never a loose file.
* ⚠ **An issue's own blast radius is a hypothesis.** SR-794 named two failing
  region tests and attributed both to the wrong one.
* ⚠ **A cap has to be physics, not budget.** Given an absurd 1 000-cell budget
  the planner reported a 576-cell fit for a whole board region until the floor
  was clamped at the thinnest dielectric.

---

## 5. Entry points

| path | what |
|---|---|
| `kicad_mcp/openems/farfield.py:598` | `_port_resonance` — the crossing list, `kind`, `f_res_from`, `r_at_res_ohm`. **SR-1046 lives here**, and so does the tuner's objective |
| `kicad_mcp/openems/ifa.py` | `meander_arm_mm`, `tune_ifa` (`:790`, `:829`), `_ifa_layout` — SR-836 landed +731 lines here |
| `kicad_mcp/openems/mesh.py` | `merge_close_lines(max_span_mm=)` bounded by default (SR-794); `_COLLAPSE_MIN_LINES` / `_COLLAPSE_RATIO` / `merge_collapse_warnings` (SR-872) |
| `kicad_mcp/openems/region.py:356` | `min_core_cells`, `DEFAULT_MIN_GAP_FRAC_LADDER`, thinnest-dielectric floor cap — SR-585's ground |
| `kicad_mcp/openems/export.py` | pours still exported from their **outline** — SR-712's exporter half |
| `kicad_mcp/openems/workdir.py` | `@manages_sim_workdir` — `sim_dir=None` is removed on return; pass `keep_sim_dir=True` to keep evidence |
| `design/openems_836_meander_correction_2026-08-15.md` | the meander law and its fit |
| `design/openems_872_cfl_floor_2026-08-12.md` | the floor pass and the three properties a replacement must satisfy jointly |
| `design/openems_provisioning.md` | bindings, and the `python -m pip` rule (SR-835) |

**Running it:** `pytest -m openems` (25 tests). The nightly lane is
`openems-solver` in `.github/workflows/nightly-heavy.yml`; that workflow now runs
its shards under `-v` (SR-810/SR-967) so per-test timing survives a cancelled job —
`grep -E '\[gw[0-9]+\].*(PASSED|FAILED)'` over the job log, and read deltas
within one `gwN`.
