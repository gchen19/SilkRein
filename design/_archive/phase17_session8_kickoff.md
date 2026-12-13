# Phase 17 kickoff — session 8: datasheet-faithful placement (close the render↔datasheet gap)

**Status: kickoff (scope).** Session 7 (`design/phase17_session7_findings.md`, commits
`d942377`/`d5330ca`/`0c6259c` on `phase17-session7-genuine-parts`) graded the TPS25810 +
BQ25622 recipes on their genuine parts and they **pass their electrical grades** — but the
rendered boards **do not look like the datasheet layout**. The diagnosis (with measured
evidence) is in **`design/phase17_placement_fidelity_scope_20260608.md`** (commit
`fdc860a`) — **read it first**; this kickoff is the actionable handoff.

**The one-line problem.** `grade_recipe_compliance` reports
`companions_within_budget = 0/5` (TPS25810) and `0/8` (BQ25622) — **every** companion
lands *outside* its datasheet `max_dist_mm` budget (soft *and* hard anchors), the BTST boot
cap is never placed (flung ~19 mm), rotations are arbitrary, the board is oversized, and
nothing is routed. The acceptance gate passes anyway because it ignores `within_budget`.

Branch: cut off `phase17-session7-genuine-parts` (or off main once session 6/7 merge).
Worktree `~/SilkRoute-e3`.

> **Discipline (unchanged).** Opt-in / default-off byte-identical. Each lever ships only
> when it **measurably improves a gradeable metric** on the genuine geometry. Report
> honestly — if a fix can't meet a budget on a tiny package, say so and fall back cleanly.
> **Anti-Goodhart hard rule (§4 of the scope):** enforce the datasheet's *electrical*
> placement constraints (proximity, ordering, loop area, backside boot). **Never** grade
> pixel/IoU similarity to the datasheet figure as an optimization target — a figure
> comparison is allowed only as a non-optimized sanity check.

---

## Enablers — already in place from session 7

- **Genuine-part test infra** (vendored real footprints + symbols, registration helpers):
  `tests/test_tps25810_genuine.py`, `tests/test_bq25622_genuine.py`, and the datasets
  `tests/datasets/phase17_{tps25810,bq25622}/`. Reuse their `_spec()` / `_register()` /
  `LIB_SYMBOLS` — the specs are complete, electrically-valid, DRC-clean today.
- **Graders, route-free + shipped:** `grade_recipe_compliance` already computes
  per-companion `pin_to_cap_mm`, `within_budget`, `companions_within_budget/with_budget`,
  `bridge_span_mm`, `hot_loop_inductance_nh`. The numbers are *there* — the gate just
  doesn't use proximity (that's slice T2a).
- **Datasheets** (local, gitignored, MAIN checkout): `kicad_mcp/tests/datasets/
  {tps25810,bq25622}.pdf`. TPS §10.1 and BQ §11.1 (8-point ordered list) are transcribed in
  the scope doc §2.
- **Scratch oracles (gitignored)** that reproduce the 0/N numbers + soft/hard comparison:
  `scratch/{tps25810_genuine_oracle_20260607,bq25622_genuine_oracle_20260608,
  bq25622_grades_20260608}.py`.

Key code sites (from the diagnosis): the relative-anchor placement
(`kicad_mcp/authoring/pcb/board_placer.py`, the `_place_relative…` pass and `push =
ic_reach + gap + comp_reach`); the `side=="opposite"` skip at **`board_placer.py:565`**; the
gate `compare_grades.beats_baseline = inductance_improved and pours_improved` in
`kicad_mcp/authoring/recipes/grader.py`.

---

## Slices (tiered; full effort/risk table in the scope doc §5)

### ⭐ T2a — gate on proximity FIRST (cheap; makes the gap regressible)
Add datasheet proximity to the acceptance so "looks wrong" becomes a measured, gated
signal **before** changing the placer. Either fold `within_budget` (a target fraction,
e.g. ≥80%) into `compare_grades.beats_baseline`, or add a separate
`meets_datasheet_proximity` field + acceptance. **Stage behind a flag** — current recipes
sit at 0/N and would go red, which is the point, but shouldn't break the existing suite
until T1 lands. Accept: the grader reports `k/N` and a gated `meets_datasheet_proximity`;
a unit test pins TPS/BQ at their current (failing) ratio so T1's improvement is visible.

