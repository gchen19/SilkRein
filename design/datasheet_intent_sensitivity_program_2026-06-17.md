# Datasheet→placement sensitivity program

**Branch:** phase19-krt-closure-kickoff · **Started:** 2026-06-17

Goal (user): for the datasheet-guidelines → scoring → placement pipeline, find
**which stage has the greatest leverage on the outcome** — converting datasheet
to a scoring spec, the rubric, or the geometric optimiser — and explore better
greenfield strategies without **overfitting to the three user-authored boards**.

## The binding constraint: only 3 trustworthy ground-truth boards

Verified 2026-06-17. Of the ~18 corpus devices with recipes, exactly **three**
have a hand-placed, datasheet-faithful gold pose measured into
`derived_reference.json`:

| Tier | Boards | Trust |
|---|---|---|
| **Measured gold** | bq25622, tps25810, tps61235 | faithful (user-authored) — gold-match valid; **also the overfit risk** |
| **Auto-placed scaffold** | lt8640, lt8640s, lt3045, ltm4644, tps65263, tps546c25, tps56a37, tps59124, tps61088, tps7h4012, lmr33630, lm2662, tlv70033, ams1117 | **NOT trustworthy** (neutral-grid placeholders, no `derived_reference.json`). User: "auto-placed placeholders — you cannot trust them." |
| **Greenfield** | adp5052 | no board at all; recipe + synthetic footprint only |

**Consequence:** "matches gold" is only available on the 3 user boards — and
tuning anything to maximise it risks the very overfitting we're worried about.
So the **primary outcome signal must be rubric-INDEPENDENT and gold-INDEPENDENT**.

## Outcome metrics (chosen with the user)

1. **Routability (PRIMARY, rubric-independent).** `diagnose_routability`
   (KRT, READ-ONLY) → `nets_failed`, plus the `congestion_nets` vs
   `placement_bound_nets` split. Available on every recipe board. Comparing
   objectives on the *same* board is fair even for the untrustworthy scaffolds
   (the placeholder pose isn't the baseline — the alternative objectives are).
   The **congestion** subset is what placement can actually move; a flat
   `nets_failed` under placement perturbation means the bottleneck is upstream
   (package/topology), itself a finding.
2. **Gold-match (ANCHOR, 3 boards only).** rubric `placement_score(build)` vs
   `placement_score(gold)` — the achievable ceiling. Never used to *tune* the
   rubric (Goodhart); only to sanity-check that intent tracks gold.
3. **Rubric self-score (REFERENCE / cheap pre-filter only).** Circular for
   stage B; printed but not decisive.

## The three perturbable stages and their knobs

| Stage | What it is | Sweep in this program |
|---|---|---|
| **A** datasheet→recipe | `LayoutRecipe` content (hot_loop, keepout, side_hints, proximity budgets, currents, pours) | ablate hot_loop / keepout / side_hints; later: perturb proximity `max_dist_mm` |
| **B** recipe→score | rubric weights `w_loop/w_prox/w_side/w_iso` + thresholds the optimiser follows | zero each weight; later: ±50% threshold bands |
| **C** score→geometry | placer objective: seed / hpwl / intent / intent+route, restarts, seed | objective sweep; later: restart/seed variance (optimiser stability) |

**Decomposition discipline:** sweep one stage, freeze the other two, read the
spread in `nets_failed` (and congestion subset). Largest spread = most sensitive
stage. Run the *identical* perturbation set across the 3 golds + greenfield
ADP5052 and check whether the user's boards behave like outliers (the overfit
test).

## Batches

