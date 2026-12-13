# Schematic Generation Redesign — Research, Review & Plan

**Date:** 2026-05-25
**Author:** drafted with Claude Code (research + code review synthesis)
**Status:** research + plan only — no code changed
**Reframe:** schematic generation is a *graph-drawing problem with domain-specific
semantic constraints*, not a PCB-autorouting problem.

This document has five parts:
1. Literature synthesis (what the research actually says, by problem)
2. Code-review findings (current implementation, by the three-layer decomposition)
3. Proposed architecture (target decomposition + interfaces)
4. Migration plan (ordered, independently evaluable steps)
5. Open questions (genuinely unsolved + decisions needing your input)

A blunt one-line summary of the finding: **the literature gives us solid,
reusable pieces for the deterministic *geometry* (placement-with-flow-constraints,
orthogonal bend-minimal routing) and a clear, validated pattern for the *template*
layer (recognize-then-draw), but the two things SilkRoute most cares about —
*when to use a wire vs. a label*, and *encoding PCB proximity intent into a
schematic* — have essentially no published solution. Those stay ours to own.**

---

## Part 1 — Literature Synthesis

### 1.1 Topology-Shape-Metrics (TSM) orthogonal graph drawing

**What it is.** Tamassia's framework draws a graph orthogonally (wires run H/V with
right-angle bends) in three stages:
- **Topology (Planarization):** fix a planar embedding; replace edge crossings with
  dummy degree-4 vertices.
- **Shape (Orthogonalization):** Tamassia's *min-cost-flow* formulation produces a
  bend-minimum *orthogonal representation* — for a **fixed planar embedding**, this
  is provably bend-optimal, in O(n² log n). Each unit of flow = 90°; total cost =
  total bends.
- **Metrics (Compaction):** assign integer coordinates (rectangularize faces, solve
  two 1-D length problems). Minimum-area compaction is NP-hard, so this stage is
  heuristic.

Source: Tamassia, *On Embedding a Graph in the Grid with the Minimum Number of
Bends*, SIAM J. Comput. 16(3):421–444, 1987; the 3-stage pipeline (GIOTTO) in
Tamassia, Di Battista & Batini, *Automatic Graph Drawing and Readability of
Diagrams*, IEEE Trans. SMC 18(1):61–79, 1988.

**Where it fails for schematics specifically — all four mismatches are real:**
1. **Degree-4 cap.** Tamassia requires max degree 4 (a grid vertex has 4 directions).
   Power/ground nets and MCU pins have degree ≫ 4.
2. **Nodes are boxes with fixed pins, not points.** A symbol is a rectangle whose
   pins emanate from fixed sides at fixed offsets ("port constraints"). Classic TSM
   assigns angles *around a point*; it has no native "edge must attach left side,
   3rd from top."
3. **Port constraints break the polynomial guarantee.** Once you fix port sides/order,
   bend-minimization becomes hard.
