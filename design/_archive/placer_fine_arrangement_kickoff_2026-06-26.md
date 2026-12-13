# Next-session kickoff: close the WITHIN-TOPOLOGY placement gap (fine arrangement)

**Branch:** pcb-pipeline-dev (pushed through `ae52077`). **Read first:** this doc +
`design/multirail_buck_frontier_2026-06-25.md`.

## The goal

Make the placer reach the **fine, hand-quality arrangement** the scorer already
ranks high but the refine can't produce. Concretely, lift the placer's
`score_layout_considerations.placement_mean` toward the hand-gold ceilings:

| gold | placer now | hand gold | gap |
|---|---|---|---|
| max38641 | 0.967 | **1.000** | the OUT-side cluster the user hand-tightened |
| tps61235 | 0.883 | 0.970 | boost arrangement (worst gap) |
| bq25622  | 0.967 | 0.988 | |
| lmr33630 | 0.987 | 0.999 | |

## Context already banked — DON'T re-derive

1. **The placer is a constructive heuristic + LOCAL refine, and it can't reach
   these arrangements.** (Full map: the `Explore` agent's analysis this session.)
   - `_apply_relative_anchors` (board_placer.py ~1082) **hard-commits each
     companion to one IC edge** via the escape normal `u` (from `side_hint`, else
     the natural nearest-pin edge). Never reconsidered.
   - `cluster_output_caps` (`_place_output_cap_row` ~1443) chains COUT off the
     inductor and **FREEZES them** (legalizer/refine can't move them).
   - `_refine` (~2457) is a **local hill-climb**: 0.5 mm nudges + same-side swaps,
     `_gen_board_move` ~2211. **No move crosses the IC body** → a companion can't
     migrate to the opposite side.
   - The refine objective is **`score_datasheet_intent` (the rubric), NOT
     `score_layout_considerations` (the gate's scorer)** — and it's **anchored to
     the cascade seed** via `intent_anchor_w` / `_seed_anchor_penalty` (~2310),
     which *penalises* the large moves a better arrangement needs.

2. **Topology is NOT the blocker — the FINE arrangement is.** SHIPPED
   `place_best_by_topology` (`ae52077`, recipes/place_best.py): enumerates
   `cluster_output_caps {on,off}` × inductor `side_hint {natural+cardinals}`,
   scores by considerations, keeps best. Corpus eval: **max38641 0.959→0.967**
   (finds the cluster-off / OUT-side region); **every other gold = +0.000**
   (baseline topology already optimal). So more topology search is exhausted —
   the residual gap is *within* the chosen topology.

3. **The hand gold for max38641** is captured at
   `tests/datasets/hand_authored_references/max38641/` (`40977ae`). It scores
   **1.0** by flipping the cluster to the OUT-pin side (inductor NORTH of the IC so
   its VOUT pad faces COUT; COUT at pin 5): OUT↔COUT 9.27→1.74 mm, CIN GND leg
   4.49→1.55 mm, SW node 1.86→2.70 mm (the one trade). This is the target.

## The scoped work (in order)

1. **Switch the refine objective to the GATE's scorer.** Make
   `refine_objective="considerations"` (a new mode) optimise
   `score_layout_considerations.placement_mean` directly, so the placer optimises
   the *same* thing it's graded on. (Today `place_intent` optimises the rubric.)
   `_objective_key` (board_placer.py ~2332) is the hook.

2. **Un-anchor (or loosen) the seed-drift penalty** so the refine CAN make the
   ~10 mm cross-IC moves a better arrangement needs. ⚠ The anchor was added for
   **stability** (bq25622 seed variance 0.97↔0.59) — so DON'T just delete it.
   Pair the un-anchored refine with **best-of-N seed selection** (the existing
   `place_best_by_rules`, which already tames seed variance by *selecting* the
   good basin, not by anchoring). Net: explore wider, select by the rules.

3. **Add the moves the refine lacks.** A 0.5 mm nudge can't migrate a part across
   the IC. Add a coarse move to `_gen_board_move` (~2211): "re-side a companion to
   a different IC edge" (recompute `u` for a candidate edge, re-place pin-local),
   accepted only if the considerations score improves. This is the move that lets
   the placer *discover* the max38641 OUT-side flip on its own (instead of needing
   the topology enumeration in step 2 of the shipped work).

4. **Don't freeze COUT under cluster_output_caps when it blocks the optimum** —
   or let the re-side move (3) override the freeze for the output caps.

## Validation

- The gate is rule-compliance: `test_placement_suite.py` +
  `test_layout_considerations.py` (GOLDS incl. max38641). Bar: placer board
  scores every placement rule satisfied + `placement_mean ≥ 0.85`; the GOAL is to
  lift it toward the gold ceilings above WITHOUT regressing the others.
- Re-run the corpus eval harness `scratch/eval_topology_corpus.py` (baseline vs
  the new refine) — same table, watch the placer column rise toward `gold`.
- Keep `test_corpus_pipeline.py` (best-of-N, the 6 original golds) green.

## Risks / non-goals

- **Seed variance is real** — measured: bq 0.97↔0.59, "more `refine_restarts` =
  WORSE" (global-recompaction). The fix is SELECTION (best-of-N by rules), not
  more annealing. Memory `project_dogbone_fanout_closed_20260625` + the
  `place_best.py` docstring have the history.
- Reaching an *exact* hand 1.0 is not required; closing most of the gap (placer
  → ~gold) is the win. The placer needn't reproduce the hand FIGURE — the gate is
  rule-compliance, not resemblance (Phase D, `_CONSIDERATIONS_NAMES`).

## This session's shipped commits (pcb-pipeline-dev, pushed)
`16dbace` keepout placed-rotation fix · `2d17def` datasheet considerations +
OUT-sense · `9b0a380` deterministic sense via · `8aff11d`/`198150d` via-in-pad
fanout (multi-rail) · `40977ae` max38641 hand gold · `ae52077` topology best-of.
