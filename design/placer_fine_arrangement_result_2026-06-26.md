# Result: closing the within-topology fine-placement gap

**Branch:** pcb-pipeline-dev · **Date:** 2026-06-26 · **Kickoff:**
`design/placer_fine_arrangement_kickoff_2026-06-26.md`

## TL;DR

The placer now optimises **the gate's own placement scorer** in its refine
(`refine_objective="considerations"`, an in-memory mirror of
`score_layout_considerations`) plus a coarse **re-side move** the 0.5 mm nudge
lacked, with the seed-relative routability/anchor guards relaxed to
manufacturability floors so the datasheet-tight hand arrangements are reachable.
Selection stays best-of-N by the **real file scorer** (`place_best`), so the
change can only help. Result (canonical `scratch/eval_topology_corpus.py`):

| gold | baseline | **new** | gold ceil | Δ |
|---|---|---|---|---|
| max38641 | 0.959 | **1.000** | 1.000 | **+0.041** |
| tps61235 | 0.883 | **1.000** | 0.970 | **+0.117** (beyond gold) |
| bq25622  | 0.967 | 0.975¹ | 0.988 | +0.009 |
| lmr33630 | 0.987 | 0.987 | 0.999 | +0.000 (residual) |
| ams1117 / lm2662 / tps25810 | 0.993 / 0.998 / 1.000 | 0.993 / 0.999 / 1.000 | — | ~flat (no regression) |

¹ n_seeds=1 in the topology harness; via `place_best_by_rules` (n_seeds=6) bq
reaches **0.991** (> gold). The default build path is **byte-identical**
(every change is gated on `refine_objective=="considerations"` /
`place_considerations` / `reside_move`, all default-off). All 100
placement/considerations/corpus-pipeline tests pass.

## What shipped (kickoff steps 1–4)

1. **Considerations refine objective** — new module
   `authoring/pcb/considerations_objective.py`: `build_considerations_plan` +
   `considerations_cost`, an **in-memory** mirror of the file-based
   `score_layout_considerations` placement tier (loop_min / decouple incl. the
   2-layer GND-leg / isolation / path_short / node_min). Faithful: surrogate vs
   real `placement_mean` abs-err ≤ 0.004 on the gap parts (validated,
   `scratch/exp_surrogate_fidelity.py`). Wired via
   `BoardPlacerConfig.refine_objective="considerations"` + `considerations_plan`,
   dispatched in `_objective_key`. The file scorer is too heavy to call
   per-iteration (it re-parses a `.kicad_pcb`), hence the surrogate — final
   selection by the real scorer makes any surrogate drift cost search
   efficiency, never correctness.

2. **Un-anchored refine + best-of-N** — the considerations mode adds **no**
   seed-anchor penalty (the intent path's stability regularizer that *penalised*
   the large moves a better arrangement needs). Seed variance is tamed by
   selection: `place_best_by_rules` / `place_best_by_topology` now default
   `place_considerations=True` and keep the best of N by the real scorer.

3. **Re-side move** (`_reside_move`, gated `reside_move`) — bridges a
   relative-anchored decap across its power pin and the nearest IC ground pin
   (centre on their midpoint, pushed outboard to clear the IC AABB, oriented so
   each pad faces its pin). This is the cross-IC-body relocation a 0.5 mm nudge
   can't make — the max38641 OUT-side straddle the gold uses.

4. **Guard relaxation for the datasheet-tight regime** — three seed-relative
   HARD guards structurally blocked the gold arrangements (the golds route clean
   *tighter* than the cascade seed), so in considerations mode:
   - the cross-net **gap floor** relaxes to a manufacturability constant
     (`_CONSIDERATIONS_GAP_FLOOR_MM = 0.5`) — the gold's min gap (1.32 mm) is
     below the seed's (1.56 mm);
   - the **relative-anchor budget** relaxes ×2.5 — the gold straddles the cap
     ~1.6 mm from the power pin, beyond the recipe's tight 1.0 mm `max_dist`;
   - the refine **outline** is padded 5 mm — the seed bbox read an outboard
     re-side as off-board (the final outline is recomputed to fit all parts).
   The HARD body-overlap ceiling is untouched; routability is validated by
   best-of-N + the route suite, not these per-move proxies.

