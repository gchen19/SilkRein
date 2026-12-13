# Schematic writing — alternative strategies not yet tried (2026-06-09)

Ideation doc. The current engine is a **heuristic lever cascade over force-directed placement**,
scored by a hand-tuned lexicographic legibility metric, selected greedily. It works on the corpus
but has hit "the cascade wall" (the lane-arbiter handoff) — the structural sign that *adding
heuristics* has diminishing returns. This doc collects approaches that are **different in kind**,
organized around the user's three-stage framing (cluster → wire → paginate) plus the cross-cutting
strategies that change *how* we search and score.

**What already exists** (so these are honest deltas): force-directed placement (`sch/placement/
force_directed.py`, two_phase, zones), clustering by **subsystem hints + proximity** only, ad-hoc
motif detectors (`_has_fb_divider`, `_detect_indicator_motif`), a hand-tuned lexicographic scorer,
VLM as opt-in *audit*, single-sheet emit. **Not present anywhere:** any solver (ILP/CP/SMT), graph
community detection, hypergraph partitioning, subgraph/topology recognition, crossing-number
minimization, planarization, retrieval/case-based layout, learned scoring, or hierarchical
pagination. That absence is the opportunity.

---

## The core reframe

Humans don't lay out 115 parts — they lay out **8 functional blocks**, each from a remembered
**template**, then wire the blocks. The current engine has no notion of a "functional block" beyond
a spec author's `subsystem` tag, and no template memory beyond three hard-coded motifs. The reliable
path is almost certainly **recognize structure → place each block from a known-good pattern →
optimize the few hard combinatorial choices → let a learned/human signal judge taste** — not a
deeper pile of local fixers. Every idea below serves one of those four.

---

## Stage 1 — Clustering / "make a cluster of related components"

**1.1 Functional-block recognition by subgraph matching (highest-leverage new idea).**
Build a **topology library** of canonical subcircuits — LDO `{reg, Cin, Cout, opt FB divider}`,
buck/boost `{controller, HS/LS FET or internal, L, Cin, Cout, FB divider, BST cap}`, charge pump,
crystal oscillator `{xtal, 2 load caps, opt feedback R}`, RC/LC filter, instrumentation amp,
H-bridge, I²C device `{IC, 2 pull-ups}`, etc. Run **subgraph isomorphism** (VF2, in `networkx`
already a dep) of each template against the netlist graph to *recognize* blocks automatically. This
generalizes the ad-hoc `_has_fb_divider`/`_detect_indicator_motif` detectors into one principled
mechanism, and — critically — it turns a flat netlist into a **hierarchy** without requiring the
spec author to tag subsystems. Reference designs (the TI datasheet rubric arc) are the source of
canonical templates. *Reliability win:* a recognized block can be placed from a known-good pattern
instead of re-derived by levers every time.

**1.2 Graph community detection (clustering without hints).** When no template matches, fall back to
**modularity/Louvain community detection** on the netlist graph, with edges weighted by net
*tightness* — a decap-to-pin net is tight, a global rail connects everything so it's down-weighted
(or contracted out before clustering, the standard "remove power nets" trick). Gives functional
clusters from topology alone. *Reliability win:* removes the dependence on hand-tagged `subsystem`,
which is the current single point of failure for clustering.

**1.3 Hypergraph min-cut partitioning (unifies Stage 1 and Stage 3).** Nets are hyperedges; a
**min-cut k-way partition** (KaHyPar/hMETIS-style; or a simple Fiduccia-Mattheyses pass) minimizes
the number of nets crossing any partition boundary. At fine grain that's clustering; at coarse grain
**that same cut is the page split** (Stage 3) — the cut nets are exactly the inter-sheet
labels/ports you want to minimize. One objective serves both stages.

---

## Stage 2 — Wiring / "run an algorithm to wire up nicely"

The current router is local (produce `geometry.wires`, then hygiene detectors clean up). The
unexplored move is to make the **hard combinatorial choices globally and first**, then realize
geometry.

**2.1 Topology-Shape-Metrics (orthogonal graph drawing) — the direct answer to "placement order is
load-bearing."** The orthogonal-drawing literature (Tamassia, GDToolkit, OGDF) splits layout into
three stages: **Topology** (planar embedding / crossing minimization — *which* wires cross),
**Shape** (orthogonalization — bend minimization, port sides), **Metrics** (compaction —
coordinates/spacing). The cascade conflates all three, which is *why* pass order is load-bearing.
Adopting TSM decouples the discrete decisions (crossings, port sides) from the continuous ones
(spacing) — the discrete ones get solved once, globally, and spacing can't undo them.