- **Batch 1 (DONE 2026-06-17):** bq25622, all three stages.
  `_sens_batch1_bq25622_2026-06-17.py`. **Result — routability sensitivity
  ranks A > B > C:**

  | Stage | sweep | Δnets_failed | most-sensitive knob | Δrubric |
  |---|---|---|---|---|
  | **A** recipe | full / −hot_loop / −keepout / −side_hints | **Δ2 (2→0)** | **−keepout → 0 failed** | 0.084 |
  | **B** rubric weights | w_side=0 / w_loop=0 / w_prox=0 | Δ1 (2→1) | w_side=0 → 1 failed | 0.081 |
  | **C** optimiser | seed / hpwl / intent / intent+route | **Δ0 (flat 2)** | — | **0.196** |

  - **Meta-finding (the important one):** the stage that moves the *rubric
    proxy* most (C, the optimiser, Δ0.196) moves the *real outcome* least
    (routability Δ0). Proxy-sensitivity ≠ outcome-sensitivity. We've been tuning
    the highest-proxy-leverage / lowest-outcome-leverage stage.
  - bq's 2 failures are 100% `placement_bound`, 0 `congestion` — the optimiser
    is **saturated against a structural/recipe constraint**, not crowding. So
    geometry can't help routability here; the recipe constraints bound it.
  - Specific levers: removing the **SW↔I2C keepout** (A2) → fully routable
    (rubric barely drops, 0.804→0.796: keepout is over-constraining vs its
    rubric weight); zeroing the **side-of-IC** term (B1) → −1 failure. Both are
    *real datasheet EMC intents* — the finding is "these constraints, not the
    solver, set the routability ceiling," NOT "delete them" (the honest fix is
    e.g. route SCL on another layer, keeping the keepout).
  - C3 intent+route(0.3) **tanked** rubric 0.804→0.607 with no routability gain
    — confirms memory: the route-seeking term's value is latent on
    structurally-bound boards; needs a congestion-limited board.
