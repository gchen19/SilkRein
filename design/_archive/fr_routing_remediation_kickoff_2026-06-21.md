# Next-session kickoff — FR 2.2.4 routing remediation

The route-verification gate
(`design/routability_capstone_recheck_result_2026-06-21.md`) cleared the
`place_intent` default flip but surfaced **4 FR-2.2.4 router-side failures** that
leave real connectivity gaps. Per the end-goal bar (datasheet-equivalent = *all
connected*; honest floors are instruments, not the finish line), these are the
focus. They are **not** placement regressions — proven in the gate result.

Branch: `pcb-pipeline-dev @ 5e2e729`. Coordinate with the KRT/FR thread
(`design/krt_autorouter_strategy_2026-06-20.md`); another agent owns KRT.

## The two failure modes (precise)

### A. FR-internal NPE crash — dense full-board routes
solar_charger (115 parts) and bq25622 6-layer. FR dies mid-pass and returns
nothing (`route None`):
```
java.lang.NullPointerException: Cannot load from object array because
  "to_trace_entries" is null
  at app.freerouting.board.ShapeSearchTree.merge_entries_in_front(:175)
  at app.freerouting.board.PolylineTrace.combine_at_start / normalize
  at app.freerouting.autoroute.BatchAutorouter.autoroute_pass(:451)
```
Tests: `test_solar_charger::test_autoroute_end_to_end`,
`test_bq25622_genuine::test_genuine_6layer_board_wires_up`.
solar_charger result line: `pass #1 ... score 802 (326 unrouted)` then crash.

### B. Silent incomplete route — tps61235 recipe (2-layer boost, RWL package)
FR returns `ok=True` but leaves **VOUT at 0 segments** (and SW 0–1) while
VIN/GND route fine. Tests: `test_route_grader::test_recipe_route_beats_baseline_live`,
`test_wide_traces::...`. Width-independent (settled: not the conductor-widening).

## What the diagnostics already say (run this session)
`diagnose_routability` (KRT, ~1–2 s, read-only) **is available** here (submodule
`e012c11`; no `KICAD_ROUTING_TOOLS_DIR` needed). On the built tps61235 recipe
board (`/tmp/widen_probe/wide/tps61235.kicad_pcb`):
- `summary: placement_bound_nets=0, congestion_nets=0`; KRT `routed_nets=['CC','VIN']`,
  residual = VIN's `L1.1` pad, `blocker_kind=unknown`, `placement_bound=false`.
- **Reading:** neither FR nor KRT cleanly routes this dense board, and KRT
  classifies the residual as *unknown* — **not placement-bound**. So failure mode
  B is genuine router difficulty on the geometry, **not** a placement gap a
  placement↔routing loop would fix. (Good to know before reaching for P0.)

## Levers, cheapest first
1. **Characterize/repro the NPE.** Is `to_trace_entries is null` triggered by a
   specific input (a via/fixed-wiring fragment, a zone, pass count)? Cheap probes:
   route solar_charger with `passes=1` vs `5`; route with fixed-wiring/return-vias
   stripped; route the un-augmented DSN. Reuse the DSN-bisection method from
   `scratch/stall_diag_20260609/` (it isolated FR behavior to DSN regions before).
   If a single injected element triggers it → we have a workaround + an upstream bug
   report.
2. **Cooperative routing** (`autorouter/cooperative.py::cooperative_route`).
   Already built: FR routes the bulk → KRT diagnoses residuals → KRT finishes the
   `finish`-classified nets with FR copper locked; `needs_placement` nets are
   returned, not closed. Measure whether it closes B (tps61235 SW/VOUT) and
   survives A (does it crash the same way, or route partial-then-finish?). This is
   the most likely near-term win for B.
3. **FR version.** 2.1.0 is **not** a clean fallback (dies at `export_dsn` — our
   augmented DSN). Options: try an intermediate FR 2.2.x build for the NPE; or file
   upstream with the solar_charger repro (the stack is clean and deterministic).
   `FREEROUTING_JAR` overrides the auto-resolved 2.2.4 (per `silkroute-machine` skill).
4. **DSN-augmentation audit.** If (1) implicates our injected SI/clearance rules or
   strategic copper, prune/condition them for the boards that crash.

## Honesty constraint
Do **not** bless A/B as goldens or relax the floors — a route leaving nets
unconnected is a real (router) regression. If FR genuinely cannot and KRT cannot
either (as the tps61235 probe hints), the legitimate outcome is a *documented*
router-capability limit + the cooperative path as the production answer — not a
lowered assertion. See `feedback datasheet_equivalence_is_the_bar`.

## Toolchain (silkroute-machine skill)
- venv: `kicad_mcp/.venv/bin/python`; `export FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java`.
- Parallel routes are temp-isolated & safe; **bound concurrency**:
  `pytest -m freerouting -n 8 --dist=loadfile` (~5–8 min vs 36 serial). Leave cores
  for a possible second session.
- Eyeball routed copper: `python scripts/review_board.py <routed.kicad_pcb>` →
  `renders/pcb/<date>/<label>/`.

## SESSION 1 PROGRESS (2026-06-21, after kickoff)
Investigated both modes; the picture sharpened materially.