4. **Non-planar + semantic crossings.** Schematics are routinely non-planar (buses,
   feedback). TSM forces planarization, and a bad planarization dominates the bend
   count. TSM is also blind to *semantic* crossing preferences ("cross a signal bus,
   not a power rail").

**Post-2010 / successor work that matters:**
- **Kandinsky model** (boxes + ports, degree > 4) — the most schematic-faithful TSM
  variant. **Bend-minimization in Kandinsky is NP-complete** (Bläsius, Brückner,
  Rutter, ESA 2014, arXiv:1405.2300). This is the key honest finding: *the faithful
  model is provably hard.* 2-approximations exist.
- **Bend-min over all embeddings via ILP** (Mutzel & Weiskircher, COCOON 2002; SIAM
  J. Opt.) — practical optimum-seeking with SPQR-trees + flow. **Convex bend costs**
  (arXiv:1204.4997) let you penalize bends non-uniformly (e.g. fewer bends on
  critical nets).
- **UML class-diagram layout** (Eiglsperger, Gutwenger, Kaufmann et al., *Information
  Visualization* 3(3), 2004) — *the most directly transferable work*: applies TSM to
  **rectangles with ports** ("UML-Kandinsky"), balancing crossings, bends, and
  directional hierarchy. Maps almost 1:1 onto schematic symbols + net bundles.
- **Layered / Sugiyama with port constraints** (Schulze, Spönemann, von Hanxleden,
  *JVLC* 25(2), 2014 — the KLay Layered / ELK algorithm) — integrates fixed-port
  positions into Sugiyama's 5-phase pipeline; explicitly motivated by data-flow/block
  diagrams. **For directional flow this is often a better fit than pure TSM.**
- **Orthogonal hyperedge routing in electrical schematics** (Helmke et al., Diagrams
  2021, LNCS 12909) — the only schematic-specific orthogonal-*hyperedge* routing work
  found. Nets are hyperedges (one net, many pins); classic TSM handles them only
  after star-expansion (which inflates degree). It's interactive/local, not a global
  optimizer.

**Implementations:**
- **ELK / elkjs** (Eclipse Layout Kernel, EPL, Java/JS) — *strongest practical fit*:
  Sugiyama placement + orthogonal routing + **fixed port constraints** + directional
  flow; its own docs name circuit schematics as a target. Permissive license.
- **OGDF** (GPL, C++) — most complete free TSM stack (PlanarizationLayout →
  OrthoLayout, two compactors). GPL is a problem for a shippable open-source tool.
- **yWorks yFiles** (commercial) — has a real `BusRouter` (schematic-bus-style H/V
  routing); paid.
- **Graphviz** `splines=ortho` — quick orthogonal polylines, no bend optimality, weak
  port control.

**Net for the schematic case:** treat **placement** (Sugiyama/layered + port
constraints, à la ELK) and **routing/shape** (Tamassia flow on a fixed,
degree-bounded topology) as *separate reusable primitives*. Accept that
bend-minimum drawing with real ports + degree > 4 is NP-complete — heuristics are the
honest ceiling. And note: *no TSM variant encodes electrical intent* (VIN-top,
signal L→R, decoupler-near-pin). That layer is ours.

### 1.2 Analog schematic synthesis (the "recognize then draw" pipeline)

This is a genuinely small literature. Three eras: classic graph-symmetry drafting
(1990s), a gap, and a 2022–2025 ML/LLM burst. The *drawing* problem is far less
studied than physical *layout*.

- **Arsintescu, A-warD** (*A Method for Analog Circuits Visualization*, ICCD 1996) —
  the canonical netlist→schematic drafter: (a) symmetry algorithm extracts topological
  structure, (b) grid-expansion places symbols using that structure. The ancestor of
  everything: **recognize structure first, then let structure drive placement.**
- **Hsu & Lin** (*Automatic Analog Schematic Diagram Generation based on Building
  Block Classification and Reinforcement Learning*, MLCAD 2022) — *closest published
  analogue to SilkRoute*: classify the netlist into a taxonomy of building blocks,
  then RL decides placement/orientation, optimizing **fewer bends, fewer crossings,
  and a "building-block compliance rate"** (a current mirror is drawn the textbook
  way). Explicitly decouples *recognition* from *drawing*.
- **EEschematic** (Liu & Chitnis, arXiv:2510.17002, 2025) — a multimodal-LLM agent
  that identifies substructures, uses **six few-shot exemplars** (cascode, current
  source, diode-connected, differential pair, current mirror) to guide placement,
  then runs a **custom deterministic wiring algorithm** with a fixed connection
  priority (VDD, GND, Gate, Drain, Source, Bulk, then I/O…). Note the architecture:
  *LLM places, deterministic code wires* — the LLM is not trusted to route.
- **Schemato** (Matsuo et al., arXiv:2411.13899, 2024) — fine-tuned LLM emitting
  schematic *source* (LTSpice `.asc`, CircuiTikz). ~93% compile success for
  netlist→LaTeX, but **degrades badly past ~5 components.**

**Takeaway:** the recognize-then-draw pipeline and the "block + canonical template as
the unit of placement" idea are validated repeatedly. The LLM-based methods all still
fall back on a fixed exemplar set + deterministic wiring — which is exactly the
three-layer split this plan proposes. *But none of these address board-level passive
proximity* (their "passives" are transistor-level mirror tails/diode loads).

### 1.3 Sub-circuit recognition & constraint generation

Deeper, more mature literature than 1.2 — but almost entirely *physical-layout*
oriented. The recognition half transfers; the constraint-consumption half doesn't.

- **Sizing Rules method** (Massier, Graeb, Schlichtmann, IEEE TCAD 2008) — the
  seminal structured-recognition work. A **hierarchical library of transistor-pair
  groups** (current mirror, diff pair, cascode…) matched bottom-up against the netlist
  by connectivity analysis; each block carries a constraint list. Library-based,
  precise, brittle to structural variants.
- **Library-free structure recognition** (Neuner, Abel, Graeb, DATE 2021) —
  *automatically generates* the recognition rules from a representative instance. Answers
  "do you need a hand-built library?" → no, rules can be synthesized.
- **GANA / GNN annotation** (Kunal, Dhar … Sapatnekar, DATE 2020; IEEE TCAD 42(9),
  2023) — a **GCN classifies higher-level blocks while classical graph rules catch
  low-level primitives** (mirror, diff pair). *Repeated, load-bearing finding across
  the field: pure subgraph isomorphism is avoided* because one analog function has too
  many structural variants. They keep exact rules for primitives, learn the rest.
- **Cadence Module Generators / PCells** — the production embodiment of "instantiate a
  matched block as an atomic unit." Templates are powerful but hand-coded SKILL and
  the placement heuristics are proprietary. (Open analogue: `openPCells`.)
- **Self-learning constraints from expert layouts** (Chen & Gielen, KU Leuven, DATE
  2024) — learns alignment/symmetry/matching constraints from example layouts. *This
  is the published validation of SilkRoute's hand-authored-reference-fixtures
  strategy.*

**What transfers:** recognize-then-draw; block+canonical-template as placement unit;
**avoid exact isomorphism** (use connectivity rules + role/purpose annotations, or a
learned classifier with exact rules only for primitives); learn "what good looks like"
from a corpus. **What doesn't:** the constraints themselves (symmetry, common-centroid,
wells, parasitics) are silicon concerns; in a schematic, symmetry is only an
*aesthetic*, not electrical.

### 1.4 Force-directed layout with semantic / directional constraints

Classic baseline: Eades spring-embedder (1984), Fruchterman–Reingold (1991),
Kamada–Kawai (1989, energy minimization → ancestor of stress majorization). The
current default placer is FR (see 2.x).

