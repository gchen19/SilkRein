# openEMS / antenna — what to do next

**2026-08-24.** Replaces `openems_next_kickoff_2026-08-23.md`, whose entire
ranked list — and both follow-ups it spawned — was consumed in one session,
every item merged and verified by merge commit:

| item | landed as | merge |
|---|---|---|
| SR-1095 measured time budget + `refused_on` | PR SR-1128 | `818bad7b` |
| SR-1136 `pour_geometry` → diagnose gate (nightly red) | PR SR-1150 | `2cddb01d` |
| SR-1127 tuner-rig vs verdict-rig ~2.3 % | PR SR-1156 | `93b6e20c` |
| SR-1094 limb-aware tap step on tight folds | PR SR-1158 | `f35d4033` |
| SR-585 `min_core_cells` re-measure + re-key | PR SR-1160 | `7a2ea89d` |
| SR-1157 tuner budget from measured excitation | PR SR-1161 | `76c25aa2` |
| SR-1159 CFL floor deduped the keep set | PR SR-1164 | `d4cacac5` |

## 1. The state of the physics

* **The verdict rig is the truth-teller and the tuner now tunes on it.**
  SR-1127 attributed the ~2.3 % rig gap entirely to the tuner's λ/30
  background mesh (air margin 0.00 %, geometry/port −0.18 % on the
  calibration arm); a pinned-gap dipole ladder shows the fine background
  within ~0.3 % of converged. `tune_ifa(polish_res_bg_mm=3.0)` finishes
  every sub-GHz tune on the verdict mesh; **both SR-744 boards PASS the
  gate** (in-band −7.81 / −8.48 dB vs the −6 bar) and the SR-744 acceptance
  test now requires PASS outright. ⚠ The gap's sign is geometry-dependent
  (2.45 GHz reads +1.8 % the other way) — never pre-compensate.
* **The tight fold is physics-limited, and the search says so.** SR-1094's
  limb-aware tap (bounded steps, deliberate segment crosses, law-break
  escalation) terminated the 868 MHz n8/a4 case in 8 of 12 solves with a
  measured verdict: tap ceiling 23.6 Ω < the −10 dB window's 26 Ω —
  radiation resistance, not the feed. Remedy = counterpoise/height/matching
  network, out of scope. Coarse folds unchanged.
* **εeff convergence is edge-singularity sampling.** SR-585's factor ladder:
  core-z −0.5 %, uniform transverse bands −3 %, x 0 % — while TEN
  edge-straddle keep lines reproduce the full 4.004 → 3.374 convergence.
  `min_core_cells` now lays `_corridor_edge_straddles` (global res
  untouched; solar fits the 12 M budget; solver-tier test on committed
  eps_th018 fixtures).
* **The rigs are honest end-to-end now**: `simulate_ifa` sizes its budget
  from the measured excitation and the loops refuse `under_integrated`/
  `rising` solves (SR-1157); the CFL floor emits keep lines verbatim (SR-1159 —
  it used to chain-collapse keep families pitched between the sliver tol
  and the floor, 46 → 6 measured).

## 2. Ranked — what remains

| # | work | why / status | cost |
|---|---|---|---|
| **SR-593** | multi-pole Djordjevic substrate loss | The one open physics lane: every match/efficiency number above is LOSSLESS — η_rad 0.99 on a meander is an upper bound with real room under it, and loss shallows every dip the gate grades. `export_to_csxcad` already carries `loss_tangent`/`dielectric_model`/`n_poles` knobs; the work is threading them to the antenna path, validating the multi-pole fit against a known answer, and re-measuring the SR-744 verdicts lossy. | research |
| SR-584 | chip antennas | tracking umbrella — unchanged | — |
| SR-562 | evals S-param mask | `deferred`/`priority:low` — authoring the mask IS the research; correctly parked | — |

**Nightly `openems-solver`:** with SR-1136 merged the lane should be green;
SR-1047's five-green counter stood at 1 (08-22) and does not reset on new
tests' teething. ⚠ The solver tier grew: the SR-744 acceptance now runs the
polish (+~2 fine solves ≈ +1 h) and the SR-585 convergence test (+2 × ~25 s).

## 3. Sharp edges added this session — do not re-derive

* ⚠ Never `rm -rf` a sim dir a probe has entered — the engine chdirs in and
  writes deleted inodes; the run "finishes" and `CalcPort` reads nothing.
* ⚠ `min_air_margin_mm` couples air to mesh (the 10-cell PML floor exceeds
  λ0/4 at λ/30) — pin air explicitly to separate axes in any A/B.
* ⚠ The dipole control's feed gap defaults to one CELL — pin it in mesh A/Bs
  (~0.5 % at 868 MHz otherwise).
* ⚠ Interleaved keep-line families: post-SR-1159 the floor honours keeps, but
  the sliver-tolerance self-dedupe remains — two grids from different
  origins can still lose coincident-class lines; single-family by
  construction (evict-then-lay) stays the clean pattern.
* ⚠ A `pgrep -f <probe> | head -1` grabs the bash WRAPPER pid — get the
  python child via `ps -eo pid,ppid,args` before arming a waiter.
* ⚠ Verify the REMOTE branch tip moved before `gh pr create` — a commit on
  the wrong branch + `git push origin <branch>` reports "Everything
  up-to-date" and exits 0 (bit twice this session).
* ⚠ A ratchet FAIL piped through `| tail` exits 0 — gate it after `set -e`.

## 4. Entry points

| path | what |
|---|---|
| `kicad_mcp/openems/ifa.py` | `tune_ifa` (polish + limb-aware tap + budget), `_corridor_edge_straddles`'s consumer-side twin lives in region.py |
| `kicad_mcp/openems/region.py` | `plan_region_mesh`, `_corridor_edge_straddles`, the re-keyed `min_core_cells` |
| `kicad_mcp/openems/mesh.py` | `apply_min_gap_floor` (verbatim keeps), `_merge_axis_lines` |
| `kicad_mcp/openems/export.py` | `loss_tangent` / `dielectric_model` / `n_poles` — SR-593's ground |
| `design/openems_1127_rig_calibration_2026-08-23.md` | rig attribution + polish walks + gate verdicts |
| `design/openems_1094_limb_aware_tap_2026-08-24.md` | tap mechanism + the saturation verdict |
| `design/openems_585_edge_straddle_cap_2026-08-24.md` | the factor ladder + the cap re-key |
