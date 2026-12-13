# sch_gd streamline — experimental results (2026-06-09)

**Branch:** `sch-gd-streamline-experiments` (worktree `~/SilkRoute-exp`, off
`sch-gd-streamline-handoff`). Companion to the five planning docs on that branch; this is the
first *measured* pass over their proposals. Scripts + raw JSON:
`scratch/exp_streamline_20260609/` (gitignored scratch; results tables reproduced here).

Experiments run:

| # | question | source proposal | verdict |
|---|---|---|---|
| E1 | is emission a pure function of the spec? | Phase-0 handoff 0a | NO — 17/17 fixtures input-order-sensitive, incl. wire-count swings |
| E1b | does the instability break connectivity? | Phase-0 handoff 0c | NO — 17/17 netlist-equivalent on every variant (kicad-cli oracle) |
| E1c | same-input cross-process determinism | Phase-0 handoff 0a | narrow: opamp only; decomposed into 3 classes w/ 3 fixes |
| E1d | does canonicalize-at-entry fix it? | (new) | YES — 13/17 fully stable, count-drift class eliminated |
| E2 | does portfolio best-of-K beat the greedy cascade? | alt-strategies M4 / toy T18 | on the metric, 7/17 strict wins — but see E2×E5 |
| E3 | hint-free clustering + VF2 block recognition | alt-strategies 1.1/1.2, toys T1/T2/T6/T7 | Louvain NEGATIVE; VF2 qualified positive (needs pin roles) |
| E4 | crossing gap vs planarity oracle | alt-strategies 2.2, toys T8/T9 | engine already crossing-clean at corpus scale; not the bottleneck |
| E5 | do metric wins read as legibility wins? (VLM blind A/B) | alt-strategies M3/M5 | **2 of 3 big lex wins read WORSE — soft tier is Goodhart-able** |

---

## E1c — same-input cross-process determinism (DONE)

Same spec, fixed combo `{}`, three separate processes under `PYTHONHASHSEED=random`,
sha256 of raw + canonical (uuid-stripped, line-sorted) emit:

- **5/6 fixtures byte-identical across all three processes** (bq25622, crystal_load,
  bus_with_third, four_sided, mcu_quad).
- **`opamp_inverter` differed in all three processes** — and one run differed in the
  *canonical* hash too, i.e. genuinely different geometry, not just emission order.

**Correction to the Phase-0 handoff:** the handoff's table claimed mcu + four_sided diverge
cross-process; measured here they are stable, and opamp (which its addendum reviewer found
stable) is the one that drifts. This confirms the handoff's own meta-finding — the same-input
nondeterminism is **intermittent and narrow**, and no 2-draw table should scope 0a. The
big, *reproducible* instability is input-ORDER sensitivity (E1).

**Discriminator (4 further processes under `PYTHONHASHSEED=0`):** opamp's *canonical* hash is
then always stable while raw bytes still drift → the persistent component is **id()-ordered
emission ORDER** (cosmetic, killable by a total-order sort in serialize). The *geometry*-level
drift seen once under a random seed is a separate, **string-hash-seeded placement decision**
(intermittent, needs its site root-caused). So 0a decomposes into three classes with three
different fixes:

| class | scope measured | fix |
|---|---|---|
| input-order sensitivity | pervasive (E1: most fixtures, incl. wire-COUNT swings 27→35 on four_sided) | canonicalize spec at entry (E1d) |
| id()-ordered emission order | opamp at least; cosmetic only | total-order sort in `serialize` |
| hash-seeded geometry decision | opamp, intermittent, rare | root-cause the site (audit per handoff) |

## E1 — input-order property test (8 shuffles/fixture, fixed combo) — DONE

Shuffling `spec["parts"]`/`spec["nets"]` order changes the emitted schematic on **17/17
fixtures** (0 fully-stable). Worst cases change the **wire count** itself:

