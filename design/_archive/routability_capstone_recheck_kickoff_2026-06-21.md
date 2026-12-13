# Next-session: re-run the routability capstones (placement default + KRT/FR) 

> **RESOLVED 2026-06-21** — gate run; see
> `design/routability_capstone_recheck_result_2026-06-21.md`. Verdict: the
> `place_intent` default flip is **routability-clean** (all placement-sensitive
> capstones pass; route-neutral on the failing recipe board under direct
> isolation). 4 capstones fail router-side, neither caused by the placement flip:
> a `to_trace_entries` NPE (solar_charger, bq 6-layer) + silent SW/VOUT-unrouted
> (tps61235 route_grader, wide_traces). FR 2.1.0 is not a clean fallback (dies at
> `export_dsn`). Open follow-up (settled below): is the SW/VOUT-unrouted the
> branch's conductor-widening or pre-existing FR — answered by the wide-vs-narrow
> route comparison.

Continuity doc. Two recent changes shifted what actually gets routed, and the
**`@freerouting` routability capstones were NOT run** for either. They must be
run together next session before any of this merges to `main`.

## Why this is pending
The default-skip pytest run excludes the `@freerouting` marker (slow, needs the
toolchain). The fast suites are green, but the fast suites don't *route*. Two
inputs to routing changed:

1. **Placement default flipped** (`pcb-pipeline-dev`, commit `b4f09e3`):
   `place_intent=True` is now the default for recipe builds (figure-anchor +
   real-loop gate). Every recipe board's part placement is different from the
   HPWL cascade, so the routed floor / DRC-after-route may differ. The loop gate
   keeps the commutation loop ≥ the cascade seed and `gap_floor` keeps channels,
   so routability *should* hold — but it is **unverified by an actual route**.

2. **KRT + Freerouting changes** (the other agent's thread): KRT submodule work
   and any Freerouting-invocation changes change *how* boards route. Same risk:
   the fast suites don't catch a routed-floor regression.

## What to run (the route-verification gate)
Toolchain: **FR 2.2.4 + Java 25** (`~/.local/opt/jdk25`), per the freerouting
skill + `reference freerouting_headless`. Run the `@freerouting`-marked tests:

```bash
cd kicad_mcp
pytest -m freerouting -p no:cacheprovider        # all routability capstones
```

Key capstones to confirm (placement-sensitive):
- `m5_routability` (placement_suite) — routes the placed board, counts
  unconnected + DRC; the backstop the fast M1–M4 can't be.
- `test_bq25622_genuine.py` freerouting capstones (local power pours, floor-1).
- `test_tps61235_2layer.py` / split capstones (the 2-layer routed floor).
- Any `@freerouting` in `test_route_grader` / `test_ground_truth_runner`.

Compare against the pre-change routed floor (these passed before the
`place_intent` flip — the floors are recorded in the genuine tests + PHASES
Phase 18/19). **A route that newly leaves unconnected items or DRC errors is a
real regression**, not a golden to bless (datasheet-equivalent = all connected,
copper intent realized; honest floors are instruments, not the finish line).

## How the two changes interact (run BOTH, then together)
- First confirm the **placement default** alone (build with the new default,
  route with the *current* FR path) — isolates the placement effect.
- Then confirm the **KRT/FR changes** on the same boards — isolates the router
  effect.
- Then the **combination** (new placement routed by the new KRT/FR path) — the
  real shipping config. Use `scripts/review_board.py` to eyeball the routed
  copper per the render-and-eyeball loop (renders → `renders/pcb/<date>/<label>/`).

## If a capstone regresses
- Placement-caused: the loop gate / `gap_floor` should have prevented an
  unroutable compaction; if not, tighten the refine guard (don't relax the
  capstone floor). The `place_intent=False` opt-out is the escape hatch for a
  specific board while investigating.
- KRT/FR-caused: coordinate with the KRT thread (see
  `design/krt_autorouter_strategy_2026-06-20.md`); the cooperative flow + KRT
  pointer are the levers.

## State at handoff
- `pcb-pipeline-dev` @ `b4f09e3` (pushed): place_intent default + loop gate;
  fast recipe-build sweep + solar_charger = 263 passed, 0 failed.
- KRT pinned at submodule `e012c11`; KRT thread is the other agent's.
- Pending = this doc: route-verification gate over (placement default) ×
  (KRT/FR changes).
