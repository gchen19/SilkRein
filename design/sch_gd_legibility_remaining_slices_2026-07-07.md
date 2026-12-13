# sch_gd legibility — remaining slices (scoping for the next session)

**Branch:** `docs/sch-gd-detector-gaps` (off the greenfield→main merge). Predecessor design:
`design/sch_gd_detector_gaps_2026-07-05.md`. Memory: `[[sch_gd_detector_gaps_20260705]]`.

## Where we are (2026-07-07)

The honest legibility floor was **~215** (not the detected 57); 69% was `label_over_pin_text` from the
`Connector_Generic:Conn_NNxMM` IC-placeholder (`circuit_to_spec.map_ic_footprint`, names hidden, NUMBERS
visible). **Fix A (hide those pin numbers) is shipped + enabled in production** (`43048eb8`, gate-train GREEN
fast). That collapsed the bulk. Current floor = **81**, re-ratcheted into
`tests/goldens/sch_gd_emit/legibility_floor_baseline.json`.

### Post-A residual floor by kind (corpus total = 81)
| count | kind | tier | has a fix lever? |
|---:|---|---|---|
| **40** | `wire_through_own_power_body` | HARD | partial — extend `power_glyph_refine` |
| 14 | `label_over_pin_text` | soft | A skips non-`U`/real connectors (may be correct) |
| 12 | `divider_as_floaters` | soft | **no** — detector only (SR-182) |
| 4 | `annotation_over_foreign_body` | HARD | no |
| 4 | `label_over_annotation` | HARD | no |
| 3 | `dense_anchor_cluster` | HARD | no |
| 3 | `wire_over_pin_stub` | **LETHAL** | no |
| 1 | `inter_net_wire_crossing` | **LETHAL** | no |

Concentrated in: tps59124 (15), adp5052 (10), tps546c25 (10), bus_with_third_consumer / tps65263 / tps7h4012 (6 each).

## Invariants the next session MUST respect (hard-won this arc)

1. **Score the FINAL serialized frame, not `res.positions`** and not a tier-subset lex — gate a geometry lever
   on the FULL `diagnose` lex. A lever's local gate is only valid if it is the genuine LAST actor
   (`SR-183`: `power_glyph_refine` mis-ordered EARLY → downstream wire actors rerouted its stub → +1 SOFT it
   never saw). New geometry levers run at end-of-`_run_once`.
2. **Levers are byte-safe opt-in**: param on `_run_once` (default OFF), threaded via the `_passthru` dict,
   called at end-of-pipeline. Default OFF ⇒ the 17 committed goldens stay byte-identical (`emit_golden_fast`,
   which is subprocess-free → reliable even under box load). Enroll in `registry.LEVERS` (a `Lever` with a
   STRICT trigger) only after proving auto-select fires on the target fixture ONLY (all golden-corpus
   fixtures excluded ⇒ goldens byte-identical). Pattern: `connector_ic_compact` (rank 13), `pullup_column`.
3. **Resolve a part's lib_id via `lib_of` = `p.symbol or default_symbol_for(p.ref, p.footprint)`**, never
   `p.symbol` alone — multi-section ICs (adp5052/tps59124/tps546c25) carry `symbol=None` and synthesise the
   connector lib_id from the footprint.
4. **`legibility_counts` returns `{}` for BOTH emit-failure AND genuine-zero.** To measure a fixture whose
   floor may drop to 0, call `serialize_to_file`+`diagnose` WITHOUT the try/except (exception = real failure;
   clean `{}` = genuine zero). Under box contention `diagnose`'s `kicad-cli sch erc` subprocess ALSO returns
   `{}` (false empty) — measure at low load or with retries.
