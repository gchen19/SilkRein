# Redirect #2 — power-stage cluster routability — scoping (FR-validated)

**Date:** 2026-06-27 · **Branch:** pcb-pipeline-dev · The "real frontier" the KRT
oracle named after lever C was deferred
(`design/leverc_floorplan_scoping_2026-06-27.md`): the external-FET commutation
cluster's placement-bound nets, not the cosmetic side metric. Test part: tps59124
(dual-rail external-FET controller).

## Measure the RIGHT board first (a trap avoided)

The bare `build_project(place_board=True)` default routes tps59124 to **27 unrouted on
BOTH 2- and 4-layer** — but that's the known dangling-via artifact: the default stamps
`gnd_stitch` return vias targeting a GND plane a no-pour build never pours, and the wide
power nets (LL1/LL2/GND/VIN) have no copper. Layer count barely moving (8→7
placement-bound) was the tell. The gallery routes a buck on its REAL stack
(`render_nogold_wiring._route_plan`): **4-layer + poured GND/power planes +
return/wide-net/sense vias + cluster_output_caps**. All numbers below use that config.

## FR-validated baseline (the real numbers)

tps59124, correct config, Freerouting (FR 2.2.4, 30 passes):

| build | unrouted (FR) | placement-bound (KRT 0.16.2) |
|---|---|---|
| baseline | **20** | 4 (EN1, VFB2, TRIP1, PGND1) |
| + `route_feedback` (2 moves) | **16** | 1 |

**`route_feedback` IS a working placement lever** — 20→16 real unrouted, validated
against FR (not just the KRT proxy). It relocates the small parts boxing in a
placement-bound pad and keeps a move only if the KRT probe + a DRC guard agree. It's
currently OPT-IN (`build_project(route_feedback=True)`) and the gallery doesn't use it.

## What the residual unrouted IS (diagnosis)

The 20 unrouted split into three populations:

1. **Controller-pin → FET-gate / PGND** (DRVH1→Q1, DRVH2→Q3, DRVL1→Q2, DRVL2→Q4,
   PGND1→Q2) — the structural core. The FET pair is frozen at **standoff ~7 mm past the
   controller's companion ring** (the adaptive `_HB_COMPANION_STANDOFF` lands the
   commutation loop beyond the FB/TRIP/EN/boot companions so it doesn't collide with
   them). The gate pads DO face the controller (~7.4–8.3 mm, verified) — orientation is
   fine — but every gate net must then cross the dense companion ring to reach its
   controller pin. **The tension: cluster FAR (clears companions, but long gate nets
   boxed by the ring) vs cluster CLOSE (short gates, but collides with companions).**
2. **Controller-pin → companion** (EN2→R9, TRIP1→R1, VBST2→C6, VFB) — short connections
   boxed in the dense QFN-24 pin field. This is what `route_feedback` mostly recovers.
3. **Wide nets LL1 (4), GND (3)** — pour/via plane-stitch residual, NOT placement
   (same class as the dogbone work `design/dogbone_fanout_result_2026-06-25.md`).

## Levers (scoped)

- **A. `route_feedback` as the placement lever (VALIDATED, tractable).** 20→16 on real
  FR. Cheapest path: enable it for dense external-FET bucks (gate on ≥1 recognized
  half-bridge, like the cluster pass) and/or improve it (it stalls after 2 moves — the
  remaining boxed pads need coordinated multi-part moves, not single relocations).
- **B. Cluster-standoff vs gate-routing (structural, research-grade).** Reconsider the
  ~7 mm standoff: route the gate/PGND nets on an INNER layer (via-down at the FET gate
  + via-up at the controller pin) so they don't fight the F.Cu companion ring — the
  4-layer stack is already there. Or interleave a gate-escape channel through the ring.
  Bigger change; gate behind a tps59124 FR proof.
- **C. Controller via-in-pad fan-out** (the gallery's `_route_best` try_fanout path,
  e.g. adp5052 13→7) — a ROUTING lever, not placement, but it directly attacks
  population #1/#2 (escape the boxed F.Cu pins to inner layers). Worth measuring as the
  baseline the placement levers must beat or complement.

## Status — lever A SHIPPED (auto-enable route_feedback for external-FET bucks)

