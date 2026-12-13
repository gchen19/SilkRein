# SR-1722 stage 1: choose among near-equivalent placements by Freerouting — 4/4 frontier boards improve

**2026-09-23.** Branch `feat/1722-placement-multi-fidelity-placement`. Freerouting 2.2.4
(PCM jar, JDK 25). Rows and scripts are in `design/router_bench/2026-09-23-1722-nuisance-selection/`.
Follows SR-1720 (`2026-09-23-1720-ensemble.md`).

## What shipped

- **`build_project(placer_overrides={...})`.** Applies `dataclasses.replace` on top of the
  *resolved* placer config.
  - The config is the recipe flow's intent or considerations config, the caller's, or the
    default.
  - `placer=` cannot do this job. An explicit placer **replaces** the recipe's refine,
    because `_recipe_placer` builds the refine only when `placer is None`. SR-1720 and SR-1154
    both measured the plain cascade for that reason.
  - Passing `None` or `{}` is a no-op.
- **`recipes/place_nuisance.place_best_by_nuisance`.** Builds `k` nuisance members ×
  `pack_orders`. The members are the SR-1720 knobs `cluster_gap_mm`, `rel_anchor_gap_mm` and
  `grid_mm`. Each candidate then goes through three steps:
  1. **Gates.** A candidate is dropped if it is physically worse than the default (a pad
     short, or `m3_orient` below min(floor, default's)), or if its grade falls below the
     default's minus 0.02.
  2. **Probe.** Survivors are routed with a Freerouting probe.
  3. **Adoption.** The least-unrouted survivor is adopted only if it beats the default
     outright. Candidate 0 is the untouched default build.
- **MCP:** `place_by_rules(..., nuisance_k=8)`.

## Feasibility: do the knobs still move the board on the default path?

Yes. With `placer_overrides` on the default recipe path, the result reports
`objective_engaged: intent`. All 8 members are distinct boards on each of the four
frontier boards (`feasibility.jsonl`). Seeds give one board per config (SR-1453).

## Result

- **Selector.** `place_best_by_nuisance(k=8, pack_orders=("height","power_flow"))`, which
  gives 16 candidates.
- **Judge.** The judge is independent of the selector's probe. It uses `router_bench`'s
  pipeline, the one SR-1720 used: SW escapes and return vias stamped → FR → recipe pours →
  refill → DRC in place against the pre-route board.

| board | default: unconnected / DRC err, grade | adopted: unconnected / DRC err, grade | adopted variant | vias, track mm | selection wall |
|---|---|---|---|---|---|
| tps59124 | 8 / 0, 0.422 | **3 / 0**, 0.446 | `power_flow`, gap 1.0, anchor 0.25, grid 0.25 | 42→46, 367→379 | 28 min |
| tps546c23 | 8 / 0, 0.642 | **3 / 0**, 0.624 | `height`, anchor 0.625 | 15→19, 114→145 | 3 min |
| tps65263 | 4 / 0, 0.611 | **3 / 0**, 0.647 | `power_flow`, gap 1.0, anchor 0.25, grid 0.25 | 59→59, 279→288 | 13 min |
| adp5052 | 6 / 0, 0.920 | **2 / 0**, 0.917 | `height`, grid 0.25 | 56→56, 142→162 | 8 min |

- **Net result:** 26 → 11 unconnected over the four boards, with zero DRC errors added.
  Every adopted board stays inside the grade floor: Δ −0.018, +0.024, +0.036, −0.003.
- **The price.** The adopted boards carry up to 4 more vias and 3–31 mm more track. That is
  the expected trade when a router finishes nets it could not finish before.
- **The selector's probe agreed in direction with the judge on every board**:
  8→3, 5→3, 4→3 and 7→4 probe unrouted. The probe routes the board without the escape
  stamps and counts only unconnected items, yet it still ranked correctly.
- **The gate censuses** (`measure.jsonl`):

  | board | gated physical | gated grade | routed |
  |---|---|---|---|
  | tps59124 | 0 | 0 | 16 |
  | tps546c23 | 8 | 4 | 4 |
  | tps65263 | 0 | 3 | 13 |
  | adp5052 | 0 | 8 | 8 |

  The gates do real work, and that is what keeps the grade inside the floor.
- **No member wins everywhere.** Two different members won two boards each. This is a
  per-board selection, as SR-1720 predicted, not a better default.

### The absolute physical gate was wrong for this job

The first run gated candidates with `place_best._physical_quality` as-is. On tps59124,
**every candidate including the default** is below `_M3_BROKEN_FLOOR`, so every variant was
dropped and the default won by forfeit. The gate is now relative: a candidate may not be
physically worse than the board the caller would have shipped. A unit test
(`test_physical_gate_is_relative_when_the_default_is_below_the_floor`) pins this.

### Side finding: the intent refine is much better than the cascade on tps65263

| board | cascade (SR-1720), FR | intent path (here), FR |
|---|---|---|
| tps65263 | 9 | 4 |
| tps546c23 | 6 | 8 |

The SR-1720 cascade numbers are its default member under FR. The recipe path's own refine
matters more than SR-1154 or SR-1720 could see, because they bypassed it.

## Caveats

- **n = 4 boards, one rep.** FR 2.2.4 was deterministic on 12/12 re-routes in SR-1720. The
  adopted boards are in-sample by construction: selected per board and judged per board.
  That is how the feature ships, not a claim that a member generalises.
- **Cost is FR-bound and one user per box.** It is 3–28 min per board at k=8 × 2 pack
  orders. The number of candidates reaching the probe, set by the gates, drives the wall
  time.
- **Probe and judge are both FR 2.2.4.** "Independent" means a different pipeline (stamps,
  pours, DRC in place), not a different router.
- **Builds use `engine="legacy"`** (as `place_best`'s sweep already does). SR-1672 retires
  `legacy`; when it does, both sweeps need the `reuse_schematic` seed.

## Next (stage 2 of SR-1722)

1. Add a cheap stage before the FR probe, so fewer candidates pay the 20–50 s route. KRT
   *unconnected* (not KRT's floor, per SR-1720) agrees with FR on 2 of 4 boards, so it is
   not yet good enough. SR-1723's learned ranker is the candidate filter.
2. Larger move sets: swaps and cluster shifts, beyond the placer's knobs.
3. Offer `nuisance_k` from `build_project` / `export_fab_package` behind an opt-in, next
   to SR-1529's `engine=`.
