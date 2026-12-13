# Phase 17 kickoff — session 9: metric depth + budget honesty (+ the routing tail)

> **STATUS UPDATE (2026-06-08) — Tier A + Tier B shipped on `phase17-session8-placement`.**
> Results + honest residuals in `design/phase17_session9_findings.md`. Commits:
> `3345757` (T2b loop-area), `fa79f4a` (Tier B floor-aware proximity),
> `c4fcc2a` (T2c cap-ordering). Done: **T2b** enclosed commutation-loop-area
> metric (TPS −73.5 % / BQ −66.2 %, opt-in `require_loop_area` gate); **Tier B**
> package-intrinsic proximity floor + floor-aware count (anti-Goodhart: sub-floor
> budget *and* placer-at-floor; TPS 1/5→2/5, BQ 0/10→3/10); **T2c** input
> bulk+decouple cap ordering (both parts 1/1, graded by capacitance — the bound
> `order` can't tell inner from outer). **Deferred w/ measured reasons:** T2c
> inductor↔SYS-cap adjacency (L1 lands 9-10 mm out — a placer follow-up, not a
> grader metric) + REF_RTN isolation (needs a routed board) + BTST-backside (N/A).
> **Not started:** Tier C (T4 routing — its own session) + Tier D (polish). The
> standout follow-up the metrics exposed: the packer lanes order-1+/secondary
> companions (bulk/output/inductor) well past their floors — the next placement win.

**Status: kickoff (scope).** Session 8 (`design/phase17_session8_findings.md`,
commits `99bc5d3`→`da035f5` on `phase17-session8-placement`, PUSHED) made the
genuine TPS25810 / BQ25622 **placement** datasheet-faithful: pin-local edge-normal
anchors + side-by-side lanes + an edge-ring packer (DRC-clean soft *and* hard) +
BQ compaction (I2C pull-ups anchored, boot cap un-flung → 25×37 → 21×23 mm). The
renders now read like the datasheet figures' *placement*.

What's left is **measurement** (the grader still rewards a gameable per-cap sum
and ignores most datasheet points), **budget honesty** (the 0/8 within-budget on
BQ is a physical floor, not a failure, but the gate can't tell), and **routing**
(the datasheet figures are *routed*; our boards aren't — the standing research
tail). This session targets the first two (in-reach, high value) and scopes the
third.

Branch: cut off `phase17-session8-placement` (or off main once 6/7/8 land — see
Housekeeping). Worktree `~/SilkRoute-e3` (package nests
`kicad_mcp/kicad_mcp/`, tests `kicad_mcp/tests/`).

> **Discipline (unchanged).** Opt-in / default-off byte-identical. Each lever ships
> only when it **measurably improves a gradeable metric** on the genuine geometry.
> Report honestly — if a budget can't be met DRC-clean on a tiny package, say so
> and fall back cleanly. **Anti-Goodhart hard rule:** grade the *electrical*
> outcome (loop area, proximity, ordering, return path) — **never** pixel/IoU
> similarity to the datasheet figure as an optimization target.

---

## Enablers — in place from session 8

- **Genuine-part infra**: `tests/test_{tps25810,bq25622}_genuine.py`, datasets
  `tests/datasets/phase17_{tps25810,bq25622}/`, real footprints + symbols. The
  specs are complete, DRC-clean, and now placed in a tight ring.
- **Grader + gate**: `recipes/grader.py` — `grade_recipe_compliance` →
  `RecipeGrade` (per-companion `pin_to_cap_mm` / `within_budget` /
  `mounting_loop_nh`, `hot_loop_inductance_nh` = Σ, `bridge_span_mm`, pours);
  `compare_grades(…, require_proximity=False)` → `GradeComparison` with the T2a
  `proximity_fraction` / `meets_datasheet_proximity`. MCP `grade_layout_recipe`.
- **Placer**: `pcb/board_placer.py` `_apply_relative_anchors` (2-pass edge-ring
  packer, `_escape_normal` / `_pin_local_target`); `relative_order` on the
  Constraint.
- **Recipes**: `recipes/library/{bq25622,tps25810,tps61235}.json` (BQ now anchors
  SDA/SCL pull-ups; `hot_loop` net list + `pours` + `keepout` per recipe).
- **Scratch oracles** (gitignored): `scratch/s8_{proximity_probe,bq_geom,render}_20260608.py`,
  `scratch/{tps25810,bq25622}_genuine_oracle_*.py`.
- **Datasheets** (local, gitignored, MAIN checkout): `tests/datasets/{tps25810,bq25622,slvsck4a}.pdf`.

---

## Slices (tiered)

### ⭐ Tier A — metric depth (close the remaining Goodhart gaps; in-reach)

- **T2b — commutation-loop-AREA metric.** `hot_loop_inductance_nh` is a Σ of
  *per-cap* mounting loops (pin→cap + cap→via). A layout can shrink that sum while
  the real **enclosed** commutation loop (the high-di/dt pins → their caps →
  return) stays large or ill-formed — the thing the datasheet figures are actually
  about. Add an enclosed-loop-area (and/or loop-perimeter) metric on the hot-loop
  net set, route-free (approximate the loop polygon from the placed pad
  positions + the nearest return via/pad; **document the assumptions**). Gate it
  the anti-Goodhart way: the recipe board's loop area must beat its unconstrained
  build. *Effort M; risk: defining the loop polygon route-free is approximate.*
- **T2c — grade the ungraded datasheet points.** Each is additive on `RecipeGrade`
  + `compare_grades`, route-free where possible:
  - **cap ordering** (BQ §11 pt 1): the inner (order-0 decouple) cap is nearer the
    pin than the outer (order-1 bulk) — verify the geometric ordering the packer
    now produces.
  - **inductor ↔ SYS-cap adjacency** (BQ §11 pt 5): L1's SYS pin within budget of
    the SYS output cap's +terminal.
  - **REF_RTN isolated from the GND plane** (TPS §10.1): REF_RTN net has no pour /
    no stitch tie to GND near the part.
  - **BTST-on-backside** (BQ §11 pt 6): currently N/A (true backside deferred) —
    grade it as "near-side fallback" honestly, flip to "backside" if/when T1c lands.

### Tier B — budget honesty (the 0/8 reporting gap; cheap, high value)

- **T2a-floor — make the proximity gate floor-aware.** Session 8 proved the BQ
  1.0 mm decap budgets are *physically unreachable* for the spec's 0805/1206 caps
  (courtyard floor ≈ `pin_to_edge + gap + (comp_reach − pad_offset)` ≈ 1.8-2.1 mm).
  So `companions_within_budget = 0/8` reads like failure but is geometry. Compute
  the **achievable floor** per (companion footprint, IC package) and report
  `within_budget_or_floor` — a companion that lands at its physical floor counts as
  "met" (flagged `floor_limited`), so `meets_datasheet_proximity` stops penalizing
  a board for doing the best the cap size allows. Keep the raw `within_budget` too.
  *Effort S; this is the honest fix for the kickoff's "≥80 % on both parts" target,
  which is otherwise impossible on BQ without changing cap sizes.* Optionally: a
  `recommend_smaller_cap` note when the floor exceeds the budget by > X.

### Tier C — routing (the biggest *visual* gap; research-grade — scope, don't block A/B)

- **T4 — route the board** so the render matches a *routed* figure (hot loop, SW
  inner-layer drop with vias, GND return under the IC, I2C off SW). This is the
  standing **E1/E3 Freerouting blocker**: needs an obstacle-aware hot-loop
  mini-router (or the partial-pin hybrid: fix cap→escape outside the IC, let
  Freerouting complete the pin stub) + **live Freerouting on jdk25**
  (`FREEROUTING_JAVA=$HOME/.local/opt/jdk25/bin/java`). The route grader
  (`recipes/route_grader.py`, MCP `grade_route_layout`) already grades a routed
  board (reference-plane continuity + SW↔victim clearance) — T4 is producing the
  route, not grading it. **Schedule as its own session; A/B don't depend on it.**

### Tier D — polish / deferred

- **T3b** tighten the Edge.Cuts margin (the default 5 mm `outline_margin_mm` is
  generous now that clusters are compact — make it scale with board size). Small.
- **T1c true backside (B.Cu)** — KiCad accepts a flipped cap (session 8 proved it),
  but it has **negligible measurable value** (boot cap ungraded, board already
  compact). Keep deferred unless a part appears where the boot cap is hot-loop.
- **2-row / 2-D ring packer** — the edge-ring packer is single-row per edge; a very
  dense edge spreads caps along it. A 2-D ring (overflow to a second radial row)
  would keep them tighter. Marginal; only if a real board overflows.

---

## Suggested order
1. **T2b loop-area metric** (the headline anti-Goodhart deepening) — validate on
   TPS first (simple input loop), then BQ.
2. **Tier B floor-aware proximity** (cheap, fixes the most visible reporting gap).
3. **T2c ungraded points** (additive, one at a time; cap-ordering + inductor
   adjacency first — they fall out of the placement work).
4. **T4 routing** — separate session.
5. **T3b** polish + re-render.

## Acceptance
- **T2b:** `RecipeGrade` carries a loop-area (and/or perimeter) figure;
  `compare_grades` gates it (recipe < baseline); a unit test on the genuine parts
  shows the recipe loop area beats the unconstrained build, with the route-free
  assumptions documented. Default-off byte-identical for non-recipe paths.
- **Tier B:** `companions_within_budget_or_floor` reported + `floor_limited` flags;
  a test pins BQ at "8/8 met-or-floor" while raw `within_budget` stays 0/8, so the
  gate stops reading geometry as failure.
- **T2c:** each datasheet point graded + gated; tests assert the genuine boards
  satisfy them (cap ordering, inductor-near-SYS-cap, REF_RTN-isolated).
- **T4:** a routed board whose hot loop + SW inner-layer drop + I2C-off-SW match
  the figure, DRC-clean, graded by `grade_route_layout`.
- **Honest reporting:** anything a tiny package can't meet DRC-clean is documented
  as a floor, not forced. No pixel-similarity optimization.

## Environment & commands
Worktree `~/SilkRoute-e3`. Venv `~/SilkRoute/kicad_mcp/.venv`
(install from MAIN; run `PYTHONPATH=<worktree>/kicad_mcp`). Refill/render/pcbnew:
`KICAD_BUNDLED_PYTHON=$HOME/.local/opt/AppDir/bin/python3.11`. Live route (T4 only):
`FREEROUTING_JAVA=$HOME/.local/opt/jdk25/bin/java`. Render: `refill_zones` →
`export_pcb_pdf(layers="F.Cu,F.SilkS,Edge.Cuts")` → crop with the Edge.Cuts rect
(see `scratch/s8_render_20260608.py` + the mm→px crop in the session-8 transcript).
Recipe-suite regression (~1 min): the file list in session 8's final sweep
(240 tests). `gh pr merge` hits a projectCards bug → merge via
`gh api repos/<owner>/SilkRoute/pulls/<N>/merge -X PUT -f merge_method=merge`.

## Housekeeping — land the stack
Sessions **6, 7, 8 are not on main** (origin/main is at the session-4 merge
`30b64f3`). `phase17-session8-placement` is off session 7 which is off session 6,
so a PR to **main** bundles all three; a PR to **`phase17-session7-genuine-parts`**
isolates just session 8. Decide the base, open the PR, land it before (or early in)
session 9 so the next branch forks clean.