**2.2 Crossing-number / planarization as a first-class objective.** Legibility ≈ few crossings.
`networkx.check_planarity` + a planarization pass (or a min-crossing heuristic) computes a near-planar
embedding *before* placement; then place to **realize** that embedding. Attack the crossing number
directly instead of detecting crossings post-hoc and nudging. (The diff_pair/regulator failures are
crossing/through-body problems a planarization-first approach prevents structurally.)

**2.3 Pin-side / orientation as a constraint problem, not a lever.** The `half[]` recompute they keep
hand-coding (mirror, rotate, which side each net exits) *is* a constraint-satisfaction problem:
choose each component's orientation + each net's exit side to minimize crossings and wrong-side
ports. Solve it as a small CP/ILP (tens of vars per sheet). **Mirror and rotate then fall out of the
optimum** instead of being separate, fighting levers (the orient×mirror bug class disappears).

**2.4 Sugiyama layered drawing for signal-flow.** Signal chains are DAGs (source → gain → ADC). The
**Sugiyama** framework (layer assignment → crossing reduction → coordinate assignment) is the
canonical "draw a DAG left-to-right" algorithm — exactly the flow-order goal the R12 lever
approximates. Power rails become top/bottom layers. A principled global directional layout replaces
the flow-order heuristic.

**2.5 Typed-net routing taxonomy.** Make wire-vs-label-vs-bus a function of **net role**: power →
rail/bus (top/bottom), point-to-point signal → direct wire, high-fanout → label, feedback → short
loop, differential → mirrored pair. A single typed router decides realization per net role, instead
of the current scatter of per-lever wire/label decisions.

---

## Stage 3 — Pagination / "what goes on multiple pages and how they link"

**3.1 Hierarchy-driven sheet decomposition.** Each block recognized in Stage 1 (or each cluster over
a size threshold) becomes a **hierarchical sheet** with **sheet pins** for its boundary nets. The
top sheet places block symbols and wires them. This is precisely how engineers paginate, and it's
the standard KiCad hierarchical-sheet model (the serializer already emits `sheet_instances`; sheet
pins/hierarchical labels are the missing piece).

**3.2 Min-cut + legibility-budget bin-packing.** Pages have a budget (parts/sheet, net density). Pack
clusters into pages to respect the budget **while minimizing inter-page nets** (= 1.3's min-cut at
page grain). Cut nets become named global labels or hierarchical pins; group related cut nets into
**buses** (the 4-bit bus, the address/data bus) so the inter-sheet contract reads as a bundle, not
20 loose labels.

**3.3 The top sheet is itself a placement problem** over block symbols — recurse the Stage 1/2
machinery one level up. A "block" is just a component with many ports; place + wire blocks with the
same engine.

---

## Cross-cutting meta-strategies (change *how* we search and score)

**M1 — Constraint-based global layout (ILP / CP-SAT). The biggest reliability lever.** Express the
**hard** legibility rules as constraints — no body overlap, ports on the correct side, grid-snapped,
power up / ground down, decap adjacent to its pin — and the **soft** ones as an objective (min
crossings, min wirelength, min area). Hand it to a solver (OR-Tools CP-SAT, or a MILP). Per-sheet
problems are tens of parts — well within reach. *Why it's the reliability play:* the cascade
*hopes* no overlap and *detects* failures; a solver **guarantees** the hard constraints by
construction and is correct on unseen topologies, not just the corpus. This is the principled
replacement for the lever cascade the cleanup kickoff's Phase 3 is circling.

**M2 — Retrieval / case-based layout from reference designs.** Keep a library of **gold block
layouts** (the hand-authored golds + extracted TI reference-design placements). For a recognized
block (Stage 1.1), **retrieve the nearest reference and apply its relative placement+routing**,
parametrically transformed to the actual parts. "This is an LDO → here's how it's drawn → instantiate
it." Generalizes the three hard-coded layer2 templates into a *data-driven, growable* template memory
— add a gold, gain a capability, no new code.

