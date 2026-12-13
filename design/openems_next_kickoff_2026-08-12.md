# openEMS / antenna — what to do next

**2026-08-12.** Replaces `openems_next_kickoff_2026-08-03.md` (PR SR-839, **still
open, never merged** — so that doc is not on `main`; read this one). Its ranking
is now partly stale: two of its six ranked items closed while it sat.

| item | PR | state |
|---|---|---|
| SR-835 solver lane cannot run | SR-841 | **CLOSED, and verified on the lane** |
| SR-794 unbounded merge chain | **SR-906 open** | code done, **verification stale — see §1** |
| SR-872 the floor pass | — | filed this arc, open |
| SR-837 tune the feed tap | — | **CLOSED** since the 08-03 ladder |
| SR-745 footprint substrate | — | **CLOSED** since the 08-03 ladder |

`main` is 119 commits past SR-906's merge-base. `ifa.py` grew +548 lines in that
window (SR-836/SR-837 territory), and `test_openems_region.py` moved too — which is
what §1 is about.

---

## 1. Do this first: SR-906's 24/24 is stale, and `main` moved the goalposts

**SR-906 is textually clean — `git merge-tree` against `main` reports no
conflict — and semantically stale.** Do not merge it on the strength of the
green tick.

Two things landed on `main` while it sat, both aimed squarely at the one test
that SR-794 broke once already
(`test_solar_pad_ports_s21_phase_delay_matches_eps_eff`):

* **SR-559 tightened that test's gate from `rel=0.25` to `rel=0.05`** — 5× —
  after finding the +14 % τ excess was mostly a real defect: `+5V` was routed
  *on In2.Cu, the reference plane*, and the zone filler carved a clearance slot
  across this net's return path. Rerouting it moved measured τ
  **86.09 → 78.22 ps** against the same 75.36 ps prediction (+14 % → +3.79 %).
* **The solar board itself changed** as part of that fix, so the geometry the
  region plan crops is not the geometry SR-906 was measured on.

Now put that next to what SR-794 does to this exact plan:

| plan | main (as measured 08-04) | with SR-794 |
|---|---|---|
| corridor + `ref_layer` | 1 746 360 cells, 210/154/54 lines | 1 088 370, **145/139**/54 |

SR-794 makes that corridor mesh **coarser**, and SR-559 left only 24 % of headroom
over a measured 3.79 % — margin against drift, not against a mesh change. A
coarser mesh under the return-path launch is precisely where τ moves. It may
well still pass; the point is that **nothing currently on record says so.**

**Done means:** rebase SR-906 onto `main`, re-run `pytest -m openems`, and get
24/24 *against the 5 % gate on the new board*. If τ lands outside 5 %, that is
not a gate to widen — SR-559 earned that number, and the honest read would be that
SR-794's coarsening is not acceptable on the corridor plan and SR-872 has to come
first.

⚠ `mergeable=UNKNOWN` on SR-906 is GitHub failing to recompute, **not** a
conflict — merge-tree is clean. Don't rebase to "fix" a conflict that isn't
there; rebase because the verification needs redoing.

---

## 2. Ranked after that

| # | work | why | cost |
|---|---|---|---|
| **SR-872** | the CFL floor pass | SR-794 bounded the *sliver* merge and thereby handed the floor pass denser input, so its chains run longer and it collapses **harder** than before: base 92/79 in-plane lines against main's 333/198, corridor 145/139 against 210/154. **This is why it should come before SR-712's exporter, contrary to the 08-03 ladder** — fill geometry is dense line input by definition, so the exporter would be calibrated against the one pass that still coarsens silently. The issue carries the three properties a replacement must satisfy jointly, and the post-mortem of the one that satisfied only two. | large |
| **SR-712** | the exporter half — a forced-line policy for fills | Sketch + acceptance in the slice-2 doc §4. Not blocked on decimation (measured dead). Blocked on SR-872 in practice, not just in principle. | large |
| **SR-836** | meander-aware correction for `tune_ifa` | The quarter-wave law does not survive folding: arm **2.6×**, resonance **4 %**, product spread **58.2 %** vs the straight arm's 3.9 %. Wanted SR-837 first; SR-837 is now **closed**, so this is unblocked — but check what the +548 lines in `ifa.py` already did before re-deriving. | medium |
| **SR-593** | multi-pole Djordjevic dielectric loss | Every efficiency number in this arc is on a **lossless** substrate. A meander's higher Q concentrates current, so η_rad = 0.63 for the folded arm is an upper bound with more room under it than the straight arm's 0.88. | research |
| **SR-584** | chip antennas | SR-583's own caveat: for most products a vendor part plus its keepout beats a synthesized trace antenna. | medium |

---

## 3. `nightly-heavy` is red every night, and none of it is openEMS

`openems-solver` has been **green six nights running since SR-841 merged**, with
the count checked, not the tick: `24 passed, 9715 deselected in 1297.49s` on
2026-08-12. That lane is healthy. The workflow still reports `failure` nightly
because of two unrelated lanes, and it has now been **twelve nights since `main`
had a trustworthy heavy signal**:

* **`freerouting-bbox`** — real routing failures, not infrastructure:
  `test_bq25622_genuine` unconnected items (4, 4, 6 across three tests),
  `test_solar_charger::test_autoroute_end_to_end` failing at the route stage,
  and a clearance violation of **0.1490 mm against a 0.1500 mm netclass
  minimum** — a 1 µm miss, which smells like a rounding/epsilon question rather
  than a routing one.
