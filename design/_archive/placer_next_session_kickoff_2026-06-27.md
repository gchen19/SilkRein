# Next-session kickoff: placer — after the fine-arrangement work

**Branch:** pcb-pipeline-dev (pushed, HEAD `3f312c7`). **Read first:** this doc +
`design/multirail_placement_frontier_2026-06-27.md` (the active frontier) +
`design/placer_fine_arrangement_result_2026-06-26.md` (the closed single-IC work).

## ▶ START HERE NEXT — redirect #2 residual is now pour/via + keep-out, not placement
**Redirect #2 lever B SHIPPED** (`generate_gate_escape_vias` / `_stamp_recipe_gate_escapes`,
this session) — the external-FET gate/PGND nets escape onto a free inner/back layer via a
DRC-filtered via-in-pad at both terminals, auto-enabled on a recognized half-bridge
(tri-state `gate_escape=None|True|False`, integrated/no-FET ⇒ byte-identical). **Real
Freerouting, full build path: tps59124 13 → 11** (rail-2 DRVH2 + LL2 route). Full write-up
+ the two tuning lessons (via must be 0.3 mm not 0.25 — the 0.25 half-routes a marginal
pin and regresses 13→14; gate/PGND only, companions regress) in
`design/powerstage_routability_scoping_2026-06-27.md` (Status — lever B). Tests
`tests/test_gate_escape.py` (6) + placement/corpus gates (100) green.

**The tps59124 residual 11 is now OUT of placement/escape scope:** wide LL1(4)/GND/VIN_PWR
= pour/via (dogbone class); EN1/EN2 = boxed companions KRT calls *congestion* (route_feedback
won't move them, via-in-pad on them regressed); rail-1 DRVH1/DRVL1/PGND1 still cross (hemmed
by EN resistors + the all-layer keep-out — rail-2 took the escape, rail-1 is too crowded).
Next gains need the keep-out opened over a gate channel OR coordinated multi-part placement —
both bigger levers. Lower-hanging fruit elsewhere: tps546c23 (0.603 intent, the new
low-water multi-rail board) placement, or the lmr33630 frozen-cascade item (#1 below).

**Lever C (floorplan rep) was INVESTIGATED and DEFERRED — its premise was wrong** (full
diagnosis `design/leverc_floorplan_scoping_2026-06-27.md`). The residual multi-rail
`side` misses are a side-hint↔synthetic-footprint-pinout DATA mismatch, not an
arrangement problem: gold recipes have hints within 1 octant of their pin (bq25622 7/10
exact), the no-gold parts don't (tps59124 9/11, tps546c23 15/21 ≥2 octants off). The KRT
oracle confirms the side misses aren't the routability bottleneck (that's the power/gate
cluster: VBST/DRVH/PGND/VIN_PWR). A floorplan rep chasing those hints would drag
companions OFF their pins to satisfy a metric misaligned with the footprint AND
uncorrelated with routability.

**Redirect #1 SHIPPED (`dc9b1e6`): side-term robustness.** `score_datasheet_intent` marks
the side term NOT-APPLICABLE when a majority of a part's hints are ≥2 octants off their
pin (footprint ≠ datasheet pinout). Gold-safe (golds <50% misaligned → guard never fires
→ byte-identical, 147 tests). Only the 2 mismatched parts move, and they RISE (phantom
misses stop dragging them): **tps59124 0.755→0.834, tps546c23 0.532→0.603**. Follow-on:
the FB/TRIP hint-lean (`_FB_HINT_BIAS_MM`, d6ec5a3) was then revealed as Goodhart (it
regressed every PHYSICAL term once side was ungraded) → set to **0.0**; the FB pass still
freezes each divider cohesively (pair-cohesion, no phantom lean).

**Redirect #2 lever A SHIPPED (`1a74cc4`): auto-enable route_feedback for external-FET
bucks.** Full scoping `design/powerstage_routability_scoping_2026-06-27.md`. FIRST avoided
the trap: the bare build's 27-unrouted is a dangling-via artifact (gnd_stitch→un-poured
plane); on the real route stack (4L+planes+vias) tps59124 is **20 unrouted, 4
placement-bound**. The `route_feedback` loop (placement↔routing, KRT probe as accept gate)
now AUTO-ENABLES on a recognized half-bridge (`_maybe_route_feedback` gates on
`recognize_half_bridges`); running it IN-BUILD (before via stamps → moved parts get vias)
gives **tps59124 20→13 unrouted on real FR** (pb 4→1, 2 moves). Byte-identical for every
non-FET board (recognizer returns []); 150 tests + new auto-enable test.

