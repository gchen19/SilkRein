# PCB component placement & routing — state of the work and strategy (2026-06-09)

**Scope.** The requested overview of the component-placement programme (with
freerouting fulfilling the remainder), plus an assessment of whether we should
devise our own routing algorithm or adopt another open-source router. Written on
branch `phase17-datasheet-fidelity-exps`; the measured evidence for the claims
in §3 lives in `design/phase17_datasheet_fidelity_experiments_2026-06-09.md`.

---

## 1. Where placement stands (the Phase 16→17 arc, all merged to main)

The placement system is a **datasheet-recipe compiler**, not a generic placer.
The pipeline, bottom-up:

1. **Constraint surface** (Phase 16): absolute/edge/region/lock anchors
   (`authoring/pcb/constraints.py`, `board_placer.py`), ampacity-driven net-class
   widths, pours, stitch vias, crosstalk/keep-out/skew `.kicad_dru` rules.
2. **Layout recipes** (Phase 17): per-part JSON transcriptions of the
   datasheet's "Layout Guidelines" section
   (`authoring/recipes/library/{bq25622,bq25622_golden,tps25810,tps61235,...}.json`)
   — companions (which cap/resistor hugs which pin, at what budget, in what
   order), hot loop, wide nets, keep-outs, pour stack. A binder resolves roles
   against the actual circuit; a compiler fans out to the Phase-16 primitives.
3. **Pin-local placement** (session 8): companions anchor at the **pin escape
   point** along the IC-courtyard edge normal (not the courtyard radial), lane
   off per-edge for multi-cap pins, and an **edge-ring packer** resolves
   same-edge collisions symmetrically. This is what produced datasheet-like
   tight orthogonal rings (BQ cluster 3.4× tighter, ~21×23 mm board).
4. **Golden zones** (session 9): recipe variants encode figure-specific intent —
   inductor-with-SYS-caps (BQ §11 pt 5), boot cap on the true back side
   (`backside_opposite`).
5. **Strategic copper as ground truth** (session 10, E1-E8): the
   datasheet-critical copper is **emitted deterministically before routing** —
   plane stack (PGND on In1+B, SW inner drop), under-IC via field, ≥2 return
   vias per cap, hot-loop escape wiring stamped `(type fix)` — all DRC-filtered
   against a live oracle, all keep-out-aware, with a route-free
   **completeness gate** (`grade_strategic_completeness`).
6. **Graders/gates**: hot-loop mounting inductance + enclosed loop area,
   datasheet proximity (floor-aware), cap ordering, pour presence, DC
   return-resistance, ground-truth rubric runner calibrated against TI EVMs.