* **`slow-regression (registry)`** — a wall of
  `test_registry_selects_recorded_combo` reds all of one shape: *"production
  selection is {...} but the recorded combo golden is {...} — selection changed;
  review + regen deliberately or fix"*, across `i2c_bidir_ports`,
  `opamp_differentiator`, `bus_with_third_consumer`, `lmr33630`,
  `signal_chain_3block`, `ltm4644` and more. Combo goldens stale against a
  changed selector, i.e. sch_gd's problem, not this arc's.
* **`slow-regression (remainder)`** — still **cancelled at its cap** every
  night. SR-810/PR SR-813 sharded this lane to stop exactly that; six days on, it
  did not take.

None of this belongs to the openEMS arc, but somebody should own it — there is
no issue tracking the twelve-night blackout, and `⚠ a test absent from a tree
reads as "green"` in any failure-list diff taken against these runs.

---

## 4. What this arc established

**A guarantee can depend on a bug.** The CFL floor's "no gap below the floor"
worked *because* the merge chain was unbounded. Bounding the chain silently
removed a floor two call sites away, and what caught it was a test that
rebuilt the grid and measured it — not a unit test of either function.

**"Satisfies both contracts" is not "does the same job".** The thinning
primitive met the floor's stated guarantee *and* the bound's, and was still
wrong, because the real requirement was never written down: keep a mesh line
*inside* every metal feature. Thinning keeps a run's first member where
averaging keeps its mean — 0.0 instead of 0.0145 — which puts the survivor
outside a thin polygon, so openEMS drops the metal
(`dropped_primitives` + `excitation_covered: False`).

**Fixing one pass can make the next one worse.** A local invariant improved and
the end-to-end mesh got coarser. Only whole-pipeline numbers showed it; every
per-function test was green.

**A script file in a scratchpad measures the wrong checkout.** `python
/tmp/probe.py` puts the *script's* directory on `sys.path[0]`, so the shared
venv's editable install wins and `import kicad_mcp` resolves to
`~/SilkRoute` — a third checkout on an unrelated branch. A
cross-tree A/B compared that tree to itself and reported "identical" **four
separate times**, which sent a diagnosis down the wrong path. Print
`module.__file__` in any cross-tree probe; use a heredoc or pytest, never a
file. (`feedback_file_scripts_hit_sibling_checkout`.)

**An issue's own blast radius is a hypothesis.** SR-794 named two failing region
tests and attributed both to the wrong one — the numbers reconciled, the labels
were swapped, and the two fixes were different (a stale threshold vs a planner
that cannot coarsen).

**Check whether a ladder has rungs.** `plan_region_mesh` logged fifteen
attempts and tried three distinct meshes: under `resolve_traces` the resolution
clamps to the finest trace on every λ rung, so the λ ladder is inert. The
attempt log looked like diligence and was mostly repetition.

**A cap has to be physics, not budget.** Given a floor ladder and an absurd
1 000-cell budget, the planner reported a **576-cell fit for a whole board
region** until the floor was clamped at the thinnest dielectric. A coarsening
knob with no physical ceiling will always find a way to "fit".

---

## 5. Corrections to the record

* **The SR-712 slice-2 doc's "all nine validated fixture meshes are
  bit-identical" is wrong as a general claim.** Across λ/50 at
  f_max ∈ {4, 5, 10} GHz it is **25 of 27**: `return_path_bridged@4GHz`
  (109 → 110 x-lines) and `via_transition@5GHz` (89 → 90) each gain one line.
  True at those fixtures' own simulation knobs; not true across a sweep.
  Corrected in `openems_794_merge_span_bound_2026-08-04.md`; the slice-2 doc
  itself still carries the original sentence and should be amended at source.
* **PR SR-839's kickoff never merged.** If its doc is still wanted on `main`,
  merge it alongside this one; otherwise close SR-839 in favour of this file.

---

## 6. Entry points

| path | what |
|---|---|
| `kicad_mcp/openems/mesh.py` | `merge_close_lines(max_span_mm=)` — bounded by default as of SR-794; the **floor call site** carries SR-872's pointer and the three properties a replacement needs |
| `kicad_mcp/openems/mesh.py` | `_COLLAPSE_MIN_LINES` / `_COLLAPSE_RATIO` + `merge_collapse_warnings` — the floor guard, already aimed at SR-872's pass |
| `kicad_mcp/openems/region.py` | `DEFAULT_MIN_GAP_FRAC_LADDER`, the thinnest-dielectric floor cap, `same_mesh_as_rung` |
| `kicad_mcp/openems/export.py` | pours still exported from their **outline** — SR-712's exporter half |
| `kicad_mcp/openems/ifa.py` | `meander_arm_mm`, `tune_ifa`, `_ifa_layout` — **+548 lines since 08-03; read before starting SR-836** |
| `kicad_mcp/openems/sparams.py` | `health_verdict` — gate on it before reading any S-parameter |
| `.github/workflows/nightly-heavy.yml` | `openems-solver` (green); `freerouting-bbox` + `slow-regression` (red 12 nights) |
| `design/openems_provisioning.md` | bindings + the `python -m pip` rule (SR-835) |

Solver tier: `pytest -m openems` — **24 tests, ~22 min on the CI runner**
(2:09:57 on a dev box carrying ~30 other pytest processes; wall time there is
contention, not the tier). Run it serially, never against another openEMS user.