### T1 — placement fidelity (the core; flips T2a green)
- **T1a — pin-local anchor.** Place a companion at the **pin escape point** with its body
  clearing only the *adjacent pads* (a local clearance check), not the full IC courtyard,
  so ≤1 mm budgets are reachable. Fall back to the courtyard-edge anchor if it can't fit
  DRC-clean (tiny 0.4 mm-pitch packages). *This is the highest-leverage change.*
- **T1b — radial cap stacking by `order`.** CPMID1 (order 0) nearest the pin, CPMID2
  (order 1) collinear just beyond — realize the recipe's `order:` geometrically
  (BQ §11 pt 1). Cap-to-cap clearance checked.
- **T1c — backside placement for `side="opposite"`.** Flip BTST boot to B.Cu under the
  SW/BTST pins + vias (BQ §11 pt 6); removes the 19 mm outlier. Currently skipped at
  `board_placer.py:565`.
- **T1d — datasheet placement mode.** Pin the hot-loop-critical companions hard and let the
  rest of the board legalize around them (a `build_project` / compiler flag), so soft-anchor
  drift doesn't pull caps off-pin.

### T3 — cosmetics (after T1; mostly falls out of it)
- **T3a** snap companion rotations to 0/90/180/270 in tidy rows (only sane once T1a places
  caps pin-local). **T3b** tighten the board outline to the placed cluster.

### T2b/T2c — deepen the metric (reward the *arrangement*, not just proximity)
- **T2b** commutation-loop-**area** metric (enclosed loop of hot-loop pins + caps + return),
  not the per-cap mounting-loop sum. **T2c** grade the ungraded datasheet points: cap
  ordering, inductor↔SYS-cap adjacency, BTST-backside, REF_RTN-isolated-from-GND.

### T4 — routing (DEFERRED / research-grade; do NOT block T1–T3 on it)
Route the board so the render shows the actual hot loop / SW inner-layer drop / GND return
/ I2C-off-SW — the only thing that makes the render match a *routed* figure. This is the
standing **E1/E3 freerouting blocker** (obstacle-aware hot-loop router or partial-pin
hybrid + live Freerouting jdk25). Schedule separately.

---

## Suggested order
1. **T2a** (1–2 h) — gate on proximity behind a flag; lock the current 0/N as a baseline.
2. **T1a + T1b + T1d** — the core placement fix; validate on **TPS25810 first** (simpler,
   no SW node), then BQ25622. Re-run the session-7 tests + re-render.
3. **T1c** — backside boot cap (self-contained).
4. **T3** cosmetics + re-render for PR evidence.
5. **T2b/T2c** — deepen the metric.
6. **T4** routing — separate session.

## Acceptance
- **T2a:** grader reports `companions_within_budget = k/N` and a gated
  `meets_datasheet_proximity`; unit test pins the baseline.
- **T1:** `within_budget` goes from `0/N` to **≥⌈0.8·N⌉** on **both** genuine parts,
  **DRC error-clean**, byte-identical for non-recipe / default-off paths, re-rendered
  (date-stamped `renders/…`, crops to `design/renders/…`) and **eyeballed** — caps now hug
  their pins in clean rows.
- **T1c:** BTST cap on B.Cu under SW/BTST with connecting vias.
- **T2b/T2c:** new metrics move in the right direction on the genuine boards; default-off.
- **Honest reporting:** if a budget can't be met DRC-clean on the tiny package, document the
  floor (like session 7's ~3 mm between-pins courtyard floor) — don't force it.

## Environment & commands
Worktree `~/SilkRoute-e3`. Venv `~/SilkRoute/kicad_mcp/.venv`
(install from MAIN; run `PYTHONPATH=<worktree>/kicad_mcp`). Refill/render/pcbnew:
`KICAD_BUNDLED_PYTHON=$HOME/.local/opt/AppDir/bin/python3.11`. Live route (T4 only):
`FREEROUTING_JAVA=$HOME/.local/opt/jdk25/bin/java`. Render: `refill_zones` →
`export_pcb_pdf(layers="F.Cu,F.SilkS,Edge.Cuts")` → `pdftoppm -r 1200 -x … -W … -H …`
(re-tune the crop per board — the ~3 mm packages used `-x 6300 -y 3950 -W 1400 -H 2000` for
BQ, `-x 6300 -y 4350 -W 1500 -H 1400` for TPS). Recipe-suite regression (fast, ~1 min):
the 18-file list in session 7's final sweep (192 tests). `gh pr merge` hits a projectCards
bug → merge via `gh api repos/<owner>/SilkRoute/pulls/<N>/merge -X PUT -f merge_method=merge`.