5. **Gate train is flock-serialised box-wide** (shared by 8 repos' runners). Don't edit product files while a
   train runs (scaffold/determinism tests spawn fresh interpreters off the live tree); don't wrap in
   `timeout`; run `kicad_mcp/scripts/sch_gd_gate_train.sh {fast|full}` from `kicad_mcp/`. `emit_golden_fast`
   is the reliable-under-load check; the floor ratchet (`test_legibility_floor`, `slow`, needs `-m ""`) flakes
   under load and is validated by direct per-fixture measurement instead.
6. **Re-baseline discipline** (when a lever changes emitted bytes): regen goldens SELECTIVELY
   (`SCH_GD_UPDATE_GOLDENS=1 pytest test_emit_golden_fast -k "<committed fixtures>"` — never bulk, or you
   create files for the 21 no-`.canon.sch` known-reds), verify `git diff` is minimal/expected, then re-ratchet
   `legibility_floor_baseline.json`.

## The slices

Each is a self-contained work-item. "Recipe" = fixture → (detector if new) → lever in `glue.py` →
end-of-pipeline call gated on trigger → unit test (drops the kind + ERC-clean + byte-safe default-OFF) →
optional strict-trigger selector enrollment → gate.

### S1 — `wire_through_own_power_body` (40, HARD) — HIGHEST VALUE, ~half the floor
A power glyph pierced by ITS OWN pin→glyph stub wire (distinct from `same_net_power_symbol_overlap`
glyph-on-glyph and `overlay_short` wire-over-FOREIGN-glyph). **Extend `layer1_geometry/power_glyph_refine.py`**
(the last-actor glyph relocate/rotate lever — its move-set already relocates glyphs via `_pwr_stub_candidates`
+ rotates). Today its gate counts `same_net_power_symbol_overlap`/`structural_pin_label`; add
`wire_through_own_power_body` to the honest cost it minimises, and prefer the stub-candidate / rotation that
puts the glyph body OFF its own stub. Gate on the full lex not rising. Carriers: the buck / multi-rail banks.
Parallelizable: yes (touches `power_glyph_refine.py` + its gate; disjoint from S2/S3).

### S2 — `divider_as_floaters` (12, soft) — detector exists, build the FIX
`SR-182` gave the `DIVIDER_AS_FLOATERS` detector (`legibility_floor.py` + `_detect_divider_floaters`), no fix.
A 2-R divider drawn as two separated floaters (each resistor label-connected, not wired into a stack). Fix
lever: when the detector fires, wire the two resistors into a vertical stack (mid-node → tap). Follow the
tier-B lever pattern (`current_mirror`, `connector_ic_compact`): toy fixture, lever in `glue.py`, strict
trigger, ERC-preserving. Parallelizable: yes.

### S3 — the two LETHAL kinds (`wire_over_pin_stub` 3 + `inter_net_wire_crossing` 1)
Small count, TOP severity (lethal outranks all in the lex). A net raked across a foreign pin's stub / two
nets' wires crossing. Likely one fixture each; a targeted re-route/relocate lever. Worth a slice for severity,
not mass. Parallelizable: yes.

### S4 — residual `label_over_pin_text` (14) — decide, then act
A's `U*`-ref gate deliberately skips non-`U`/real-connector placeholders (tps59124's 9). EITHER broaden the
gate (if those are also IC placeholders wrongly ref'd) OR accept it (real connectors legitimately show pad
numbers). START by auditing tps59124's residual carriers (are they real connectors or mis-ref'd ICs?). Cheap,
decides whether there's work here at all. Parallelizable: yes (audit-only first).

### S5 — Detector-fidelity round 2 (eyeball the post-A renders)
The original premise: the detector must catch what the eyeball sees. The 3 gaps (SR-180/SR-181/SR-182) came from ONE
eyeball pass on the PRE-A renders. Re-render the corpus post-A and review for NEW undetected classes (the
floor only tracks 9 `LEGIBILITY_KINDS`; more defects exist outside them). Output = a list of new detector
slices. This is the natural PARALLEL FAN-OUT (see below). Feeds future S1-style slices.

### S6 — Research-grade: big-IC unique-net crowding (DEFER, notes only)
tps59124/adp5052/tps546c25's residual is STRUCTURAL — a 49-pin single-edge column stays cramped even with
numbers hidden and detectors clean. Deep fix = a genuine multi-side IC symbol / pin redistribution across 4
edges (D1 symbol-synth was DISPROVEN as relabel-only — a real symbol with pins on 4 sides is the open
question). Long-horizon; not a lever. Keep as a design note, don't loop on it.

### Closed / do NOT pursue
- **Fix B (slide labels off numbers)** — mooted by A (no visible numbers left to slide off).
- **SR-180 (thin-connector wire artifact)** — subsumed by SR-181/A.
- **`group_same_net_pin_labels` enrollment** — user HELD it (modest −16) and A removed the labels it grouped.

## Execution modes

### Parallel-agent plan (one comprehensive pass)
Fan out S1, S2, S3, S4-audit as **independent worktree agents** (each branches from CURRENT HEAD — heed
`[[worktree_agents_stale_base]]`: isolation branches from session-START HEAD, so re-plan if HEAD moved). Each
agent: build its lever DEFAULT-OFF + unit test + toy fixture in its own worktree, prove byte-safe (goldens
unchanged), return the patch — do NOT enroll or commit to the shared branch. Then a SERIAL integration pass
applies them one at a time (the `glue.py`/`registry.py` hunks are additive and non-overlapping — each adds its
own function + registry entry), decides enrollment per lever, re-baselines once, runs ONE `fast` gate train.
Guard: `[[subagent_rogue_commit_check_git]]` — verify git after every fan-out (agents may `git add -A` despite
"don't commit").