- **Batch 2+3 (DONE 2026-06-17):** tps25810 + tps61235 (user gold) + adp5052
  (greenfield), recipe-derived sides (no gold leakage).
  `_sens_batch23_crossboard_2026-06-17.py`. **Cross-board Δnets_failed:**

  | board | prov | ΔA recipe | ΔB rubric-wt | ΔC optimiser | top |
  |---|---|---|---|---|---|
  | bq25622 | user-gold | **2** | 1 | 0 | A |
  | tps25810 | user-gold | 0 | 0 | 0 | flat (0 failed in all 10 — already fully routable) |
  | tps61235 | user-gold | **1** | 0 | 0 | A |
  | adp5052 | **greenfield** | **1** | 0 | 1 | A (hpwl-only C bump) |

  **Conclusions (robust, not overfit):**
  1. **Stage A (datasheet→recipe) is the highest-leverage stage on every board
     that has any routing failure** — and it holds on GREENFIELD adp5052, so the
     finding is NOT an artifact of the 3 user boards. The overfit test passes.
  2. **The keepout is the universal lever.** On every board with a keepout (bq,
     tps61235, adp5052), `A2_nokeepout` → **0 failed**. The SW↔sensitive-net
     isolation guideline is *the* constraint that sets the routability ceiling.
     It's a real EMC intent → the honest fix is a layer/topology move (route the
     victim on an inner layer), which is upstream of placement, not "delete it."
  3. **congestion_nets = 0 on EVERY board × EVERY config.** The whole corpus is
     `placement_bound`/structural, never crowding-limited — so the geometric
     optimiser has almost no routability lever by construction. That's *why* C is
     flat. Improving the solver won't help routability until a board is actually
     congestion-limited.
  4. **Proxy≠outcome holds corpus-wide:** C moves the rubric most, routability
     least. We've been polishing the lowest-outcome-leverage stage.
  5. **`intent_w_route(0.3)` is net-negative everywhere** (tanks rubric 0.6–0.9,
     zero routability gain) — do NOT default it; it needs a congestion board.
  6. **Greenfield-specific:** on adp5052 hpwl *degrades* routability (2 vs
     intent's 1) — intent's value on greenfield is "don't make it worse" +
     +0.10 rubric, not routability gain over seed. And **dropping side_hints
     RAISES adp's rubric 0.786→0.872** (routability-neutral) → side_hints are the
     least-validated recipe field on greenfield (authored from figure, no gold)
     and can actively mis-steer. Prime greenfield-strategy target.
- **Later:** optimiser-stability (seed/restart variance as its own "stage"),
  proximity-budget continuous sweep, threshold-band sweep.

- **Batch 4 (DONE 2026-06-17) — lt3045, a NEW archetype (precision LDO,
  guard-ring isolation, NO hot-loop).** `_sens_lt3045_2026-06-17.py`,
  builder `tests/lt3045_build.py`. **The sensitivity profile FLIPS:**

  | Stage | Δnets_failed | note |
  |---|---|---|
  | **C** optimiser | **4** | `hpwl` 1→**5 failed** (induces 4 placement_bound); seed/intent/introute all = 1-net floor |
  | A recipe | 1 | keepout removal does NOTHING (vs universal lever on switchers); −side_hints 1→2 but RAISES rubric 0.929→0.955 |
  | B rubric-wts | 0 | flat |

  **Headline: "which stage is most sensitive" is ARCHETYPE-DEPENDENT.**
  - Switchers: routability ceiling set by the RECIPE (keepout topology),
    upstream of placement → Stage A dominates, optimiser saturated/flat.
  - Precision LDO: routability set by the OPTIMISER — a bad objective (`hpwl`)
    *induces* placement-bound failures on the tight Kelvin/star-ground topology;
    `intent` (and seed) avoid them → Stage C dominates, recipe flat.
  - So **`hpwl` is a landmine on Kelvin/precision parts** (don't use it there);
    `intent`'s value is "don't induce hpwl's damage," not beating seed (both at
    floor). On switchers all three objectives are equivalent (saturated).
  - The persistent 1-net floor across lt3045 configs (14/15 pads, neither
    congestion nor placement_bound) is a structural 2-layer/exposed-pad-GND
    residue, not a placement signal.
  - Greenfield side_hint pattern repeats (adp5052 + lt3045): dropping side_hints
    RAISES the rubric → side_hints are the least-validated recipe field.

## PDF→recipe extraction prototype (lt3045, blind agent extraction)

`_grade_extraction_lt3045_2026-06-17.py`; blind subagent saw ONLY datasheet
layout text (`/tmp/lt3045_extract/layout_for_extractor.txt`), never the hand
recipe. Scorecard vs `library/lt3045.json`:

| field | result | type |
|---|---|---|
| pin_map | **9/9 100%** | mechanical |
| companion identity (net+role) | **5/5 100%** | mechanical |
| currents (none stated) | agree | mechanical |
| gnd_stitch | 3/5 | semi |
| GND pour | 1/1 (+1 extra VOUT island) | semi |
| **side_hint** | **0/5** | FIGURE-only (text states no compass side) |
| **keepout aggressor** | **MISS** (VOUT vs VIN) | judgment |
| **keepout victims** | **1/3** (got SET; missed OUTS, PGFB) | judgment |

**The datasheet→recipe stage splits into two sublayers:**
1. **Mechanical** (pins, companion identity, GND pour, currents) — blind text
   extraction ≈ **100%**. Automatable now, no figure needed.
2. **Figure/judgment** (side_hint, keepout aggressor+victims) — blind extraction
   **fails**. side_hint needs the layout FIGURE (not in text); keepout needs
   interpretation. **This is the SAME field (keepout) the sensitivity study found
   most outcome-leverage on switchers** — so the hard-to-extract sublayer is
   exactly the high-leverage one.

**Roadmap that falls out:** auto-extract the mechanical scaffold (cheap, reliable),
spend human/VLM effort on (a) reading the recommended-layout FIGURE for side_hints
and (b) keepout interpretation. Automating the easy 80% doesn't touch the leverage;
the figure+keepout 20% is where both the difficulty and the outcome live.

**SCHEMA GAP surfaced:** the blind extractor read the guard ring literally —
"ring tied to the OUT pin" → aggressor=OUT, victim=SET — while the hand recipe
models aggressor=VIN (noise source) with victims SET/OUTS/PGFB. BOTH defensible:
a guard ring is an *equipotential shield*, not an aggressor→victim keepout, so the
`keepout{aggressor,victims}` schema mis-fits guard-ring isolation. Consider a
distinct `guard_ring{net, encircle_role}` primitive for precision parts.

## Pipeline improvements shipped from the lt3045 renders (2026-06-17)

Eyeballing the lt3045 intent placement exposed two fixable gaps; both done, green.

**(a) Orphan-resistor clustering** (`board_placer._pull_orphans_near_ic`). All
parts land in one `misc` cluster; shelf-packing stranded the non-companion
PG/feedback-divider resistors (R3/R4/R5) at the board bottom while companions got
yanked up to the IC. Fix reseeds IC-connected orphans (no companion entry, connect
to exactly one recipe-anchored IC) in a column under the IC; the legalizer spreads
them. **Tightly gated → byte-identical** on bq25622/tps25810/tps61235 (every part
is already a companion, `orphans_pulled=[]`) and on no-recipe boards; only lt3045
changes (`['R3','R4','R5']`). Regression 87 passed (solar + side_fidelity +
genuine + datasheet_intent). Render: R3/R4/R5 now cluster under U1.

**(b) `guard_ring` schema primitive** (`schema.GuardRing` + scorer check). A guard
ring is an *equipotential shield*, not an aggressor→victim keepout — the
`keepout{}` schema mis-fit it (the lt3045 recipe even left a note "for a future
guard-ring primitive"). New `guard_ring{net, encircle, both_sides, text_source}`;
lt3045 carries `{net:VOUT, encircle:SET}` (ring at OUT potential around the SET
reference, verbatim p15). Scorer adds a placement-tier `guard_ring` check: guard
net adjacent to the protected node, penalised when a FOREIGN pad is nearer (the
shield isn't anchored). **Immediately earned its keep:** on the current placement
the guard (VOUT) is 1.0 mm from SET but a foreign pad is 0.5 mm — so the rubric
(blind at 0.929) now *sees* the unshielded SET and scores 0.857. Additive/byte-safe
(recipes without `guard_ring` emit no check); 3 new tests + full datasheet_intent
suite green.

**(b+) guard term wired into `intent_objective` (done).** Added `IntentPlan.guard`
+ `w_guard` + the term in `intent_placement_score`, so the placer *optimises* the
shield, not just scores it. **Key fix:** both the objective AND the scorer now
EXCLUDE the IC's own pins from the guard computation — the SET↔neighbour-pin pitch
is fixed and un-moveable, so a placement metric must grade the COMPANION geometry
(is RSET/CSET hugged by the guard caps, away from foreign caps); IC-pin-adjacent
leakage is the copper ring's job. Result on lt3045:

  | w_guard | placement | guard margin | shield |
  |---|---|---|---|
  | 0.0 (off) | 0.821 | 0.283 | foreign closer — unshielded |
  | 1.0 (on, default) | **0.953** | **0.980** | guard closest — SHIELDED |

The placer now pulls the VOUT/COUT companion to hug the SET node (1.57 mm) and
pushes foreign nets out (3.05 mm). **Byte-safe:** `plan.guard=None` for every
guard-less recipe (bq/tps25810/adp5052/tps61235 verified) → objective unchanged;
`test_build_project_default_off_byte_identical` + 68-test intent/recipe suite green.

**Remaining follow-on:** copper-tier ring-zone verification (needs zone emission)
— the actual ring around the IC pin, the one thing placement can't realise.

## What a result looks like

A ranking of `Δnets_failed` (and `Δcongestion`) per stage, per board, with the
overfit annotation. E.g. *"Stage C (optimiser) moves congestion failures most on
all 3 golds AND on ADP5052 → invest in the geometric step; the recipe/rubric are
already near-saturating"* — or the opposite, *"Stage A dominates only on the
user boards → the recipes are overfit; greenfield ADP5052 is recipe-insensitive
because its budgets are uncalibrated."*

## VLM figure-reading prototype (2026-06-18)

Blind vision reads (subagent sees only the extracted figure image + pin-function
context, never the hand recipe), graded vs the hand recipes. Tests whether the
datasheet LAYOUT FIGURE recovers the high-leverage fields blind TEXT extraction
missed (side_hints, keepout/guard).

- **lt3045 (ADI, Figure 8 "Recommended DFN Layout" — UNLABELED copper artwork):**
  per-component side_hints NOT recovered (VLM honestly returned "unknown" — no
  refdes/net labels). BUT the GUARD RING was recovered high-confidence (white-
  outlined copper island shielding the high-Z SET node, tied to output potential
  = the hand recipe's guard_ring{VOUT encircles SET}) — the field blind TEXT got
  wrong. Plus GND via field / pour / isolation islands.
- **bq25622 (TI, Figure 11-2 "Layout Example: Top Layer" — LABELED):** 4/4 visible
  companion sides correct, high-confidence, read straight from printed labels
  (VBUS→NW, PMID→N, REGN→W, L1→E; SYS/BAT lost only to a tight crop). Matches the
  hand side map.

**Finding: VLM figure-reading works — its ceiling is the figure TYPE, not the
model.** Labeled placement figures (TI) → side_hints recoverable; unlabeled
copper-artwork figures (ADI) → only structural intent (guard rings, vias, pours).

**Datasheet→recipe automation strategy (now fully mapped):** (1) TEXT → mechanical
fields ~100%; (2) VLM on the layout FIGURE → side_hints (labeled figs) + guard/
keepout STRUCTURE (any fig); (3) human/demo-board → residue (per-component sides
on unlabeled artwork). Attacks the highest-leverage stage; ~80% automatable, the
20% residue has a defined fallback. Figures: /tmp/lt3045_fig/ (fig8*, bq_fig11_2).
