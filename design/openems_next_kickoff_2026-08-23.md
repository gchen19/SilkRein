# openEMS / antenna — what to do next

**2026-08-23.** Replaces `openems_next_kickoff_2026-08-21.md`, whose entire
ranked list has been consumed in one arc: **SR-1046/SR-1047 (PR SR-1057), SR-712
(PR SR-1073), SR-767 (PR SR-1083), SR-744 (PR SR-1096) are all closed and on `main`**,
verified by merge commit, and **SR-1095 sits on PR SR-1128, all six checks green,
unmerged**. The oracle now tracks, the exporter draws the filler's copper,
there is an end-to-end antenna gate that fab checks, and the sub-GHz meander
is matched on the tuner's rig — and the arc's last measurement opened the
next question: the tuner's rig and the verdict's rig disagree by ~2.3 %.

| item | landed as | merge |
|---|---|---|
| SR-1046 patch oracle inverted + SR-1047 tap-snap tie | PR SR-1057 | `86de7767` |
| SR-1056 tuner objective discontinuous → it TRACKS | PR SR-1059 | `5cea8763` |
| SR-712 exporter half — pours from their FILL | PR SR-1073 | `eff14068` |
| SR-767 end-to-end antenna gate, fab-checked | PR SR-1083 | `144f9dd0` |
| SR-744 meandered IFA matched at 868/915 MHz | PR SR-1096 | `03ccb136` |
| SR-1095 measured time budget + `refused_on` | **PR SR-1128 — merge this first** | — |

---

## 0. STEP 0 — merge PR SR-1128

All six checks green at time of writing. It closes SR-1095 and also carries
`42bad973`, the fix for one of the two 08-23 nightly reds (below). Until it
merges, the gate on `main` still runs sub-GHz boards on a blind 90 k budget.

## 1. The lane

`openems-solver` nightly: **08-21 red** (pre-SR-1057), **08-22 GREEN at 25
passed — night 1 of SR-1047's five-green acceptance**, **08-23 red (2 failed,
25 passed)** — both failures are the *first nightly runs* of tests this arc
added, and both are understood:

* `test_antenna_gate.py::test_the_651_board_is_refused_by_the_gate` — a wrong
  assertion of the acceptance test itself (it graded where the NEAREST
  resonance candidate sits; a detuned antenna puts a shallow dip at +2.9 %
  while the +13.8 % study feature stays in `candidates`). **Fixed on PR
  SR-1128** (`42bad973`). The refusal was correct both nights.
* `test_openems_diagnose.py::test_solar_iteration3_model_fails_gate_with_
  localized_bridges` — the gate now **passes** on the solar model, because
  SR-1073 draws the pours from their fill and the outline-as-solid bridges the
  test localizes no longer exist. That is the fix working; the test's premise
  needs `pour_geometry="outline"` threaded through
  `check_rasterized_connectivity` → `_prepare_sim` → `export_to_csxcad`
  (it already passes `honor_copper_keepouts` the same way) — **SR-1136**,
  small, and the lane is red until it lands.

## 2. Ranked

| # | work | why now | cost |
|---|---|---|---|
| **SR-1136** | thread `pour_geometry` to the diagnose gate; the bridge test pins `"outline"` and gains a fill-mode `passed=True` twin | The lane is red on it nightly; the threading mirrors an existing kwarg; the pair then documents exactly what SR-1073 changed. | small |
| **SR-1127** | tuner rig vs verdict rig: calibrate the ~2.3 % gap, then tune ON the verdict rig or pre-compensate | The arc's real open physics. With trustworthy runs (post-SR-1095) both SR-744 boards read ~2.3 % below the tuner's own resonance and 0.5–1.3 dB over the −6 dB bar at a ±1 % band — the shift IS the verdict. Needs a known-answer A/B at sub-GHz (dipole control scaled, or a third rig at higher resolution), then a per-knob attribution (boundary `ANTENNA_BC` vs `PML_8`, air box, background mesh, port). Acceptance: 868/915 boards PASS the gate; 2.45 GHz cases unchanged. | medium |
| **SR-1094** | limb-aware tap step on tight folds | The 868 MHz n8/a4 case: the tap step snapped across limbs (+41 %) and SR-837's guard stopped it unmatched. `_reachable_taps` already knows the segments; bound the step to the current one. Worth doing after SR-1127 so its acceptance runs on the aligned rig. | medium |
| **SR-585** | `min_core_cells` cap re-measure | ⚠ Now **four** mesh-adjacent changes since the 07-31 filing (SR-794, SR-872, SR-723, SR-1073). Re-measure before believing the issue's description. | medium |
| **SR-593** | multi-pole Djordjevic loss | Every efficiency and match number above is on a **lossless** substrate — including SR-1127's gap analysis, where loss would shallow every dip. η_rad 0.99 on a meander is an upper bound with a lot of room under it. | research |
| SR-584 / SR-562 | chip antennas (tracking) / evals S-param mask | unchanged | medium / small |

## 3. Facts established this arc — do not re-derive

* **`_port_resonance(mode=)`** — the caller declares the mode its feed
  radiates on (`"anti"` for a probe/edge-fed patch, default `"series"`), and
  **`track_hz=`** makes a loop take the candidate nearest its own
  prediction instead of re-running the cold ladder (SR-1056). The IFA's
  fundamental is a *different kind of feature per tap* — no slope rule works
  at every tap, and in a lossless model Prad = Pacc so radiated power cannot
  discriminate modes.