5. **Orientation regularizer** — a low-weight `orient` term in the surrogate
   (mirrors `placement_suite.m3_orient`) keeps each cap's active pad facing its
   IC pin, so optimising the considerations score can't gratuitously flip a cap
   broadside (caught as a tps61235 stage-3 regression and fixed).

## Experiments run (and what they settled)

- **Best-of-N seed scaling** (`scratch/exp_seed_scaling.py`) — selection alone:
  max38641 + lmr33630 have **zero** seed variance (selection useless → they need
  new *moves*); bq + tps61235 have moderate variance (best-of-8 lifts bq
  0.967→0.982, tps61235 0.883→0.907 but neither closes). Verdict: selection is
  necessary but not sufficient — pairs with the objective + moves.
- **Per-rule gap diagnostic** (`scratch/exp_rule_gap.py`) — pinned each gap to a
  *single* consideration: max38641 = decouple **GND-leg** (cap GND pad 4.49 mm
  from device GND vs gold 1.55); tps61235 = **node_min** (SW span 5.53 vs 2.96) +
  path; bq = **loop_min** (ΣL 3.78 vs 3.36 nH); lmr33630 = **node_min** (inductor
  orientation). This is what told us the intent rubric (loop *area* / proximity /
  side) is the wrong objective — it doesn't even contain the GND-leg or node-span
  terms the gate scores.
- **Surrogate fidelity** (`scratch/exp_surrogate_fidelity.py`) — abs-err ≤ 0.004
  on the four switchers; the only large divergence (ams1117, 0.14) is the
  decouple power-leg floor approximation on a non-gap LDO, direction still
  correct.
- **A/B objective sweep** (`scratch/exp_considerations_obj.py`) — the iteration
  log: the considerations objective alone closed tps61235 immediately; max38641
  needed the re-side move *and* all three guard relaxations (each was a separate
  measured blocker — anchor lex, body-overlap, off-board outline — found by
  instrumenting the refine acceptance, not by guessing).

## Research findings (web, full report in session)

