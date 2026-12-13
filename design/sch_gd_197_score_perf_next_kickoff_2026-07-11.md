# sch_gd `_score` performance — next-slice kickoff (2026-07-11)

Branch `feat/sch-gd-heldout-corpus`. Successor to
`design/sch_gd_197_profile_and_fixes_2026-07-09.md` (Slices 1–4) and the
`design/sch_gd_197_routing_at_scale_kickoff_2026-07-08.md` T0 mandate. This scopes
what remains on **SR-197 runtime-at-scale** after four byte-safe passes, gives a
review-oriented map of the subsystem, and lists the pertinent issues.

---

## 0. Where we are (what already landed, honest numbers)

The SR-197 wall is `refine_for_legibility` (≈89 % of one `_run_once`), a greedy
descent that calls `_score()` **~802×** per pass. Four byte-identical passes have
cut the per-`_score` cost without touching the descent's decisions:

| slice | change | measured (CONTROLLED) | commit |
|---|---|---|---|
| S3-a | byte-safe scorer pruning (`_overlap_area` early-out, W×P bbox reject, `wire_hygiene` bbox reject) | sonde_u refine 149→46.7 s (3.2×) | `356219d7` |
| S3-b | fast S-expr parser (`sexpr._fast_loads`) | 2.8× on parse (isolated) | `e1993848` |
| S3-c | **in-memory pool** — `_score` builds pool+segs via `build_pool_from_geometry` (killed the serialize→text→parse round-trip) | 1.24× end-to-end `_run_once(sonde_u)` | `d5e8a389` |
| S4 | **Occupancy spatial index** — grid on `Occupancy.items` | 1.38× `_score` / 1.16× end-to-end | `1a10ce9d` |

All pushed to `origin/feat/sch-gd-heldout-corpus`. Gate train GREEN each time
(fast tier main 478 passed). Byte-identity proven per-slice (17 emit-goldens +
`test_pool_from_geometry` destack=False validator + placement/solar/registry).

**Net effect:** sonde_u `_run_once` is ~24–28 s at low box load (was ~47 s clean
pre-S3). The kickoff's T1 bar — **kit/interf_u "under a few minutes"** — is NOT
yet met: interf_u (547 nets) and kit (160 parts) were never re-measured after
S3/S4 (box was CI-contended all session).

### ⚠ Measurement protocol (this bit us twice — read before benchmarking)
On this 8-repo shared box, load swings 6→62. **Never** conclude a speedup from
two *separately-run* profiles/walls — the delta is dominated by load, not code
(S4 first showed a bogus **3.5×** from cross-load `cProfile`, then a bogus
**0.90×-slower** from a 2-sample end-to-end with a muddy baseline). The honest
instrument is a **controlled interleaved same-process A/B** toggling ONLY the
change (`scratchpad/occ_score_ab.py` per-`_score`, `occ_e2e_ab.py` end-to-end;
`inmem_e2e_ab.py` for the S3 round-trip). Within one profile the *relative*
breakdown is fine; cross-invocation *deltas* are worthless. See memory
`controlled_interleaved_ab_not_cross_load`.

---

## 1. Subsystem map (for review)

The hot path is one function calling one scorer over and over. Five files:

```
refine_for_legibility()                 layer1_geometry/legibility_refine.py:113
  greedy descent, max_iters=40; PHASE 1 cap nudges (~455), PHASE 2 label slides (~497)
  each candidate: _translate_cap → _score() → accept-gate → accept | _revert
  _score()                               legibility_refine.py:186   ← THE 802× multiplier
    pool, segs = build_pool_from_geometry(…, destack=False, with_segments=True)
    ca  = derive_critical_attachments(…)             # pin-map proximity
    sc  = score_pool(pool, detect_net_merge=True, critical_attachments=ca)
    cost= area_weighted_legibility_cost(sc, pool)    # occupancy-based
    hyg = detect_wire_hygiene(pool=pool, segs=segs)  # exemption-free geom defects
    returns (sc.lex_tuple(), pin_text_soft, cost.total); side-channels _hyg, _capt

build_pool_from_geometry()              sch/obstacle_pool_from_geometry.py:104
  reconstructs the synthetic nodes serialize would emit, feeds the parser's
  _register_* → an ObstaclePool byte-identical to build_pool_from_sch(serialize()).
  Runs _joint_relocate_boxed_ics + _annotation_overrides (occupancy-aware R/V
  placement — the single biggest sub-cost) + _expanded_subsystem_boxes.

score_pool()                            sch/boundary_score.py:2767
  LOCAL (grid-indexed pairwise): _classify_pair over overlapping bbox pairs.
  GLOBAL passes (the decomposability blockers):
    _infer_wire_nets (:1546)            connectivity components (wire↔label↔pin)
    _detect_lethal_net_merge (:1785)    global net-bond components (detect_net_merge)
    _detect_lethal_wire_through_pin (:1673)  W×P interior crossings
    _detect_cross_cluster_wires / _detect_cluster_bbox_overlap
    _escalate_dense_wire_clusters (:1470)    over the WHOLE violation set
    _escalate_stacked_annotations (:1247)    anchor-proximity over the pool

Occupancy                               sch_gd/occupancy.py   ← now spatially indexed (S4)
  flat (bbox,net,key,kind) set; collides/count/cost/segment_* filtered by kinds +
  same-net + own-key exemptions. Queried heavily by _annotation_overrides and
  area_weighted_legibility_cost.
```

**Per-`_score` cost split (sonde_u, single-profile relative — VALID within one run):**
`build_pool_from_geometry` 46 % (of which `_annotation_overrides` 36 %),
`score_pool` 32 %, `area_weighted_cost` 17 %, `detect_wire_hygiene` 5 %. After S4
indexed the occupancy substrate, **`score_pool` is the largest remaining bucket
(~39 %)**.

**Byte-identity contract (non-negotiable for any `_score` change):** the descent
accept-gate reads `(lex, pin_text_soft, cost)` + `_hyg`/`_capt`. A change is
byte-safe iff every one of those is bit-identical on every candidate → the descent
makes the same accept/revert sequence → identical emission. Gate with the golden
harness (17 byte-checked goldens), the destack=False validator, and the fast gate
train. Float sums (`cost`) must preserve summation ORDER.

---

## 2. Pertinent GitHub issues

| # | state | title | relation |
|---|---|---|---|
| **SR-197** | OPEN | perf: per-pass runtime & auto-select sweep don't scale | **the driver.** S3/S4 are progress; T1 ("few minutes" on kit/interf_u) still open. |
| SR-188 | OPEN | epic: validate motif-solver generalization beyond the tuning corpus | parent epic; SR-197 is a scale child. |
| SR-190 | OPEN | build held-out corpus (KRT + kicad_demos) | DONE (corpus landed); provides kit/interf_u/sonde_u/tigard. |
| SR-191 | OPEN | cold held-out generalization harness (render + diagnose scorecard) | the scorecard that consumes fast `_run_once`; unblocked by SR-197. |
| SR-192 | OPEN | reduce placement-bound `label_over_pin_text` on dense ICs (69 % floor bulk) | the *quality* frontier, gated behind SR-197 being fast enough to iterate. |
| SR-193 | OPEN | on-grid placeholder-IC anchoring in the generic placer | independent placement fix; not perf. |
| SR-194 | OPEN | unify stale vendor golden baselines | CI hygiene; the 21 "missing canon golden" fails live here. |

The immediate work is **SR-197 only**. SR-191/SR-192 are the payoff (a fast pass makes
the auto-select sweep and the cold scorecard usable), but need no code here.

---

## 3. Next scoped items (ranked by leverage × safety)