**Next — redirect #2 lever B (deferred, research-grade):** the residual 13 is wide
LL1/GND (pour/via, out of placement scope) + the structural cluster-standoff↔gate-routing
tension. `route_feedback` stalls after 2 moves (single-part greedy; already drives pb 4→1,
so the rest is congestion single relocations can't open — coordinated multi-part moves are
the improvement). Lever B = inner-layer gate escape (route DRVH/DRVL/PGND on an inner
layer so they don't fight the F.Cu companion ring). Floorplan rep (lever C) stays deferred
unless a REAL-footprint multi-rail part (side reliable) needs it.

## Where we are (banked — don't re-derive)

The within-topology fine-placement gap is **closed** for the single-IC golds. The
placer's refine now optimises the GATE's own scorer in-memory
(`refine_objective="considerations"`, module `considerations_objective.py`) + a
coarse **re-side move** + relaxed seed-guards + an orient term. Results
(`scratch/eval_topology_corpus.py`):

| gold | before | now | gold ceil |
|---|---|---|---|
| max38641 | 0.959 | **1.000** | 1.000 |
| tps61235 | 0.883 | **1.000** | 0.970 |
| bq25622  | 0.967 | **0.991** | 0.988 |
| lmr33630 | 0.987 | 0.987 | 0.999 ← only residual |

Default build path is **byte-identical** (every lever gated on
`place_considerations` / `refine_objective=="considerations"` / `reside_move`,
all default-off except where `place_best` opts in). 207 placer tests pass.

**Metropolis annealing (`refine_anneal`) is a DEAD END as a gain lever** — see the
result doc. Its apparent bq win was the scorer rewarding a shorting/broadside
compaction (a Goodhart artifact); once made legal it gives no gain. It stays
opt-in, default-off. **Do not re-try enabling it by default** without first
building a physical-quality gate in selection (below).

## The work, in priority order

### 1. lmr33630 residual — a CASCADE/unfreeze fix, NOT a refine move (re-scoped)
**Investigated + prototyped a coordinated `node_cluster` refine move, then REVERTED
it — a refine move is the wrong layer for lmr33630.** Two hard findings:

1. **lmr33630's refine is a no-op: `movable == []`.** Its recipe uses the
   `tight_decaps` gold-replay cascade, which hard-places AND **freezes every part**
   (`rel_fixed` + the frozen output-cap row) to replay the figure — independent of
   `cluster_output_caps`. So NO refine move (reside, node_cluster, anneal) can ever
   touch it. That's why every refine lever this far was flat for lmr33630.
2. The `node_cluster` move itself was **built and validated correct** — applied
   directly to lmr33630's placement it makes L1 the span driver toward its VOUT caps
   + tucks C3 + nudges the colliding output caps clear, reaching a **legal pm 0.990**
   (node_min 0.883→1.0, path_short preserved). But (a) it can't fire on lmr33630
   (frozen), and (b) wired into the considerations path it **regressed bq/tps61235
   stage-3** (it fires there and its output-cap declustering breaks them). Net
   negative ⇒ reverted (HEAD unchanged at `a108baf`).

**The real fix is at the CASCADE / gold-replay layer, not the refine.** Options:
(a) apply the node-arrangement logic inside `_place_output_cap_row` / the
`tight_decaps` placement so the FROZEN cascade lands L1 as the span driver from the
start; or (b) un-freeze lmr33630 for the considerations refine (drop `rel_fixed` /
the output-row freeze in considerations mode) so the validated `node_cluster` move
can run — but that risks the gold-replay figure + DRC-clean stamped copper that the
freeze protects, and must NOT regress the other golds that share the path. The
node_cluster geometry from this session (bridge + span-driver + decluster) is the
reusable piece if (b) is pursued. ⚠ Don't "game" node_min by pushing the inductor
far — in the gold it sits at 3.0 mm because it's between SW and its VOUT caps; the
move respected that (output-net-centroid direction) and that part worked.

Given lmr33630 already passes the gate (0.987 ≥ 0.85) and the fix touches the
shared frozen-cascade path, this is **lower priority than #2** unless the
frozen-cascade refactor is wanted for its own sake.

### 2. Physical-quality gate in `place_best` selection — DONE (`5d4354c`)
Shipped: `_physical_quality` filters a candidate as acceptable iff (no cross-net pad
short, catalog-pad-size proxy with **min**-half-dim radius so it never false-positives
a DRC-legal board) AND (`m3_orient ≥ _M3_BROKEN_FLOOR=0.85`). Applied AHEAD of
`placement_mean` in both selectors, **gated on `refine_anneal`** so the strict
default stays byte-identical (its boards are already clean; a fixed m3 floor can't be
the per-part `min_orient` bar — 1 broadside = 0.80 on a 5-cap part vs 0.909 on
11-cap — so it only separates clearly-broken from fine, and is scoped to annealing
where it's needed). Result: with annealing ON, every selected board is now legal
(bq/tps61235/max38641/lmr33630 all m3-ok, 0 shorts) where annealing default-on
previously broke stage3; **`refine_anneal` is now safe to enable**. Left opt-in
pending a gain call — annealing+gate is neutral-to-slightly-positive (max38641
0.988→1.000 where it finds a legit better basin; bq ~neutral, confirming its earlier
"gain" was Goodhart). Strict numbers unchanged; 122 placer tests pass.

### 3. Multi-rail buck placement — A+B SHIPPED (`acec257`), follow-on open
Full diagnosis in **`design/multirail_placement_frontier_2026-06-27.md`** (read it).
`tps59124 / tps65263 / adp5052 / tps546c23` have NO `layout_considerations` → scored
by the INTENT rubric. tps59124 = 0.677; the FET half-bridge machinery WORKS, the
misses (proximity/compactness/side) are the RECIPE COMPANIONS the cascade columns.
It's structural (best-of-N +0.01). **KEY: the inductor is trapped — its SW pin is
occupied by the frozen FET cluster, and intent grades its proximity to the
CONTROLLER pin, so the physically-right placement (at the FET SW node, at standoff)
is penalised. Two one-sided prototypes (correct hints; cluster inductor with FETs)
each made it WORSE (0.587 / 0.589).** So the fix is a COUPLED lever **A+B**: cluster
the external-FET power-stage incl. the inductor at the FET SW node AND re-anchor the
inductor's intent proximity grade there — landed as one change, gated on "≥2
recognized half-bridges" so single-rail/integrated golds stay byte-identical.
Floorplan rewrite (sequence-pair/B\*-tree, lever C) is the highest-ceiling fix for
the `side` misses but defer until A+B show the ceiling. adp5052/tps546c23 need a
corpus `spec.json` added first. **A+B is now SHIPPED (`acec257`): tps59124
0.677→0.696, golds byte-identical (147 tests).** FOLLOW-ON: the gain is modest because
only the INDUCTOR was re-clustered — extend the per-rail cluster to the caps + FB/TRIP
resistors (still loosely columned), add adp5052/tps546c23 specs, then lever C. See the
multirail doc's Status section.

## Validation harnesses (local, `kicad_mcp/scratch/`, gitignored)
- `eval_topology_corpus.py` — the canonical before/after table (baseline vs new).
- `exp_considerations_obj.py` — A/B considerations objective vs baseline, best-of-N.
- `exp_anneal.py` — strict vs annealing (⚠ measures `placement_mean` ONLY → it
  MISSED the DRC short; always cross-check with `test_corpus_pipeline` stage3,
  which runs m3_orient + a real DRC).
- `exp_rule_gap.py` / `exp_seed_scaling.py` / `exp_surrogate_fidelity.py` — the
  diagnostics that scoped each gap.
- Gate: `pytest tests/test_corpus_pipeline.py tests/test_placement_suite.py
  tests/test_layout_considerations.py` (the rule-compliance + best-of-N gates).

## Standing lesson (applies to every item above)
**Validate a placement lever against the legality/DRC + m3_orient signal, not the
considerations scorer alone.** The scorer's blind spots (unanchored-cap
orientation, pad-edge clearance, node-span metric structure) become the optimizer's
exploits — this bit us twice this session (the gap-floor relaxation needed the
overlap ceiling; annealing needed the legality guards). `test_corpus_pipeline`
stage3 is the honest gate because it runs m3_orient + DRC.