**M3 — Learned legibility scorer distilled from the VLM preferences.** The VLM audit already produces
**pairwise human-like preferences** (~70% agreement). Distil them into a **fast learned ranking
model** over cheap geometric features (crossings, wirelength, overlap, symmetry, alignment,
white-space balance). Then the search optimizes a *model of human taste* instead of hand-tuned lex
weights — and it's deterministic and ~free at inference, unlike the VLM. This is the missing
"objective" upgrade: the lex tiers are a hand-built proxy; a learned reward is the real thing.

**M4 — Portfolio / beam search over *whole* layouts (not greedy levers).** Generate K diverse full
candidates — different seeds, cluster orderings, block orientations, template choices — and pick the
best by (M3 + lex). Embarrassingly parallel, robust, and it sidesteps the order-dependence that
makes the cascade fragile. Pairs naturally with the Phase-3 declarative pipeline (a registry of
generators feeding one global selector).

**M5 — VLM *in the loop*, targeted (not just audit).** Today VLM is a yes/no arbiter kept out of the
pipeline for cost/determinism. A bounded upgrade: render → VLM identifies **which region/transform**
is wrong (not just "worse") → apply a targeted deterministic edit → re-render. Tier it (VLM only on
low-confidence regions a cheap detector flags) so cost and nondeterminism stay bounded. Closes the
"render and actually look" loop the CLAUDE.md mandates, instead of leaving it to a human.

**M6 — Richer intent input (atopile-style typed connections).** Raise the input abstraction: let the
spec carry **semantics** — net classes (power/diff/bus/analog), block types, signal-flow direction —
instead of a flat netlist the engine must reverse-engineer. Layout exploits the typing directly (a
diff pair *declares* it's a diff pair). The `strategic_layout` recipes already lean this way; make it
the contract. Reduces the guessing that the detectors do heuristically.

---

## What I'd actually bet on (honest ranking)

Reliability comes from **structure + guarantees + a real taste signal**, not more local fixers. If I
were sequencing a research bet on top of the cleanup kickoff:

1. **Stage 1.1 functional-block recognition (subgraph matching).** Highest leverage, lowest exotic-
   ness (VF2 is in `networkx`), and it unlocks hierarchy (Stage 3.1), retrieval (M2), and per-block
   solving. This is the "lay out 8 blocks, not 115 parts" enabler.
2. **M1 constraint-based per-block layout (CP-SAT).** Apply the solver *inside a recognized block*
   (small, bounded) where guarantees matter most; keep force-directed for the coarse inter-block
   placement. Hybrid, not rip-and-replace — and it's the principled core the Phase-3 registry wants.
3. **M2 retrieval from golds + M3 learned scorer.** Turn the gold corpus and the VLM prefs you're
   *already collecting* into a growable template memory and a fast taste model. Compounding returns:
   every gold added makes the system better with no new code.
4. **Stage 3.1 hierarchy-driven pagination**, once block recognition exists — it's nearly free then.
5. **2.1 TSM / 2.2 planarization** as the long-horizon answer to crossings if the solver route
   proves too slow at sheet scale.

These compose with the current engine rather than replacing it: block-recognition + per-block solver
+ retrieval can each ship behind the Phase-3 lever-registry as a new *generator*, scored by the same
(soon learned) objective. The force-directed placer stays as the inter-block coarse layout.

## Pitfalls / what not to expect

- **No single algorithm "solves" schematic layout** — even Altium/KiCad don't auto-draw publishable
  schematics; the reliable production answer is **hierarchy + templates/retrieval + per-block
  optimization + human/VLM taste**, which is why M2/M3 matter as much as M1.
- **Solvers need good objectives or they produce *technically optimal, ugly* layouts** — M1 without
  M3 optimizes wirelength/crossings and can still read worse than a human's. Pair them.
- **Subgraph isomorphism is NP-hard in general** but trivial at this scale (templates are ≤ ~10
  nodes); bound the template size and it's fast. Watch for over-matching (a divider that's really
  part of something larger) — gate with the same strict-trigger discipline the levers use.
- **Learned scorer needs enough preference data** — the VLM corpus may be too small initially; bootstrap
  with synthetic perturbations (a known-good gold vs. a deliberately degraded copy) to seed the ranker.
- **Don't let these become an 8th–20th lever.** They belong as *generators behind the Phase-3
  registry* with one global selector — adding them to the cascade reproduces the wall.
