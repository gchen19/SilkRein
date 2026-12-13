# SR-197 session 2026-07-11 — VLM score-vs-visual proxy check + S5 slices

Branch `feat/sch-gd-heldout-corpus`. Continues
`design/sch_gd_197_score_perf_next_kickoff_2026-07-11.md`. Two threads this
session: (1) the user-mandated **VLM proxy check** — is the score the refine
descent optimizes a good proxy for *visual* legibility? (2) the next perf
slices (S5.x), T0 re-measure pending a quiet box.

---

## 1. VLM proxy check — design

Harness: `scratchpad/vlm_refine_ab.py`. Per board, one process, two arms
differing ONLY in `legibility_refine` (OFF vs ON, default combo otherwise):
`_run_once` → `serialize(**SERIALIZE_KW)` → artifact scored with the exact
`_score` instruments (`build_pool_from_sch` → `score_pool(detect_net_merge=True)`
→ `area_weighted_legibility_cost`) → `annotate_schematic` (full `diagnose()`
lens + defect overlay) → PNG eyeballed (this is the VLM step). The ON arm also
captures the descent's own report (`cost_before/after`, `n_accepted`,
internal-frame lex) via a wrapper.

Renders: `kicad_mcp/renders/schematic/2026-07-11/197-vlm-<board>/`.
Raw JSON: `scratchpad/vlm_refine_ab.json`.

## 2. Results (numbers)

| board | arm | wall s | artifact lex | artifact aw_cost | diagnose lex | descent report |
|---|---|---|---|---|---|---|
| mcu_decoupling_congestion | OFF | 2.5 | (0,1,12,23) | 80.53 | (0,1,12,24) | — |
| mcu_decoupling_congestion | ON | 37.1 | (0,0,12,17) | **33.79** | (0,0,12,17) | 15 accepted; cost 99.93→39.89 |
| bq25622 | OFF | 1.4 | (0,0,12,7) | 24.29 | (1,1,3,7) | — |
| bq25622 | ON | 6.8 | (0,0,12,7) | 24.29 | (1,1,3,7) | 0 accepted; internal frame lex (3,2,13,4)! |
| sonde_u (held-out) | OFF | 13.2 | (5,8,78,62) | 1755.7 | (17,10,32,61) | — |
| sonde_u (held-out) | ON | 70.5 | (4,7,78,64) | **1781.6 (WORSE)** | (16,10,32,63) | 5 accepted; internal cost 1503.7→1387.4 |
| esp_prog (held-out) | OFF | 3.1 | (0,1,52,48) | 689.6 | (0,8,7,48) | — |
| esp_prog (held-out) | ON | 23.7 | (0,1,52,48) | **690.2 (flat)** | (0,7,6,48) | 5 accepted; internal cost 683.1→580.1 |
| tps61235 | OFF | 1.9 | (0,0,11,11) | 78.3 | (0,1,6,11) | — |
| tps61235 | ON | 3.0 | (0,0,10,9) | **53.8** | (0,1,5,9) | 4 accepted; internal cost 38.13→37.91 |

## 3. VLM verdict (renders eyeballed)

- **mcu (tuning scale): score IS a good visual proxy.** OFF shows the C10/C11
  body-overlap HARD and a cramped diagonal cap chain; ON visibly spreads the
  three cap fans and the overlap marker is gone. The 99.9→39.9 descent bought a
  genuinely more legible sheet.
- **sonde_u (held-out scale): score is a WEAK visual proxy.** The sheets are
  near-identical at a glance. The dominant visual defect — a dense pile of
  inter_net_wire_crossing lethals + wire_through_own_power_body HARDs below the
  left 74LS125 (~(175,140) mm) — is pixel-identical in both arms; the refine
  pass can't touch it (it only nudges caps / slides labels). The 5 accepted
  nudges moved peripheral caps (C2/C3); one was real (cleared the
  wire-through-C2.2 lethal). Meanwhile the descent's internal −116 cost
  "improvement" **inverted to +26 on the shipped artifact** (1755.7→1781.6,
  cosmetics 62→64) — the §1.5 frame gap of
  `design/sch_gd_next_scoped_kickoff_2026-07-11.md` (in-memory destack=False
  frame excludes serialize's relocate_crossing_stubs / de-stack / centering,
  and wire_hygiene + glyph_pierce_refine run AFTER refine) reproduced on the
  SR-197 corpus.