* **`_arm_loop` holds the tap** it built on a folded arm (SR-1047 — the
  `feed_frac × arm` request sits on a snap tie, ±3.81 mm from both segments
  on the 4-limb fold) and passes `simulate_ifa(feed_arc_mm=)`.
* **Pours export from their fill** (`pour_geometry="auto"`, SR-712/SR-1073):
  forced mesh lines stay the outline path's; carves/anti-pads/keepout boxes
  become hints; `detect_stale_fills` checks tracks, pads **and vias** — every
  `examples/phase_7c_openems` board carries a SYNTHETIC emitter-written fill
  and only the via check catches `via_transition`'s. solar_charger's fill was
  stale from SR-559 until SR-1073 transplanted a fresh one (⚠ a KiCad-10
  `refill_zones` **rewrites the file format** — transplant `filled_polygon`
  blocks by zone uuid, never commit the refilled file).
* **The antenna gate** (SR-767): static rules → SR-651-recipe sweep → in-band
  |S11| against a *declared* bar + nearest-candidate tolerance → verdict in
  `<board>.antenna_verdict.json` keyed by the board's SHA-256;
  `export_fab_package(antennas=…)` warns on missing/stale, errors on
  REFUSED; `build_project` reads `spec["rf"]["antennas"]` for the static
  stage. `recipe_for(f0)` scales the air margins to λ0/4; the sweep window
  is the tuner's 0.55–1.45 × f0; sub-GHz boards want `resolution_mm=0.6,
  min_gap_mm=0.2` (the recipe's 0.30 mm is the 2.4 GHz meander's number —
  21.6 M cells otherwise).
* **The time budget is measured, not assumed** (SR-1095, PR SR-1128): a
  `setup_only` probe reads the engine's `Excitation signal length` (~1 min),
  `simulate_ports(excitation_multiple=4)` raises `NrTS` to cover it, the
  result carries `timestep_budget`, and refusals carry
  `refused_on: rig | antenna`. N_excite at 868 MHz / 0.6 mm is **40 k steps**
  vs 15 k at 2.45 GHz / 0.3 mm — 90 000 was never physics.
* ⚠ **A truncated run FLATTERS the physics.** The under-integrated 90 k runs
  read in-band max −6.4 / −7.2 dB; the honest 4× runs read **−4.65 / −5.48**
  — and the fake +0.7…+2.2 dB passivity excursions disappeared with full
  integration (the tripwire needs no carve-out). Never quote S-params from a
  run whose health verdict is not `decayed`/healthy-`ringing`.
* **Wall-clock on this box under load ~30**: sub-GHz tuner solve ~10–15 min
  (1.2 M cells); a 3.7 M-cell gate run at 160 k steps 2.4–3.1 h; the
  9 M-cell asset tag at 90 k ≈ 2.4 h. The solver tier is 27 tests now.

## 4. Traps that cost real time this arc

* ⚠ **`pkill -f` / a `pgrep -f` with the pattern in your own command line
  kills your own shell** (exit 144, twice). Kill by PID from
  `ps -eo pid,args | grep "[p]attern"`.
* ⚠ **Never assert where the NEAREST resonance candidate sits** — it is a
  diagnostic; the refusal is the in-band match and the rules (the 08-23 red).
* ⚠ **The affected-tests smoke maps a solar_charger change to ~40 files /
  55 min** and the self-hosted runner can drop mid-job (`runner=null`, no
  log blob) — `gh run rerun <id> --failed` before diagnosing. SR-1076
  (bq25622 loop_min) is a declared red on `main`; don't attribute it to
  your PR.
* ⚠ **Probes import the checkout of their CWD** — print `module.__file__`
  first; a probe launched before a rebase keeps the pre-rebase code.
* ⚠ **Commit→push→publish chains**: `set -e`, explicit `git add`, verify the
  tip moved and the remote matches before any comment names a sha.

## 5. Entry points

| path | what |
|---|---|
| `kicad_mcp/openems/antenna_gate.py` | the gate: `recipe_for`, `antenna_verdict`, `refused_on`, sidecar; SR-1127's consumer |
| `kicad_mcp/openems/run.py` (`simulate_ports`) | `excitation_multiple` / `timestep_budget`; where a rig A/B would add knobs |
| `kicad_mcp/openems/ifa.py` | `tune_ifa` (tap hold, tracking), `_reachable_taps`/`snap_tap` — SR-1094's ground |
| `kicad_mcp/openems/health.py` | `measure_excitation_timesteps`, `budget_timesteps`, verdict ladder |
| `kicad_mcp/openems/diagnose.py` | `check_rasterized_connectivity` — SR-1136's threading target |
| `kicad_mcp/openems/export.py` | `pour_geometry` / `_resolve_pour_geometry` |
| `design/openems_1095_gate_time_budget_2026-08-23.md` | the budget mechanism + before/after table |
| `design/openems_744_meander_closeout_2026-08-23.md` | the 868/915 evidence, tight-fold failure |
| `design/openems_767_antenna_gate_2026-08-22.md` | why the verdict is the in-band match |
| scratchpad `m744/*.json`, `gate651/`, `gate_ifa/` (session 8925433e) | raw sweeps/verdicts — reaped at 7 days |

**Running it:** `pytest -m openems` (27 tests; the two sub-GHz acceptance
tests are also `slow`). Nightly lane `openems-solver` in
`.github/workflows/nightly-heavy.yml`; SR-1047's acceptance counter stands at
**1 of 5 greens** (08-22) and resets only on a regression of its own tests,
not on new tests' teething (08-23's reds are SR-1128/`42bad973` + SR-1136).
