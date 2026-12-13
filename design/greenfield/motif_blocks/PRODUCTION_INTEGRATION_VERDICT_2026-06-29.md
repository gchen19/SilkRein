# Production integration (item C) — VERDICT: do NOT port Phases 1–3

**Session 15 · follow-up to `PRODUCTION_INTEGRATION_SCOPING_2026-06-29.md`.** After the user approved
Phases 1–3 (base `pcb-pipeline-dev`, bank exemption OK), an empirical de-risking pass (run the sandbox
post-pass detectors against PRODUCTION-built buck geometry) showed the scoping doc's framing was too
optimistic. **All of Phases 1–3 are inert or redundant against production `sch_gd`.** No production code
was written; the `sch-gd-motif-integration` worktree was removed.

## How verified
Production `sch_gd` Geometry is reachable as `glue._run_once(spec).geometry/.parts/.catalog`
(`glue.py:280`, `RunResult` at `glue.py:184`) — the exact `(geom, parts, cat)` triple the sandbox
detectors take, with **shared IR types** (`sch_gd.ir.WireSeg`/`PowerSym`). Built all 5 multi-rail buck
fixtures (`tests/datasets/hand_authored_references/{tps546c23,tps59124,tps65263,adp5052,lmr33630}`) and
ran the placement-agnostic detectors. Raked-body counts: **0, 0, 1 (inductor L2), 0, 0** — 1 marginal
hit across 5 boards, and an inductor at that (the relocator targets compact passives).

## Per-phase verdict

| Phase | Sandbox pass | Verdict | Evidence |
|---|---|---|---|
| 1 | `route_vconf="relocate"` (vconf-leg relocator) | **INERT** | A "vconf leg" is created ONLY inside `fanout_place` (`vconf.add(id(it))` when a fanned block's gravity opposes the fan), stashed on dynamically-set `geom.deferred_legs`/`deferred_mode`. `grep deferred_legs\|vconf\|fanout_place` across `kicad_mcp/authoring/` = 0 hits; production `ir.Geometry` has no such fields. Production places with `solve_layout` (springs+groups) — no fan, no vconf legs. A ported pass finds an empty list and no-ops. |
| 2 | `_reorient_pierced_glyphs` | **REDUNDANT** | Production already has `refine_glyph_pierce` (`layer1_geometry/power_glyph_refine.py:342`, `_PIERCE_KIND="wire_through_own_power_body"`) which re-faces each pierced glyph toward its pin. |
| 2 | `lane_order` | **REDUNDANT** | Production has `lane_arbiter` (registry lever 10, `layer2_templates/lane_arbiter.py`): a GLOBAL multi-group lane assignment — strictly more capable than the sandbox's within-fan-half lane ordering. |
| 3 | `relocate_raked` (`_raked_block_refs`) | **~INERT** | Placement-agnostic detector, so it CAN fire — but finds ~0 targets in production geometry (1 inductor across 5 bucks). Not worth a lever + its golden risk. |
| 4 | `decap_array` bank | **comparison, not port** | Production has `comb_planner` (registry lever 2, `layer2_templates/comb.py`). The sandbox refinements (segmented bus, `array_origin="band"`, tie-leg-autonet gating) are candidate improvements to compare against it — gated on the missing buck goldens. |
| 5 | `fanout_place` whole-placer | deferred (high risk), and now clearly NOT the path | Production springs+groups; folding the fan placer is a placement-mode fork with no demonstrated win over `solve_layout` on the production corpus. |

## Root cause — why the premise didn't hold
`sch_gd` is **not a scaffold** (the stale README prose) — it is the LIVE production schematic engine and
has **independently, and more maturely, implemented equivalents** of nearly every sandbox post-pass, as
first-class `registry.LEVERS` with strict trigger/guard discipline and a monotone improve-or-no-op
selector. The sandbox grew its post-passes to reach parity, against the SOLAR clusters, using a
different placement structure (per-IC pin-edge fanout). The structures the post-passes key on
(vconf legs, fan-half lanes) **do not exist** in production geometry, and the placement-agnostic ones
(rake, pierce) find ~0 targets because production already places cleanly / already refines them.

## Recommendation
1. **Drop Phases 1–3** (and 5). Shipping them would be dead code — the standing lesson (*validate a
   lever moves real geometry*) applied to the integration itself.
2. **Phase 4 is the only candidate with possible net-new value**, and only as a MEASUREMENT: does the
   sandbox comb (segmented bus / `array_origin="band"` / autonet tie-leg) beat production's
   `comb_planner` on the hand_authored corpus? This needs the buck goldens (the 21 fixtures missing in
   the greenfield worktree) — do it on `pcb-pipeline-dev`. If the sandbox comb wins on specific
   fixtures, contribute those refinements to `comb_planner`; otherwise close it.
3. **The durable value of the sandbox** is as a research corpus + a source of detector test cases — not
   as code to fold in. The solar U2–U5 clusters exercise dense-edge patterns the production
   hand_authored corpus lacks; they could become production regression fixtures.

## Phase 4 — RAN IT (2026-06-29): comb is redundant + correctly gated; the gap is PLACEMENT
Built the multi-rail bucks through production `_run_once` default vs `comb_planner=True`, scored with the
production `diagnose`:

| fixture | default lex | comb_planner=True lex | comb effect |
|---|---|---|---|
| tps546c23 | (3, 2, 24, 28) | **(17, 15, 25, 45)** | REGRESSES (3→17 lethal) → improvement-gated selector rejects it → ships un-combed |
| tps59124 | (28, 4, 59, 71) | (28, 4, 59, 71) | NO-OP (identical) → comb doesn't fire on the half-bridge buck |

Two corrections to the scoping doc landed here: (a) production's comb is NOT single-column-only — it
emits **per-side QFN teeth** (`comb.py` ~L243 `sides = sorted({p[3] for p in supply_pins})`, "radial for
a QFN") with centralized-GND handling explicitly worked for bq25622; the "radial SKIPPED" docstring is
stale. The sandbox's segmented-bus refinement is ALSO already in production (`_emit_comb_teeth`: "each
shared rail is a CHAIN that terminates at EVERY cap pad … dissolves wire_over_foreign_pin +
collinear_wire_overlap"). (b) So there is **no net-new comb to port** — production's comb is more complete
than the sandbox bank.

The real residual: the multi-rail bucks ship with lethals from PLACEMENT, not combing — dense
single-edge IC pin columns (`wire_over_pin_stub`×24 on tps59124, `dense_anchor_cluster` + overlapping pin
labels on tps546c23) and clustered VIN caps. The comb can't fix that (it regresses or no-ops), and the
sandbox bank wouldn't either — it hit the SAME congestion (item A: pin-adjacent bank impossible next to a
dense pin column). Cleaning these is the WHOLE-PLACER problem (Phase 5, deferred/high-risk), which the
sandbox solved for the SOLAR clusters with a different placer (`fanout_place`) — not transferable as a
comb refinement. **Phase 4 closed: no port.** Renders for review:
`kicad_mcp/renders/schematic/2026-06-28/phase4-comb-compare/{tps546c23,tps59124}_{default,comb}.png`.

**Item C is fully closed: production `sch_gd` already owns every concern the sandbox post-passes/bank
target, more completely. The sandbox's durable value is a research corpus + detector tests, not code to
fold in.**

See [[greenfield_vconf_relocation_20260627]]. Supersedes the "fold the winning placers into production"
framing in the kickoff's item C.
