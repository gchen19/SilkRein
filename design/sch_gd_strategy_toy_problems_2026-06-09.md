# Toy problems for the alternative strategies (2026-06-09)

Companion to `sch_gd_alternative_strategies_2026-06-09.md`. For each new-strategy direction
(block recognition, graph clustering, constraint/crossing-min layout, hierarchy/pagination,
retrieval, learned scoring, portfolio search), what's a *good* toy to drive it.

## The framing shift (why these aren't more A–E fixtures)

The existing corpus (1–3 ICs) tests **local taste** — decap placement, port labels, a mirrored
pair — where "good" is subjective and needs a hand-authored gold. The new strategies are
**structural/global**, and the crucial difference is:

> **Most of these toys have a COMPUTABLE ORACLE.** The min-cut is computable. The crossing number
> of a small graph is known. A netlist *built from* known blocks has a known decomposition. A planar
> graph either embeds with 0 crossings or it doesn't (`networkx.check_planarity`). So you grade
> against the **math**, not a hand-drawn gold — far cheaper, exact, and not subject to taste drift.

That splits the toys into two regimes: **oracle-graded** (block recognition, clustering, crossings,
pagination, orientation) and **taste-graded** (retrieval quality, learned scorer) where the human/VLM
preference *is* the oracle. Build the oracle-graded ones first — they're cheap and decisive.

A second shift: these need a **bigger, richer input** than the corpus. Some can't even be *expressed*
until the IR grows (multi-sheet emit; pin electrical-type — the `i2c_bidir_ports` lesson; block-type
hints). Each toy below is tagged **[expressible now]** or **[needs schema: X]**.

Discipline carried over from the gap corpus that worked: every capability gets a **positive**, a
**decoy/near-miss**, and (where it matters) a **scale** case.

---

## Stage 1 — Functional-block recognition (subgraph matching)

**T1 `block_single_ldo` — positive.** A netlist that *is* exactly one LDO (reg + Cin + Cout + FB
divider). **Oracle:** detector returns `{LDO: {U1,Cin,Cout,Rfb1,Rfb2}}`. Trivial; the smoke test.
[expressible now]

**T2 `block_three_disjoint` — multi-block + power-sharing.** LDO + crystal-osc + I²C-device, sharing
only VCC/GND. **Oracle:** exactly 3 blocks, correctly partitioned. The real test: **power-net sharing
must not fuse them** (contract/down-weight power before matching). [expressible now]

**T3 `block_shape_ambiguous` — THE killer decoy.** Two groups with the **same graph shape** but
different semantics: a 3-pin LDO (Cin, Cout) vs a 3-pin **voltage reference** (Cin, Cout) — identical
topology, different function; and a standalone divider vs a divider that's really a buck's FB tap.
**Oracle:** the matcher must *not* claim them on topology alone — it needs **pin electrical role** to
disambiguate (output pin vs reference pin) and **maximal match** (the divider belongs to the buck,
not standalone). This is the anti-Goodhart core: topology is ambiguous; roles disambiguate. [needs
schema: pin electrical types — same gap `i2c_bidir_ports` hit]

**T4 `block_shared_capbank` — partition under ambiguity.** Two LDOs sharing one output-cap bank.
**Oracle:** a defined tie-break (nearest-pin ownership) assigns each cap deterministically; assert it.
[expressible now]

**T5 `block_recognition_at_scale` — reduction.** ~60 parts = 8 instances of known blocks + glue.
**Oracle:** recognizes 8 blocks, reduces 60 parts → 8 nodes. Tests that recognition *scales the
problem down* (the whole point). [expressible now; large]

---

## Stage 1 — Graph clustering without hints (community detection)

**T6 `cluster_no_hints` — hint-free.** T2's netlist with **all `subsystem` tags stripped**.
**Oracle:** Louvain/modularity recovers the same 3 communities the hints would have given. Removes the
dependence on hand-tagged subsystems (the current single point of failure). [expressible now]

**T7 `cluster_power_dominated` — the contraction test.** Every part touches VCC/GND, so naïve
modularity sees one giant blob. **Oracle:** after power-net down-weighting/contraction the true
clusters emerge. Decoy variant: a **bridge part** (a level-shifter wired into two subsystems) — assert
the documented boundary assignment, don't let it fuse the two. [expressible now]

---

## Stage 2 — Crossing minimization / planarization / orientation

These are the most decisively oracle-graded — crossing numbers are exact.

**T8 `planar_zero_crossing` — positive.** A netlist with a known planar embedding. **Oracle:**
`check_planarity` says planar → the layout **must reach 0 crossings**. [expressible now]

**T9 `k33_min_crossing` — the exact-minimum test.** A netlist that *is* K₃,₃ (provably crossing
number 1). **Oracle:** the engine must produce **exactly 1** crossing, not 3 — i.e., it finds the
*minimum*, not merely *a* routing. K₅ (crossing number 1) is the sister fixture. These are the
sharpest possible tests of a crossing-min claim. [expressible now]