- **esp_prog (held-out): proxy under-reports a real (small) gain.** ON is
  visibly slightly cleaner (one wire_through_own_power_body HARD gone, the
  Y1/27pF crystal cluster decluttered, load-cap C2 pulled 19.4→15.2 mm toward
  Y1) — but the artifact cost is FLAT (689.6→690.2). Internal −103 ≠ artifact 0.
  Both held-out boards show the descent's in-memory win not surviving
  serialization; the direction of the residual just differs.
- **tps61235 (tuning): opposite divergence, favorable.** Internal claims −0.2;
  the artifact improved −24.5 with lex (0,0,11,11)→(0,0,10,9).
- **bq25622: frame gap in its rawest form.** Refine was a no-op (0 accepted),
  yet its internal frame scores (3,2,13,4)/39.99 where the artifact is
  (0,0,12,7)/24.29 — the gate evaluates a frame 3 lethals apart from what
  ships. Also a lens gap on the artifact itself: production lex (0,0,…) vs
  diagnose (1,1,…) — diagnose sees a lethal+HARD the production scorer excuses.

## 4. Implications

1. **For SR-197 (perf): unchanged mandate, sharpened payoff.** At held-out scale
   the refine pass is ~81 % of the wall (sonde_u 13.2→70.5 s) and currently buys
   ~1 lethal per board. Fast `_score` is still the gate to iterating on ANY of
   this — but perf alone won't make refine *valuable* at scale.
2. **legibility_refine needs the SR-183 treatment** (what main gave
   `power_glyph_refine`): final-frame gating — accept on the serialized frame's
   cost, not the in-memory destack=False frame — or at minimum a wholesale
   final-frame guard (revert the whole pass if the artifact cost rose). On
   sonde_u the current gate ships a strictly worse artifact by its own metric.
   Filed as issue SR-217.
3. **The proxy hierarchy is confirmed at scale**: descent cost <
   artifact honest cost < diagnose lens < the picture. Every gate above the
   picture must be anchored to the FINAL serialized frame + FULL diagnose lens
   (the §1.5 rule) — the refine gate currently violates both at scale.

## 5. S5 slices landed this session

