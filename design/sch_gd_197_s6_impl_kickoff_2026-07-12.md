# SR-197 S6 implementation kickoff — incremental-score substrate (next session)

Branch `feat/sch-gd-heldout-corpus` (worktree
`~/SilkRoute/.claude/worktrees/agent-a55fa591f7e7e80a1`, HEAD
`9453bf95` at write time). Prereq reading, in order:

1. `design/sch_gd_197_s6_locality_test_2026-07-11.md` — the validated research
   this implements. Everything below assumes it.
2. `kicad_mcp/scratchpad/s6_locality_test.py` — the committed harness; its
   `_predict()` IS the reference implementation of the test (conditions 1–6).
3. `design/sch_gd_197_vlm_proxy_and_s5_2026-07-11.md` §8–§10 — where the walls
   stand (sonde_u ~34 s, interf_u ~521 s, kit ~4 848 s; T1 = "kit/interf_u in
   a few minutes" ⇒ kit needs ~10×).

## 0. What S6 is (one paragraph)

Every remaining wall actor is candidate-descent-shaped: rigidly translate a
small glyph set (a cap + its wires/labels/power symbols, or one label + an
optional stub), score the WHOLE frame, accept-or-revert. ~600–6 500 full
scores per run buy a handful of accepts. S6 replaces "score the whole frame"
with "prove the global passes unchanged in O(k), then recompute only the
violations/costs the k moved glyphs touch" — measured: the globals are
invariant for 64–97 % of candidates, and a candidate touches only 1–13 % of
the pairwise work. Ceiling 5–15× on `_score`; on interf_u the globals alone
are ~25–30 % of the wall (26 ms × 6 450 calls), so even the first slice pays.

## 1. Slice plan (each independently gateable; land in this order)

### S6-a0 — input-equality memo for the globals (lowest risk, do first)
Cache, per descent (state lives in the CALLER, threaded in — see §2):
`(edges, anchors) → (conn_resolved, wire_nets_by_uuid, merge_violations)`.
`edges = {wire_uuid: (ka, kb)}`, `anchors = {uuid: (key, net)}` — exactly the
harness's `_capture`. On dict-equality vs the cached frame (C-level `==`),
reuse all three outputs — **byte-identical by purity** (same input, pure
function). Measured coverage: 58–67 % of consecutive frames on the held-out
boards (no-change column), 44 % tps61235, 2.5 % mcu. Keep a 2–4-entry LRU so
the revert-to-baseline re-score after every rejected candidate also hits.

### S6-a — locality fast path (the research payoff)
On memo miss, diff the two frames (O(W) dict pass — still ≪ the 26 ms full
pass on interf_u), derive the changed occurrences, and run conditions 1–6
verbatim from `s6_locality_test.py::_predict`. On PASS, reuse the cached
outputs with two adjustments; on FAIL, full recompute + refresh cache.

Implementation musts (all from the research doc §5 + measured unsound cases):
- **Conditions 5–6 are NOT optional.** The `_infer_wire_nets` fallback
  (`boundary_score.py:1678`) colors uncolored components by wire-SPAN ×
  anchor-coord coincidence (`_seg_passes_through_point`, tol 0.1). Without
  them the test is measurably unsound (2 frames tps61235, 34 real crossings
  interf_u). Use RAW endpoints for span checks, not the rounded keys the
  harness used. Grid the uncolored-wire spans + anchor coords (the harness
  brute-forces → its 19 ms test-µs max tail; the grid removes it).
- **Never reuse the raw parent forest.** Path-compressed parent POINTERS can
  reference moved coords from unmoved entries. Resolve once at build into
  `coord → component_id` (O(W)); on a passing move the maintenance is O(k):
  delete k old coords, insert k new coords with the same ids.
  `_detect_lethal_wire_through_pin`'s terminal exemption + `wire_keys` then
  read current coords correctly. The `conn` tuple consumers
  (`_infer_wire_nets`, WTFP, net-merge) need a compatibility shim or a new
  resolved-form parameter — pick ONE representation and convert at the seam.
- **Merge violations**: identical as a SET under a passing test, but
  `location=root` (a coord) translates when a whole component rigidly moved.
  Translate cached locations for moved roots (preferred — diagnose overlays
  stay honest). The refine/glue gates never read locations, so this cannot
  change accepts.
- **add/remove frames** (phase-2 stub appends, cross-actor surface swaps):
  always full-recompute. They are 0.5 % (mcu) – 33 % (tps61235) of frames;
  the structured single-stub delta rule (research doc §4) is a LATER
  extension, not this slice.

### S6-b — persistent pool (apply/revert instead of rebuild)
`build_pool_from_geometry` is 14.5 % of interf_u `_score`. Maintain ONE pool
per descent; apply the candidate's translation to the affected obstacles'
bbox/anchor (the `_translate_cap` undo list names every moved glyph), revert
on reject. This also gives S6-c stable obstacle identity for free and makes
the S6-a frame-diff O(k) (the undo list IS the diff — no O(W) pass at all).
Gate: pool-equivalence assert vs a fresh `build_pool_from_geometry` on every
Nth candidate under a debug env var, plus the standard byte gates.
CAUTION: obstacle bboxes are derived from glyph geometry by `_register_*`
parsers — a rigid translation of a glyph translates its bbox exactly (all
bboxes are axis-aligned and translation-equivariant); rotations (phase-2
label rotation candidates) change bbox SHAPE → recompute those obstacles
through the real `_register_*` path, don't hand-translate.

### S6-c — pairwise-violation delta
Cache the violation list keyed by ascending `(i, j)` obstacle-index pairs
(exactly `score_pool`'s `sorted(_cand)` iteration). Per candidate: drop
cached pairs touching changed obstacles, re-classify changed × grid-neighbor
pairs, splice in canonical (i, j) order. Measured: 1.0–12.8 % of pairs per
candidate. Conservative invalidation for the consulted indexes
(`pin_tip_anchors`, `pin_owning_body`, `body_nets`): also re-classify any
pair whose obstacle sits at a coord that entered/left those indexes (their
entries change only for moved glyphs; maintain them O(k) from the undo list).
The two escalation passes (`_escalate_dense_wire_clusters`,
`_escalate_stacked_annotations`) are cheap (O(V) / anchor-local) — rerun them
whole on the spliced list rather than delta-ing them.

### S6-d — canonical re-sum (bit-exactness backbone for b/c/e)
`aw_cost.total`, lex counts, hygiene counts, pin_text_soft, caption count are
aggregates over ORDERED contribution sequences. NEVER incrementally
add/subtract floats (associativity breaks bit-identity). Delta the
SEQUENCES, then re-sum the full sequence in canonical order — O(V) float adds
(~µs) per candidate. aw_cost's three sources each have a canonical order:
violation-list order, ascending-index raw-scan pairs, pin_texts × crowd.

### S6-e — hygiene + CA-proximity delta
`detect_wire_hygiene(pool=, segs=)` (11.6 % interf_u) is per-wire×body —
recompute only moved wires / wires near moved bodies via the occupancy grid.
`derive_critical_attachments(..., plan=_ca_plan)` proximity: only moved pins'
attach distances change.

## 2. Where the state lives + plumbing

Per-CALLER cache object (e.g. `ScoreCache` in a new
`kicad_mcp/authoring/sch/score_cache.py`), created by `refine_for_legibility`
and threaded into `score_pool(pool, ..., cache=...)` (a new optional kwarg,
`None` ⇒ today's path byte-identical). Do NOT use a module-global keyed
cache: the capture stream showed actors interleave (surface swaps), and a
global cache would thrash + risk cross-actor reuse. Rollout order for
consumers: `legibility_refine._score` first (its `_translate_cap`/`_revert`
undo list gives exact moved-glyph sets), then glue `_score_fn`/`_score_fn_rake`
(S5.4 already moved them onto `build_pool_from_geometry` — same seam), then
pierce `_counts`, then `resolve_pin_stub_crossings`' scorer. Note the flag
surfaces differ per call site (`detect_net_merge=True` everywhere in the hot
paths — glue.py:1659/1813/1836/2465/2606/2751 — but double-check each site's
other detect_* flags before assuming one cache shape fits; cache outputs are
keyed by the full detector-flag tuple to be safe).

## 3. Byte-identity gates (the non-negotiables, per slice)

1. 17 committed emit-goldens (`test_golden_harness.py`) + 16 pool-contract
   tests (`test_pool_from_geometry.py`).
2. destack=False validator: `scratchpad/inmem_score_validate.py` — 17/17.
3. Full-pipeline artifact byte-diff on the 5-board corpus (mcu, bq25622,
   sonde_u, esp_prog, tps61235) vs pre-change artifacts — the S5.4 method.
4. Per-candidate shadow mode for S6-a/c during development: env-var-gated
   `assert incremental == full` on every Nth score; run one full board per
   actor with N=1 before removing.
5. Gate train `fast` tier minimum before commit (product change, not
   LOW-RISK); `scripts/sch_gd_gate_train.sh` from `kicad_mcp/`, flock queues.

## 4. Measurement protocol (the honest numbers)

- Controlled interleaved same-process A/B ONLY (see memory
  `controlled_interleaved_ab_not_cross_load`; ≥30 reps for sub-2× effects —
  the S5.1 mcu 0.86×→1.18× lesson).
- py-spy for relative splits, cProfile only for call counts (§9 caveat:
  cProfile billed aw_cost 30 % where the real delta was far less).
- Re-wall order after slices land: sonde_u (fast sanity) → interf_u
  (expect ≥1.3× from a0+a alone) → kit LAST and only py-spy-instrumented
  (80 min; never cProfile it). Quiet box (load < 8), check
  `pgrep -af 'pytest|freerouting'` first.
- Expected checkpoints: a0+a → interf_u ~521 s → ≤ ~390 s. b/c/d → the 5–15×
  `_score` ceiling starts showing on sonde_u/interf_u e2e. kit re-wall only
  after glue `_score_fn` + pierce `_counts` are on the substrate (kit spreads
  across all four actors — sch_gd_197_vlm_proxy §T0 Finding 1).

## 5. Session-start checklist

1. `git -C <worktree> pull` (branch is PUSHED at `9453bf95`); confirm PR SR-228
   (`fix/217-final-frame-guard` → this branch) state — if merged, rebase noise
   is possible in glue.py's tail (guard gate sits after `_run_once`; S6
   touches `_score`/score_pool — no overlap expected, but check).
2. Check no gate train running (`/tmp/kicad_mcp_gate_train.lock`, CI runner).
3. Slice order: a0 → a → (re-wall interf_u) → b → c+d together → e →
   (re-wall all four boards, then kit).
4. If a slice stalls on byte-identity, ship what's green and record the
   failing frame as a repro in scratchpad — do NOT weaken a gate to pass.

## 6. Success criteria

- T1 progress: interf_u under ~2 min wants a0+a+b/c/d on refine; kit under
  ~10 min additionally wants the substrate under glue hop-reroute + pierce.
- Every slice default-ON only if bit-identical by construction + gates green;
  anything weaker lands default-OFF behind a flag (repo lever convention).
- If, after b/c/d, kit is still >2× from T1: the remaining lever is S7
  (candidate pre-filter) — with the incremental scorer it becomes sound
  (exact cheap re-scores, not heuristic bounds); design there, not caps.