- `regulator_with_fb_and_indicator`: **8/8 shuffles drift the count, 14→29 wires** — the
  layout's wire segment count more than doubles purely on input order.
- `four_sided_chip`: 7/8 count drift, 27→35. `mcu_quad_decoupling`: 6/8, 35→41.
  `bq25622_charger`: 5/8, 35→38. `opamp_inverter`: 5/8, 16→19.
- Every remaining fixture shows geometry drift (same count, different canonical wires).

Root cause is structural, not a single bug: `parse_spec` (`pcb_writer.py:806`) lifts parts
and nets **in input list order**, and nothing downstream imposes a canonical order — so list
position is the tie-break for placement, routing, and label decisions everywhere. This is the
measured mechanism behind "the errors keep coming back": any pass that re-orders an internal
list re-rolls every downstream tie-break, so a fix tuned on one ordering regresses under
another.

## E1d — canonicalize-at-entry: the cheap structural fix WORKS

Sorting `parts` by ref + `nets` by name (+ nodes within nets) before `run_on_spec`:

- **13/17 fixtures become fully byte-stable** under the same shuffles.
- **The wire-count-drift class disappears entirely** (0 count_diff anywhere).
- Residual: `crystal_load_caps` + `regulator` reorder-only (fix = total-order sort in
  serialize, already planned as 0b canonicalization); `diff_pair_mirror` (2/4) +
  `dual_ic_star_ground` (1/4) geometry drift — the id()/hash class, now scoped to **2
  fixtures instead of 17**.

→ Phase-0a should be re-sequenced: (1) canonicalize spec order at `parse_spec` (5 lines),
(2) total-order sort in serialize, (3) THEN hunt the residual id()/hash sites on just
diff_pair + dual_ic + opamp. That converts the handoff's "rest of the week" estimate into
likely ~a day.

## E1b — netlist-equivalence oracle over the shuffled emissions (kicad-cli 10.0.0)

For every fixture × (orig + 3 shuffles): emit → write `.kicad_pro` → `kicad-cli sch export
netlist` → compare the `(ref,pin)` partition (power pseudo-refs dropped) against the spec.

