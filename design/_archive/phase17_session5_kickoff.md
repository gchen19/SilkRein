# Phase 17 kickoff — session 5 (after session 4)

**Status: kickoff (handoff).** Session 4 closed **four** of the five session-4 items
(C0, C1, C2-slice-1, C4) — all committed and **pushed** to
`origin/phase17-session4-kickoff` (`b95506f` → `39433ee`). This hands off what's
left. Read the per-item findings docs (linked below) before reopening any thread.

Branch: `phase17-session4-kickoff` (worktree `~/SilkRoute-e3`). The next
session can keep working on it or cut a fresh branch off it.

> **Discipline (unchanged).** Opt-in / default-off byte-identical. Ships only when it
> **measurably beats the unconstrained build** on a *gradeable* metric. The grader
> precedes the lever. A proxy that doesn't move the oracle is dead.

---

## What session 4 shipped (done — context, not work)

| Item | Commit | One-liner |
|---|---|---|
| **C0** footprint fidelity | `8f22ab1` | Grade the TPS61235 recipe on the **genuine part** — real `RWL0009A` footprint + real `TPS61235PRWLR` symbol (QFN9P_ROOMY deleted as invalid); `symbol_lib` now parses one-line UltraLibrarian pins. Findings: `phase17_c0_footprint_revalidation.md`. |
| **C1** determinism (SR-41) | `b94c720`+`f929600` | `build_sch` byte-identical across `PYTHONHASHSEED` via a **nearest-consumer** decoupler snap (deterministic *and* shortest-stub) — solar stays LETHAL 0, sch_gd untouched, no corpus re-baseline. Regression test added. Findings: `phase17_c1_determinism_findings.md`. |
| **C2** T5a coupling grader | `f2d2c1e` | **Slice 1** — the DC transfer-impedance ground-coupling grader (`recipes/coupling_grader.py`); split→0 ≪ solid→>0. The metric T5a was deferred for lacking. |
| **C4** recipe breadth | `39433ee` | **TPS25810** USB-C recipe (`library/tps25810.json`) — a power *switch* (input hot loop), and the **edge-adjacent REF/REF_RTN between-pins (T5b) showcase** the diagonal RWL0009A couldn't give. Binder extended for resistor companions. |

⚠ **Scratch oracles live only in this worktree** (`scratch/` is gitignored): the C1
determinism oracle `scratch/c1_repro_20260607.py` (builds a corpus fixture under
several seeds + UUID-normalized diff — invaluable for any further placement-determinism
work) and the C0 re-grade `scratch/c0_refootprint_regrade_20260607.py`. Copy them out
if you reset the worktree.

---

## C3 — T3 whole-board DRC-clean (close the FR-stochastic tail) · **the only untouched session-4 item**

The forced loop ships and beats the free route deterministically, but Freerouting
intermittently leaves a sub-µm clearance miss on an **unrelated** net (a VIN track
grazing the switch pad at 0.1989 vs 0.200 mm) — the cramped real-RWL routing tail, not
the forced loop. Make the *whole* board reproducibly DRC-clean: try a **deterministic
FR seed**, **more passes**, or a **cheap post-route DRC-repair nudge** (find the sub-µm
clearance violations, nudge the offending track off the pad). The `freerouting`-marked
test `test_force_path_return_vias.py::test_forced_loop_ships_and_beats_free_route` is
the oracle (now on the real footprint per C0).

**Caveats for whoever takes this:** live Freerouting needs `FREEROUTING_JAVA=$HOME/.local/
opt/jdk25/bin/java` (present). Each route is **~7 min and stochastic**, so iterating on an
intermittent failure is slow and noisy — budget for it, and prefer a *deterministic*
mechanism (seed or post-route repair) over "more passes" so the fix is verifiable. **Risk:
medium.**

---

## C2 — T5a split-GND lever, slices b–d (the grader exists; build the rest)

Slice 1 (the coupling grader) shipped. The remaining slices realize and grade the
actual lever:

