# PCB placement: what the datasheet lane actually shipped, and what to do next

**Date:** 2026-08-17 · **Scope:** review of the datasheet-driven placement scope
of work + external research on better placement/layout optimization options.

**Written because** the datasheet-placement attempt "might not have turned out as
expected — OR the MCP tooling didn't expose that feature out to an agent tool to
use." The answer is **both, in a specific and fixable way**: the lane *did*
correct its own course (figure-resemblance → datasheet-rule compliance), the
corrected path is real, measured, and on `main` — and **none of it is reachable
from the MCP tool surface.** The agent-facing tools drive the path the repo's own
measurements already refuted.

---

## Part 1 — What the lane actually built (verified against HEAD `0e6632f2`)

### 1.1 There were two generations, and the second one supersedes the first

**Gen 1 — figure geometry (Phase 19 D1/D2).** Encode the datasheet layout
*figure* as each companion's angle + normalized radius off the anchor IC, place
to match, and grade the angular deviation.

| surface | file | status |
|---|---|---|
| `place_to_match_datasheet` | `tools/placement.py:160` | MCP tool ✅ |
| `grade_datasheet_placement` | `tools/placement.py:112` | MCP tool ✅ |
| `extract_datasheet_layout` (VLM) | `tools/placement.py:214` | MCP tool ✅ |

**Gen 2 — datasheet *rules* (`layout_considerations`, 2026-06-23).** The scope
doc `design/datasheet_considerations_scoring_scope_2026-06-23.md` states the
reversal in its own words:

> Today the placement gate … is the **gold-resemblance** suite (M1 pose, M2
> tightness, M3 facing, M4 axis) — it measures how much a placement *looks like
> the hand board*, which is a Goodhart proxy (**it has repeatedly rewarded
> matching the datasheet *figure* over the datasheet *rules***). The datasheet's
> written **layout considerations** are the real definition of a good layout. …
> the gold flips from *target* to *sanity check*.

That is precisely the distinction the request names — *manufacturer-recommended
vs assumed*. The manufacturer's recommendation lives in the numbered §-layout
prose ("keep the input cap loop small", "keep FB away from SW"), which is a set
of **parametric predicates with budgets**, not a set of coordinates. A figure is
one *instance* of a solution to those predicates on the manufacturer's own EVM
board, with their connector positions and their board outline. Copying its
geometry copies the accident along with the intent.

| surface | file | status |
|---|---|---|
| `score_layout_considerations` (the rule gate) | `recipes/considerations_grader.py:318` | **NOT an MCP tool** ❌ |
| `refine_objective="considerations"` (rule-driven placement) | `project_builder.py:759` | gated on `place_considerations`, **default `False`** ❌ |
| `place_best_by_rules` (gold-free seed selection by the rules) | `recipes/place_best.py:143` | **NOT an MCP tool** ❌ |
| `place_considerations` param on `build_project` | `tools/authoring.py:312` | **absent from the MCP signature** ❌ |

The rule taxonomy is genuinely good — seven consideration types, each a
first-principles metric, each `applicable=False` on a placement-only board so a
hand gold is never failed for copper it was never meant to carry:

`loop_min` (mounting inductance vs an overshoot budget `L_max = ring·VIN·t_edge/I`)
· `decouple` (proximity + device-pin loop) · `isolation` (sensitive↔noisy pad
clearance) · `path_short` (MST length vs the courtyard-touch floor) · `node_min`
(switch-node copper span) · `plane` · `thermal`.

### 1.2 So: did it "not turn out as expected"?

**The figure-geometry generation was measured and found harmful, and the repo
recorded that honestly.** From `LIMITATIONS.md` "Phase 19 — datasheet
intent-realizer":

- Intent placement is **metric-good but routability-REGRESSING**. On the
  production router (FR 2.2.4 / Java 25), the D1 `datasheet_ref` placement routes
  the 2-layer board to **floor 0**; the B0 intent placement regresses to **floor
  1** — FB left unconnected — because the tight bare-courtyard pack puts the FB
  divider at radius ≈3.2 mm vs D1's ≈5.3 mm and crowds the tap to pin 6.
