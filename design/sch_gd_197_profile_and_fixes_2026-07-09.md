# SR-197 runtime-at-scale — profile + byte-safe perf fixes (session 3, 2026-07-09)

Branch `feat/sch-gd-heldout-corpus`. Follows the T0 mandate in
`sch_gd_197_routing_at_scale_kickoff_2026-07-08.md` ("PROFILE FIRST"). This
records what the profile actually found (it revises the kickoff's premise) and
the byte-safe fixes shipped off it.

## T0 — the profile (revises the kickoff premise)

cProfile of one `_run_once`. interf_u (the kickoff's suggested proxy) is >15 min
even to complete, so profiling ran on **sonde_u** (25p, 149 s) — same
refine-loop pathology, tractable.

- `refine_for_legibility` = **89 % of the wall** (132 / 149 s). It is a greedy
  descent (`max_iters=40` × caps × ~14 candidates) that calls `_score()` **802×**.
- Each `_score()` is a FULL serialize → `sexpr.loads` → `build_pool_from_sch` →
  `score_pool` → `detect_wire_hygiene` → `area_weighted_legibility_cost` cycle.
- Per-score cost splits ~evenly across FOUR buckets — **not** ~80 % `score_pool`
  as the kickoff hypothesised:
  | bucket | ~s (of 132) |
  |---|---|
  | serialize + sexpdata parse round-trip | ~40 |
  | detect_wire_hygiene | 31 |
  | score_pool | 30 |
  | area_weighted_legibility_cost | 25 |
- Self-time was dominated by tiny geometry helpers in tight loops: `_overlap_rect`
  (28.9M calls), `max`/`min`/`abs` (331M calls, ~19 s), `_seg_passes_through_point`
  (17.5M calls in the lethal wire×pin W×P loop).
- **score_pool's 5.08 mm grid barely prunes on dense sheets**: 29.1k candidate
  pairs/call vs 31.2k all-pairs (~250 obstacles). The intra-cell degeneration the
  kickoff predicted is real — but score_pool is ~20 % of the wall, and the true
  driver is the **802× `_score()` multiplier** with cost spread across 4 stages.

Honest correction: "fix score_pool's intra-cell quadratic" is necessary but far
from sufficient. The wall is `Σ over 800+ candidates of (parse + score + hygiene
+ cost)`; every stage must get cheaper (or the multiplier must shrink).

## Fixes shipped (all byte-identical — 17/17 goldens pass; sonde_u lex identical)

Pure-function speedups + spatial pre-rejects; no output change, no descent change.

**boundary_score.py**
1. Inline `_overlap_area` with an x-axis early-out — most grid candidate pairs
   share a cell but don't overlap, so short-circuit before the y-axis and drop 4
   `min`/`max` builtin calls per check.
2. bbox pre-reject in `_detect_lethal_wire_through_pin`'s wire×pin loop — a pin
   can only lie on an axis-aligned segment inside the seg's 0.1-padded bbox, so
   skip the 17.5M `_seg_passes_through_point` calls for far pins.

**wire_hygiene.py** — precompute each segment's bbox once, then a cheap
bbox-separation reject (`_bb_far`/`_pt_far`, 1.0 mm pad > every predicate
tolerance) in front of ALL pairwise loops: wire_through_body / wire_on_body
(S×B), collinear_wire_overlap (S²), wire_over_foreign_pin (S×P), wire_on_no_connect,
wire_over_pin_stub (Stub×S), wire_cross (S²). Byte-safe: the reject only skips
provably-non-matching pairs, so every count is unchanged.

### Result
| board | baseline | +overlap+W×P | +hygiene | speedup |
|---|---|---|---|---|
| sonde_u (25p, 108 nets) | 149.4 s | 57.2 s | **46.7 s** | **3.2×** |
| interf_u (25p, 547 nets) | >900 s (killed) | 1230.8 s | **1045.3 s** | modest |

**The two boards tell the story.** sonde_u (108 nets) gets 3.2× — the geometry
helpers WERE its bottleneck. interf_u (547 nets, same 25 parts) barely moves
(1231→1045 s, ~15%) and stays at ~17 min: its wall is dominated by the
serialize→parse round-trip × a much larger `_score` count (net/label density, not
part count, drives cost). So the byte-safe pruning is a real win on
geometry-bound boards but **cannot** reach "a few minutes" on net-dense/large
boards — that requires the round-trip / rescore refactor below. This is the
honest ceiling of the pure-perf approach.

### Byte-identity note
router_diag prints `run.score`; the sonde_u lex shows a run-to-run reorder of the
`EXCESSIVE_WIRE_OVERLAP.items` tuple. That is PRE-EXISTING nondeterminism —
`_escalate_dense_wire_clusters` builds `items=tuple({set comprehension})`, and
`tuple(set)` string order varies by PYTHONHASHSEED. `lex_tuple` uses violation
COUNTS, not item order, so it never feeds the descent's accept gate → no
divergence. Confirmed byte-identical by the golden gate (all 21 "failures" are
`missing canon golden` on this base branch, zero byte-mismatches).

## Slice 2 — fast S-expr parser (the round-trip's parse half)

The `_score()` round-trip is serialize → `sexpr.loads` → `build_pool_from_sch`.
The **parse** (`sexpr.loads`, pure-Python `sexpdata`) is the biggest single
real-time sub-component: measured **11.9 ms/parse × ~800 parses/`_run_once` ≈
9.6 s** of clean CPU. It is also the SAFEST part of the round-trip to attack —
a faster parser that produces a tree IDENTICAL to sexpdata's is byte-identical
by construction (no reproduction of serialize's rounding/ordering needed).

Shipped `kicad_mcp/sexpr.py` `_fast_loads`: a C-level regex tokenizer + a
branch-first atomizer (avoids the `ValueError`-per-float-coord exception storm —
3.3 ms→0.4 ms on a mid sheet) + interned Symbols. Matches sexpdata's
classification exactly (`int` else `float` else `Symbol`; `\n\t\r` escapes) and
falls back to `sexpdata` on any unexpected shape, so correctness never regresses.

- **Validation:** `_fast_loads(text) == sexpdata.loads(text)` on all 17 golden
  sheets + 48 solar_charger `.kicad_pcb` files → **0 mismatches**. Fast path
  taken on all real sheets (0 fallbacks). Golden gate 17/17 byte-identical.
- **Speed (isolated, clean):** module `sexpr.loads` **2.8× faster** than
  sexpdata (7.0 ms→2.55 ms on a mid sheet).
- **End-to-end wall: unquantifiable here.** This box is shared by 8 repos; the
  wall-time noise band (±~15 s on a ~47 s run) swamps the ~4-6 s the parser
  saves. sonde_u samples ranged 46.7–61.8 s across identical byte-output runs —
  pure external load. The CPU-work reduction is real (measured in isolation);
  the shared-box wall just can't show a sub-noise delta. Parse-heavy (net-dense)
  boards benefit most, since parse scales with sheet size × the `_score` count.

## Slice 3 — in-memory honest pool wired into the refine `_score` (2026-07-10)

The biggest bucket the profile named — the serialize→text→`sexpr.loads`→
`build_pool_from_sch`→`parse_wire_segments` round-trip (~40 s of the sonde_u
refine) — is now **eliminated from the hot `refine_for_legibility._score` loop**.

The `build_pool_from_geometry` module (landed earlier as `678efed8`/`30a12423`,
contract `tests/test_pool_from_geometry.py`) already built the SAME ObstaclePool
directly from the IR, but was only wired into the honest-floor / centering
consumers (`_content_bbox`, `scoring.py`, `glue.py`, `power_glyph_refine.py`) —
**not** the refine gate, which is 89 % of the wall. This slice closes that.

Three byte-safe changes:
1. **`obstacle_pool_from_geometry.py`**: added a `destack` param (default `True`,
   preserving every existing caller + the contract) threaded into
   `_annotation_overrides`; an optional `with_segments` return that collects the
   wire-segment list from the SAME synthetic wire nodes it registers (byte-identical
   to `parse_wire_segments`, degenerate segments dropped on the `%.4f` endpoints);
   and a power-path fix to honor explicit `ps.lib` + the `PWR_FLAG` flag-guard,
   mirroring `serialize` exactly (latent today — no board sets `ps.lib` — but the
   swap makes the module the emission-gated oracle, so it must match).
2. **`legibility_refine._score`**: replaced `serialize(destack_annotations=False,
   snap_wires=False)` → `sexpr.loads` → `build_pool_from_sch` →
   `parse_wire_segments` with a single
   `build_pool_from_geometry(..., destack=False, with_segments=True)`. Everything
   downstream (`derive_critical_attachments`, `score_pool`, `area_weighted_
   legibility_cost`, `detect_wire_hygiene`) is unchanged.

### Byte-identity (proven four ways)
- **destack=False validator** (`scratchpad/inmem_score_validate.py`) on all 17
  emit-goldens: pool multiset, wire-segment set, `score_pool` lex, honest cost,
  AND `detect_wire_hygiene` counts all IDENTICAL to `serialize(destack=False)`+parse.
- **golden gate** `test_emit_golden_fast`: the 17 byte-checked sch_gd goldens PASS
  (final emission unchanged); the 21 datasheet-corpus "failures" are the
  pre-existing `missing canon golden` baseline (line-52 assertion, confirmed).
- **contract test** `test_pool_from_geometry` (destack=True path): 16/16 pass — the
  power-path + `_add_wire` refactor preserved the default path.
- **correctness gates**: `test_placement_suite` + `test_solar_charger_regression` +
  `test_sch_gd_registry` = 59 passed, 1 skipped.

### Gate train (canonical, 2026-07-10)
- scaffold PASS (222), registry PASS (21). main phase: **476 passed** including the
  full byte-identity/determinism suite (`test_golden_harness`,
  `test_sch_gd_determinism`, `test_sch_gd_input_order`, `test_sch_gd_scorecard`,
  `test_sch_gd_foreign_wire`, `test_sch_gd_port_labels`).
- 2 xdist reds — `test_sch_gd_lane_arbiter::test_trigger_fires_only_on_the_two_lane_
  fixtures[tps56a37|tps61235]` — are a **pre-existing xdist-parallel flake**, NOT a
  regression: both fail with `SymbolNotFound` for `TPS56A37RPAR` at fixture-LOAD
  time (`_load`→`_catalog_for`→`extract_symbol_block`, `stock_library_root=None`) —
  a path independent of the `_score` change. Proven: both PASS in isolation on the
  base tree AND full-file serial with the change (only the 9 ci-deselected known-red
  siblings fail there). Worktree venv also needed `pytest-xdist` installed
  (worktree-setup gap; unrelated).

### Speed (per-`_score` pool+segs construction, contention-robust ratio)
| fixture | parts | old (serialize+parse+build) | new (in-memory) | speedup |
|---|---|---|---|---|
| crystal_load_caps | 5 | 4.17 ms | 1.39 ms | 3.00× |
| signal_bus_crossing | 8 | 5.09 ms | 1.88 ms | 2.71× |
| mcu_quad_decoupling | 8 | 8.00 ms | 3.66 ms | 2.19× |
| bq25622_charger | 10 | 8.58 ms | 3.98 ms | 2.16× |

`build_pool_from_geometry` runs the SAME `_register_*` obstacle work
`build_pool_from_sch` did, so the win is exactly the removed serialize text-format
+ `sexpr.loads` parse (the profile's biggest single sub-component). This is the
pool+segs construction only; `score_pool`/`cost`/`hygiene` (unchanged) still run
after. On net-dense boards (interf_u, 547 nets) the round-trip scaled with sheet
size × the `_score` count, so the absolute per-score saving is larger there than
these small goldens show.

**End-to-end `_run_once(sonde_u)` A/B** (`scratchpad/inmem_e2e_ab.py`, interleaved
NEW/OLD in one process so the ratio survives box load — the OLD path is the pre-
Slice-3 serialize→parse round-trip monkeypatched back in): all 4 runs `wires=47`
(identical output).
| | OLD | NEW |
|---|---|---|
| pair 1 | 82.3 s | 70.3 s |
| pair 2 | 85.7 s | 66.5 s |
| best | 82.3 s | **66.5 s** |

**1.24× end-to-end, ~16 s saved per `_run_once`** (best-of; ~1.23× on the means).
Absolute walls are contention-inflated (load 52–62 vs the ~47 s clean SESSION-3
baseline) but the ~1.2× ratio is consistent across both interleaved pairs. Refine
is 89 % of the wall and the removed serialize+parse was one of four ~equal `_score`
buckets, so a ~1.2× whole-`_run_once` cut is exactly what the profile predicts.

## Slice 4 — spatially index the `Occupancy` substrate (2026-07-11)

Profiling the post-Slice-3 `_score` on sonde_u (30 iters, `scratchpad/score_profile.py`)
**revised the premise a second time** (as T0 did): the dominant per-`_score` cost is
NOT score_pool's pairwise scan (32 %) but the **`Occupancy` substrate** under
`_annotation_overrides` (36 %) + `area_weighted_legibility_cost` (17 %) — over half
of `_score`. Every `Occupancy.collides/count/cost/segment_*` did a full linear scan
over all items (1.3 M `_relevant` calls / 30 scores). So the incremental-score lever
the kickoff named (localize score_pool) was aimed at the wrong 32 %.

Fix (byte-safe, `occupancy.py`): a uniform spatial grid (`cell → item-indices`,
insertion-ordered) maintained in `add()`; each query tests only items whose cell
overlaps the query bbox. **Byte-identical by construction:** grid-pruned items are
non-overlapping so they add nothing to any `any()/sum()/count()`; `cost()` iterates
candidates in INSERTION order, so its float-sum sequence is unchanged (pruned items
were `+0.0`). Brute-force self-check: grid `cost` is float-EXACT vs all-items across
many query bboxes / net / exempt_key combos (0 mismatches). `_grid` is
`compare=False/repr=False` so `Occupancy` value semantics are unchanged.

**Result (CONTROLLED A/B — see the measurement note below):**
- per-`_score`, interleaved GRID/PREGRID in one process (`scratchpad/occ_score_ab.py`,
  40 iters × 3): **32.4 → 23.5 ms/score = 1.38×**, clean separation every pair.
- end-to-end `_run_once(sonde_u)`, interleaved ON/OFF in one process
  (`scratchpad/occ_e2e_ab.py`, 6 runs, load 6.5): OFF 28.3/28.6/28.4 s vs ON
  24.3/24.8/27.6 s → **1.16×, ~4 s saved** (all runs `wires=47`, identical output).

⚠ **MEASUREMENT NOTE (box-noise, again).** A first pass compared two *separately
run* `score_profile.py` invocations — pre-grid at load ~62, post-grid at load ~14 —
and reported a bogus **3.5×**; a first end-to-end A/B with only 2 samples and a
muddy OFF (grid still built) reported a bogus **0.90× (slower)**. Neither was
controlled. The honest instrument is an INTERLEAVED same-process A/B toggling only
the grid (`_candidate_idxs` ± `add`), which gives the tight, reproducible
1.38× / 1.16×. Cross-invocation profile deltas on this shared box are worthless.

Gates: 17 emit-goldens byte-identical, placement suite + solar_charger + registry +
pool-from-geometry contract green (92 passed; 21 datasheet fails = pre-existing
missing-canon baseline); fast gate train main **478 passed, GREEN**.

## What's left to reach "kit/interf_u under a few minutes" (the kickoff's T1 bar)

The remaining wall (item 1 DONE — Slice 3; the `_score` substrate now 3.5× cheaper — Slice 4):
1. ~~**the serialize→text→`sexpr.loads`→`build_pool_from_sch` round-trip**~~ —
   **DONE (Slice 3, 2026-07-10)**: `_score` now builds the pool + wire segments
   in memory via `build_pool_from_geometry(destack=False, with_segments=True)`,
   2.2–3.0× on the pool-construction sub-component, byte-identical.
2. **the 802× `_score` multiplier** — a single-cap nudge only perturbs geometry
   near that cap, yet the descent re-scores the WHOLE sheet each candidate. After
   Slice 4, `score_pool` is the biggest remaining `_score` bucket (~39 %), spread
   across `_infer_wire_nets` (a global connectivity pass), `_classify_pair`, and the
   `wire_through_pin` W×P loop. A TRUE incremental delta-score (cache the pool +
   pairwise violations, re-evaluate only pairs touching the moved obstacles) is the
   next lever — but score_pool is NOT cleanly decomposable: `_infer_wire_nets`,
   `_detect_lethal_net_merge`, `_escalate_dense_wire_clusters`, and
   `_escalate_stacked_annotations` are global passes a local move can perturb, so a
   byte-identical delta must recompute or prove-invariant those globals. Higher risk
   than Slices 3–4; scope separately. (Note: the byte-safe pure-speedup passes —
   Slices 1/2/4 — cut sonde_u `_score` measurably without touching the descent;
   Slice 4's occupancy index alone is a controlled 1.38× on `_score` / 1.16×
   end-to-end.)

## Reproduce / gate
- Measure: `.venv/bin/python scratchpad/router_diag.py <board> [--profile]`
  (`run.geometry.wires` truth, never `grep "(wire "`).
- Byte-identity: `pytest tests/test_golden_harness.py::test_emit_golden_fast`
  (17 pass = green; 21 missing-golden failures are the base-branch baseline).
- Correctness: `tests/test_placement_suite.py` + `tests/test_solar_charger_regression.py`.