**The division of labour mostly holds — with one honest asterisk found this
session.** All three boards build DRC-error-clean and route to 0 DRC *errors*
(TPS25810: 4 clearance errors, a ~2 µm DSN rounding shortfall, fix known). But
the capstone "0 unconnected" assertions turn out to be **vacuous** — kicad-cli
reports unconnected items under a top-level `unconnected_items` key, not in
`violations` — and on this session's runs Freerouting 2.2.4 **stalled at pass
2 on the unmodified HEAD board**, leaving 12-17 truly unconnected (an A/B
proved the pour experiments didn't cause it). Sessions 9/10 reported genuine
0/0 with the same jar, so this is stochastic/environmental — but the tests
must be fixed to read the right key and the wire-up re-validated before "the
router fulfils the remainder" can be quoted as continuously verified
(experiments doc §1a).

**What was still wrong** (why renders don't look like the TI figure), diagnosed
and partially closed this session — gaps G1-G6 and experiments EXP-A/B/C/D/V in
`design/phase17_datasheet_fidelity_experiments_2026-06-09.md`:
un-anchored datasheet-named parts fling (fixed for TPS61235: −33 % board area);
the wide-net island pour sprawls (whole-net bbox); no top-layer per-net power
islands (the figure's defining look); and a previously *unmeasured* gap — the
figure assigns each functional group a **side of the IC** and we get 43-56 %
side agreement. A deterministic side-map metric now exists; honoring
`side_hint` in the edge-ring packer is the next placer lever.

## 2. The placement thesis going forward

Placement quality is **recipe completeness × packer fidelity**, and both are
now measurable without routing:

- **Recipe completeness**: every part the datasheet layout section names must
  have a companion entry (EXP-A: one missing entry cost 33 % board area). The
  V1 VLM golden-graph extraction (below) makes transcription semi-automatic:
  figure → `{component → side, layer, pour}` + pour inventory.
- **Packer fidelity**: distance budgets (existing), side-of-IC agreement (new),
  cap ordering (existing), orthogonality/rows (cosmetic, mostly falls out of
  pin-local anchoring).
- **Strategic copper**: presence-complete per recipe (existing gate), now
  extended toward the figure's *top-layer* power islands (EXP-B/C).

The honest boundary stays: datasheet 1.0 mm budgets are physically unreachable
with 0805/1206 parts on 2.5 mm packages (floor ≈ 1.8-2.1 mm; a 0402 reaches
~1.2 mm) — fidelity there is a **BOM choice**, not a placer defect. Specs that
want the EVM look must specify EVM-sized passives.

## 3. Where the VLM fits (evaluator redesign, measured)

Planted-defect experiment (`scripts/exp_vlm_evaluator_protocols_20260609.py`,
58 calls): absolute VLM scoring has **zero discrimination** (identical scores
for good and defect boards — this is why prior VLM-as-judge attempts added
little); A/B forced choice is swamped by **first-position bias** (8/9 vs 1/9 by
order) though honest on identical-image ties (12/12). What works:

- **Structured deviation extraction** (fixed taxonomy → placement levers):
  **9/9 planted defects named**, stable, and its good-board findings were real
  gaps, not noise.
- **Golden-graph extraction from the figure alone**: near-perfectly repeatable
  and matched an independent hand-read — reliable enough to ingest recipes.

So: VLM **once at ingestion** (extract the golden graph, freeze into the
recipe), **deterministic metrics in the search loop** (graders + side-map
agreement), VLM **deviation-set diffs as a regression arbiter / discovery
tool** — never scalar scores, never single-order pairwise.

## 4. Routing: keep Freerouting for the remainder — and shrink the remainder

### 4.1 What we actually need from a router

After the strategic copper is laid deterministically, the remainder is
low-risk: short companion stubs, I2C/status/EN signals, with planes carrying
power return. On the three toys Freerouting already fulfils this remainder to
0/0 with the ground truth surviving. The router is **not** asked to produce the
datasheet layout — placement + strategic copper are; it only has to not ruin
it (keep-outs + `(type fix)` + DSN class injection enforce that).

### 4.2 Freerouting: what it costs us

- **Stochastic & order-sensitive** — repeat runs differ; regression tests must
  assert properties (0 unconnected / 0 errors / ground-truth survival), not
  byte-identical output. A determinism tail we've already paid (SR-41-class).
- **Local minima on dense boards** — CLAUDE.md's "accept partial solutions and
  iterate per-net" remains true beyond the toys (solar_charger scale).
- **Java 21+ subprocess** + load-bearing invocation flags (GUI-off config,
  `-mt 1` because its MT optimisation is broken, etc.).
- No notion of our electrical intent beyond net classes/rules — everything we
  care about must be encoded as constraints or pre-laid copper (which is
  exactly the architecture we've built).

### 4.3 Alternatives assessed

| option | verdict |
|---|---|
| **Freerouting** (Java, DSN/SES; CLI/headless supported; the only maintained general open-source PCB autorouter) | **Keep.** Proven on our pipeline; interop is stable; costs above are managed. |
| **OrthoRoute** — GPU PathFinder on a Manhattan lattice, a KiCad-IPC plugin aimed at very dense many-net boards | Watch. Young, single-author, GPU dependency; PathFinder's negotiated congestion is attractive for dense digital boards, which is *not* our regime (power layouts are pour- and loop-dominated). Re-evaluate if solar_charger-scale digital fan-out becomes the bottleneck. |
| **gEDA toporouter** (topological) | Dead upstream, gEDA-format-bound. No. |
| **Quilter / DeepPCB / JITX** (AI/cloud) | Commercial, closed; off-thesis (we need a verifiable local loop). |
| **OpenROAD/TritonRoute-class IC routers** | Wrong geometry regime (gridded nm-scale, no teardrops/pours/thermals); porting cost exceeds writing our own. |
| **KiCad's own push-and-shove** | Interactive only; KiCad 10 exposes no batch routing IPC. |

### 4.4 Should we devise our own router?

**Not a general-purpose one.** A competitive shove/rip-up router is a
multi-year effort and Freerouting-the-remainder is already at 0/0 on the
target class. What IS worth building — and is half-built — is the
**deterministic strategic layer**, extended in two directions:

1. **Polygon/pour routing for power (the datasheet's own idiom).** TI figures
   don't route power as traces; they pour per-net top-layer islands between
   the pads they serve (EXP-C). Pour emission + DRC filter + refill is
   deterministic, fast, and visually/electrically faithful. Every net moved
   into copper-island ground truth is a net Freerouting can no longer
   misroute. EXP-B/C measured the shape of this: clustered + side-filtered
   islands are default-viable (BQ SW island −52 % area, DRC-clean,
   byte-identical where already compact); per-net F.Cu power islands work at
   0.8 mm margins with per-island fill priorities but stay recipe opt-in —
   the pour cannot replace the 0.4 mm-pitch pin escape, so the router keeps
   that job.
2. **Escape/stub routing for companions** — the `generate_hot_loop_escape_wiring`
   pattern (pin → escape point → cap pad, DRC-oracle-filtered, stamped
   `(type fix)`) generalised to any companion whose pin and pad already face
   each other after pin-local placement. Short, greedy, oracle-checked — not a
   maze router, and that's the point: after faithful placement the connection
   is geometrically trivial.

If a true in-house remainder-router is ever justified (e.g. Freerouting
flakiness starts costing CI time), the right scope is a **deterministic A*
maze router on a coarse grid for the signal remainder only**, reusing the
existing DRC-filter oracle as its legality check — a bounded few-week project,
to be attempted only when the strategic layer stops shrinking the remainder.
Decision rule: **build copper generators, not routers**; adopt a second router
only when a concrete board class fails the current pipeline.

## 4.5 Design rules are a fab-technology choice (units note)

The §1a "irreducible 4" finding deserves its proper frame: whether a 0.4 mm
(15.75 mil) pitch pad is track-attachable is not a router setting — it is a
**fab capability class** decision. In mils (many fabs and US teams still quote
imperial): our current netclass clearance 0.155 mm ≈ **6.1 mil** and the
0.4 mm-pitch pad corridor is 0.2 mm ≈ **7.9 mil**. Threading *between* pads
needs `width + 2·clearance ≤ 7.9 mil` — true only at HDI-class rules (~3 mil
trace / 2 mil space); even an "advanced" 3.5/3.5 mil class does not fit.
Attaching *outward* along the pad silhouette fits at standard 5/5 or 6/6 mil —
which is what the escape-stub generator realises deterministically.

Implication: the emitter should carry **named technology profiles** (e.g.
`std-6/6mil`, `adv-3.5/3.5mil`, `hdi-3/2mil` — each defining min trace/space,
via drill/annulus, and the DSN rule floor), the spec picks one, and a
**pitch-vs-profile attachability lint** classifies every IC pin at compile
time: track-attachable / needs escape stub / needs pour-attach. That converts
today's hard-won BQ diagnosis into a reusable compile-time check instead of a
per-board surprise, and makes "smaller traces" an explicit technology+cost
decision rather than a knob. Graders/reports should print both mm and mil.

## 5. Recommended next steps (in order)

0. **Route-truth restoration — DONE except the stub generator.** Assertions
   fixed (read the top-level key); DSN clearance margin shipped (TPS25810 now
   a genuine 0/0); BQ stall root-caused by DSN bisection (experiments doc
   §1a): keep-out exported to all 4 layers + circle over U1 (~6 blocked
   attachments) + an irreducible 4 — 0.4 mm-pitch middle-row pins are
   geometrically un-attachable by tracks under our clearances; the datasheet
   attaches them with pours. **Next concrete build item: a per-pin
   `(type fix)` escape-stub generator for fine-pitch ICs** (generalise
   `generate_hot_loop_escape_wiring`; stub ≤ pad width straight out the pad
   end is KiCad-clearance-legal) + the G7 keep-out reshape. Those two land →
   re-run the now-honest capstones for the real 0/0.
1. **`side_hint` in recipes + edge-ring packer honoring it** — closes G6
   (43-56 % → target ≥85 % side agreement); the golden graphs for all three
   parts are already extracted and validated.
2. **Recipe-completeness lint**: every datasheet-named small part must bind a
   companion (EXP-A class); fail recipe ingestion otherwise.
3. **Land EXP-B/C** (clustered island pours + top-layer power islands) behind
   recipe opt-in, gated on the route capstones (results in the experiments
   doc).
4. **TPS25810 post-route clearance fix** (4 errors, new observation). Root
   cause measured: Freerouting lays VPU tracks at 0.1476-0.1482 mm against the
   0.15 mm Power netclass clearance — a ~2 µm DSN rounding shortfall. Fix: pad
   the clearance emitted into the DSN by a small epsilon (~5 µm) in
   `autorouter/dsn.py`.
5. **V1-ingestion tool**: `extract_golden_graph(figure_png) → recipe fields`
   with n=2 agreement + human confirm, so new parts onboard in minutes.
6. Re-run the full-suite gates and ship the experiment branch as a PR.