- The fix attempt (fan the divider in angle, keep high-Z taps off the tight pack)
  *did* clear FB — and the congestion simply **moved**, costing 2 reproducible
  `clearance` DRC errors on the SW track. **Reverted.** The conclusion recorded:
  the congestion is emergent and "can't be fixed by a one-shot placement
  heuristic; it needs a **place → route → adjust feedback loop**."
- PR SR-297 is the cleanest version of the same lesson: a **+0.22 intent-score**
  lever regressed FR unrouted **7→8** (tps546c23) and **8→14** (tps59124), ×3
  interleaved, deterministic. Standing validation bar #4 now reads: *"Intent-score
  wins alone prove nothing."*

That is not a failed lane. That is a lane that built a metric, discovered it was
Goodhart, and replaced it. The problem is what happened next.

### 1.3 The exposure gap — the concrete answer to the second hypothesis

**The corrected path never reached the agent.** Three independent gates each
close it:

1. `place_considerations` defaults to **`False`** (`project_builder.py:257`).
2. It is **not a parameter** of the MCP `build_project` tool — which does expose
   `layout_recipes`, `layout_recipes_hard`, `use_library_recipes`. So there is
   **no argument an agent can pass, at any value, to select the rule objective.**
3. `score_layout_considerations` — the gate the whole pivot was built around —
   has **no `@mcp.tool()` wrapper.** An agent cannot ask "does this board comply
   with the manufacturer's written layout rules?"

Meanwhile the tool an agent *does* reach, `place_to_match_datasheet`, advertises
itself in its own docstring as *"the north-star 'MCP derives layout from a
datasheet' surface"*, and `grade_datasheet_placement` as *"the **quantitative**
'does this layout look like the datasheet' metric — the one an eyeball (human or
model) gets wrong."* Both describe the superseded figure-resemblance objective.
An agent reading the tool surface will confidently pick the refuted path, and
nothing in the surface tells it otherwise.

### 1.4 The data behind the tools is thinner than the tools imply

| artifact | coverage |
|---|---|
| recipes in `recipes/library/` | **29** |
| …carrying `layout_considerations` (the rule data) | **8** — lmr33630 (9 rules), max38641 (7), tps61235_2layer (6), bq25622 (6), tps61235 (5), lm2662 (5), ams1117 (4), tps25810 (3) |
| …carrying `datasheet_ref` (figure angles) | **1** — `tps61235_2layer → tps61235_fig39` |
| registered `IntentRef`s | **3** — bq25622, tps25810, tps61235 |
| boards under the M5 routability gate (`_M5_WIRED`) | **2** — tps61235, tps25810 |
| trustworthy hand golds | **3** |

So `place_to_match_datasheet`'s precise-angle mode engages on **exactly one
part**. On the other 28 recipes it silently degrades to side-hint placement —
the docstring says so, but a caller who passes a recipe name and gets a
`datasheet_grade` back has no obvious signal that the headline feature didn't
fire. 21 of 29 recipes carry **zero** rule data, so even with the gap in §1.3
fixed, the rule gate would be inert on most of the library.

**Provenance discipline is already established and should not be relaxed when
backfilling.** The recorded failure mode: `tps61235.json` was given
`wide_nets: SW inner_layer:true` because the *figure* showed inner SW pours —
but SLVSCK4A p27 text mandates only a bottom-layer GND plane, no SW-inner rule.
BQ25622's SW-inner *is* correct because SLUSEG2D §11 p75 says it verbatim. Same
visual feature, opposite verdict. Every rule needs a quoted §-cite.

---

## Part 2 — Better options, from the external state of the art

### 2.1 The single most transferable idea: a route-free routability proxy

Every dead end above has the same shape — the placement objective cannot see
routability, so improving it makes routing worse. The repo has tried both
extremes and measured both:

- **Score-only selection** → measured-dead (SR-297).
- **Route-probe selection** → works but costs one Freerouting probe per candidate
  arm (~30–60 s each), so it shipped **opt-in, default OFF** (SR-308). KRT as
  arbiter was *measured-dead* — it inverts on tps546c23 and is blind on tps59124.

The missing middle is a **cheap analytic congestion estimate**, which is exactly
what IC placement has used for two decades and what PCB placement papers have
now adopted:

- **RUDY / PinRUDY** — Rectangular Uniform wire DensitY: spread each net's
  expected wire volume uniformly over its bounding box, sum per bin; PinRUDY does
  the same for pin density. Ripple's refinement decomposes multi-pin nets by
  rectilinear MST first. Milliseconds, no router. ([CircuitNet routability
  features](https://circuitnet.github.io/feature/routability%20features.html),
  [DREAMPlace routability](https://www.cse.cuhk.edu.hk/~byu/papers/C112-DATE2021-DREAMPlace-Cong.pdf))
- **NSLW — Number of Surface-Layer Wires** ([PCBAgent, ASP-DAC
  '25](https://dl.acm.org/doi/10.1145/3658617.3697736)). PCB-specific and, for
  this repo, better than RUDY: it counts the nets forced to route on the surface
  layer. Minimizing it *reduces layer count* and is the industry-relevant quality
  number. PCBAgent reports **+39.6 % NSLW** improvement from LLM-guided refinement
  rounds, reaching ~90 % of manual-layout quality on HPWL and NSLW across 17
  industrial tasks at up to 76 % placement density.

Either gives a selection key that correlates with FR outcome at ~0 cost, letting
`select_by_routability` go default-ON. **Validation is already specified**: the
repo has 3 hand golds and the ×3-interleaved FR A/B harness. Measure Spearman ρ
between the proxy and the FR unrouted count *before* wiring it — the same
discipline that correctly killed the decap-placement lever in Phase 16 B2 (ρ≈0.13
vs its oracle ⇒ NO-GO) and killed KRT-as-arbiter in SR-308.

### 2.2 Masks: represent hard constraints as legality, not as penalty

PCBAgent's second transferable idea is representational. It carries two grids:

- a **position mask** `s_p ∈ {0,1}^{N×N}` — 0 where placing this component
  satisfies *all* hard constraints (overlap, boundary, spacing), 1 where it does
  not. The policy's logits over illegal cells are masked out, so **illegal
  placements are unreachable rather than penalized**;
- a **wire mask** `s_w ∈ R^{N×N}` — the HPWL increase for each candidate cell,
  used to bias sampling toward low-cost positions.

SilkRoute's legalizer instead places-then-repairs, and its tiered lexicographic
score (`constraint_violations / courtyard_overlaps / off_board_parts /
keepout_violations + hpwl`) *penalizes* illegality after the fact. A mask
formulation would make the `Constraint.tight` bare-courtyard pack — the direct
cause of the FB-crowding regression in §1.2 — expressible as a *legality*
question ("is there any cell where this cap meets both its `decouple` budget and
the FB `isolation` clearance?") rather than an objective the annealer can trade
away.

### 2.3 Placement *order* is a free lever the repo has never swept

PCBAgent Table 4 varies only the sequence in which components are placed —
by size, by connectivity, by a linear combination of size + net count + …. The
best sequence gives **~30 % lower HPWL** than the worst, with no change to the
algorithm. SilkRoute's cascade has a fixed implicit order (connectors → clusters
by subsystem → decaps snapped → signal-flow ordering). This is the cheapest
untried experiment in the whole lane: sweep the order, keep the best by the
existing scorer, gate on FR.

### 2.4 Anchor the global placement on power flow, not on the figure

[Tsou et al., DAC '24 / TCAD '25](https://dl.acm.org/doi/10.1145/3649329.3663495)
("Modern Automatic PCB Placement with Complex Constraints") is the closest
published match to this repo's problem — heterogeneous irregular components,
diverse wire widths, strict clearance, power/signal flow. Three stages:

1. **SA-based pad alignment** to cut wire crossings while holding spacing;
2. **force-directed global placement guided by anchor points extracted from the
   power circuit flow**;
3. **window-based legalization** for overlap removal + rule adherence.

Reported: **+13.5 % routability, −26 % runtime vs ePlace-MS** on real industrial
designs.

Stage 2 is the important one for this repo. SilkRoute *already has* the power
graph — `analyze_power_tree`, `synthesize_power_tree`, `analysis/power_tree.py`.
Anchoring the force-directed placer on power-flow-derived anchors would supply
the structural "which IC edge / which side" decision that the kickoffs repeatedly
name as **the residual hand-vs-auto gap** — and it derives that structure from
the *circuit*, not from a figure, so it generalizes to all 29 recipes instead of
the 1 with a `datasheet_ref`. It is a strictly better source of the same
information the figure was being mined for.

### 2.5 The analog-layout precedent: extract constraints, don't copy layouts

[MAGICAL](https://yibolin.com/publications/papers/ANALOG_ICCAD2019_Xu.pdf) and
ALIGN (DARPA IDEA) solve the structurally identical problem for analog ICs, and
neither copies a reference layout. MAGICAL runs: **automatic layout-constraint
extraction from the netlist graph** → parametric device generation → analytical
placement with post-placement optimization → routing. Constraints (symmetry
being the canonical one) are *derived* by graph analysis of the netlist, because
"constraint extraction becomes a significant problem when the number of
constraints gets larger."

The lesson for SilkRoute is the one the `layout_considerations` pivot already
half-learned: **the durable artifact is the constraint, not the geometry.** The
figure is a lossy encoding of constraints that were written down in prose two
pages earlier. And where a rule *can* be inferred from the netlist + part class
(a switcher's hot loop is derivable from the topology; a decap's owner is
derivable from `decouples`), it should be **derived**, not transcribed — which is
how the 21 zero-rule recipes get non-zero coverage without 21 datasheet reads.

### 2.6 What the agent should be doing in the loop

PCBAgent's LLM agent is instructive by what it does *not* do: it does not place
parts. It consumes **defect descriptions**, and it **adjusts the scoring weights
in the objective** and reweights trajectories in the replay buffer. The
optimizer optimizes; the model decides *what good means* and reads the residual.

That is a much better fit for this MCP than "agent nudges footprints", and it is
close to what SilkRoute is already structured for — every mutation returns a
structured delta against its verification signal. The missing piece is exactly
the one from §1.3: the agent cannot currently read the rule-compliance signal,
so it cannot close the loop. **Expose the scorer and the loop closes itself.**

### 2.7 Commercial baseline (for calibration, not adoption)

Quilter (physics-driven RL, generates multiple candidate layouts in parallel for
tradeoff comparison), DeepPCB (RL, cloud, native KiCad), and Cadence Allegro X AI
(< ~5100 components, < 100 pins/cm²; an 80-component 4-layer board placed in
2 min vs ~60 min manual). The notable convergence with this repo's own evidence:
**candidate generation + selection**, which is exactly `place_best_by_rules`.
SilkRoute's differentiator is that its selection key can be a *datasheet-derived
rule compliance score* — something none of these expose, and which is only
valuable if an agent can actually read it.

---

## Part 3 — Ranked recommendations

> **Status 2026-08-22:** lanes 1, 2, 4, 9 are merged and three defects the toys
> found are fixed; the live state of every lane is in
> `design/pcb_placement_kickoff_next_2026-08-22.md`, which supersedes the table
> below.

Ordered by (measured evidence × cost). Issues filed alongside this doc.

| # | Lane | Why now | Cost |
|---|---|---|---|
| **1** | **Expose the rule path to agents** — `grade_layout_considerations` MCP tool, `place_considerations` on `build_project`, a `place_best_by_rules` surface, `evals/tool_groups.json` entries | The work is already built, tested, and on `main`. This is wiring, not research. Highest value per hour in the lane. | S |
| **2** | **Fix the agent-facing narrative** — the datasheet tools still advertise the refuted figure-resemblance objective; `place_to_match_datasheet` must report when precise-angle placement did *not* engage | An agent cannot route around a docstring that points at the wrong path. Silent degradation to side-hint on 28/29 recipes is a correctness-of-surface issue. | S |
| **3** | **Route-free routability proxy (NSLW + RUDY) as the selection key** | Directly attacks the SR-297/SR-308 dead end with the missing middle. Validate ρ vs FR on the 3 golds *before* wiring — the Phase-16-B2 discipline. | M |
| **4** | **Sweep placement order** | ~30 % HPWL from ordering alone in the literature; a sweep over the existing cascade, no new algorithm. | S |
| **5** | **Backfill `layout_considerations`** — 21/29 recipes carry zero rules; derive what the netlist implies, transcribe the rest with §-cites | Lane 1 is inert without rule data. Derivation (not transcription) is what makes this tractable. | M |
| **6** | **Power-flow anchors for global placement** | Supplies the which-IC-edge structure the kickoffs name as the residual gap, from the circuit rather than the figure — generalizes past the 1 board with a `datasheet_ref`. | M–L |
| **7** | **Floorplan representation (sequence-pair / B\*-tree)** | Already named lane C/E; precondition is hand golds. Keep `deferred` — do not start before lane B golds exist, and judge by FR from day one. | L |

**Standing bars that apply to every one of these** (from
`design/pcb_placement_next_kickoff_2026-07-18.md`, all measured — do not
relitigate): FR ×3 controlled-interleaved at FANOUT=0 for any placement lever ·
DRC the routed board separately · gold corpus byte-identity on every default-path
change · **intent-score wins alone prove nothing.**

---

## Sources

- [Late Breaking Results: Modern Automatic PCB Placement with Complex Constraints (DAC '24)](https://dl.acm.org/doi/10.1145/3649329.3663495) · [journal version, IEEE](https://ieeexplore.ieee.org/document/11195800/)
- [PCBAgent: An Agent-based Framework for High-Density PCB Placement (ASP-DAC '25)](https://dl.acm.org/doi/10.1145/3658617.3697736) · [PDF](https://www.cse.cuhk.edu.hk/~byu/papers/C247-ASPDAC2025-PCBAgent.pdf)
- [MAGICAL: Toward Fully Automated Analog IC Layout (ICCAD '19)](https://yibolin.com/publications/papers/ANALOG_ICCAD2019_Xu.pdf) · [NSF copy](https://par.nsf.gov/servlets/purl/10192511)
- [An analytical approach and fine-tuning strategy for PCB placement optimization (2025)](https://www.sciencedirect.com/science/article/abs/pii/S016792602500224X)
- [CircuitNet — routability features (RUDY / PinRUDY)](https://circuitnet.github.io/feature/routability%20features.html)
- [Global Placement with Deep Learning-Enabled Explicit Routability Optimization (DATE '21)](https://www.cse.cuhk.edu.hk/~byu/papers/C112-DATE2021-DREAMPlace-Cong.pdf)
- [Clearance-Constrained PCB Global Placement with Heterogeneous Components](https://www.semanticscholar.org/paper/093e19e4e50b1d38ff2a5f0739ef64e300c80d7e)
- [Quilter vs DeepPCB vs Flux.ai (2026)](https://www.quilter.ai/blog/the-2026-guide-to-autonomous-pcb-design-quilter-vs-deeppcb-vs-flux-ai)

**Internal:** `design/datasheet_considerations_scoring_scope_2026-06-23.md` ·
`design/pcb_placement_next_kickoff_2026-07-18.md` ·
`design/placement_kickoff_next_2026-07-19.md` ·
`design/multirail_placement_frontier_2026-06-27.md` ·
`LIMITATIONS.md` "Phase 19 — datasheet intent-realizer" · PR SR-297 · issues SR-308
(closed) SR-65 (closed) SR-595 SR-596 SR-157