### T0 — RE-MEASURE first (do this before any new code)
The last clean large-board numbers predate S3/S4. On a **quiet box** (load < 8),
run controlled A/Bs of `_run_once` for **interf_u** (547 nets — round-trip/parse
heavy) and **kit** (160 parts — pairwise/occupancy heavy). This tells us (a) how
far S3+S4 already moved the T1 boards, and (b) which bucket dominates at scale
(net-density vs part-count stress differ — sonde_u is neither). Harnesses exist;
just point them at the board. **Do not scope a fix off sonde_u alone.**

### S5 — cheap byte-safe wins still on the table (LOW risk)
Same pattern as S3-a/S4 — pure speedups, no descent change, gate with goldens:
1. **`_infer_wire_nets` per-`_score` rebuild** (score_pool's biggest sub-cost now).
   It's a global connectivity pass recomputed every candidate though the wire set
   barely changes. Options: memoize on a cheap wire-set signature, or index the
   endpoint-bonding scan. Byte-identity: must return the identical net map.
2. **`_foreign_body_area`** (serialize.py:778) still scans `occ.items` directly —
   route it through the new `Occupancy` grid (add an `overlap_area(bbox,…)` grid
   method). Small but free.
3. **`_detect_lethal_wire_through_pin`** W×P — already bbox-rejected (S3-a); check
   whether the pin side can be grid-bucketed too.

### S6 — TRUE incremental delta-score (HIGH leverage, HIGH risk — research-grade)
Cache the pool + pairwise violation set across candidates; on a single-cap nudge,
re-evaluate only pairs touching the moved obstacles, then `new = base − removed +
added`. **Blocker (documented):** score_pool is NOT cleanly decomposable — the
global passes (`_infer_wire_nets`, `_detect_lethal_net_merge`,
`_escalate_dense_wire_clusters`, `_escalate_stacked_annotations`) can be perturbed
by a local move (a moved wire endpoint can shift net inference sheet-wide). A
byte-identical delta must recompute or PROVE-invariant those globals. Feasibility
question to answer first (cheap experiment): on a real descent, how often does a
cap nudge actually change `_infer_wire_nets` / the net-merge set? If ~never, gate
the fast path on "globals unchanged" and fall back to full `_score` otherwise —
byte-identical, and fast on the common case. This is the honest way in.

### S7 — reduce the 802× multiplier itself (orthogonal to per-`_score` cost)
Prune candidates geometrically before scoring: a cap nudge whose moved bbox
touches no other obstacle differently cannot change lex/hygiene and can only change
cost locally. A sound *lower-bound* pre-filter that skips provably-non-improving
candidates keeps byte-identity (skipped candidates would have been reverted).
Needs a proof the bound is conservative.

**Recommendation:** T0 (re-measure interf_u/kit) → decide between S5 (safe,
incremental) and S6/S7 (bigger, riskier) based on which bucket dominates at scale.
If interf_u is parse/round-trip-bound, S3 already helped most and S5.1 is next; if
kit is pairwise/occupancy-bound, S6/S7 are where the wall is.

---

## 4. Reproduce / gate
- **Measure (controlled only):** `scratchpad/occ_score_ab.py <board>` (per-`_score`),
  `scratchpad/occ_e2e_ab.py <board> ONONON` (end-to-end), `scratchpad/inmem_e2e_ab.py`
  (S3 round-trip). Profile *relative* split: `scratchpad/score_profile.py <board>`.
  Truth for wires = `run.geometry.wires`, never `grep "(wire "`.
- **Byte-identity:** `pytest tests/test_golden_harness.py::test_emit_golden_fast`
  (17 pass = green; the 21 datasheet-corpus fails are the pre-existing missing-canon
  baseline — SR-194) + `tests/test_pool_from_geometry.py` (contract) + the
  destack=False validator (`scratchpad/inmem_score_validate.py`).
- **Full gate:** `scripts/sch_gd_gate_train.sh fast` (main group; ~40 min). Worktree
  venvs may need `pip install pytest-xdist`. Known xdist flake:
  `test_sch_gd_lane_arbiter…[tps56a37|tps61235]` (SymbolNotFound at fixture load —
  independent of `_score`; passes serial).