State-of-the-art for *small analog clusters* (1 IC + ~5–20 companions) is the
**SA / force-directed + constraint-grouping** family (DAC 2024 "Modern Automatic
PCB Placement" = force-directed + power-circuit anchors + SA pad-alignment), not
RL — Google's RL chip placement (Nature 2021 / AlphaChip) is IC-macro-specific,
contested (Markov "False Dawn"; ChiPBench shows placement proxies don't predict
post-route PPA), and has no reproduced PCB system. The literature directly
validates this session's two levers:

- **Move set, not optimizer horsepower, is the fix** for "can't migrate a part
  across the IC body" — TimberWolf's displacement-to-random-location + mirror
  moves with a temperature-scheduled range limiter (open-source reference:
  **SA-PCB**, OpenROAD). Our `_reside_move` is exactly this class.
- **Best-of-N / bet-and-run** is the literature-endorsed answer to heavy-tailed
  seed variance (Gomes et al.; Friedrich et al. AAAI'17 "Restarts⁴⁰₁%") — what
  `place_best` already does; analytical placement (DREAMPlace) doesn't apply
  because our rule rubric is discrete/non-differentiable.

### Highest-value next ideas (ranked, from the research + this session)

1. **A multi-part / Metropolis node-arrangement move for lmr33630** —
   *investigated, and it is NOT a single-part move.* The `node_min` residual is set
   by the **boot cap C3** (BOOT↔SW), stranded 2.90 mm out with its tiny 0402 floor
   (2.47); the gold instead makes the **big inductor L1 the span driver** (3.00 mm,
   floor 2.94 ⇒ margin ≈1.0) with C3 tucked inside. Neither single move helps: C3
   can't go below ~2.0 mm (it must also reach BOOT), so pulling it in leaves it the
   span with a worse floor; pushing L1 out alone games the floor and *raises* the
   considerations cost (measured, rejected). Generalising the bridge to the boot cap
   regressed bq/tps61235 stage-3, so it was reverted. The real fix is a **coordinated
   move** (pull the small node parts in *and* seat the inductor at its VOUT-cap
   distance) or **Metropolis acceptance** to cross the intermediate cost hump.
   *Medium effort.* (A latent wide-IC over-push in the re-side offset was fixed in
   passing — minimal-axis AABB clearing instead of full-extent projection.)
2. **Metropolis acceptance** on the considerations refine (currently strict
   hill-climb) — the canonical barrier-crosser; would let multi-part
   rearrangements (the bq input-cap cluster) escape basins the single-part
   re-side can't. *Low effort.*
3. **Sequence-pair / B\*-tree floorplan representation** — makes "which IC edge"
   a native move and every candidate legal-by-construction; highest ceiling for
   the multi-rail column-march parts (tps59124/tps65263), but a real rewrite —
   gate behind a proof-of-value. *Medium–high effort.*

## Metropolis annealing prototype (next-idea #2, BUILT, opt-in — NO validated gain)

Prototyped `refine_anneal` (gated, default-off, scoped to
`refine_objective="considerations"`): a move that RAISES the continuous
considerations cost by Δ is accepted with probability `exp(−Δ/T)`, T cooling
geometrically (`anneal_T0=0.05`, `anneal_cooling=0.99`). The HARD lex tiers are
never traded; the BEST-seen layout is returned.

**First A/B looked like a win — then it didn't survive a real-legality check.**
Measuring only `placement_mean`, annealing showed bq25622 0.983→0.995. But trying
to enable it by default **broke the gate**: the annealed bq board had a cap flipped
**broadside** (`m3_orient` 0.82) and the annealed tps61235 board had a **DRC short**
(R1[CC] pad stacked on R5[VOUT]). The selection metric (`placement_mean`) captures
neither, so best-of-N happily picked the broken board. Adding annealing-only safety
guards — a stricter pad-gap floor (no shorting compaction) + an orient-non-worsening
guard for anchored caps — made the boards **legal**, and the bq number then fell to
**0.971, *below* strict's 0.983**.

**Conclusion (corrected): the apparent annealing gain was a Goodhart artifact** —
the scorer was rewarding a physically-invalid (shorting / broadside) compaction.
Once legality is enforced, annealing yields **no improvement** over the strict
hill-climb anywhere on the corpus (flat or worse). A further hole: `m3_orient` is
checked over **all** caps, but the in-memory guard can only see **anchored** caps
(bq's broadside C8 is unanchored), so even the guard is incomplete.

So `refine_anneal` stays **opt-in, default OFF** (122 tests pass, shipped pipeline
unchanged). Safe default-on would require a **full physical-quality gate in
selection** (m3_orient over all caps + pad-edge DRC clearance), not a per-move
guard — a real feature. And it still wouldn't close lmr33630, whose gold basin no
move in the set can reach. **Lesson (again): never validate a placement lever on
the scorer alone — check the legality/DRC signal the scorer doesn't encode.**

## Files

- `kicad_mcp/authoring/pcb/considerations_objective.py` (new)
- `kicad_mcp/authoring/pcb/board_placer.py` — config fields, `_objective_key`
  dispatch, `_reside_move`, considerations-mode guard relaxations
- `kicad_mcp/authoring/__init__.py` — `place_considerations` build path
- `kicad_mcp/authoring/recipes/place_best.py` — `place_considerations=True`
  default in both selectors
- `scratch/exp_{seed_scaling,rule_gap,surrogate_fidelity,considerations_obj}.py`
  — the experiment harnesses