S5 (detector round 2) is a separate Workflow: N reader agents each eyeball a slice of the post-A renders
(multi-modal sweep) → a completeness-critic synthesis agent dedups into a ranked list of new detector slices.

### Ralph-loop plan (autonomous, iterate-until-plateau)
```
loop (autonomous):
  1. measure floor by kind         (read legibility_floor_baseline.json, or re-measure at low load
                                     WITHOUT the try/except to avoid the {}-ambiguity)
  2. pick the top residual kind that has a known recipe (S1 > S2 > S3 > S4)
  3. build/extend its lever         (default-OFF, end-of-pipeline, gated on full lex; toy fixture + unit test)
  4. verify byte-safe               (emit_golden_fast 17/17 — reliable under load)
  5. gate                           (fast train; flock-queued — one at a time)
  6. if green AND floor dropped:    enroll (strict trigger, prove goldens byte-identical) → re-baseline → commit → push
     else:                          revert; mark the kind research-grade; move to the next kind
  7. stop when the only residual kinds left are research-grade (S6) or all recipes exhausted
```
Termination is clean (floor plateau / only S6 left). Good ralph-loop shape because it's iterate-until-metric
with a hard stop. Human checkpoint recommended before each enrollment/re-baseline (golden churn).

### Suggested order
S1 (biggest mass) → S3 (lethal severity) → S2 (detector→fix) → S4 (audit, maybe no-op) → S5 (find the next
batch) → S6 (design note only). S1 alone recovers ~half the remaining floor.

---

## Session 2026-07-07 outcome + DEFERRED-SESSION PREP

Executed "fan-out then ralph integrate": 4 parallel worktree agents built S1/S2/S3 + the S4 audit;
I integrated serially. **Memory: `[[sch_gd_remaining_slices_20260707]]`.**

### What is COMMITTED — `6a2193de` (LOCAL ONLY, unpushed)
Three levers, **DEFAULT-OFF**, hand-merged into `glue.py` (+ `power_glyph_refine.py` for S1,
`wire_cleanup.py` for S3, one new test file each). Verified: `test_emit_golden_fast` **17/17
byte-identical**, fast unit tests 17/17, slow carrier tests 4/4. NOT enrolled in `registry.LEVERS`.
- S1 `power_glyph_avoid_pierce` — wins when forced: four_sided_chip 4→0, tps61088 3→1, crystal_load_caps 2→1.
- S3 `derake_uncross` — wins when forced: tps546c25 wire_over_pin_stub 3→0, tps7h4012 crossing 1→0.
- S2 `stack_divider_floaters` — zero corpus payoff (carriers placement-bound); capability only.

### Branch state (for the push decision)
`docs/sch-gd-detector-gaps` was MERGED to main via **PR SR-184** (`fe61804a`). Local tip is **2 unpushed
commits** ahead of both origin/docs and origin/main: `6a2193de` (the levers) + `475137c1` (this prep
doc), sitting on top of what's now in main. Push decision for next session: push the tip to the docs
branch (or a fresh branch) and open a NEW PR to main **after its gate train**. See
`[[ci_architecture_strategy_20260707]]`.

### ⛔ S3 auto-select ENROLLMENT — ATTEMPTED + BACKED OUT (do not retry naively)
Enrolled `derake_uncross` as `Lever` rank 13 (mirrors `pullup_column`), then reverted. Two blockers,
both discovered only by doing it:
1. **tps546c25 never selects derake.** Live auto-select picks `{decap_anchor}` (from
   `_AUTO_LEVER_CANDIDATES`, selection.py:64 — a base candidate grid, PRE-EXISTING) which already
   clears its `wire_over_pin_stub`. derake at rank 13 is pre-empted.
