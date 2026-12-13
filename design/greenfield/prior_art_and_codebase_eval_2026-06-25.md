# Schematic auto-layout — prior art, design validation, scoped work, codebase eval

**Date:** 2026-06-25
**Branch:** `greenfield-sch-motifs`
**Status:** working note — research synthesis + actionable backlog. Pairs with
`motif_blocks/MOTIF_BLOCKS.md` (living design doc) and `motif_blocks/NEXT_2D_ROUTER_KICKOFF.md`
(the routing piece, already scoped — issue SR-79). Supersedes nothing; adds the *why* and
the *what-next-beyond-the-router*.

---

## 0. Why this note exists

We've spent many sessions on the schematic writer. The arc was:

1. **Graph + spring-weight solver** → got loaded with rules → conflicting constraints →
   deadlocked / degenerate output.
2. **Motif / standard-building-block solver** (current) → cleaner, but still fights on:
   wiring logic, spacing motifs vs. components, and aesthetically-nice wiring.

A deep prior-art dive (5 parallel research streams, 2026-06-25) answers three things:
**did anyone solve this, why did our spring solver deadlock, and is the motif pivot the
right call?** Short version: **nobody has solved general netlist→legible-schematic; our
spring deadlock is a named, provable failure mode; and the motif architecture is the
field's convergent answer.** This note records that, then scopes the work it implies and a
protocol for evaluating the external codebases worth borrowing from.

---

## 1. The one-paragraph finding

A netlist encodes **connectivity**; a legible schematic encodes **intent** — functional
grouping, signal-flow direction, conventional poses (VIN top / GND bottom). *That intent is
not in the netlist and must be supplied externally.* Every shipping tool that produces
usable output (tscircuit, netlistsvg, d3-hwschematic, SKiDL) converges on the **same
recipe**: fixed per-symbol port positions as a routing **input** → motif/template placement
→ a **separate** orthogonal-routing stage with hyperedge merging. Our two-phase design
(motif synthesis + fanout placement, scored by an oracle) *is* this recipe. The remaining
pain is exactly the part the literature flags as hardest and least-solved: **inter-motif
wiring** and **the wire-vs-label decision**.

> **HEADLINE FINDING (promoted from §7b, measured 2026-06-25):** on *our* corpus the
> bottleneck is **placement / fanout-assignment, not wiring.** The dominant lethal is
> `inter_net_wire_crossing` (11 of 14 lethal), and **56% of crossings are between SHORT legs** —
> a short leg can't be routed around and a short local net can't sensibly be labelled, so the
> crossing exists because the two blocks were *assigned* to pins/sides whose short legs cross.
> The router (W0, now built) and the labeler (W1) are mop-up for the long-leg minority; the
> 4 `cluster_bbox_overlap` are also placement. **The highest-leverage lever is the oracle
> searching fanout ASSIGNMENTS (which block → which pin / side / lane), not the router.** The
> honest-lex oracle (session 7) is the enabling substrate for exactly that search.

---

## 2. Why the spring solver deadlocked (cite these in design reviews)

Three independent, citable mechanisms — the reason **not** to go back:

- **Over-constrained force/stress solvers form "positive cycles" and then silently drop
  constraints.** Conflicting separation constraints (A wants ≥X apart, B wants ≤Y, X>Y) are
  formally infeasible; production solvers (IPSep-CoLa, libcola/WebCoLa) guarantee
  termination *only by quietly diluting* the constraints they can't satisfy — output looks
  done but isn't what you specified. This is our "rules → deadlock" in formal terms.
  ([IPSep-CoLa](https://pubmed.ncbi.nlm.nih.gov/17080805/);
  [Dwyer constrained layout](https://www.sciencedirect.com/science/article/pii/S0012365X08000083))
- **Per-rule constraint piling provably doesn't generalize.** SetCoLa (EuroVis 2018) names
  it: needs "thousands of similar constraints… specific to the particular graph… cannot
  generalize." Their fix — raise the abstraction to constraints over *node sets* — is the
  same move as our motifs (a node-set with baked-in geometry).
  ([SetCoLa](https://jhoffswell.github.io/website/resources/papers/2018-SetCoLa-EuroVis.pdf))
- **Force-directed is structurally wrong for schematics.** Schematics use **Manhattan**
  edges; "the Manhattan distance function might not be differentiable, which makes direct
  application in numerical solvers not possible." Force/stress methods need smooth
  gradients. Plus: no orthogonality, no fixed pin geometry, no VIN-top/GND-bottom; and
  readability ≠ energy minimum.
  ([Cheong & Si, *Information Visualization* 2020](https://journals.sagepub.com/doi/abs/10.1177/1473871618821740))

General lesson: aesthetic objectives **intrinsically conflict** (crossings vs. bends, both
individually NP-hard), so "add another energy term" trends to infeasibility or a degenerate
compromise. The field's response was **staged pipelines** (each rule class its own phase)
and **grouped abstractions** — both point at our constructive motif approach.

---

## 3. The motif approach has direct prior art (we're not alone)

| System | What it does | What we steal |
|---|---|---|
| **EEschematic** (Edinburgh 2025, [arXiv 2510.17002](https://arxiv.org/html/2510.17002v1)) | MLLM places **6 canonical analog substructures** as few-shot exemplars, then a custom wiring algo reconstructs nets by **connection-type priority (VDD, GND, Gate, Drain, Source, Bulk, I/O)**, with render-compare-refine. ~90% on textbook blocks. | (a) **few-shot canonical motifs beat exhaustive libraries**; (b) **connection-priority wiring order**; (c) the render-eyeball loop (we already mandate it). |
| **tscircuit `schematic-autolayout`** ([repo](https://github.com/tscircuit/schematic-autolayout)) | 3 templates (row / column / **central "bug" IC-in-middle + ascending columns**) + refinement: **port alignment + vertical column shift when adjacent columns share the same bottom net (GND rail)**. Routing is a *separate* package. | the **shared-rail column-shift** pass; the central-bug template = our IC fanout; routing-as-separate-stage discipline. |
| **AnalogCoder** (AAAI 2025, [arXiv 2405.14918](https://arxiv.org/abs/2405.14918)) | LLM agent emits PySpice code; keeps a **reusable modular sub-circuit "circuit tool library."** | the motif-library-as-first-class-archive concept. |
| **BAG/BAG2** (Berkeley, [EECS-2019-23](https://www2.eecs.berkeley.edu/Pubs/TechRpts/2019/EECS-2019-23.html)) | Hand-draw a golden **schematic template** once; generator copies+parameterizes it. | clean "author motif once, stamp parameterized" precedent (schematic-level). |
| **ALIGN / MAGICAL** ([ALIGN](https://www.researchgate.net/publication/333336922), [MAGICAL](https://par.nsf.gov/servlets/purl/10356326)) | **Subgraph-isomorphism recognition** of diff-pair / current-mirror / etc., then hierarchical bottom-up compose. | the **recognizer front-end** (recognize motif by topology, not by name) + compose-upward discipline. |

Convergent pattern everywhere: **recognize small primitives → stamp parameterized motif
with intra-motif wiring pre-baked → compose hierarchically with defined port faces (power
up, GND down) → route only inter-motif connections, often via labels.**

---

## 4. What's a dead end (don't spend time here)

- **Returning to a global force/energy solver** — provably the wrong tool (§2).
- **End-to-end LLM schematic emission.** Schemato (fine-tuned Llama-3.1-8B, netlist→LTspice
  `.asc`) hits 76% compile rate but **degrades sharply past 5 components**
  ([arXiv 2411.13899](https://arxiv.org/html/2411.13899)). Real designs out of reach. Its
  *eval metrics* (Graph Edit Distance, MSSIM vs. reference, compile-rate) are worth
  borrowing for our gates, though.
- **Citing Google AlphaChip RL as "RL works for layout."** It's physical placement
  optimizing wirelength/area (not legibility) and the results are formally contested (Nature
  Addendum 2024). Limited transfer.

---

## 5. Gap analysis — where our design already matches, where it diverges

**Already aligned with the field (keep):**
- Two decoupled phases (motif synthesis ⟂ fanout placement) — matches everyone's
  placement/routing split.
- Scored oracle (`_oracle.py::score_placement`) as fitness — matches the "measure, don't
  eyeball" discipline; the literature's caution is exactly that legibility isn't capturable
  by connectivity alone, so a render-compared score is right. **(Update, session 7:** the
  score is now the FULL production lex `(lethal,hard,soft,cosmetic)` from the same in-memory
  `diagnose` the gate uses, with glyph-clutter as a pure tiebreaker — replacing the earlier
  hand-weighted 4-kind wire subset that was blind to `cluster_bbox_overlap` / `wire_over_power_glyph`
  / `critical_attach_far` and so mis-ranked the comb. `best_strategy`'s tuple-compare is now
  improvement-or-no-op against the real detector — the *right substrate for an assignment search*,
  since a faithful fitness is the precondition for searching placements honestly.)
- Motifs as gravity-locked stamps with ports/reach — matches BAG/EEschematic stamping.
- Render-and-eyeball loop (CLAUDE.md step 3) — matches EEschematic's visual refinement.

**Where we diverge / have gaps (the work):**
- **G1 — Inter-motif wiring is a 1-D L-leg, not a router.** The field uses a real
  orthogonal router (A*/maze + rip-up-reroute) for the part everyone calls hardest. → the
  existing **`NEXT_2D_ROUTER_KICKOFF.md`** (issue SR-79) is exactly this. **Highest priority,
  already scoped — do it first.**
- **G2 — No wire-vs-label policy.** We draw wires; manual best practice (and a literature
  *gap* — no published tool automates this) is: wire local/short, **label long-span /
  high-fan-out**. This is the single biggest decluttering lever and a defensible original
  contribution.
- **G3 — Motifs are recognized by spec name, not by topology.** ALIGN-style subgraph-iso
  recognition would let us catch motifs the spec didn't tag (and validate the ones it did).
- **G4 — Label/clutter scoring is ad-hoc.** `clutter_floor` / `oracle_floor` rediscovered
  boundary-labeling informally. Formalizing against the boundary-labeling objectives gives a
  principled oracle term.
- **G5 — Connection-priority wiring order is implicit.** EEschematic's explicit VDD→GND→
  signal→I/O order is a cheap, principled way to decide *which net gets the clean lane.*
- **G6 — Hierarchical seam.** The field's named failure mode of per-block layout:
  independently-clean clusters → ugly inter-cluster connections. Matches our inter-cluster
  label/wire debt. Needs a deliberate seam-stitching pass, not just better per-cluster
  builds.

---

## 6. Scoped work items

Ordered by leverage. Each: **what / why / acceptance / effort / depends-on.** W0 is the
existing kickoff (listed for sequencing; don't re-scope it here).

### W0 — 2-D leg router + collision-aware comb placement  *(already scoped)*
- **See `NEXT_2D_ROUTER_KICKOFF.md`, issue SR-79.** Closes the four open residuals (u5 array
  tie crosses +3V0, u2 comb GND graze, u2 cluster_bbox_overlap, u3 divider-tap body cut).
- **Why first:** it's G1, the field's hardest-and-most-important piece, and it unblocks
  honest measurement of everything else (W4/W5 want a router to route around).
- **Effort:** M–L (already scoped S1–S4). **Depends-on:** nothing.

### W1 — Wire-vs-label policy (G2)  ★ highest *new* leverage
- **What:** a per-net decision function `should_label(net, geom) → bool` run before leg
  routing. Heuristic to start: **label if** estimated leg span > T_span **OR** fan-out
  degree ≥ D **OR** the only clean leg would cross ≥ C foreign wires/bodies; **else wire.**
  Emit a net-label stub (we already emit IO/rail labels) instead of the leg.
- **Why:** literature-confirmed dominant decluttering technique *and* an open niche (no
  published tool automates it). Directly attacks "aesthetically-nice wiring." Turns the
  hardest long/crossing legs — the ones W0's router struggles with — into trivial stubs.
- **Acceptance:** on u3/u5 (worst inter-block debt), label-vs-wire flips the longest-span
  nets to labels; `score_placement` lethal/hard drops vs. all-wire baseline; netlist stays
  whole; default path (policy off) byte-identical.
- **Effort:** M. **Depends-on:** none (orthogonal to W0; ideally land *before* W0 so the
  router has fewer hard legs to solve). Consider doing **W1 before W0.**
- **Open Q:** thresholds T_span/D/C — calibrate on the corpus via the oracle (sweep, keep
  the values that minimize corpus lethal+hard without raising label-clutter floor).

### W2 — Connection-priority wiring order (G5)  ★ cheap
- **What:** when multiple ports of a motif compete for the clean lane off a pin-block edge,
  route in EEschematic's priority order: **VDD → GND → Gate/control → Drain/out →
  Source/in → I/O.** First-come gets the straight lane; later nets fan away (the Kandinsky
  rule we already approximate in `_allocate_1d_away`).
- **Why:** principled tie-break for "which net gets the nice wire," near-free, composes with
  W0/W1.
- **Acceptance:** power rails consistently get straight legs; no netlist change; corpus
  hard-count non-increasing.
- **Effort:** S. **Depends-on:** none.

### W3 — Formalize label/clutter scoring against boundary labeling (G4)
- **What:** re-express `clutter_floor` / label terms in `_oracle.py` using boundary-labeling
  objectives: **min leader crossings, min bends/leader, min total leader length**, plus the
  exact 3-part rectangle-overlap predicate (vertex-of-A-in-B, vertex-of-B-in-A,
  edge-intersect).
  ([Boundary Labeling, Wolff et al.](https://www1.pub.informatik.uni-wuerzburg.de/pub/wolff/pub/bksw-blmea-06.pdf))
- **Why:** gives the oracle a principled, literature-backed basis instead of hand-tuned
  penalties; makes W1's label placement scoreable.
- **Acceptance:** new term reproduces current rankings on the corpus (no regressions) and
  scores W1's labels sensibly; documented weights.
- **Effort:** M. **Depends-on:** W1 (so there are labels to score).

### W4 — Topology-recognizer front-end (G3)
- **What:** subgraph-isomorphism (or WL-relabeling) matcher: given the spec graph, detect
  decap-cluster / divider / pullup-bank / diff-pair / current-mirror **by topology**, emit
  the matching motif. Start as a *validator* (does the spec-tagged motif match its
  topology?), graduate to *recognizer* (suggest motifs for untagged subgraphs).
  ([ALIGN recognition](https://www.researchgate.net/publication/333336922))
- **Why:** removes reliance on hand-tagging; catches the motifs we currently miss
  (status-LED/bootstrap/diff-pair noted in cluster work).
- **Acceptance:** recognizer reproduces every hand-tagged motif on the corpus + finds ≥1
  currently-untagged real subgraph (e.g. a u3 LED indicator) with zero false-positives on
  the toy fixtures.
- **Effort:** L. **Depends-on:** none, but lower priority than W0–W2.

### W5 — Exact CP-SAT placement for a stuck cluster (anti-deadlock escape hatch)
- **What:** for any single cluster that keeps deadlocking under the heuristic placer, scope
  an OR-Tools CP-SAT placement: `NoOverlap2D` for bodies + alignment + pin-side ordering
  constraints, objective = our oracle proxy. Hard constraints = no silent dilution (the §2
  failure), kept small enough to be tractable.
  ([Luteberget "Drawing with SAT"](https://luteberget.github.io/preprints/schematic-2021-03-18.pdf))
- **Why:** the literature's proven anti-deadlock tool; scoped to one cluster it sidesteps
  the scalability wall. A research spike, not a commitment.
- **Acceptance:** on one chosen stuck cluster, CP-SAT placement scores ≤ the heuristic's
  best on `score_placement` and is netlist-whole. If it can't beat the heuristic, document
  and shelve.
- **Effort:** L (spike). **Depends-on:** stable oracle (W3 helps).

### W6 — Seam-stitching pass (G6)
- **What:** after per-cluster builds, a dedicated inter-cluster pass that routes/labels the
  connections *between* clusters (currently the worst-looking part). Likely = W0 router +
  W1 policy applied at the cluster-boundary level.
- **Why:** the field's named hierarchical-decomposition failure mode; matches our inter-
  cluster debt.
- **Acceptance:** corpus-level (not per-cluster) lethal/hard drops; cross-cluster nets
  prefer labels.
- **Effort:** M–L. **Depends-on:** W0, W1.

**Suggested sequence:** W1 → W0 → W2 → W3 → (W4 ∥ W6) → W5 spike.
Rationale: W1 removes the hardest legs *before* the router (W0) has to solve them; W2/W3
are cheap principled wins on top; W4/W6 are the larger structural pieces; W5 is a spike to
run only if a cluster stays stuck.

---

## 7. External codebase evaluation — protocol + first-pass assessment

The user asked: **which external codebase is the best fit, what are the advantages/
disadvantages, and what do we borrow (or adopt) — if we need anything at all.** Below is a
rubric, a first-pass assessment, a concrete hands-on eval protocol, and a decision frame.

### 7.1 Candidates

| # | Codebase | License | Lang | What it is |
|---|---|---|---|---|
| C1 | **tscircuit `schematic-autolayout`** | MIT | TS | Template placement + alignment refinement (closest paradigm match). |
| C2 | **netlistsvg** | ISC/MIT | JS | Yosys-JSON → SVG via **ELK** (layered + orthogonal routing). |
| C3 | **d3-hwschematic** | MIT | JS | Interactive ELK-based HW visualizer; hyperedge + hierarchy. |
| C4 | **ELK (elkjs)** | EPL-2.0 | Java/JS | The layout *engine* under C2/C3: layered placement + orthogonal edge routing + hyperedge merge. |
| C5 | **SKiDL (schematic gen)** | MIT | Python | Anchor + collision-nudge placement, KiCad-native `.kicad_sch` output. |
| C6 | **EEschematic** | (paper; code TBD) | — | Motif-exemplar + connection-priority wiring + visual refine (reference design, maybe not reusable code). |

(We already have `design/tscircuit_assessment.md`, 2026-04-26 — incorporate-selectively
verdict. This eval is narrower: *just the schematic layout/routing engine*, not the whole
ecosystem.)

### 7.2 Rubric (score each 1–5)

1. **Paradigm fit** — placement/routing split, motif/template support, port-as-input.
2. **Routing quality** — orthogonal, obstacle/symbol-avoidance, hyperedge handling.
3. **Wire-vs-label** — does it (or can it) decide to label instead of wire?
4. **KiCad-nativeness** — distance to `.kicad_sch` S-expr (our stable interface).
5. **License compatibility** — can we vendor/derive? (EPL-2.0 = weak-copyleft, file-level;
   MIT/ISC = trivial.)
6. **Integration cost** — Python in-process vs. JS/Java subprocess vs. port-the-idea.
7. **Maturity/maintenance** — shipping? active? analog-aware or digital-only?

### 7.3 First-pass assessment (from research; confirm via 7.4)

**C1 tscircuit `schematic-autolayout`** — *closest paradigm twin.*
- **+** Exact same model (templates + alignment refinement, routing separate); MIT; the
  shared-rail column-shift and central-bug template are directly stealable *ideas*.
- **−** TypeScript (subprocess or port); operates on Circuit JSON not KiCad; template set is
  shallow (3) and passive-oriented, no semantic motif recognition; beta/changing.
- **Verdict:** **borrow ideas, don't integrate.** Port the column-shift + central-bug
  template logic into our placer. We already do most of this.

**C2 netlistsvg / C3 d3-hwschematic / C4 ELK** — *the routing engine question.*
- **+** ELK is the real thing: mature layered placement + **orthogonal edge routing +
  HyperedgeDummyMerger** (the G1 piece) + fixed-port constraints. C2/C3 prove it on
  netlists. This is the strongest *routing* candidate.
- **−** **Digital/dataflow-oriented** (directed signal flow, DOWN direction) — analog
  schematics (bidirectional rails, power up/GND down) fight the layered model. EPL-2.0
  (weak-copyleft — vendoring elkjs means keeping it as a separable component; we can call it,
  not melt it into our GPL/whatever tree without care). JS/Java = subprocess boundary.
  Output is its own coordinate model → still must translate to `.kicad_sch`.
- **Verdict:** **evaluate ELK as the inter-motif router (W0/W6) specifically.** Two paths:
  (a) shell out to elkjs for orthogonal edge routing on the inter-cluster graph and
  translate back; (b) reimplement the one algorithm we need (orthogonal hyperedge routing
  with fixed ports) in Python following ELK's approach. Lean toward (b) unless the eval shows
  ELK's analog handling is good enough — a subprocess + coordinate-translation boundary for
  *every build* is heavy, and we only need one of ELK's many phases.

**C5 SKiDL** — *the only KiCad-native one.*
- **+** Emits `.kicad_sch` directly (our format); MIT; Python (in-process). Hierarchical
  net-stub decomposition + GND-down/power-up convention matches ours.
- **−** Placement is crude (anchor + 50-mil nudge), no motifs, author-admits "needs cleanup
  at scale," routing punted. We're already *past* SKiDL's sophistication.
- **Verdict:** **reference for KiCad S-expr emission details only.** Nothing to adopt
  layout-wise; possibly useful as a sanity check that our emitter matches a second
  independent KiCad writer.

**C6 EEschematic** — *the design to imitate, not the code.*
- **+** Best-matched *method* (motif exemplars + connection-priority wiring + visual
  refine). Directly informs W1/W2/W5 and validates our whole direction.
- **−** Research artifact; code reusability unknown; MLLM-in-the-loop (we want
  deterministic). Analog-transistor-level, not board-level.
- **Verdict:** **steal the method (W2 connection-priority order, exemplar discipline), not
  the code.**

### 7.4 Hands-on eval protocol (one afternoon, before committing to W0's router build)

The decision that actually matters: **build our own Python orthogonal router (W0) vs. lean
on ELK.** Make it evidence-based, not vibes:

1. **Pick one hard sub-problem** = the u3 inter-cluster wiring (worst current seam) + the u5
   array-tie-crosses-+3V0 residual. These are the G1/G6 cases.
2. **ELK spike (C4):** export that sub-graph (nodes = motif blocks with fixed ports, edges =
   nets) to ELK JSON; run elkjs with `layered` + `ORTHOGONAL` routing + `mergeEdges`; render
   the result; **eyeball it against our current output and a hand-drawn reference.** Measure:
   does it (a) keep our fixed port faces, (b) route without crossing symbol bodies, (c)
   handle the rail hyperedge cleanly, (d) produce something we could translate to
   `.kicad_sch`?
3. **Our-router baseline:** estimate effort/quality of the W0 Python router on the same two
   cases. **(Update, session 7:** the W0 router is now BUILT, not hypothetical — `_route_leg_2d`
   + `_seg_hits_box/_point/_wire` + `_route_obstacles` exist and work. NB the kickoff's claim that
   this machinery was recoverable "from git history" was WRONG — it was never committed; it was
   rebuilt from the kickoff's S1 spec. So this step is now a *measurement* of the built router, not
   an effort estimate.)
4. **Score both on the §7.2 rubric** for *this* sub-problem; write the result into
   `MOTIF_BLOCKS.md`.
5. **Decision gate:** if ELK's analog output is good *and* coordinate-translation is
   tractable → wrap ELK as the W0/W6 router (subprocess, cached). If it fights the analog
   conventions or the translation is ugly → build the Python router (W0 as scoped), borrowing
   ELK's *algorithm* (orthogonal hyperedge routing, dummy-node segment graph) not its code.

### 7.5 Decision frame — do we need any external codebase at all?

**Probably not as a dependency — yes as a source of algorithms.** Reasoning:
- Our paradigm (motif + scored oracle + KiCad-native emit) is already the field consensus
  and is **more KiCad-native and more semantically-aware than any candidate.** Adopting C1/
  C2/C5 wholesale would be a *downgrade* on intent-awareness and a *sideways move* on
  placement.
- The **one** thing we genuinely lack — a real orthogonal/hyperedge router — is the only
  place an external dep (ELK) could pay off, and even there the subprocess + translation tax
  argues for reimplementing the single algorithm in Python (W0).
- So the likely outcome: **build, with borrowed algorithms.** Concretely take: ELK's
  orthogonal-hyperedge-routing algorithm (W0/W6), tscircuit's shared-rail column-shift (into
  the placer), EEschematic's connection-priority order (W2) and exemplar discipline,
  boundary-labeling objectives (W3). Confirm via the 7.4 spike before writing the router.

---

## 7b. Empirical triage — what's real work vs copy-paste (measured 2026-06-25)

Ran the corpus harness + targeted probes to classify each W-item by *how much already
exists*, instead of guessing. Reproduce: `cd kicad_mcp && .venv/bin/python
../experiments/greenfield_sch/_eval_corpus.py oracle` plus the probes in
`$CLAUDE_JOB_DIR/tmp/probe_defects.py` / `probe_crossings.py`.

**Baseline (oracle-best): corpus lethal=14, hard=7.** Actionable defect ledger:

| sev | kind | count | which W-item attacks it |
|---|---|---|---|
| lethal | `inter_net_wire_crossing` | 11 | W1 (label long ones) + placement/W0 |
| hard | `cluster_bbox_overlap` | 4 | **placement** (W0-S3 collision-aware), not routing |
| hard | `label_over_annotation` | 3 | W3 (label placement) |
| lethal | `wire_through_body` | 1 | divider top-exit stub (motif fix), *not* router |
| lethal | `inter_net_wire_overlap` | 1 | W0 router |
| lethal | `wire_through_foreign_pin` | 1 | W0 router |

**Crossing-length analysis** (16 exemption-free hygiene crossings; long ≥ 20 mm):
- both segs long: 12% · one long: 31% · **both short: 56%**.
- median crossing-seg length **17.8 mm** (just under the label threshold).
- **W1-addressable (≥1 long seg → label it away): 44%. Both-short (can't route around a
  short leg → must PLACE better): 56%.**

**The reframing this forces:** the dominant remaining defect is `inter_net_wire_crossing`
(11/14 lethal), and **most crossings (56%) are between short legs** — meaning the blocks are
*placed* such that their short legs cross. You can't route a short leg around much, and you
can't label a short local net. So **the single highest-leverage lever is better placement /
fanout *assignment* (which block lands on which pin/side), i.e. W0-S3 + the oracle searching
assignments — more than the router or the labeler.** W1 cleanly mops up the 44% long-leg
crossings; W0's router handles the 2 genuine obstacle lethals; the 4 `cluster_bbox_overlap`
are also placement. **Verdict: placement is the bottleneck, not wiring.**

### Per-item difficulty (BUILT / SMALL / REAL)

| W | Item | What already exists | Verdict | Effort |
|---|---|---|---|---|
| **W0** | 2-D router + collision placement | `_route_leg_2d` + `_seg_hits_box/point/wire` + `_route_obstacles` BUILT & working for single-obstacle detours (`route_legs` cut U3 13→10). **Missing: collision-aware *placement* (S3) + compound multi-obstacle legs.** | **Refinement, not green-field.** The router is ~70% done; the *placement* half (S3) is the real gap and the real lever. | M |
| **W1** | Wire-vs-label policy | Label *emit* fully exists (`_io_label_far_end`, global labels, `floorplan.label_pin`). **Missing: the decision predicate only.** | **Small new logic, reuses all emit.** Addresses 44% of crossings. Necessary-not-sufficient. | S–M |
| **W2** | Connection-priority order | `_allocate_1d_away` orders by geometric position; priority is a **sort-key tiebreak** added to existing order logic. | **≈ copy-paste / small.** Cheap, low-risk. Do first. | S |
| **W3** | Boundary-labeling scoring | Overlap predicates exist (`_collinear_overlap`, Liang-Barsky cross, 3-part bbox test in `wire_hygiene`). **Missing: leader-crossing/bend/length objective.** | **Partial.** Predicates reusable; objective is new. Only 3 hard defects → low priority. | M |
| **W4** | Topology recognizer | **Nothing.** But `networkx` IS installed → `GraphMatcher` (VF2) available. | **Real build**, not from scratch. Motif-graph modeling + integration is the work. | L |
| **W5** | CP-SAT exact placement | **`ortools` NOT installed** (nor z3/scipy/pulp; networkx+numpy are). | **Blocked on dep add**, then a real spike. Defer. | L |
| **W6** | Seam stitching | Depends on W0/W1; the 4 `cluster_bbox_overlap` + cross-cluster crossings live here. | **Real**, gated on W0/W1. | M–L |

### Revised sequence (evidence-based)
1. **W2** (cheap sort-key win, ~1 sitting).
2. **W1** (label the 44% long-leg crossings — small surface, biggest cheap lethal drop).
3. **W0-S3 collision-aware placement / assignment search** (the actual bottleneck — the 56%
   both-short crossings + 4 bbox-overlaps are placement, and the router half is already built).
4. **W3** (3 hard label defects; do when chasing the tail).
5. **W4 / W6** (larger structural builds) — **W5 only if a cluster stays stuck after 1–3** and
   only after `pip install ortools`.

Note this **partly supersedes §6's "W1 before W0" framing**: W1 still goes early, but the data
says the *placement* half of W0 (S3), not the router, is where the lethal mass actually is.

- **W1 vs W0 ordering:** I recommend W1 (wire-vs-label) *before* W0 (router) — labeling the
  hard long nets means the router has far fewer brutal legs to solve. Agree, or do you want
  the router first because the residuals in issue SR-79 are already scoped against it?
- **ELK spike (7.4):** worth the afternoon before committing to the W0 Python router, or are
  we confident enough in build-our-own to skip it?
- **Scope of W4 (topology recognizer):** validator-only first (cheap, catches mis-tags), or
  go straight for the recognizer (suggests motifs for untagged subgraphs)?

---

## 9. Source appendix (key citations)

- Force/constraint deadlock: [IPSep-CoLa](https://pubmed.ncbi.nlm.nih.gov/17080805/) ·
  [Dwyer constrained layout](https://www.sciencedirect.com/science/article/pii/S0012365X08000083) ·
  [SetCoLa](https://jhoffswell.github.io/website/resources/papers/2018-SetCoLa-EuroVis.pdf)
- Force-directed unfit for schematics: [Cheong & Si 2020](https://journals.sagepub.com/doi/abs/10.1177/1473871618821740)
- Motif methods: [EEschematic](https://arxiv.org/html/2510.17002v1) ·
  [tscircuit schematic-autolayout](https://github.com/tscircuit/schematic-autolayout) ·
  [AnalogCoder](https://arxiv.org/abs/2405.14918) ·
  [BAG](https://www2.eecs.berkeley.edu/Pubs/TechRpts/2019/EECS-2019-23.html) ·
  [ALIGN](https://www.researchgate.net/publication/333336922) ·
  [MAGICAL](https://par.nsf.gov/servlets/purl/10356326)
- Routing / engine: [netlistsvg](https://github.com/nturley/netlistsvg) ·
  [d3-hwschematic](https://github.com/Nic30/d3-hwschematic) ·
  [ELK Layered](https://eclipse.dev/elk/reference/algorithms/org-eclipse-elk-layered.html) ·
  [Orthogonal Hyperedge Routing GD2012](https://link.springer.com/chapter/10.1007/978-3-642-31223-6_10) ·
  [TSM tutorial](https://kam.mff.cuni.cz/conferences/gd2019/part1.pdf) ·
  [NTU EDA routing (A*/rip-up)](https://cc.ee.ntu.edu.tw/~ywchang/Courses/PD_Source/EDA_routing.pdf)
- Labels: [Boundary Labeling, Wolff et al.](https://www1.pub.informatik.uni-wuerzburg.de/pub/wolff/pub/bksw-blmea-06.pdf)
- Exact solvers: [Luteberget "Drawing with SAT"](https://luteberget.github.io/preprints/schematic-2021-03-18.pdf)
- Limits: [Schemato (LLM, 5-component cliff)](https://arxiv.org/html/2411.13899) ·
  [SKiDL schematic gen](https://github.com/devbisme/skidl/discussions/125) ·
  [FITEE ASG review](https://www.newswise.com/articles/a-review-of-automatic-schematic-generation-techniques-and-their-application-to-printed-circuit-boards)