- **S5.2** — `_foreign_body_area` (serialize.py `_annotation_overrides`) routed
  through the new `Occupancy.overlap_area()` grid method (S4's index). Byte-
  identity: grid candidates return in insertion order; pruned items are
  non-overlapping (contribute exactly 0.0) → float sum bit-identical.
  Gate: 17 emit-goldens + pool contract + destack=False validator — GREEN;
  gate train fast 478 passed.
- **S5.1** — SHIPPED: score_pool used to build the wire-endpoint union-find
  4× per call (`_infer_wire_nets` ×2 — score_pool body + recompute inside
  `_detect_lethal_wire_through_pin` — plus that detector's own terminal-pin
  union-find, plus `_detect_lethal_net_merge`'s). Now `_build_wire_connectivity`
  runs ONCE per score_pool and is threaded through as optional params (None →
  compute, external callers unchanged ⇒ byte-identical by construction; the
  build loop is verbatim, path compression never changes roots).
  **Measured (controlled interleaved A/B, `scratchpad/s51_conn_ab.py`, min-of-N,
  byte-identity asserted in-process):** score_pool sonde_u **1.52×**,
  tps61235 1.28×, esp_prog 1.21×, mcu 1.18×. (First 12-rep mcu read 0.86× —
  load jitter on the shared box; 30-rep interleaved settled at 1.18×. The
  measurement-protocol lesson holds even for interleaved runs: use enough reps.)

## 5b. Frame-gap decomposition (sonde_u)

`scratchpad/frame_gap_decompose.py`: serialize the SAME refine-ON final
geometry under every SERIALIZE_KW variant — including the descent's own frame
(destack=F, no relocate/center/snap) — and score each artifact. **All variants
score ≈1781.6** (cosmetic-only wiggle 57–64), nowhere near the descent's
cost_after=1387.4. **Serialize-time cosmetics are EXONERATED.**

`scratchpad/inmem_validate_heldout.py` then cleared the other suspect: the
S3-c contract (`build_pool_from_geometry` ≡ serialized-frame pool) **HOLDS on
held-out boards** — sonde_u + esp_prog: lex/cost/hygiene/obstacle-multiset all
identical. The in-memory pool is NOT the leak; Opus 4.8's S3-c work is sound
at scale.

Full attribution (`scratchpad/frame_gap_actors.py`): with
`wire_hygiene=False, glyph_pierce_refine=False` the refine-frame artifact
scores 1543.5 / lex (6,13,103,49); the ship pipeline scores 1770.4 / lex
(4,7,79,57). So the downstream actors trade **+~230 area-cost for
−2 lethal −6 HARD −24 SOFT** — by design (hygiene reroutes around bodies with
longer, busier paths). At held-out scale the refine descent's −116 (8 % of a
~1500 floor) is simply swamped by that trade; at tuning scale (mcu −60 %) it
isn't. Residual descent-vs-1543.5 delta = instrument differences at ship time
(ship serialization doesn't pass driven_power_nets; ca coverage differs).

Consequence: legibility_refine's per-nudge gate is honest for its frame, but
its VALUE judgment at scale must be made post-hygiene — a wholesale
final-frame guard (accept the whole pass only if the post-downstream artifact
improves) is the right "SR-183 treatment", not per-candidate final-frame scoring
(which would multiply the wall by the serialize cost again).

## 5c. S6 feasibility probe (globals invariance during descent)

`scratchpad/s6_globals_invariance.py` — hash `_infer_wire_nets` output +
net-merge violation set per call across a full `_run_once`:

| board | infer calls | distinct maps | consecutive changes | modal share | net-merge modal |
|---|---|---|---|---|---|
| tps61235 | 558 | 19 | 96 (17 %) | 0.25 | 0.97 |
| mcu_decoupling_congestion | 3104 | 10 | 39 (1.3 %) | 0.95 | 0.99 |
| esp_prog | 2156 | 39 | 165 (7.7 %) | 0.15 | 1.00 |
| sonde_u | 1986 | 40 | 102 (5.1 %) | 0.13 | 0.97 |

Read: 83–99 % of candidate scores leave the wire-net map unchanged; the
net-merge set is ~97–100 % invariant. So S6's "globals unchanged" fast path
would hit ~90 %+ of the time — but the blocker stands: verifying invariance
cheaply without recomputing the global pass IS the research problem
(union-find has no cheap sound locality test today). Numbers say the prize is
real; the safe S5 path (dedup + share the union-find within one score_pool
call) is the tractable slice of the same cost.

## 6. T0 results (kit; interf_u in flight)

**kit `_run_once` wall = 11 199 s (3.11 h)**, started at load 4.16 (box mostly
quiet; a ~30-load stretch mid-run). Post-S3/S4/S5 the T1 bar ("a few minutes")
is off by ~50× at 160 parts. The cProfile pass was killed — py-spy sampling
(zero overhead) replaced it: 13 manual stack dumps across the run +
`scratchpad/t0_kit_pyspy.speedscope` (8 998 samples @50 Hz; ⚠ the 180 s window
straddled the wall-pass tail and the first minutes of a second run, so shares
are a two-phase blend — the *targets* below appear in both phases and in the
manual dumps).

**Finding 1 — the kickoff's "refine is ~89 % of the wall" does NOT transfer to
part-count scale.** On kit the wall spreads across FOUR score-gated actors:
`resolve_inter_net_crossings` ~31 % (via glue's `_score_fn`/`_try_reroute_hop`),
`refine_glyph_pierce` ~29 % (`_counts`), `refine_for_legibility` ~25 %
(`_score`), and `resolve_pin_stub_crossings` (`_polyline_clean` /
`_seg_through_bbox`, caught in dumps at the 3 h mark). "Do not scope a fix off
sonde_u alone" was the right warning.

**Finding 2 — the leverage is the shared substrate, not any one actor:**
- `score_pool` 43 % total (S5.1 lands directly on this);
- **`derive_critical_attachments` ~24 %** — `_consumer_pins`/`_pin_count` walk
  `circuit.nets`×parts and `_spec_get` alone is **14 % SELF**. These are pure
  functions of the SPEC, which never changes during a run — only the pin-xy
  proximity part is geometry-dependent. → **S5.3: memoize the spec-derived
  half per run** (byte-safe: identical inputs ⇒ identical output), re-derive
  only proximity per call.
- **the serialize→parse round-trip is still alive outside refine**:
  `score_schematic` 40 % total, `_fast_loads` + a raw sexpdata path in samples —
  `resolve_inter_net_crossings` / `resolve_pin_stub_crossings` score through
  the SERIALIZED frame; S3-c only converted `legibility_refine._score`.
  → **S5.4: port `_score_fn` to `build_pool_from_geometry`** (S3-c-shaped;
  the contract harness already exists, incl. the held-out validator).
- `_build_pin_owning_body` 9 % self → S5.5 candidate (grid/share per pool).

**interf_u (quiet box, load 3.65 @start): wall = 583.3 s (9.7 min)** — was
~1045 s at S3-a time, so the S3-c/S4/S5.1 chain roughly **1.8×**'d it. Still
above the T1 bar; kit (11 199 s) is the real outlier.

**interf_u relative split** (cProfile, 2.6× overhead, shares valid;
`scratchpad/t0_interf_u.pstats.txt`; run includes S5.1, predates S5.3):
`refine_for_legibility` = **93 %** of `_run_once` (5 921 `_score` calls) — the
kickoff premise HOLDS on the net-dense axis (kit's four-actor spread is the
part-count axis). Inside `_score`: score_pool 37 %,
**area_weighted_legibility_cost 30 % — 331 s SELF** (`_overlap_area` called
1.08 **billion** times, `_symbol_owner` 304 M — the next slice, S5.6:
grid/precompute the cost loop), build_pool_from_geometry 14.5 %
(`_register_symbol` 70 s + `_annotation_overrides` 67 s), detect_wire_hygiene
11.6 %, `_infer_wire_nets` 8 % (single post-S5.1 build; further = S6),
derive_critical_attachments + `_pin_count` ≈ 7 % (reclaimed by S5.3).

**T0 verdict / slice ranking:** S5.3 (shipped, ~7 % interf_u + a kit-scale
multiple), then **S5.6 area_weighted cost loop** (30 % interf_u), then S5.4
(port glue `_score_fn`/stub-resolver to the in-memory pool — kit's
serialize+disk-write-per-candidate path), then S6/S7 (research-grade).

## 7. Parallel track (user-directed)

Item A of `design/sch_gd_next_scoped_kickoff_2026-07-11.md` (SR-126 production
lex blind to `wire_through_own_power_body`) delegated to a subagent on
`fix/126-lens-gap` off `greenfield-sch-motif-library` — scorer-side, no
collision with this branch's refine/pool churn. Report pending.

## 8. Session close (late additions)

- **S5.3 SHIPPED** (`0a3c37ec`, train GREEN 478): spec half of
  derive_critical_attachments precomputed once per run
  (`build_critical_attach_plan`), threaded through `_score` / `_counts` /
  glue `_score_fn` (`score_schematic(ca_plan=)`). 11× on the derive call.
- **S5.6 SHIPPED** (train GREEN 478): grid-pruned both
  `area_weighted_legibility_cost` scans + hoisted `_symbol_owner`.
  Bit-identical incl. contributor lists (brute-force vs git-HEAD impl,
  6 boards). aw_cost 4.7× (sonde_u); **e2e `_run_once(sonde_u)`
  47.6→34.2 s = 1.39×**.
- Cumulative sonde_u arc: ~149 s (pre-S3) → ~34 s (post-S5.6) ≈ **4.4×**;
  interf_u 1045→583 s pre-S5.3/S5.6 — re-measure next session (expect
  meaningfully under 583 s with S5.3+S5.6, which target its two biggest
  buckets after score_pool).

### Next-session kickoff (ranked)
1. **Re-measure interf_u + kit walls** post-S5.3/S5.6 (harness:
   `scratchpad/t0_wall_profile.py`; py-spy for kit — do NOT let the cProfile
   pass run on kit).
2. **S5.4** — port glue `_score_fn`/`_score_fn_rake` (+ the label-slide
   `_hard_of` and `resolve_pin_stub_crossings`' scorer if same-shaped) off the
   serialize→temp-file→parse path onto `build_pool_from_geometry` +
   `score_pool`. The detector-surface flags differ per call site (pre-Phase-4
   surfaces — read the comments); the held-out validator pattern is the gate.
   This is kit's biggest lever (score_schematic ~40 % of its blended profile).
3. **SR-217** — wholesale post-hygiene final-frame guard for legibility_refine.
4. **SR-126 follow-up** — push/PR `fix/126-lens-gap` (subagent work, commit
   `f09e6ea6` in ~/SilkRoute) after user sign-off; guard
   enrollment needs a corpus sweep.

## 9. Post-close additions (same day, loop continued)

- **S5.4 SHIPPED** (train GREEN 478): glue's hop-reroute gates
  (`_score_fn`/`_score_fn_rake`) now score `build_pool_from_geometry` in
  memory instead of serialize→temp-file→`score_schematic` per candidate.
  Byte-identity: 17/17 fresh emit-goldens + full-pipeline artifact byte-diff
  on 5 boards vs the morning's pre-S5.3 artifacts — all BYTE-IDENTICAL.
  Payoff is kit-shaped (score_schematic ≈40 % of kit's blended py-spy
  profile); re-wall kit next session.
- **interf_u re-wall post-S5.3/S5.6: 521 s** (quiet box; 583 s same-day
  before them; 1045 s at S3-a → cumulative ≈2×). More modest than sonde_u's
  1.39× because **cProfile inflates tight pure-Python loops** — it billed
  aw_cost at 30 % where the uninstrumented delta says far less.
  ⚠ Measurement-protocol addendum: use py-spy SAMPLING for relative splits;
  trust cProfile only for call counts / structure, not shares.
- Remaining next-session ranking is unchanged (§8) except S5.4 is done:
  (1) kit re-wall (py-spy only), (2) SR-217 final-frame guard, (3) SR-126 push/PR
  decision, (4) S6/S7 research if perf still gates.

## 10. kit re-wall (session-closing measurement)

**kit `_run_once` = 4 848.5 s (80.8 min), load@start 3.01 — vs 11 199.4 s
pre-S5.3 same-day quiet-box baseline = 2.31×.** The S5.3/S5.4/S5.6 trio more
than halved the worst board. Held-out walls now: sonde_u ~34 s (4.4× vs
pre-S3), esp_prog fast, interf_u ~521 s (2×), kit ~4 850 s (2.3×). T1 ("kit /
interf_u in a few minutes") still needs another ~10× on kit — that's S6/S7
(incremental score / candidate pre-filter) territory plus possibly capping the
per-actor candidate counts; all remaining levers are research-grade, per the
original kickoff's assessment. Measurement note: launcher-PID pitfalls twice
this session — `$!` after a heredoc-nohup and `pgrep|head` both grabbed a
sleeping WRAPPER (wchan=do_wait, 0 % CPU) while the real worker ran at 99 %;
check the child, not the wrapper, before declaring a run stuck.