2. **Pathologically slow.** Computing tps7h4012's auto-select WITH derake enrolled ran >93 min
   (killed) — derake's in-build 12-iteration `serialize`+`kicad-cli erc` greedy loop runs inside
   EVERY candidate build the selector evaluates. Disqualifying for the production emit path.
   ⚠ **S1's guard has the same shape** (2× serialize+diagnose per build) → the same slowness risk
   if S1 is enrolled. Strongly consider: these heavy levers may belong as DEFAULT-OFF (deliberate
   invocation) only, not auto-selected. Selection-lock itself was SAFE (the 3 committed
   `test_registry_selects_recorded_combo` fails — diff_pair_mirror/i2c_bidir_ports/indicator_not_anchored —
   are PRE-EXISTING, proven by `git stash` of registry.py; carriers have no `combo.json`).

### 🔑 BLOCKER for any floor re-baseline: the baseline (81) is STALE
The buck-fixture entries in `legibility_floor_baseline.json` carry combo `{}` (the generic FALLBACK
the floor's docstring says it measures), but LIVE auto-select picks `{decap_anchor}` etc. — already
MORE legible (tps546c25 total 10→4 with no new lever). So the honest current auto-select floor is
already below 81 for several fixtures. **Decide first: does the floor measure the fallback-`{}` emit,
or the shipped auto-select emit?** The docstring says both — resolve it before re-baselining, else you
bake pre-existing `decap_anchor` drift and mis-attribute it. Re-baseline mechanics that work:
`json.dumps(base, indent=2, sort_keys=True)+"\n"` round-trips the file byte-exact (minimal diff);
`legibility_counts` cold-builds 49-pin ICs at MINUTES each and its `diagnose` can false-`{}` under
load (measure quiet). A ready-but-SEMANTICS-BUGGY starter script is at
`scratchpad/rebaseline_s3.py` (it used `select_lever_combo_registry` = auto-select, which is the very
semantics question above — fix that before reuse).

### S4 — recipe ready, NOT applied (re-baseline event)
tps59124's 9 residual `label_over_pin_text` = MOSFETs Q1-Q4 (SOT-23-6, `symbol=None`) rendered as
`Conn_01x06` placeholders. Fix A skips them (gate is U-only, `serialize.py:1263`
`str(ref)[:1].upper()=="U"`). Broaden to `str(ref)[:1] not in {"J","P"}`. NOT byte-safe (fix A ON in
prod SERIALIZE_KW) — also re-emits `mosfet_gate_drive.canon.sch` (its Q1 SOT-23→Conn_01x03) → selective
golden regen + floor re-baseline. Net corpus: label_over_pin_text 14→~5 (remaining 5 = bus_with_third_consumer
J1 real-connector 4 + bq25622 1, both ACCEPT).

### Recommended deferred-session order
1. Resolve the floor **fallback-vs-autoselect semantics** → one honest full re-baseline (surfaces the
   `decap_anchor` drift; this is likely the real floor win, independent of the new levers).
2. Decide the home for the heavy S1/S3 levers (default-OFF vs a cheaper-triggered enrollment).
3. Apply S4 gate-broaden (re-baseline event).
4. Push `6a2193de` + open PR; run ONE `fast` gate train on a quiet box.

---

## Session 2026-07-08 — item 1 re-baseline SHELVED (infeasible + counterproductive); S4 SHIPPED

### ✅ Item 1 floor semantics — RESOLVED: measure the SHIPPED auto-select emit (user decision)…
…but the **re-baseline itself was SHELVED** (2nd user decision, after the data came in). The floor
*should* measure `select_lever_combo_registry(spec)` per fixture (what ships), not bare `{}` — backed by
the test docstring and consistency with golden/scorecard/invariants. Executing it, however, hit two walls:

**Wall 1 — computing the shipped combo is INFEASIBLE for real fixtures.** `select_lever_combo_registry`'s
lazy `connection_aware_orient` runs O(N²) `score_pool` builds; on a QUIET box (load 2), fixtures ≥10-13
parts exceed 300 s (lmr33630=10, lt8640=13) and 34-part adp5052 **explodes to 30 GB RAM** before OOM
(faulthandler: the hotspot is `boundary_score.py:2863 score_pool`). So the improvement cases the doc
predicted (tps546c25 10→4, tps59124) can't be measured here without hours / OOM-ing the shared CI box.
(Repeated background runs were OOM-killed on adp5052 — NOT harness kills; `setsid`-detached procs survive,
but the 30 GB blowup during CI bursts kills them. A watchdog driver at
`scratchpad/guarded_rebaseline.py` caps RSS 20 GB / time 300 s per fixture so it can never OOM the box.)

**Wall 2 — where it DID measure, the floor RISES.** The selector optimises its own lex (honest-area /
lethal-hard), NOT `LEGIBILITY_KINDS`, so several fixtures ship a combo WORSE than `{}` on legibility:
| fixture | `{}` | shipped auto-select | combo |
|---|---|---|---|
| ams1117 | 0 | **2** ↑ | connection_aware_orient, port_labels |
| max38641 | 1 | **2** ↑ | joint_power_annotation, port_labels |
| tlv70033 | 1 | **3** ↑ | pin_anchor, port_labels |
| lm2662 | 1 | 0 ↓ | comb_planner, port_labels |
| crystal_rotated | 0 | 0 = | {} |

Net of the 5 measurable `{}` fixtures: **3 → 7** (rises). The predicted wins are exactly the unmeasurable
big ones. So a faithful re-baseline is both uncomputable AND (where computable) raises the floor while
merely EXPOSING the selector's bad trades. **User decision: SHELVE it, keep the current baseline, file the
two root-cause bugs (S7 + score_pool) and ship the tractable work (S4 + push) instead.**

### 🆕 S7 — selector-quality (FILED, deferred): auto-select ships worse-than-`{}` on legibility-kinds
Broad, not just ams1117 (see table). The registry selector's levers (`pin_anchor`,
`connection_aware_orient`) each ADD `wire_through_own_power_body` while improving area/lethal. Recipe: the
floor-rescue in `registry.select_lever_combo_registry` should reject a folded combo strictly worse than
`{}` on `tier_lex(legibility_counts)` (add `{}`/the legibility-kind count as a tie-breaker). Fixes the
regressions at the source AND is the prerequisite for a sane auto-select re-baseline. Bigger scope.