**`route_feedback` now AUTO-ENABLES when a recognized discrete half-bridge is present**
(`authoring/__init__._maybe_route_feedback` gates the default-on behaviour on
`recognize_half_bridges(...)`; integrated/no-FET boards return `[]` ⇒ byte-identical,
loop stays opt-in there). Running it IN-BUILD (before the strategic-via stamps, so the
moved parts get their vias at the new positions) beats the post-hoc loop: **tps59124
20 → 13 unrouted on real Freerouting** (placement-bound 4→1, 2 moves), vs 16 when the
loop ran after the build. Gated to the exact board class it helps; every other corpus
part (adp5052/tps546c23/tps65263/max38641/lt3045/bq25622…) auto-skips. 150 placer/
corpus/route_feedback tests pass + new `test_half_bridge_board_auto_enables_route_feedback`.

**Remaining (deferred, research-grade):** the residual 13 is dominated by wide LL1/GND
(pour/via, out of placement scope) + the structural cluster-standoff↔gate-routing
tension (lever B: inner-layer gate escape). `route_feedback` itself stalls after 2
moves (single-part greedy local optimum; it already drives placement-bound 4→1, so the
remaining is congestion the move-set can't open with single relocations — coordinated
multi-part moves are the next improvement if lever A's ceiling is hit). Diagnosis
harness: `scratch/diag_multirail.py`.

## Status — lever B SHIPPED (gate-net inner escape via-in-pad), tps59124 13 → 11

**The gate/PGND nets escape onto a free inner/back layer instead of crossing the F.Cu
companion ring.** `generate_gate_escape_vias` (recipes/hot_loop.py) drops a small
via-IN-PAD at BOTH terminals of each recognized half-bridge's 2-node gate (DRVH/DRVL)
and PGND-return net, so the autorouter dives the connection under the ring on an inner
layer. Stamped IN-BUILD after `route_feedback` + the strategic vias
(`_stamp_recipe_gate_escapes`, auto-enabled on a recognized external half-bridge, tri-state
`gate_escape=None|True|False`; integrated/no-FET boards ⇒ no-op ⇒ byte-identical). **Real
Freerouting, full build path: tps59124 13 → 11** (rail-2 DRVH2 + LL2 now route).

**No stamped inner TRACK — measured dead end.** The switcher quiet-zone keep-out spans
*every* copper layer over the FET/inductor cluster, so a deterministic inner gate track
there is dropped by the keep-out DRC (`items_not_allowed` on every gate leg). The
via-in-pad lets FR route AROUND the keep-out, which it does. So: vias, no tracks.

**Two load-bearing tuning lessons (both cost a full route to learn):**
1. **Via size 0.3 mm, NOT 0.25.** At 0.25 the DRC filter KEEPS a marginal QFN-pin via
   that FR can only HALF-connect — a dangling F.Cu→B.Cu via that displaces neighbours
   (VFB1 breaks, LL2 1→2) → **board regresses 13 → 14**. At 0.3 that via is filtered out
   and the kept set routes 13 → 11. The isolated PoC (stamp on a pre-built board) read
   11 at 0.25; only the **full build→route** exposed the 14 — the standing lesson again.
2. **Both terminals, gate/PGND only.** FET-terminal-only = no help (13). Broadening to the
   companion nets (VFB/VBST/EN/TRIP) = **worse, 13 → 14** (the extra via field displaces
   FR — "stamp-clean copper can lose post-route"). Scope is exactly gate + PGND.

**Residual 11 (out of placement/escape scope):** wide LL1 (4) + GND + VIN_PWR =
pour/via (the dogbone class); EN1/EN2 = boxed companions KRT calls congestion (not
placement-bound, so `route_feedback` won't move them; via-in-pad on them regressed);
rail-1 DRVH1/DRVL1/PGND1 still cross — DRVH1's controller via is filtered (annulus), and
rail-1 is hemmed by the EN resistors + keep-out (rail-2, less crowded, took the escape).
Tests: `tests/test_gate_escape.py` (6) + the placement/corpus gates (100) green, golds
byte-identical. Further gains need the keep-out opened over a gate channel or coordinated
multi-part placement — both bigger than this lever.