**The extensions that matter for "power up, ground down, signal L→R":**
- **Magnetic spring model** (Sugiyama & Misue, *JVLC* 6(3), 1995) — edges are
  magnetized springs in a global field; a **parallel field** pulls edges toward one
  direction (→ top-to-bottom or L→R flow). Crucially, edges can be tagged **magnetic
  or non-magnetic** — make *power/ground* edges directional, leave signal edges free.
- **IPSep-CoLa** (Dwyer, Koren, Marriott, IEEE TVCG 12(5), 2006) — *the most directly
  usable result.* Adds **separation constraints** (`x_j − x_i ≥ gap`, or y) to stress
  majorization, solved by gradient projection at near-unconstrained speed. One
  primitive expresses **(a) directed flow** ("VCC.y < consumer.y", "GND.y >
  consumer.y" as hard constraints), **(b) non-overlapping nodes**, and **(c)
  grouping**. Production implementation: **WebCoLa / cola.js** (MIT), with built-in
  `flowLayout`, `avoidOverlaps`, group constraints, and a literal `downwardedges`
  example.
- **DiG-CoLa** (Dwyer & Koren, InfoVis 2005) — *auto-detects which subgraph is
  hierarchical (flow)* and only imposes direction there, drawing acyclic-free regions
  as normal undirected layout. Good model for a circuit that mixes directional
  (power, signal chains) and non-directional (passive networks) structure.
- **Cheong & Si**, *Force-directed algorithms for schematic drawings and placement: A
  survey* (Information Visualization 19(1), 2020; arXiv:2204.01006) — names VLSI
  placement and schematic drawing as domains, and states the design principle that
  schematic nodes/edges should be **snapped to an orthogonal grid** after the force
  layout. (No prescribed snapping algorithm — you invent the policy.)

### 1.5 Wire vs. net-label heuristics

**Honest framing: this is almost entirely informal convention. There is NO IPC/IEEE
numeric standard** for "draw a wire vs. place a label." (IEEE 315 / IPC-2612
standardize *symbols* and schematic *preparation*, not this decision.) No source
gives a Manhattan-distance number or an exact fanout count for the switch — anyone
citing one is stating personal preference. The robustly citable, encodable triggers:

1. **Cross-sheet → ports / global labels** (Altium, Bald Engineer KiCad guide). The
   clearest near-threshold is *scope-based, not distance-based*: local wires within a
   sheet, ports/global labels between sheets.
2. **Power / ground → symbols, always** (SparkFun, schemalyzer) — least controversial.
3. **High fanout / would create a 4-way junction → prefer labels.** The one recurring
   *numeric* rule is "**≤ 3 wires to a node**, prefer T-junctions over 4-way crosses"
   (a 4-way dot reads ambiguously). This is a junction-drafting rule, but it *pushes
   high-fanout nets toward labels.*
4. **Long wire that would cross the sheet / rats-nest → label** (SparkFun, Altium) —
   qualitative.
5. Strong-convention flow rules: **inputs left, outputs right; higher voltage top,
   ground bottom; feedback right-to-left.** Stated most explicitly by the schemalyzer
   blog; Cadence/EMA commit only to L→R. Treat top/bottom as strong convention, not
   standard.

**This directly validates two existing SilkRoute intuitions:** "labels are for
cluster-scale routing" (≈ rule 1, the cross-cluster/sheet boundary is the real
trigger) and the `critical_attach`/cluster heuristics are "as principled as anything
in the literature — the field simply hasn't formalized this."

---

## Part 2 — Code-Review Findings

Schematic authoring lives in `kicad_mcp/kicad_mcp/authoring/`, orchestrated by
`sch_writer.py:build_sch` (~4000 lines) with logic split into `authoring/sch/*` and
`authoring/trace_solver/*`.