### 🆕 S8 — `score_pool` scalability blowup (FILED): O(N²)+/30 GB on large designs
`boundary_score.py:2863 score_pool` scales pathologically (time AND memory) on big pools — adp5052 (34
parts) → 30 GB; even 10-13-part fixtures blow past 300 s inside the selector's O(N²) orient loop. Blocks
any select-based measurement of large designs. (The prior grid-index perf win, `sch_gd_scoring_perf`, was
not enough for these.) Needed before S7's re-baseline is feasible box-side.

### ✅ Item 2 — heavy S1/S3 levers stay DEFAULT-OFF (capability-only)
Both do serialize+diagnose INSIDE their gate (`derake_uncross`: up to 12 greedy iters × 2 emits;
`power_glyph_avoid_pierce`: 2 emits/build) → the >93-min pathology if auto-selected. NOT enrolled in
`registry.LEVERS`; deliberate-invocation capability + foundation for a future cheap-static-trigger rewrite.

### 🔑 Measurement is subprocess-free (corrects invariant #4's kicad-cli-erc worry)
The path `cached_run_once → serialize_to_file → diagnose(=score_schematic)` is pure-Python (grep: zero
`subprocess`/`kicad-cli` in `boundary_score.py`/`serialize.py`/`corpus_render.py`). So `diagnose` is
DETERMINISTIC regardless of box load — load affects SPEED only (ams1117 measured byte-stable under load
45). The `kicad-cli sch erc` procs seen under load are the CI suite's, not this path. The real cost is
`score_pool` compute (S8), not erc flakiness.

### ✅ Item 3 — S4 gate-broaden SHIPPED
`serialize.py:1263` `str(ref)[:1].upper()=="U"` → `not in ("J","P")`. Verified:
- **emit_golden_fast: 17 committed goldens PASS** (only `mosfet_gate_drive` changed — its Q1 Conn_01x03
  gains `(pin_numbers (hide yes))`, +3 lines; regenerated). The other 21 failures are the pre-existing
  no-`.canon.sch` known-reds (unchanged).
- **tps59124 floor 15→6** (`label_over_pin_text` 9→0; baseline entry updated). `mosfet_gate_drive` floor
  UNCHANGED at 1 (its Q1 numbers weren't producing a counted `label_over_pin_text` — bytes changed, count
  didn't). `bq25622_charger` unchanged (its 1 `label_over_pin_text` is a real J/P connector) and
  `bus_with_third_consumer` unchanged (golden passed → S4 didn't touch its J1).
- Unit tests extended (`test_sch_gd_hide_placeholder_pin_numbers.py`, 9 pass): Q-ref hidden, J*/P* kept.

### Execution state (2026-07-08)
- Item 1 re-baseline: **SHELVED** (see above). Current baseline kept (with the S4 tps59124 15→6 edit).
- Item 3 (S4): **committed**.
- Item 4: push `6a2193de` (levers) + `7043b456` (prep) + S4 commit + these docs → fast gate train → PR.
  Box is a busy shared CI runner; run the train in a quiet window.