**Cooperative routing on tps61235 = NEGATIVE.** `cooperative_route` on the built
bare-recipe board: FR residual `[GND, VOUT, SW, VIN]`; KRT classified VOUT/SW
"routable" (finish), GND/VIN placement-bound; **KRT-finish closed 0 nets**
(`closed: []`). KRT cannot finish VOUT/SW either, even with FR copper locked. So
cooperative is not the mode-B fix.

**Mode B root cause = bare-recipe build has no routing provisions, not an FR-only
bug.** Eyeballed (`renders/pcb/2026-06-21/tps61235-spec-{placement,routed}/`):
placement is **DRC-legal, 0 errors, no courtyard overlaps** (the build-time
overlap warning is the *schematic* audit, not the PCB). FR lays copper tightly
around U1 (VIN/GND/hot-loop) but the wide **VOUT (0.6mm) → right-side 22µF caps**
and **SW (0.4mm) → L1** never escape the fine-pitch RWL package. The contrast is
decisive: the curated `tps61235_2layer` recipe (which **passed** the gate) carries
`local_power_pours` (VOUT/VIN realized as copper *islands*, not routed traces) +
`intent_ref`/`datasheet_ref`, and its test pre-routes the SW escape. The bare
`tps61235` recipe (route_grader, wide_traces) has **none** — `local_power_pours:
None`, no escapes — so FR must route wide power nets as bare traces through
congestion, and fails. Both mode-B tests just `build_project + autoroute`.

**Mode A stays FR-engine.** solar_charger injects no fixed wiring yet crashes →
FR's own routing on a 115-part board. Cooperative won't help (FR crashes in
stage 1). Upstream/workaround territory.

### Remediation directions (revised, within-our-control first)
1. **Mode B — emit routing provisions in the bare build path.** Mirror the
   curated recipe: auto-emit `local_power_pours` for wide power nets (VOUT/VIN)
   and/or escape stubs for wide pins on fine-pitch packages, so FR isn't asked to
   thread 0.6/0.4mm traces out of a VQFN-HR. This is robust to FR version and the
   gate already proves the curated path routes. (Reuse the genuine board's
   `local_power_pours` + the `generate_*`/strategic-copper escape machinery.)
   Alternatively the K1 dogbone-fanout prepass (router-eval thread) for the
   fine-pitch escape.
2. **Mode A — upstream report + version triage.** File the deterministic
   `to_trace_entries` NPE with the solar_charger repro. Try an FR 2.2.x build
   between the capstone-era FR and 2.2.4. Note 2.1.0 is DSN-incompatible now
   (dies at `export_dsn`), so a clean older-FR A/B needs the DSN export made
   2.1.0-compatible first.
3. **NOT the fix:** cooperative routing (tested, closed 0); the placement↔routing
   loop (mode B is escape-bound, not placement-overlap-bound — placement is
   DRC-legal); blessing floors.

### Open question to settle next
Did route_grader/wide_traces ever pass, and on which FR? They were authored
phase17 (`66f2ca5`/`8f22ab1`). If they passed on an older FR, mode B is partly an
FR regression *and* a missing-provisions gap; if they never passed, they are
aspirational fixtures for the bare path. A `main`-era FR route would settle it,
but needs the DSN/FR-version compat above.

## SESSION 2 — MODE B SHIPPED (2026-06-21, commit f1710ce PUSHED)
Implemented the mode-B fix. The targeted-escape approach (validated in session 1
by stamping `generate_sw_escape` → SW routed at 0.4mm) was generalized:
- **`generate_wide_net_escapes`** (`recipes/hot_loop.py`) — one targeted `(type
  fix)` dogleg per recipe `wide_net`, from the wide net's IC pad to its nearest
  companion, at the recipe width. Same proven shape as the SW escape; graceful
  skip for unresolvable nets.
- **`build_project(..., wide_net_escapes=False)`** flag + `_stamp_recipe_wide_net_escapes`,
  same off-by-default recipe-stamper family as `wide_net_vias`/`return_vias`/
  `pin_escape_stubs`. Default byte-identical (verified: stamped key absent when off,
  count 2 when on). Reported as `layout_recipes.wide_net_escapes_stamped`.
- Tests: `route_grader` + `wide_traces` build with the flag; `wide_traces`' narrow
  variant declares the nets at 0.2mm (faithful "no widening") so it escapes+routes
  for the comparison.

**Result:** SW routes at 0.4mm, **VOUT at 0.6mm** (was 0). All 4 freerouting mode-B
tests pass (`wide_traces`, `route_grader` live, + `tps61235_2layer` floor-0/1
confirm `generate_sw_escape` untouched). Regression: 98 non-freerouting tests green
(solar_charger regression, bq genuine, placement suite, strategic copper, datasheet
extraction). **2 of the 4 gate failures resolved.**

Remaining = **mode A** only (the `to_trace_entries` NPE on solar_charger + bq
6-layer): upstream FR report + version triage, out of our code.

## Adjacent (not this focus, noted)
- P0 placement↔routing loop is still the headline *structural* unlock, but the
  tps61235 probe shows B is router-bound not placement-bound, so the loop is not
  the fix for these 4. Revisit P0 once routing is healthy.
- Corpus is thin (3 golds, 1 auto-extracted recipe) — separate P1 thread.
