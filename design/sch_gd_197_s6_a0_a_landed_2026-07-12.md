# SR-197 S6-a0 + S6-a — incremental-score substrate, first two slices LANDED

Branch `feat/sch-gd-heldout-corpus`. Implements the first two slices of
`design/sch_gd_197_s6_impl_kickoff_2026-07-12.md`, from the research in
`design/sch_gd_197_s6_locality_test_2026-07-11.md`.

## What landed

- `kicad_mcp/authoring/sch/score_cache.py` — per-descent `ScoreCache`,
  threaded via a new `score_pool(cache=…)` kwarg (`None` ⇒ original path
  untouched). First consumer: `refine_for_legibility._score`.
- **S6-a0** exact-input memo: capture = raw wire endpoints (+ names) +
  rounded anchor `(coord, net)` pairs, in pool order; tuple equality ⇒
  replay `(comp, wire_keys, wire_nets, merges)` byte-identically by purity.
- **S6-a** locality fast path: on exact miss, conditions 1–6 (verbatim the
  validated harness semantics, with the kickoff's implementation musts:
  RAW spans for the fallback conditions, gridded uncolored-span/anchor
  queries, resolved `coord → component_id` map instead of the raw forest,
  translated merge-violation locations, add/remove frames always full).
  On PASS, outputs are relabeled through the old→new coord mapping —
  **bit-identical to a full recompute** (the relabeling is an isomorphism
  of the union-find input sequence, so fresh roots = relabeled old roots;
  asserted, not just argued — see shadow soaks below).
- WTFP gained a `conn_resolved=(comp, wire_keys)` seam — it only ever asks
  membership + root equality, which the resolved map answers with the same
  values the forest would.
- The cached net-merge stream is replayed at the same append point in
  score_pool ⇒ violation order unchanged.

## Where state lives (kickoff §2, honored)

One `ScoreCache` per `refine_for_legibility` call, LRU 4-deep (baseline
survives candidate + revert frames). No module-global cache. Outputs keyed
by `detect_net_merge` (the flag surface of this call site).

## Gates (all GREEN, 2026-07-12)

1. `tests/test_score_cache.py` — 15 tests: byte-identity on hit, miss
   correctness, LRU baseline retention, flag keying, raw-span capture
   sensitivity, locality adoption (incl. translated merge locations via
   `to_dict` equality), condition-2/6 rejection cases, add/remove ⇒ full,
   chained adoptions, strict shadow over both hit kinds, poisoned-entry
   shadow catch.
2. Targeted suites `test_boundary_score` + `test_pool_from_geometry` +
   `test_incremental_score`: green (112 incl. the 8 a0 tests at a0-commit
   time; re-run green post-S6-a).
3. `scratchpad/inmem_score_validate.py`: 17/17 ALL GOOD (both slices).
4. **Shadow soak N=1** (`KICAD_MCP_SCORE_CACHE_SHADOW=1`, every hit
   full-recomputed and asserted bit-equal — comp, wire_keys, wire_nets,
   merge stream):
   - tps61235: 249 scores, 111 exact + 111 locality, 0 divergence (89.2 %)
   - mcu_decoupling_congestion: 1 482 scores, 7 exact + **1 459 locality**,
     0 divergence (98.9 % — above the research's 97.4 % prediction)
   - sonde_u: 802 scores, 555 exact + 188 locality, 0 divergence (92.6 %)
5. Full-pipeline artifact byte-diff (`scratchpad/s6a0_e2e_ab.py`, cache ON
   vs forced-miss, one process): mcu, bq25622_charger, sonde_u, esp_prog,
   tps61235 — all byte_identical=True (a0 run; S6-a run pending at write
   time, updated below).
6. Golden harness: failing set unchanged vs pre-change (21 known reds —
   identical ids to previous session's `gate_golden_v3.txt`).
7. Gate train `fast` tier: pending at write time (queued after slice
   commits; see session memory for outcome).

## Measured effect (correctness runs, NOT the A/B)

Soak walls are shadow-inflated (every hit also full-recomputes) — ignore
them. The honest re-wall (controlled interleaved same-process A/B, ≥30
reps, quiet box) is deferred until box load < 8; expectation from the
research: interf_u ~521 s → ≤ ~390 s from these two slices alone.

## Next (kickoff order)

S6-b persistent pool → S6-c pairwise delta + S6-d canonical re-sum →
S6-e hygiene/CA delta → port the substrate under glue `_score_fn`,
pierce `_counts`, stub resolver → re-wall all four boards, kit last.

## S6-b scoping findings (this session, code audit — REVISES the kickoff)

The kickoff's S6-b framing ("apply the candidate's translation to the
affected obstacles — the `_translate_cap` undo list names every moved
glyph") is **incomplete**: `build_pool_from_geometry` contains three GLOBAL
derived passes whose outputs a cap move can perturb non-locally, so
translate-only pool maintenance is unsound:

1. `_annotation_overrides` (serialize.py:684; ~67 s / 6 252 calls ≈ 30 % of
   interf_u's build share) — a shared `Occupancy` seeded with ALL bodies +
   power glyphs, and **placed annotations accumulate into it sequentially**:
   part N's Reference/Value slot choice depends on parts 1..N-1's placements
   AND on every neighbor's body/power geometry. A cap nudge can flip a
   later part's override. Per-part memoization is unsound as-is.
2. `_expanded_subsystem_boxes` — box bboxes expand to fit member parts; a
   member move resizes the box rectangle + textbox obstacles.
3. `_joint_relocate_boxed_ics` — mutates blocking power symbols' sym_at/stub
   based on title-bbox overlap; a move can change who blocks.

Cost split (t0 interf_u pstats): build_pool 223 s cum / 6 130 calls ≈
36 ms/call = `_register_symbol` ~70 s + `_annotation_overrides` ~67 s +
misc ~86 s.

Soundest S6-b decomposition: keep the three derived passes FRESH per score
(they are ~half the build) and cache the REGISTRATION half per part, keyed
on exactly `_register_symbol`'s input surface (lib_id, at, rot, ref/value
texts, override positions) — a pure function, so reuse is byte-identical by
construction; unmoved parts with unchanged overrides hit. Ceiling ~2× on
the build (~7 % e2e interf_u) unless `_annotation_overrides` gets its own
incremental scheme (research-grade: the sequential occupancy accumulation
is the blocker — same shape as the S6 union-find problem, possibly
locality-testable the same way: a move that doesn't change any part's
collision set leaves all overrides fixed).
