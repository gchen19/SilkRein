# Phase 17 kickoff — session 3 (what's left after T1/T2/T4)

**Status: kickoff (design only).** Written after **PR SR-39** (T1 copper-island pours +
T2 SW inner-layer via array + T4 roomy fixture) — branch `phase17-t1-pours`, off
`main` @ `d8f2183`. This scopes the threads PR SR-39 left open, plus the follow-ups
that session surfaced.

Read first, in order:
1. `design/phase17_datasheet_match_kickoff.md` — the T1–T6 thread map (the parent).
2. `design/phase17_scope.md` / `design/phase17_followup_kickoff.md` — the D/E as-built map.
3. This doc.

The worked fixtures: **TPS61235 boost** on the real `RWL0009A` VQFN-9
(`tests/datasets/phase17_tps61235/`) and the new relaxed-pitch **`QFN9P_ROOMY`**
(`tests/datasets/phase17_roomy_boost/`) — the same `tps61235` recipe binds both.

> **Discipline (unchanged).** Every lever opt-in / default-off byte-identical.
> Nothing ships on "looks like the figure" — it ships when it **measurably beats
> the unconstrained build** on a *gradeable* metric (`recipes.grade_recipe_compliance`
> placement tier, `recipes.grade_pour_compliance` pour tier, `recipes.route_grader`
> route tier). Add the grader before the lever. Validate geometry against pcbnew;
> don't assert FR-stochastic numbers.

---

## What PR SR-39 added (build on, don't rebuild)

- **Shaped-island pours** — `PourSpec.shape ∈ {plane, island}` + `margin_mm`;
  `pcb_writer._emit_pour_specs(circuit=)` bounds an island to its net's pads + margin.
  `(island_removal_mode 0)` on all zones.
- **SW → second inner layer (T2)** — compiler realizes `wide_net.inner_layer`
  (F.Cu + In2 island pair + `CompiledRecipes.wide_via_specs`); `recipes.generate_wide_net_vias`
  drops a DRC-filtered via array (one via per net pad). Lands DRC-clean on both fixtures.
- **Pour grader** — `recipes/pour_grader.py grade_pour_compliance(pcb, bound, circuit)`:
  DC current-spreading R (IC pin→companions through the islands+vias) vs the equivalent
  trace. VOUT ~6×, SW ~11–12×. Folded into the `grade_layout_recipe` MCP tool.
- **Pad-rotation fix** — `_net_pad_world_positions` now uses KiCad's y-down `R(-frot)`
  (matches `_parse_pads`/pcbnew). ⚠ See **F1** below — `footprint_geom` itself is *not*
  fixed.

**Findings to carry forward:**
- A VOUT *output* island's plane cap is **anti-resonant** with the bulk output caps
  (raises high-freq PDN |Z|). Output islands are current-handling/thermal, **not**
  decoupling. Graded by DC spreading; AC anti-resonance reported as a caveat.
- "T2 is fixture-bound on RWL0009A" was a **false** mid-session call (an artifact of
  midpoint via placement + the rotation bug). The lever is not footprint-bound.
- SW vias are a **post-build force-path step** (like return vias): `build_project`
  emits the islands; `generate_wide_net_vias` + `stamp_fixed_wiring` completes the
  inner-layer path. The In2 SW island is empty until the vias are stamped.

---

## Threads, in priority order

### T6 — `grade_route_layout` MCP tool · trivial · do first
**Why.** The route grader (E3, `recipes/route_grader.py`: `grade_route_compliance` +
`compare_route_grades`) ships but is only reachable from Python. Mirror the placement
`grade_layout_recipe` MCP tool.
**Do.** Add a `grade_route_layout(routed_pcb, spec, recipe, baseline_routed_pcb=)` tool
in `server.py`: `parse_spec` → `bind_recipe` → `grade_route_compliance` per IC, +
`compare_route_grades` when a baseline is given. Return `{ok, grades, comparison?}`.
**Oracle.** A unit test that the tool returns the same numbers as the Python API on a
committed routed fixture (`tests/datasets/phase17_tps61235/recipe.routed.kicad_pcb`).
**Risk:** none. ~30 lines + 1 test.

### F1 — pad-rotation audit of `footprint_geom.pad_world_positions` · medium · correctness
**Why.** PR SR-39 fixed the *island* helper (`_net_pad_world_positions`) to `R(-frot)`,
but `footprint_geom.pad_world_positions` / `courtyard_half_extents` still rotate **CCW
(`R(+frot)`)**. `_parse_pads` (verified vs pcbnew, e.g. `RWL0009A`/`1206` at 90°) uses
`R(-frot)`. So the **placer's** model of where rotated-part pads/courtyards land is
y-mirrored from reality — a latent bug that could mis-place or mis-courtyard rotated
parts (it surfaced as the T2 island miss; the placer may paper over it because
courtyards are near-symmetric).
**Do.** Compare `footprint_geom.pad_world_positions` to `analysis.pdn._parse_pads` for
a part at 0/90/180/270° (assert equality). If they disagree, fix `footprint_geom` to
`R(-frot)` and re-run the placer corpus (watch the cascade/HPWL + DRC oracle — this is
load-bearing for placement). If the placer is self-consistent and a broad fix regresses,
scope a narrower correction + document.
**Oracle.** `pad_world_positions == _parse_pads` for rotated parts; placer corpus DRC
no worse. **Risk: medium** (shared helper; the minefield CLAUDE.md/LIMITATIONS warn about).

