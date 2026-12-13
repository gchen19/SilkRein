# KRT v0.16.2 (merge-upstream-drandyhaas) — value for the PLACER

**Date:** 2026-06-27 · **Branch (SilkRoute):** pcb-pipeline-dev · **KRT submodule:**
`merge-upstream-drandyhaas-2026-06` (v0.16.2; was `silkroute` v0.15.11). This evaluates
whether the newer KRT has anything useful for the board **placer** (not the router).

## How the placer touches KRT at all

KRT is a router, but it exposes ONE placer-facing surface: `diagnose_routability`
(`kicad_mcp/autorouter/routability.py`) — a ~0.3–0.6 s read-only diagnostic that
classifies *why* a net fails to route: **placement-bound** (a pad boxed in by static
neighbours — the lever the placer controls) vs **congestion** (a routing-order
problem). Two placer consumers:

1. **`route_feedback.py` (`refine_pcb_by_routability`, opt-in `route_feedback=True`)** —
   the P0 placement↔routing loop. Diagnoses the placed board, and for each
   placement-bound pad RELOCATES the small movable parts boxing it in, keeping a move
   **iff the real KRT probe says placement-bound dropped** AND a DRC guard passes.
   **The KRT blame signal directly decides which parts to move.**
2. **`routability_oracle.py` (`select_placement_by_routability`)** — best-of-N
   selection by the same diagnostic.

So the accuracy of KRT's placement-bound / blame classification is exactly what
determines the placer's routability-driven moves.

## What's new in 0.16.2 that reaches the placer (verified)

All improvements are to the placement-bound / obstacle path; the diagnose JSON schema
the SilkRoute wrapper parses is **unchanged** (verified: 53 integration tests pass, see
below).

1. **Exact-capsule rip-up blame map — SR-203 (`blocking_analysis.py`, commit `5b9b02a`).
   The headline for the placer.** The old blame rebuilt blocked cells with a SQUARE box
   around a Bresenham line (+ floored circle for vias), over-reaching ~√2 in diagonal
   corners. A frontier cell blocked by net A's real capsule could fall inside net B's
   square over-reach → **the wrong net got blamed**. For `route_feedback` that means it
   would relocate the parts around the *wrong* pad. 0.16.2 measures the exact float
   capsule (the same geometry `obstacle_map` uses) ⇒ blame is correct ⇒ the loop moves
   the right part.
2. **Per-layer via→track keep-out + multilayer via-spanning launch — SR-195/SR-170
   (`obstacle_map.py`).** On 4-layer boards (max38641 / bq dogbones) a pad reachable via
   an inner layer through its own via barrel is no longer falsely "boxed in"; via
   obstacles are modelled per-layer (not a max-track-width proxy). ⇒ fewer FALSE
   placement-bound ⇒ `route_feedback` wastes fewer probes and its accept gate is more
   trustworthy.
3. **Drill-hole / via-via exact keep-out — NEW signal (`obstacle_map.py`
   `block_via_cells_near_drills`, float via-via radius).** Pads boxed by a drill/via
   cluster are now detectable as placement-bound instead of "unknown". A signal the
   placer didn't have.
4. **Blind/buried/micro via parsing — #6 (`kicad_parser.py`).** Enables correct
   placement analysis on HDI boards (the old parser silently dropped typed vias).

## Empirical validation (this box, KRT 0.16.2 built)

- `diagnose_routability` / oracle **run against 0.16.2**: `available=True`, correct
  schema (`placement_bound`/`congestion`/`failed`/`routed`/`placement_bound_nets`),
  0.34 s on max38641 (4-layer, score 0 — fully routable).
- **53 KRT-integration tests pass** (`test_diagnose_routability`, `test_route_feedback`,
  `test_placement_routability_oracle`, `test_board_routability`) — no schema/API break.
- **Live `route_feedback` loop on the new KRT:** tps59124 (multi-rail 2-layer) —
  placement-bound `[VBST2,TRIP1,PGND1,DRVH2,VIN_PWR,DRVH1] → [VBST2,TRIP1,PGND1,DRVH2,
  DRVH1]`, 1 accepted DRC-clean move (resolved VIN_PWR), 0 DRC-rejected. lt3045 — PG
  placement-bound, no improving move found, correctly no-op. Signal is actionable.

## Verdict & recommendation

**Yes — useful, and it's a drop-in.** The value is concentrated in the **exact-capsule
blame map (SR-203)**: it makes `route_feedback`'s "which part is boxing this pad in"
correct, which is the single signal that loop acts on. The 4-layer via/multilayer fixes
remove false placement-bound on the dogbone boards (max38641 / bq) where `route_feedback`
+ the oracle are most used. No integration work: schema-compatible, all tests green.

**Action:** adopt KRT 0.16.2 by bumping the SilkRoute submodule pointer — but land
`merge-upstream-drandyhaas-2026-06` on the `silkroute` branch first (the pinned branch),
per the two-step commit-KRT-then-bump-pointer co-dev flow in
`design/krt_submodule_codev_2026-06-13.md`. Do NOT pin SilkRoute to a throwaway merge
branch. No placer code change is needed to benefit.

**Not useful for the placer:** the bulk of the 319-commit merge (diff-pair hybrid
escape, single-ended routing, length matching, plane routing) is router-side — it
improves the production route, not the placement signal.