**Critical orientation fact (don't skip):** there are *two* live placement paths and a
*third* offline one.
- **Default `build_project`/`build_sch` (all flags False):** legacy single-phase
  **Fruchterman–Reingold** placer + `route_2node_wire` + per-pin labels for any net
  with > 2 nodes.
- **Production path `use_cluster_architecture=True`:** auto-enables cluster-first
  placement, direction-aware labels, label-aware placement, pin-aware decouplers,
  `avoid_pin_raking`, cluster-local routing, emit-time-aware placement.
- **Offline HPWL hill-climb (`cluster_autoplacer.py`):** *not* called from
  `build_sch`/`build_project` at all — only from `scripts/run_autoplacer_on_fixture.py`
  and `scripts/toy_asymmetric_ic.py`. It is the harness that produces the
  `autoplaced.{sch,png}` comparison artifacts. When people say "the autoplacer
  over-compacts," this is the thing — and it runs *on top of* the cluster-first placer
  via an `emit_callback`.

Organized by the three-layer decomposition:

### 2.1 What is (wrongly) in the optimization objective — [judgment, mislabeled as deterministic]

**The objective is a PCB-autorouter objective.** The autoplacer's acceptance key is
`(lex_tuple, wire_length_mm)` (`cluster_autoplacer.py:149-150`), and `wire_length_mm`
is set from **HPWL** — `compute_hpwl` at `cluster_autoplacer.py:550`, defined at
`:171-226` as per-net `(max_x − min_x) + (max_y − min_y)`, the textbook half-perimeter
Manhattan bounding box, divided by `(node_count − 1)`. (Stale-comment trap: the
docstring at `cluster_autoplacer.py:59-67` claims it uses *emitted* wire length "not
HPWL"; the code at line 550 uses HPWL. Don't trust the comment.)

Consequences:
- **`boundary_score` has no anti-compaction, whitespace, or flow term.** Of its ~24
  classified `ViolationKind`s (`boundary_score.py:69-178`), every one is a geometric
  collision/overlap/crossing **except** `critical_attach_far`. So two layouts with an
  equal violation tuple are ranked *purely by HPWL* (`cluster_autoplacer.py:892`) →
  the tightest legal packing always wins. There is literally no term rewarding
  legibility, signal flow, or breathing room.
- **Correctness and taste are fused in one lexicographic tuple.** `lex_tuple()` =
  `(n_lethal, n_hard, n_soft, n_cosmetic)` (`boundary_score.py:259`). LETHAL/HARD
  (must-not-happen) and SOFT/COSMETIC (aesthetic) sit in the *same* tuple used as a
  hard accept gate. No architectural seam between "reject because broken" and "prefer
  because prettier."

### 2.2 Compaction is hard-wired into seeding & constants — [deterministic]

Even with the optimizer off, the layout starts maximally tight:
- `_TELEPORT_PROXIMITY_MM = 6.0` and `constructive_initial_placement` places every
  passive at `pin_world + outward*6mm` (`cluster_autoplacer.py:95, 561`).
- `DECOUPLER_PROXIMITY_MM = 6.0`, 5 mm sibling stacking
  (`placement/decoupler_snap.py:34-35`).
- `MIN_PART_CLEARANCE_MM = 3.0` and `LABEL_AND_STUB_ALLOWANCE_MM = 8.0`
  (`keepout.py:22, 32`) — comments document tuning these *down* for fit, not
  readability.
- `DENSITY_FACTOR = 0.92` (~8% slack) and exact-tiling BSP packing with no inter-slot
  gap (`placement/two_phase.py:68, 220-253`).
- Legacy FR spring constant `k = MIN_SYMBOL_SPACING = 15.24 mm`
  (`placement/force_directed.py:173`); lower `k` ⇒ tighter clustering.

These are geometry constants that currently encode "fit on the page," not "readable
spacing." They belong to the deterministic layer and should be re-derived from
legibility, decoupled from page-fit.

### 2.3 Functional grouping informs partitioning but not layout — [template/judgment seam missing]

Real hierarchical decomposition *exists and runs before placement*:
- **Louvain community detection** on a weighted net graph —
  `subsystem_inference.py:159 infer_subsystems_from_nets` →
  `networkx...louvain_communities` (`:226`) → greedy merge to K.
- **Role inference** — `role_inference.py:269 infer_roles_from_topology`, a
  deterministic 9-rule first-match cascade (test_point → connector → LED → MCU →
  power_mgmt → decoupling → filter inductor → passive → None).
- **Sheet partitioning** — `partition_subsystems_to_sheets` + `plan_sheet_assignments`
  (`authoring/__init__.py:104-129`, `sch/cluster_sheet_planner.py`).

**The gap:** grouping decides *which cluster/sheet* a part lands in, but within and
across clusters the layout reverts to FR-energy / HPWL with only a single binary
orientation flip (`placement/orientation.py maybe_flip_for_orientation`). No
signal-flow or port-side rule consumes the grouping. The intent is used to *partition*,
never to *lay out*.

### 2.4 Sub-circuit handling is bespoke one-offs, not a template layer — [template]

There is **no general template/primitive abstraction.** Three decoupler mechanisms +
a frozen oscillator + role-only filter detection coexist:
- **(a) Decoupler snap-near** (`placement/decoupler_snap.py`) — caps placed by the FR
  placer, then snapped to the bypassed Vcc pin at 6 mm offset; orientation a *separate*
  pass. Cap is **not** grouped atomically; it's placed then pulled.
- **(b) Pin-local decoupler** (`pin_local_decoupler.py`, flag `wire_decouplers_to_pins`,
  *not* in the umbrella) — draws the cap to pins, but requires the author to
  pre-declare `PartSpec.decouples = "U1.10"`.
- **(c) Oscillator template** (`oscillator_template.py`, flag `avoid_pin_raking`) — the
  most template-like, but it **hardcodes two literal reference geometries** (`_CANONICAL`
  at `:64`, `_ROTATED` at `:95`) copied mm-for-mm from hand-authored fixtures, mapped
  into the chip's OSC-pin frame. Breaks silently for any topology outside the two
  captured arrangements.
- **Voltage dividers / diff pairs / filters:** no placement template. Dividers are just
  2-pad `wire` nets; filters are a *role* only; diff pairs are recognized only in the
  ERC/analysis layer, never in authoring.

Two *divergent decoupler detectors* also exist: strict `role_inference._is_decoupling_cap`
(requires a named power rail) vs. loose `decoupler_snap._looks_like_decoupler` (any
non-GND second net). No single source of truth for "what is a decoupler."

The relationship detector `boundary_score.derive_critical_attachments` (`:1771`) already
*detects* decoupler↔pin / crystal↔OSC / load-cap↔crystal relationships — but it routes
them to an HPWL **penalty** (`critical_attach_far`) rather than a template **emitter**.

### 2.5 Wire-vs-label is a single fanout test + post-hoc regret — [judgment]

The base decision is a fixed priority cascade at `sch_writer.py:1884-1906`:
`global → hier → power(name match) → wire if len(nodes)==2 → else label`.

- **No distance or crossing test at classification time.** A 2-pad net spanning the
  whole sheet is classified `wire`, routed by `route_2node_wire` (`routing.py:33`),
  *then* possibly reverted to labels by a post-hoc **give-up-to-label** check (`route_len
  > max(2.5×straight, straight+80mm)`, `sch_writer.py:3320-3348`). Decision is made
  twice, the second time discarding work.
- **Two conflicting definitions of "cross-cluster wire."** The *classifier*
  (`cluster_topology.classify_nets`, `:140-157`) demotes *any* wire touching > 1
  cluster to a label — binary, no distance. The *scorer*
  (`boundary_score._detect_cross_cluster_wires`, `:911-977`) only penalizes wires with
  span > `_CROSS_CLUSTER_SHORT_MM = 40.0` (`:908`) or that enter a body interior. They
  can disagree: a 10 mm adjacent-cluster hop is force-labeled by the classifier but
  would be a perfectly fine wire by the scorer. (The 40 mm exemption is itself a
  hand-tuned constant added to address the "cross_cluster_wire too strict for simple
  designs" issue already in project memory.)

### 2.6 Flag explosion / entangled paths

`build_sch` has 20+ boolean `use_*` flags (`sch_writer.py:1532-1551`), several of which
*must* be toggled together (`avoid_pin_raking` + `pin_aware_decouplers`, ":don't enable
one without the other", `:1704`), while `orient_decouplers` / `wire_decouplers_to_pins`
are separate opt-ins outside the umbrella. The default path and the umbrella path
exercise largely different code, so "what the emitter does" depends heavily on caller
flags. This is the surface that any redesign has to collapse.

### 2.7 Where the seams already half-exist

`place_parts` (`placement/__init__.py:137`) threads pinned positions (deterministic) +
FR + K-series heuristics + orientation flip (taste) in one linear pipeline.
`cluster_placer.place_parts_cluster_first` (`:332`) mixes deterministic probe-pack /
shelf-pack (steps 1-5) with heuristic K11 snap + K30 separation + emergency clamp
(step 6, `:522-544`). The cleanest existing template-ish code (`oscillator_template`,
`pin_local_decoupler`) is invoked ad-hoc by flag checks inside `build_sch` rather than
through any registry. **The seams are latent; nothing enforces them.**

---

## Part 3 — Proposed Architecture

Target: **four layers** with explicit interfaces and a hard rule — *correctness is a
binary gate, taste is a separate score; never fuse them.* The user's three-layer
framing maps onto layers 1–3 below; I split out a Layer 0 because "what must never
happen" needs to be its own pure, testable thing (the current code's worst sin is
fusing it with taste).

```
 spec (CircuitSpec: parts, nets, roles, purposes, criticality)
   │
   ▼
┌─────────────────────────────────────────────────────────────────────┐
│ LAYER 3 — JUDGMENT (taste-laden, LLM-eligible)                        │
│  • functional grouping into blocks (today: Louvain; could be LLM)     │
│  • block-level relative placement + signal-flow intent                │
│    (VIN top, GND bottom, signal L→R, feedback R→L)                    │
│  • sheet boundary decisions                                           │
│  OUTPUT: a LayoutPlan IR — NOT geometry. Constraints + block tree.    │
│  NOT responsible for: exact coordinates, routing, correctness.        │
└─────────────────────────────────────────────────────────────────────┘
   │  LayoutPlan
   ▼
┌─────────────────────────────────────────────────────────────────────┐
│ LAYER 2 — TEMPLATES (recognize-then-draw, deterministic per match)    │
│  • Primitive registry: detect(graph)→matches; emit(match)→LocalLayout │
│    (decoupler↔pin, crystal+2 load caps, divider, RC filter, diff pair)│
│  • each match = an opaque placed unit + handled_nets/handled_pins     │
│  OUTPUT: placed template instances; residual graph for Layer 1.       │
│  NOT responsible for: cross-block placement, global routing.          │
└─────────────────────────────────────────────────────────────────────┘
   │  placed templates + residual graph
   ▼
┌─────────────────────────────────────────────────────────────────────┐
│ LAYER 1 — DETERMINISTIC GEOMETRY (clean-math)                         │
│  • constrained placement of residual parts (separation constraints    │
│    from LayoutPlan: flow direction, non-overlap, grouping)            │
│  • wire-vs-label classification (fanout + Manhattan span + crossing)  │
│  • orthogonal routing + bend minimization on degree-bounded topology  │
│  • label placement                                                    │
│  OUTPUT: full geometry (coords, wires, labels).                       │
│  NOT responsible for: deciding grouping or flow intent (consumes them)│
└─────────────────────────────────────────────────────────────────────┘
   │  geometry
   ▼
┌─────────────────────────────────────────────────────────────────────┐
│ LAYER 0 — INVARIANTS (pure correctness gate, binary)                  │
│  • grid snapping, pin world-coords, edit-preservation pinning,        │
│    sheet/paper sizing                                                 │
│  • LETHAL + HARD boundary detection ONLY (wire_through_pin, net_merge,│
│    body_overlap, label_inside_body…)                                  │
│  • emits .kicad_sch; validates via ERC                                │
│  NO taste. A layout either passes or fails. SOFT/COSMETIC live above. │
└─────────────────────────────────────────────────────────────────────┘
```

### 3.1 The interfaces (be concrete)

**`LayoutPlan` (Layer 3 → Layer 2/1).** A pure data structure, no coordinates:
- `blocks: list[Block]` where `Block = {id, member_refs, kind: cluster|template, sheet}`
- `flow_constraints: list[SepConstraint]` where
  `SepConstraint = {a: ref|net, b: ref|net, axis: x|y, min_gap: mm, reason: str}` —
  e.g. `{VCC_net, consumer, axis=y, min_gap=…, reason="supply above"}`. This is *exactly*
  the IPSep-CoLa separation-constraint primitive, so Layer 1 can consume it with cola.js
  / a QP solver or a simple projection.
- `block_layout: relative arrangement of blocks (a coarse grid / ordering), not pixels`
- `net_routing_hints: optional per-net {prefer: wire|label}` (Layer 3 may override).

**`Primitive` protocol (Layer 2).** Replaces the three bespoke decoupler paths + the
frozen oscillator:
```
class Primitive(Protocol):
    name: str
    def detect(self, graph: NetGraph, roles: RoleMap) -> list[Match]: ...
    def emit(self, match: Match, frame: PinFrame) -> LocalLayout: ...
    # LocalLayout = {placed_parts: {ref: (xy, rot)}, wires, labels,
    #                handled_nets, handled_pins}
```
Detection uses **connectivity rules + role/purpose annotations**, *not* subgraph
isomorphism (the field's repeated finding, §1.3). `emit` produces a *parameterized*
local layout in a pin-relative frame (generalize `oscillator_template`'s basis-transform
so it stops hardcoding fixture mm). The existing
`boundary_score.derive_critical_attachments` becomes the detector feeding this layer
instead of feeding a penalty.

**`Placement` contract (Layer 1).** Input: residual parts + `LayoutPlan.flow_constraints`
+ placed-template bounding boxes (opaque obstacles). Output: coordinates. Internally:
constrained stress-majorization / separation-constraint solve (cola.js `flowLayout` or
a Python port), *then* orthogonal grid snap (§Open Q). Wire-vs-label is decided **once,
here, by a unified cost model** (fanout + span + cluster/sheet crossing), replacing both
the fanout-only classifier and the post-hoc give-up bail.

**`Invariant` gate (Layer 0).** `validate(geometry) -> {ok: bool, lethal: [...],
hard: [...]}`. This is `boundary_score` *restricted to LETHAL+HARD*. SOFT/COSMETIC move
into a separate `legibility_score(geometry) -> float` that Layer 3 (or an optimizer) uses
for *preference*, never as a gate.

### 3.2 The single most important change

**Split the objective.** Today `(lex_tuple, HPWL)` fuses a binary correctness gate with
a compaction preference. Replace with:
- **gate** = `Layer0.validate` returns pass/fail on LETHAL+HARD.
- **preference** = `legibility_score` = weighted sum of SOFT/COSMETIC violations
  **plus new positive/negative terms the literature and your fixtures justify**: flow
  alignment (penalize VCC-below-consumer, signal flowing R→L), whitespace/breathing
  room (penalize density below a readable spacing — the *opposite* sign of HPWL),
  crossing count, bend count. HPWL drops from "the tiebreak" to at most a small
  regularizer (or is removed entirely — see Open Q 5).

This is what stops over-compaction at the root: the optimizer currently has *nothing*
pulling against tightness.

### 3.3 What maps to off-the-shelf vs. stays custom

- **Layer 1 placement** ← cola.js / IPSep-CoLa separation constraints (directional
  flow + non-overlap + grouping), or ELK Layered if we adopt a JVM/JS engine.
- **Layer 1 routing** ← Tamassia min-cost-flow on a degree-bounded topology for
  bend-minimal orthogonal routes (custom-ish; OGDF is GPL so likely reimplement the
  flow on the small per-net subgraphs).
- **Layer 2 recognition** ← custom (connectivity rules + your role/purpose annotations).
  This is SilkRoute-novel territory; the literature only confirms the *shape* of the
  approach.
- **Layer 3 grouping** ← keep Louvain as the deterministic default; LLM is an optional
  override that emits the same `LayoutPlan`.
- **wire-vs-label thresholds + critical-net proximity** ← *entirely custom; no
  published solution.*

---

## Part 4 — Migration Plan

Ordered so each step is independently evaluable against the hand-authored reference
fixtures (`tests/datasets/hand_authored_references/`) and the solar_charger regression.
Steps 1–4 are low-risk refactors that pay off immediately; 5–8 are the architectural
build-out. **Flagged ⚑ = needs your decision before implementation.**

**Step 1 — Split correctness from taste in the score.** In `boundary_score.py`, expose
`validate_invariants()` (LETHAL+HARD → pass/fail) and `legibility_score()` (SOFT+COSMETIC
→ float) as distinct entry points. Change `cluster_autoplacer` accept gate to: *reject if
invariants regress; otherwise rank by legibility_score.* No behavior change yet if
legibility_score == current SOFT/COSMETIC weighting + HPWL. Pure plumbing; byte-diffable.

**Step 2 — Add anti-compaction + flow terms to `legibility_score`; demote HPWL.** Add a
whitespace term (penalize spacing below a readable target) and a flow-alignment term
(penalize VCC-below-consumer / signal R→L), using the relationships
`derive_critical_attachments` already computes. Reduce HPWL to a small regularizer.
*This is the step that visibly fixes over-compaction* — evaluate by re-running the
autoplacer on all 7 fixtures and eyeballing renders against `hand_wired.png`.

**Step 3 — Unify the two cross-cluster-wire definitions.** Extract one shared predicate
(`is_cross_cluster_wire(wire, clusters)` with the span + body-interior test) used by both
`cluster_topology.classify_nets` and `boundary_score._detect_cross_cluster_wires`. Removes
the classifier/scorer disagreement (§2.5). Re-baseline `signal_bus_crossing`.

**Step 4 — Unify wire-vs-label into one pre-classification cost model.** Replace the
fanout-only cascade (`sch_writer.py:1889`) + post-hoc give-up bail (`:3320`) with a single
`classify_net(net) → wire|label|power|port` using fanout + estimated Manhattan span +
cluster/sheet crossing (the four citable triggers from §1.5). Removes the route-then-regret
two-stage decision. ⚑ *The thresholds here need your RF/PCB judgment (Open Q 1).*

**Step 5 — Extract the `Primitive` protocol; migrate the three decoupler paths + the
oscillator into it.** Define `Primitive` (§3.1), a registry, and convert
`oscillator_template`, `pin_local_decoupler`, `decoupler_snap` into registered
primitives with a *parameterized* (not fixture-hardcoded) emit. Collapse the two
decoupler detectors into one and the 3+ interdependent flags into a single
`decoupler_strategy` enum. Route `derive_critical_attachments` output to primitive
emitters instead of the HPWL penalty. Big refactor; do it behind a flag and validate
fixture-by-fixture.

**Step 6 ⚑ — Decide the placement engine and prototype it.** Prototype Layer 1
constrained placement with **cola.js separation constraints** (or a Python port /
re-impl of gradient-projection) consuming `LayoutPlan.flow_constraints`. Compare HPWL,
legibility_score, and eyeballed renders against the FR placer on all fixtures. *Decision
needed: external dependency vs. pure-Python re-implementation (Open Q 4).*

**Step 7 ⚑ — Prototype Tamassia bend-minimal orthogonal routing** on degree-bounded
per-net subgraphs, replacing `route_2node_wire`'s detour search. Evaluate bend count +
crossing count vs. current. *Decision: is bend-minimality worth the implementation
weight vs. the current good-enough L-router (Open Q 5)?*

**Step 8 — Formalize the `LayoutPlan` IR and the Layer 3 boundary.** Make Louvain +
role-zone + sheet-planning emit a `LayoutPlan` consumed by Layers 1–2, and add an
*optional* LLM grouping override that emits the same IR. This is the last step because
it only pays off once Layers 0–2 consume the IR cleanly. ⚑ *Decision: how much to lean on
LLM here (Open Q 3).*

A reasonable first PR is **Steps 1+2 together** — they are self-contained, directly
attack the headline complaint (over-compaction), and don't require any architectural
commitment.

---

## Part 5 — Open Questions

**Q1 — Wire-vs-label thresholds (needs your RF/PCB judgment).** The literature gives
*no* numeric Manhattan-distance or fanout threshold for the wire→label switch (§1.5).
The only firm triggers are qualitative (cross-sheet → port; power → symbol; >3-way
junction → label; long/rats-nest → label). I need your call on: at what *span* (mm) does
a 2-pad wire become a label? At what *fanout* do we force labels (3? 4?)? Should the
trigger be span, fanout, cluster-crossing, or a weighted combination — and with what
weights? Your hand-wired fixtures are the ground truth; we can fit thresholds to them,
but you should sanity-check the resulting rule.

**Q2 — Critical-net proximity is unsolved in the literature (needs your domain
encoding).** "Decoupler near power pin, crystal + load caps near OSC pins" — the
explicit cross-domain coupling where the *schematic* encodes *PCB* proximity intent — has
**no published solution** anywhere (the analog-IC work is transistor-level and addresses
silicon parasitics, not board passives). This is genuinely SilkRoute-novel. Question: do
you want proximity to remain a *soft preference* (legibility term), become a *hard
template* (the cap is drawn atomically with its pin, always), or be *author-declared*
(like today's `PartSpec.decouples`)? Each implies a different home in the layer stack.

**Q3 — How much LLM in Layer 3?** Louvain grouping works (100% per-sheet net match on
solar_charger) and is deterministic/free. The literature's LLM schematic methods
(Schemato, EEschematic) degrade past ~5 components and are used only for *placement
suggestion*, never routing. Recommendation: keep deterministic grouping as default, LLM
as an opt-in override that emits the same `LayoutPlan`. Do you agree, or do you want LLM
in the default path for block-level taste (functional grouping, sheet boundaries)?

**Q4 — External layout engine vs. pure-Python (licensing + dependency).** The strongest
off-the-shelf options are **ELK** (EPL, JVM/JS — adds a non-Python runtime) and
**cola.js** (MIT, JS — needs a JS bridge). **OGDF** is the most complete TSM stack but
**GPL**, which is likely incompatible with shipping SilkRoute as permissively-licensed
open source. Pure-Python means re-implementing IPSep-CoLa gradient projection (well-
documented, tractable) and Tamassia's flow (more work). Do you want to take a JS/JVM
dependency for layout quality, or stay pure-Python and re-implement?

**Q5 — Is bend-minimal routing worth it, and does HPWL stay at all?** Tamassia gives
provably bend-minimal routing *for a fixed embedding* but is NP-complete in the faithful
ports + degree>4 model (§1.1). The current L-router with detour search is "good enough"
on small nets. Two coupled decisions: (a) replace the router with a flow-based
bend-minimizer, or keep the L-router and just fix the wire/label decision? (b) Does HPWL
survive *at all* in the new objective, or is it removed entirely in favor of
flow+whitespace+crossings+bends? I lean toward removing HPWL as a tiebreak (it's the
over-compaction lever) and keeping the L-router until Step 7 proves bend-min pays off —
but flag both for you.

**Q6 — Orthogonal grid-snap policy after force layout (uninvented).** The Cheong & Si
survey asserts schematic force-layouts must be snapped to a Manhattan grid but prescribes
*no algorithm*. If we adopt constrained force placement (Step 6), we have to invent the
snapping policy (which grid pitch, how to resolve collisions introduced by snapping). No
literature to lean on; this will be empirical against fixtures.

**Q7 — Keep the offline HPWL autoplacer?** `cluster_autoplacer.py` is offline-only
(produces comparison artifacts), not in the emit path. Once the objective is split
(Steps 1-2) and placement moves to constrained force (Step 6), is there still a role for
a post-placement hill-climb, or does it get retired? It's currently the main consumer of
the fused `(lex, HPWL)` key, so its fate is coupled to Q5.

---

## Appendix — Verified citations

Graph drawing / TSM:
- Tamassia, *On Embedding a Graph in the Grid with the Minimum Number of Bends*, SIAM J. Comput. 16(3):421–444, 1987.
- Tamassia, Di Battista, Batini, *Automatic Graph Drawing and Readability of Diagrams*, IEEE Trans. SMC 18(1):61–79, 1988.
- Bläsius, Brückner, Rutter, *Complexity of Higher-Degree Orthogonal Graph Embedding in the Kandinsky Model*, ESA 2014 / arXiv:1405.2300.
- Mutzel, Weiskircher, *Bend Minimization in Orthogonal Drawings Using Integer Programming*, COCOON 2002.
- *Optimal Orthogonal Graph Drawing with Convex Bend Costs*, arXiv:1204.4997.
- Eiglsperger, Gutwenger, Kaufmann et al., *Automatic Layout of UML Class Diagrams in Orthogonal Style*, Information Visualization 3(3):189–208, 2004.
- Schulze, Spönemann, von Hanxleden, *Drawing Layered Graphs with Port Constraints*, JVLC 25(2):89–106, 2014.
- Helmke et al., *Interactive, Orthogonal Hyperedge Routing in Schematic Diagrams…*, Diagrams 2021, LNCS 12909.

Analog schematic / recognition:
- Arsintescu, *A Method for Analog Circuits Visualization*, ICCD 1996.
- Hsu, Lin, *Automatic Analog Schematic Diagram Generation based on Building Block Classification and Reinforcement Learning*, MLCAD 2022.
- Liu, Chitnis, *EEschematic: Multimodal-LLM Based AI Agent for Schematic Generation of Analog Circuit*, arXiv:2510.17002, 2025.
- Matsuo et al., *Schemato — An LLM for Netlist-to-Schematic Conversion*, arXiv:2411.13899, 2024.
- Massier, Graeb, Schlichtmann, *The Sizing Rules Method…*, IEEE TCAD, 2008.
- Neuner, Abel, Graeb, *Library-free Structure Recognition for Analog Circuits*, DATE 2021.
- Kunal et al., *GANA: Graph Convolutional Network Based Automated Netlist Annotation…*, DATE 2020; *GNN-Based Hierarchical Annotation…*, IEEE TCAD 42(9):2801–2814, 2023.
- Chen, Gielen, *Self-Learning … analog layout constraints*, DATE 2024.
- Graeb (ed.), *Analog Layout Synthesis: A Survey of Topological Approaches*, Springer, 2010.

Force-directed / constraints:
- Sugiyama, Misue, *Graph Drawing by the Magnetic Spring Model*, JVLC 6(3):217–231, 1995.
- Dwyer, Koren, Marriott, *IPSep-CoLa…*, IEEE TVCG 12(5):821–828, 2006. (Impl: WebCoLa/cola.js, MIT.)
- Dwyer, Koren, *DiG-CoLa: Directed Graph Layout through Constrained Energy Minimization*, InfoVis 2005.
- Cheong, Si, *Force-directed algorithms for schematic drawings and placement: A survey*, Information Visualization 19(1), 2020 / arXiv:2204.01006.

Wire-vs-label (informal — vendor docs / engineering convention, NOT standards):
- SparkFun *How to Read a Schematic*; Altium *Using Net Labels* / *Anatomy of Your Schematic Netlist, Ports, and Net Names*; Bald Engineer *KiCad Bus, Labels, and Global Labels*; schemalyzer *Schematic Design Best Practices*; Cadence *Electrical Schematic Design Checklist*; EMA *Rules to Make Schematics Clear*.

**Could-not-verify flags (do not over-trust):** Tamassia/Di Battista/Batini 1988 and the
Sizing Rules / symmetry-constraint internal algorithms were confirmed by abstract/secondary
sources only (PDFs returned binary/403); Lee & McNamee *aesthetic routing for transistor
schematics* could not be verified (cited only second-hand inside EEschematic); GDToolkit's
current availability could not be verified. No citation in this document was invented.