**T10 `crossing_vs_legibility` — decoy (a crossing is sometimes fine).** A case where the strict
min-crossing layout reads *worse* than a 1-crossing aligned bus (the `signal_bus` "deliberate
crossing" lesson). **Oracle:** taste-graded — asserts crossing-count is **not** minimized blindly at
the cost of bus alignment. Guards against Goodharting the crossing metric. [expressible now;
taste-graded]

**T11 `orientation_csp` — mirror/rotate falls out of the optimum.** A 2-IC design where 0 crossings
is reachable **only** by one specific mirror+rotate combination. **Oracle:** enumerate the (small)
orientation space; the min-crossing assignment is computable — assert the engine finds it. Directly
tests "orientation as a CSP" and retires the orient×mirror bug class. [expressible now]

---

## Stage 3 — Pagination / hierarchy

**T12 `paginate_clean_bus` — positive.** Two subsystems joined by a 4-net bus. **Oracle:** 2 sheets;
the **min-cut = 4** nets become exactly 4 sheet pins. Tests sheet decomposition + the inter-sheet
contract. [needs schema: multi-sheet emit + sheet pins]

**T13 `paginate_mincut_vs_naive` — minimize the cut.** A design where the obvious
(alphabetical/subsystem) split cuts 12 nets but a smarter partition cuts 3. **Oracle:** min-cut is
computable (= 3); assert pagination finds it, not the naïve 12. [needs schema: multi-sheet]

**T14 `paginate_budget_forced` — no clean seam.** One cohesive block too big for a page's legibility
budget — must split a tightly-connected block (every split cuts many nets). **Oracle:** budget-aware
bin-packing picks the least-bad cut within the budget; assert parts/sheet ≤ budget. The hard case
hierarchy-on-clean-seams doesn't cover. [needs schema: multi-sheet + budget]

**T15 `paginate_bus_grouping` — bundle the cut nets.** 16 boundary nets that form an 8-bit data + 8-bit
address bus. **Oracle:** 2 bus bundles, not 16 loose labels. Tests cut-net grouping into the
inter-sheet contract. [needs schema: multi-sheet + bus labels]

---

## Cross-cutting (taste-graded — the human/VLM preference IS the oracle)

**T16 `retrieval_variant` — generalize past exact match.** A block that's a slight variant of a gold
(different cap values / one extra bypass, same topology). **Oracle:** retrieves the matching reference
layout and **parametrically** applies it (doesn't demand an exact match, doesn't fall back to
from-scratch). [expressible now once a retrieval library exists]

**T17 `scorer_pref_pairs` — calibrate the learned scorer.** A *set* of (layout-A, layout-B) pairs of
the same netlist with a known human/VLM preference. **Oracle:** the learned scorer ranks them in
agreement. **Decoy pair:** one where lex-score and human pref **disagree** (lex prefers fewer
crossings; human prefers the cleaner 1-crossing bus) — proves the learned scorer captures what the
hand-tuned lex misses. This *is* the training/eval set for M3, not just a test. [needs: VLM
preference data — start by perturbing golds: gold vs deliberately-degraded copy]

**T18 `portfolio_two_optima` — escape the greedy trap.** A netlist with two distinct good layouts
(e.g., two valid global orientations of equal local score). **Oracle:** portfolio/beam search
**generates both** and the selector picks the better by the global score, where the greedy cascade
gets stuck in the first. Demonstrates the portfolio value directly. [expressible now]

---

## Start-here minimal set (cheapest, most decisive)

If you build six, build these — all oracle-graded, all [expressible now], one per capability:

1. **T9 `k33_min_crossing`** — the exact-minimum crossing test (sharpest, hardest to fake).
2. **T2 `block_three_disjoint`** — multi-block recognition + power-sharing.
3. **T3 `block_shape_ambiguous`** — the roles-not-topology decoy (also re-motivates pin-type schema).
4. **T6 `cluster_no_hints`** — hint-free clustering recovers the partition.
5. **T11 `orientation_csp`** — orientation-as-CSP, retires the orient×mirror bug.
6. **T13 `paginate_mincut_vs_naive`** — pagination minimizes the cut (needs the multi-sheet schema —
   the one item that forces the IR to grow, so it doubles as the schema-readiness probe).

## What is NOT a good toy here

- **Don't reuse the 1–3-IC corpus fixtures to test global strategies** — they're too small to exhibit
  clustering, crossings, or pagination; a green there proves nothing about a 60-part board.
- **Don't hand-author golds where an oracle exists.** For min-cut/crossing/block-decomposition, a
  hand-drawn gold is *weaker* than the computed answer and invites taste drift. Reserve hand/VLM golds
  for T10/T16/T17 where the question is genuinely "does it read better."
- **Don't build the [needs schema] toys before the schema** — they'll just fail to express. T12–T15
  gate on multi-sheet emit; T3/T17 gate on pin electrical types. Use them as the *acceptance specs*
  for that schema work, not as immediate fixtures.
- **Don't grade a crossing-min toy on crossings alone** (T10 is the reminder) — a metric with no
  counter-case is a Goodhart trap, the same lesson the A–E decoys taught.