**17/17 fixtures: every variant matches the spec partition, and all variants agree with each
other.** The order-instability is **layout-only — connectivity is never corrupted** on this
corpus, including every wire-count-drifting emission. This defuses the handoff's worst-case
scenario ("count drift = latent connectivity bug") into "count drift = router redundancy /
alternate segmentations of the same nets." It also validates the Phase-0c harness end-to-end
(the `.kicad_pro` + default-netlist-format gotchas reproduce exactly as documented; the
s-expression netlist needs a real parser, not the handoff's regex sketch).

---

## E3 — hint-free clustering + VF2 block recognition (DONE; detail in `out/exp3_blocks.md`)

**Part A, Louvain community detection (alt-strategies 1.2): NEGATIVE.** Mean ARI vs the
`subsystem`-tag oracle: **0.297**; perfect on only 4/17 fixtures. Structural causes: modularity
*over-splits* every single-subsystem fixture, and decaps on shared rails are topologically
symmetric between ICs — the subsystem tag encodes intent that is **absent from net topology**.
Power down-weighting (toy T7's trick) changed exactly 1/17 outcomes. → Hint-free clustering
cannot replace `subsystem` tags at corpus scale; keep the tags (or grow M6-style typed intent).

**Part B, VF2 subgraph block recognition (alt-strategies 1.1): qualified POSITIVE.** Sub-ms
per fixture, mean part coverage 0.67. crystal_osc 2/2, pullup-pair 4/4, fb_divider 2 genuine +
1 false positive (MOSFET Rg+Rpd gate network — template-indistinguishable from a divider).
**ldo_block 0/2 under rail-exclusive matching** (an LDO's defining edges ARE rails); the
rail-inclusive variant recovers both LDOs but floods resistor templates with decoys, and
bq25622 (a charger) matches ldo_block — **toy T3's "topology is ambiguous, roles disambiguate"
decoy showed up for real, unprompted.** Design consequences: per-template net policies,
pin-role attributes in the IR, and a hub-IC exemption in the greedy claim rule.

---

## E4 — crossing gap vs planarity oracle (DONE)

Star-expansion of each spec netlist → `networkx.check_planarity`; emitted artifact scored for
`INTER_NET_WIRE_CROSSING`:

- **16/17 netlists are planar** (only `bus_with_third_consumer` is not), and the engine
  already emits **0 crossings on 15 of those 16**.
- The single gap: `i2c_bidir_ports` ships 2 crossings on a planar circuit (its baseline also
  carries 5 `WIRE_OVER_PIN_TEXT`).
- Caveat: zero crossings is partly achieved by **label-routing** nets rather than drawing
  them — the oracle says a 0-crossing *wire* drawing exists; the engine sometimes reaches 0
  by not drawing.

**Verdict on alt-strategies 2.1/2.2 (TSM / planarization-first):** NOT the bottleneck at
corpus scale — the corpus is essentially planar and the engine is already crossing-clean on
it. Crossing minimization only becomes a differentiator on larger, denser sheets
(solar_charger-class); don't spend the next sprint there.

---

## E5 — VLM legibility judging (Anthropic API, blind A/B + defect listing) — DONE

Renders in `renders/exp_streamline/vlm-judging-2026-06-09/`; raw JSON `out/exp5_vlm.json`,
`out/exp5b_stability.json`. Model: claude-fable-5 (vision).

**Engine vs hand-authored gold (blind A/B):**

| fixture | verdict | repeat-stability (5 fixed-side samples) |
|---|---|---|
| opamp_inverter | **gold, high** | 5/5 same verdict — robust |
| bq25622_charger | **gold, high** | (not repeated) |
| mcu_quad_decoupling | toss-up | 3 gold / 2 engine, all low-medium |
| regulator_with_fb_and_indicator | **engine, low-med** | 5/5 same direction |

Three takeaways:

1. **The engine is NOT uniformly behind gold** — it beats the hand-drawn regulator gold
   5/5 (the gold is over-compressed), and ties mcu. The "approach gold everywhere" framing
   in the planning docs is too pessimistic; per-fixture it's already a mix.
2. **VLM-as-judge reliability is confidence-stratified:** high-confidence verdicts repeat
   5/5; low/medium ones can be coin flips (mcu 3/2). Any VLM gate must be majority-of-N
   *and* confidence-gated — single-sample audits (the current opt-in pattern) will flap.
3. **Defect listing (M5 probe) works:** asked for region + parts + a deterministic fix per
   defect, the model produced concrete, locally-verifiable items (e.g. bq: "R1/R2 bodies
   nearly on top of each other, value texts collide — move R2 4 grid units left"; regulator:
   "net labels sit on top of pin names on U1's left pins"). Engine baselines graded
   `messy` (opamp, bq, regulator) / `usable` (mcu) — and the defect *classes* are
   overwhelmingly **annotation/text collisions**, not wiring topology. That matches E4
   (wiring is already crossing-clean): **the legibility frontier on this corpus is text
   placement, not wire routing.**

**P2 (metric-win vs perceived-win):** on bq, the portfolio's lex-best candidate from the raw
`_run_once` grid was judged *worse* than the production auto-select baseline (low conf) —
consistent with the lex ordering itself (the production pipeline's refine passes are doing
real work that the raw lever grid lacks).

---

## E2 — portfolio best-of-K vs the greedy cascade (DONE)

Grid per fixture: 7 lever combos (`_DEFAULT_LEVER_CANDIDATES`) × 3 input orders (orig + 2
shuffles), every candidate scored on the serialized artifact (`_serialized_lex` + honest
area tiebreak), best-of-grid vs the production auto-select baseline. Full table in
`out/summary_tables.md` / `out/exp2_portfolio.json`.

- **Portfolio strictly lex-beats the production pick on 7/17 fixtures** — some by wide soft-
  tier margins (four_sided 12→7, mcu 15→9, regulator 11→9). Ties 6/17; production wins 4/17.
- **4 of the 7 wins came from a SHUFFLED input order** (bus shuf1, mcu shuf1, regulator
  shuf0, signal_chain via combo) — input order is a real, currently-unsearched layout
  dimension (consistent with E1: order changes geometry, so it changes scores: 11/17
  fixtures show order-sensitive lex per combo).
- Honest asymmetry: the grid uses raw `_run_once` (no lazy orient, no refine passes), the
  baseline is the full production pipeline — the portfolio won 7/17 **with a handicap**.
  Production's refine passes are real (they're why it wins bq/diff_pair/signal_bus).
- Cost note: this naive portfolio is ~2.5 min/fixture; auto-select baseline is 45–297 s per
  4–10-part fixture (34.7 min corpus total). Neither scales to solar_charger as-is (Phase 5
  stands).

### E2×E5 — the anti-Goodhart cross-check (the most important result in this report)

VLM-judging the three biggest lex wins (blind A/B vs their baselines):

| fixture | lex (soft tier) | VLM verdict |
|---|---|---|
| mcu_quad_decoupling | 15 → 9 | **baseline reads better — HIGH confidence** |
| four_sided_chip | 12 → 7 | baseline reads better (medium) |
| regulator_with_fb_and_indicator | 11 → 9 | portfolio reads better (medium) |

**2 of 3 large metric improvements are perceived legibility regressions.** The soft tier of
the hand-tuned lex is exploitable: a stronger search (which is exactly what a portfolio is)
optimizes into the proxy's blind spots. The alt-strategies doc predicted this verbatim
("solvers need good objectives or they produce technically optimal, ugly layouts — pair M1
with M3"); it is now a measured fact on this engine.

**Consequence:** search upgrades (M4 portfolio, M1 solver, deeper cascades) are **blocked on
an objective upgrade** (M3 VLM-distilled scorer, or at minimum VLM majority-gating of
soft-tier trades). Do not ship a stronger selector against the current soft tier.

---

# Synthesis — what this means for the streamline plan

## Diagnosis of "the errors keep coming back"

The engine's output is a function of *incidental iteration order*, not only of the circuit:
17/17 fixtures change output when the spec's list order changes, because `parse_spec`
preserves input order and list position is the universal tie-break. Every code change that
touches any intermediate list re-rolls every downstream tie-break — so a fix tuned on one
ordering regresses under another, which **is** the recurring-regression experience. Crucially
(E1b) the churn never corrupted connectivity on the corpus: the disease is instability +
taste, not electrical correctness.

## What the experiments confirmed / refuted in the planning docs

| planning-doc claim | verdict from measurement |
|---|---|
| 0a "nondeterminism, several id() sites, ~a week" (handoff) | Re-scoped: pervasive part is INPUT-ORDER sensitivity, killable by canonicalize-at-entry (13/17 instantly stable, count drift → 0). Residual id()/hash hunt is ~3 fixtures, not 17. |
| 0a handoff's per-fixture DIFFERS table | Wrong on 3 of 4 cells re-measured (mcu/four_sided stable same-input; opamp drifts). Its own "don't scope from 2 draws" warning was correct. |
| count-drift = possible latent connectivity bug | **Refuted on corpus**: 17/17 netlist-equivalent across all variants (kicad-cli oracle). |
| 0c harness design (.kicad_pro gotcha, default format) | Confirmed end-to-end; netlist needs a real s-expr parser, not regex. |
| 1.2 hint-free Louvain replaces subsystem tags | **Refuted** (ARI 0.297; intent isn't in the topology). |
| 1.1 VF2 block recognition | Qualified positive (0.67 coverage); blocked on pin-role schema (T3 decoy appeared for real on bq25622). |
| 2.1/2.2 planarization/TSM as the answer | Not at corpus scale (16/17 planar, engine already 0-crossing on 15). Revisit only at solar_charger scale. |
| M4 portfolio search beats greedy | Confirmed on the metric (7/17 strict wins, order is an unsearched dimension) — **but Goodharts the soft tier (E2×E5)**. |
| M3 learned/VLM objective is co-requisite | **Confirmed and now the binding constraint.** |
| M5 VLM-in-the-loop feasibility | Feasible: defect listings are concrete + deterministic-fixable; judging must be majority-of-N + confidence-gated (high-conf verdicts repeat 5/5, low-conf are coin flips). |
| "approach the gold everywhere" framing | Too pessimistic: engine already beats one gold (regulator 5/5), ties mcu; loses opamp/bq (high conf). |

## Verdict: no redraft — re-sequenced procedure improvement

The engine's core is sound where a redraft would be expensive (connectivity, crossings,
planarity, structure preservation). Its failures are (a) tie-break instability, (b) an
exploitable soft tier, (c) annotation/text placement, (d) selector cost. None of those needs
a new engine; all four have measured, targeted fixes. Recommended sequence:

1. **Phase 0, re-sequenced 0a (days, not the handoff's week):**
   canonicalize spec order in `parse_spec` (sort parts by ref, nets by name, nodes within
   nets) → total-order wire/label/junction sort in `serialize` → THEN hunt the residual
   id()/hash sites on diff_pair / dual_ic / opamp only. Adopt this report's E1 property test
   (K-shuffle, in-process) + E1b netlist harness as the standing 0b/0c gates — both are
   already written and validated in `scratch/exp_streamline_20260609/`.
2. **Phase 2 decompose + Phase 3 registry as planned**, with two amendments:
   - the registry's selector should search **input-order/candidate diversity** (E2: it's
     free lex headroom) — but only land it together with (3);
   - entry canonicalization becomes part of the pipeline contract (an unsorted spec is a
     bug at the boundary, not a tolerated input).
3. **Objective before search (new priority, from E2×E5):** distil VLM majority-judgments
   into the scorer (M3-lite: recalibrate/extend the soft tier on VLM-preferred-vs-rejected
   pairs — E2's 51-candidate-per-fixture grids + judgments are the seed dataset), and gate
   any soft-tier-trading selector change behind a VLM majority vote. Until then, treat
   soft-tier-only improvements as **unproven**, not wins.
4. **Annotation/text placement pass (new, the visible frontier):** every VLM defect list is
   dominated by text collisions (values on wires, labels on pin names, stacked refs) on
   artifacts that are wiring-clean. A dedicated post-placement text-legalization pass
   (annotation positions are free variables that touch no connectivity) is the
   highest-taste-per-risk item on the board.
5. **Pin-role schema in the IR (M6-lite)** to unlock VF2 block recognition (and the T3
   decoy), then block recognition as a Phase-3 registry *generator* (per-template net
   policies; hub-IC exemption in the claim rule). Louvain: drop it.
6. **Phase 5 stands** (45–297 s/fixture auto-select at 4–10 parts cannot meet 115).

## Reproduction

All scripts under `kicad_mcp/scratch/exp_streamline_20260609/` (gitignored; this report
carries the numbers): `baseline.py`, `exp1_determinism.py`, `exp1b_netlist.py`,
`exp1c_crossproc.py`, `exp1d_canon_input.py`, `exp2_portfolio.py`, `exp3_blocks.py`,
`exp4_crossings.py`, `exp5_vlm.py`, `exp5b_stability.py`, `summarize.py`; results JSON in
`.../out/`; renders in `renders/exp_streamline/vlm-judging-2026-06-09/`. Env:
`PYTHONPATH=<worktree>/kicad_mcp`, venv `SilkRoute/kicad_mcp/.venv`, kicad-cli 10.0.0,
model claude-fable-5 for vision.

---

# Appendix — full result tables

## E1/E1d — order sensitivity (8 shuffles) vs canonicalized input (4 shuffles)

| fixture | E1 identical | E1 reorder | E1 geom | E1 count | wires seen | E1d identical/4 |
|---|---|---|---|---|---|---|
| bq25622_charger | 0 | 0 | 3 | 5 | [35, 36, 37, 38] | 4 |
| bus_with_third_consumer | 0 | 0 | 6 | 2 | [32, 33] | 4 |
| crystal_load_caps | 3 | 1 | 4 | 0 | [19] | 2 |
| crystal_rotated | 1 | 3 | 4 | 0 | [25] | 4 |
| diff_pair_mirror | 0 | 0 | 8 | 0 | [20] | 2 |
| dual_ic_star_ground | 3 | 0 | 5 | 0 | [16] | 3 |
| dual_ldo_power_tree | 0 | 1 | 7 | 0 | [21] | 4 |
| four_sided_chip | 0 | 1 | 0 | 7 | [27, 29, 30, 32, 34, 35] | 4 |
| i2c_bidir_ports | 0 | 2 | 6 | 0 | [22] | 4 |
| indicator_not_anchored | 1 | 3 | 4 | 0 | [13] | 4 |
| mcu_quad_decoupling | 0 | 0 | 2 | 6 | [35, 38, 39, 40, 41] | 4 |
| mosfet_gate_drive | 0 | 0 | 5 | 3 | [22, 24] | 4 |
| opamp_inverter | 0 | 1 | 2 | 5 | [16, 17, 19] | 4 |
| regulator_with_fb_and_indicator | 0 | 0 | 0 | 8 | [14, 15, 16, 26, 29] | 2 |
| same_net_doubled_wire | 2 | 0 | 6 | 0 | [18] | 4 |
| signal_bus_crossing | 0 | 0 | 7 | 1 | [26, 31] | 4 |
| signal_chain_3block | 0 | 0 | 3 | 5 | [24, 25] | 4 |

## E1b — netlist equivalence (orig + 3 shuffles vs spec)

17/17 fixtures: every variant matches the spec partition.

## E2 — portfolio best-of-K vs auto-select baseline

| fixture | baseline lex | portfolio best lex | better? | winning combo/order | order-sensitive combos |
|---|---|---|---|---|---|
| bq25622_charger | [0, 0, 10, 13] | [0, 0, 11, 10] | baseline | {"align_decaps": true}/orig | 7 |
| bus_with_third_consumer | [0, 0, 16, 6] | [0, 0, 16, 4] | PORTFOLIO | {"decap_anchor": true}/shuf1 | 7 |
| crystal_load_caps | [0, 0, 8, 3] | [0, 0, 8, 3] | tie | {}/orig | 0 |
| crystal_rotated | [0, 0, 6, 2] | [0, 0, 6, 2] | tie | {}/orig | 0 |
| diff_pair_mirror | [0, 0, 4, 4] | [0, 0, 8, 1] | baseline | {"align_decaps": true, "decap_anchor": true}/shuf1 | 7 |
| dual_ic_star_ground | [0, 0, 6, 0] | [0, 0, 6, 0] | tie | {"align_decaps": true}/orig | 0 |
| dual_ldo_power_tree | [0, 0, 6, 7] | [0, 0, 6, 7] | tie | {"align_decaps": true}/orig | 0 |
| four_sided_chip | [0, 0, 12, 1] | [0, 0, 7, 5] | PORTFOLIO | {"align_decaps": true, "decap_anchor": true}/orig | 5 |
| i2c_bidir_ports | [2, 0, 5, 1] | [2, 0, 5, 1] | tie | {}/orig | 7 |
| indicator_not_anchored | [0, 0, 7, 4] | [0, 0, 7, 4] | tie | {"decap_anchor": true}/orig | 0 |
| mcu_quad_decoupling | [0, 0, 15, 2] | [0, 0, 9, 8] | PORTFOLIO | {"align_decaps": true, "decap_anchor": true}/shuf1 | 7 |
| mosfet_gate_drive | [0, 0, 10, 6] | [0, 0, 10, 5] | PORTFOLIO | {"align_decaps": true, "decap_anchor": true}/orig | 5 |
| opamp_inverter | [0, 0, 5, 4] | [0, 0, 5, 2] | PORTFOLIO | {"align_decaps": true}/orig | 6 |
| regulator_with_fb_and_indicator | [0, 0, 11, 12] | [0, 0, 9, 13] | PORTFOLIO | {"align_decaps": true, "decap_anchor": true}/shuf0 | 7 |
| same_net_doubled_wire | [0, 0, 5, 1] | [0, 0, 5, 4] | baseline | {"align_decaps": true}/orig | 7 |
| signal_bus_crossing | [0, 0, 6, 3] | [0, 0, 12, 4] | baseline | {}/orig | 7 |
| signal_chain_3block | [0, 0, 10, 11] | [0, 0, 10, 7] | PORTFOLIO | {"align_decaps": true}/orig | 4 |

## E4 — planarity oracle vs emitted crossings

| fixture | planar (full) | planar (signal-only) | emitted crossings |
|---|---|---|---|
| bq25622_charger | True | True | 0 |
| bus_with_third_consumer | False | False | 0 |
| crystal_load_caps | True | True | 0 |
| crystal_rotated | True | True | 0 |
| diff_pair_mirror | True | True | 0 |
| dual_ic_star_ground | True | True | 0 |
| dual_ldo_power_tree | True | True | 0 |
| four_sided_chip | True | True | 0 |
| i2c_bidir_ports | True | True | 2 |
| indicator_not_anchored | True | True | 0 |
| mcu_quad_decoupling | True | True | 0 |
| mosfet_gate_drive | True | True | 0 |
| opamp_inverter | True | True | 0 |
| regulator_with_fb_and_indicator | True | True | 0 |
| same_net_doubled_wire | True | True | 0 |
| signal_bus_crossing | True | True | 0 |
| signal_chain_3block | True | True | 0 |

## Baseline timings/lex

| fixture | time_s | lex (lethal,hard,soft,cosmetic) | visual (overlay,crossing) |
|---|---|---|---|
| bq25622_charger | 102.3 | [0, 0, 10, 13] | [0, 0] |
| bus_with_third_consumer | 213.9 | [0, 0, 16, 6] | [2, 0] |
| crystal_load_caps | 86.1 | [0, 0, 8, 3] | [1, 0] |
| crystal_rotated | 113.3 | [0, 0, 6, 2] | [1, 0] |
| diff_pair_mirror | 53.7 | [0, 0, 4, 4] | [0, 0] |
| dual_ic_star_ground | 44.7 | [0, 0, 6, 0] | [0, 0] |
| dual_ldo_power_tree | 296.8 | [0, 0, 6, 7] | [1, 0] |
| four_sided_chip | 217.2 | [0, 0, 12, 1] | [0, 0] |
| i2c_bidir_ports | 47.3 | [2, 0, 5, 1] | [0, 2] |
| indicator_not_anchored | 57.8 | [0, 0, 7, 4] | [2, 0] |
| mcu_quad_decoupling | 235.4 | [0, 0, 15, 2] | [0, 0] |
| mosfet_gate_drive | 69.6 | [0, 0, 10, 6] | [0, 0] |
| opamp_inverter | 64.0 | [0, 0, 5, 4] | [0, 0] |
| regulator_with_fb_and_indicator | 145.2 | [0, 0, 11, 12] | [0, 0] |
| same_net_doubled_wire | 110.3 | [0, 0, 5, 1] | [1, 0] |
| signal_bus_crossing | 147.4 | [0, 0, 6, 3] | [0, 0] |
| signal_chain_3block | 77.8 | [0, 0, 10, 11] | [0, 0] |