### F2 — fold the SW via array into the recipe build path · small
**Why.** Today `build_project(layout_recipes=…)` emits the SW F.Cu+In2 islands but
*not* the bridging vias (a separate `generate_wide_net_vias` + stamp). So the shipped
guide board has an empty In2 SW island until a second step runs — a usage cliff.
**Do.** Either (a) a `build_project(..., stamp_wide_net_vias=True, cli=…)` path that
generates+stamps them inline (needs a `cli` for the DRC filter), or (b) emit the SW
transition vias directly in `build_pcb` like `_generate_stitch_vias` (geometry-only,
DRC-filter optional). Keep default-off byte-identical.
**Oracle.** One-call `build_project` on the roomy fixture → In2 SW island *filled*,
DRC-clean, `grade_pour_compliance` SW reachable. **Risk: low.**

### T3 — E1 force-path robustness (the forced hot loop actually ships) · high · research-grade
Two open gaps from `phase17_followup_kickoff.md` §E1 (unchanged):
- **T3a — pin *less*.** `generate_hot_loop_escape_wiring` truncates to *stamped*-DRC-clean,
  which over-constrains Freerouting (forced route fails on the dense fixture). It needs a
  routability signal, not just DRC: cap the pinned fraction, validate against an actual
  *route*, or pin on an inner layer. ⭐ The T2 trick may transfer: **pin the hot loop on
  an inner layer via the now-working via-array + island mechanism**, leaving F.Cu clear
  for FR's pin entry.
- **T3b — re-stamp on the routed board.** `stamp_fixed` can't re-add the loop after SES
  import (KiCad drops the native net table). Reserialize SES→native before stamping, or
  stamp by net-name. **Note:** the *pre-route* stamp path (return vias / T2 vias) works —
  consider whether forcing the loop pre-route (then routing) dissolves T3b.
**Oracle.** Forced route completes DRC-clean AND the pinned loop is on the final board
AND its routed loop inductance beats the free route — reproducibly. **Risk: high.**

### T5 — structural recipe expressiveness · high · longer-horizon
- **AGND/PGND split + single-point tie** — the pipeline merges grounds into one `GND`;
  the datasheet separates analog/power grounds joined near the IC. Needs split-ground
  modeling in the binder + pour generator (the pour grader's reference-plane check
  already keys off ground roles).
- **Between-pins placement** — D2 anchors a cap "near a pin"; the datasheet wants output
  caps *between* the VOUT and PGND pins. Needs pad-pair-targeted relative anchors + the
  deferred `side:"opposite"`/backside frame.
- **Footprint thermal/PGND pad + via-in-pad** — explicit non-goal (footprint-lib).

### Wishlist (don't block)
- **Keep-out-aware pour outlines** — island/plane pours are still rectangles; cut them
  back around the switcher keep-out / foreign nets for cleaner SW/VOUT islands. (T1
  shipped rect islands; this is the polish.)
- **openEMS / routed validation of the island wins** — the DC-spreading + plane-cap
  grades are closed-form proxies. Validate the VOUT/SW island R (and the anti-resonance
  finding) against a routed board or a field solve on a few cases (openEMS not installed).
- **Recipe library growth** — a third part (e.g. TPS25810 USB-PD) to keep stress-testing
  the schema/binder.

---

## Suggested sequencing
**T6 (freebie) → F1 (rotation audit, correctness) → F2 (fold-in vias)** are quick and
de-risk the foundation. **T3** is the research headline — try the inner-layer-pin idea
(T3a) on the now-working via mechanism before escalating. **T5** is longer-horizon.

## Environment & commands
Worktree this session: `~/SilkRoute-e3` (no venv). Use the main checkout's:
```
# offline tests / builds
PYTHONPATH=<worktree>/kicad_mcp ~/SilkRoute/kicad_mcp/.venv/bin/python -m pytest ...
# Freerouting / DSN: FREEROUTING_JAVA=$HOME/.local/opt/jdk25/bin/java
# zone refill / pcbnew ground truth: $HOME/.local/opt/AppDir/bin/python3.11
#   (PYTHONPATH=$HOME/.local/opt/AppDir/shared/lib/python3.11/dist-packages)
```
⚠ Grade pours on the **emitted** board, not a pcbnew-refilled one (refill re-saves the
net table and breaks `analyze_ac_pdn` cap discovery). `analyze_pdn`/plane-cap mesh the
zone *outline*, so no refill is needed for grading.

Recipe test group: `tests/test_pour_island.py`, `test_sw_inner_layer.py`,
`test_tps61235_recipe.py`, `test_layout_recipe_compiler.py`, `test_pour_specs.py`,
`test_wide_traces.py`, `test_return_vias.py`, `test_route_grader.py`, `test_recipe_grader.py`.
Full suite: 24 pre-existing failures (trace_tighten / trace_solver / schematic-placement /
3D-freecad / solar_charger-dsn) — not ours.