- **(b) Split-copper `PourSpec` modeling.** Emit **two GND regions on one net** + a
  single-point tie (one via/bridge at a declared location) + a keep-apart rule between
  the two regions. Today a net gets one pour outline and `_emit_pour_specs` keys zones
  by `(net, layer)` — this is new machinery. (This is also what TPS25810's "REF_RTN
  isolated from the GND plane" would want — see C4.)
- **(c) A fixture** where the split is demonstrable — the analog parts (FB/CC, or
  TPS25810's REF/REF_RTN side) clustered physically apart from the power caps so the two
  regions are distinct. solar_charger U3 or a purpose-built split-ground fixture.
- **(d) Bind T5a to the recipe** + a beats-baseline acceptance gate: build a split board
  and a solid-plane baseline, grade both with `grade_ground_coupling`, assert
  `compare_coupling(split, solid).isolation_improved`. The grader + `compare_coupling`
  gate are ready in `recipes/coupling_grader.py`. Full scope:
  `phase17_t5a_agnd_pgnd_split_deferred.md` (the "coupling grader" bullet is now ✅).
  **Risk: medium-high** (new pour machinery).

---

## C1 follow-up — remove the conftest `PYTHONHASHSEED` pin (SR-41 secondary acceptance)

`build_sch` is now deterministic, but `tests/conftest.py` still re-execs to pin
`PYTHONHASHSEED=0` for the whole suite. The placement reason is gone; the only thing
blocking removal is that a global removal also runs the **sch_gd scorecard/scaffold
selector** under random seeds — its own potential hash-order is a *separate* concern.
**To close it:** run the scorecard + scaffold (`test_sch_gd_scorecard.py`,
`test_sch_gd_scaffold.py`, ~10 min) under a couple of non-zero seeds; if green, delete
the conftest re-exec and re-verify the previously-flaky tests + `test_build_sch_determinism`.
If the selector turns out seed-sensitive, that's a new (separate) determinism slice.
**Risk: low-medium.**

---

## Wishlist (don't block) — carried from session 4
- **Keep-out-aware pour outlines** — cut island/plane rectangles back around the switcher
  keep-out / foreign nets for cleaner SW/VOUT islands.
- **openEMS validation** — field-solve the island DC-spreading + loop-inductance + the new
  *coupling* proxies on a handful of cases (openEMS not installed here).

## Suggested sequencing
**C1-follow-up (conftest pin) first** — cheap, finishes SR-41. Then **C3** (bounded, but slow
FR) or **C2 b–d** (the research headline, larger). C2 b–d is the highest-value but biggest
build; C3 is the most self-contained remaining feature.

## Environment & commands
Worktree: `~/SilkRoute-e3`. Venv: `~/SilkRoute/kicad_mcp/.venv`
(install is from the MAIN checkout — always run with `PYTHONPATH=<worktree>/kicad_mcp` and
from the worktree). Tests are pinned deterministic via `tests/conftest.py`
(`PYTHONHASHSEED=0`, re-exec); pass an explicit `PYTHONHASHSEED` to reproduce a layout.
Live route: `FREEROUTING_JAVA=$HOME/.local/opt/jdk25/bin/java`,
`KICAD_BUNDLED_PYTHON=$HOME/.local/opt/AppDir/bin/python3.11`. Zone refill / pcbnew ground
truth: the AppDir python. `gh pr merge` hits a projectCards bug — merge via
`gh api repos/{owner}/{repo}/pulls/<N>/merge -X PUT -f merge_method=merge`. TPS25810
datasheet: `kicad_mcp/tests/datasets/tps25810.pdf` (MAIN checkout, not committed).

**Pre-existing failures on this branch (NOT from session-4 work, env/`FileNotFoundError`):**
`test_authoring_hierarchical.py` (~10) and two solar_charger sch_gd tests
(`test_directional_labels::test_solar_charger_label_body_overlap_drop`,
`test_trace_solver_detour::test_solar_charger_no_collision_fallback`) — confirmed failing on
`b95506f`. Don't chase them as regressions.
