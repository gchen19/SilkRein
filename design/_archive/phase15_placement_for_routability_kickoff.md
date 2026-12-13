# Phase 15 kickoff — placement that optimizes routing paths

**Start here next session.** Goal: make the board placer produce floorplans a
router can route **short, clean, and with few vias** — i.e. place *for
routability*, not just for non-overlap + raw wirelength. Branch off `main`
(Phase 14a–14d + the centering/PDF follow-up are all merged).

Prereq reading (these encode the lessons that make or break this work):
- `memory/project_phase14c_routing_channels_20260602.md` — the place→route→DRC
  oracle, and the **two findings that constrain everything below**.
- `memory/project_phase14_board_bringup_20260602.md` — the 14b placement cascade.
- `design/phase14c_placement_routability_kickoff.md` — prior framing.
- `memory/project_sch_gd_R1_nogo_20260530.md` + `project_sch_gd_pintext_crowd_metric_20260530.md`
  — the schematic-side "don't ship a proxy that doesn't predict the gold"
  discipline. Same trap waits here.

---

## Where we are (the honest baseline)

`authoring/pcb/board_placer.py` runs a deterministic cascade:
**B** cluster (by `subsystem`/`role`) → **C** intra-cluster shelf-pack → **D**
inter-cluster signal-flow order → **E** decoupler-snap → **F** legalize
(remove courtyard overlaps) → **G** opt-in hill-climb refine (`refine=True`).

`authoring/pcb/board_score.py` scores a placement as
**`(lex_tuple, hpwl)`** = `((courtyard_overlaps, off_board, keepout), HPWL)`.
HPWL (node-count-weighted half-perimeter wirelength over pad world positions)
is the *only* "routing path" signal, and it only breaks ties — it never gates.

**The gap this phase closes:** the objective has no model of *routability*.
HPWL rewards compaction, and the min cross-net pad gap — the thing 14c proved
actually predicts routing success — is only a **guard floor** inside Pass G
(`_min_cross_net_pad_gap`), not part of the objective. So the placer never
*optimizes* for routability; at best it avoids regressing one proxy of it.

## Two findings from 14c that constrain every idea below

1. **HPWL is treacherous.** Minimizing it compresses the board and *erodes*
   routability — an HPWL-greedy Pass G with no guard produced a board that
   routed with a stable 6 clearance violations. Any objective that's
   wirelength-dominated will do this. Wirelength is *a* term, never *the* term.
2. **The predictor is the minimum cross-net pad gap, not courtyard overlap.**
   Rotated-courtyard AABBs are too loose; the gap between pads of *different*
   nets is what the router actually runs out of. Generalize this into the
   objective.
3. (Operational) **Freerouting routing is non-deterministic** — validate
   routability across a few runs, and never put a real route inside an inner
   search loop. In-process score for search; real route only on finalists.

---

## The ideas (a menu; recommended order A → B → C → D)

### A. A routability-predictive objective (THE foundation — do first)

Replace the bare HPWL tie-breaker with a `routability_cost` the search actually
minimizes. Candidate terms, each **earning its place only by predicting the
oracle** (see the empirical gate):

- **Congestion (RUDY).** Rectangular Uniform wire DensitY: for each net, smear
  its bounding-box "wire demand" uniformly over a coarse grid; sum per bin; the
  peak/overflow bins predict where the router runs out of channel. The standard
  route-free congestion proxy in analytic placement. This is the missing
  routability signal and the one most likely to correlate with routed DRC.
- **Min cross-net pad gap, promoted from guard to objective.** Penalize gaps
  below the net-class channel width (`clearance + track + clearance`); the
  routing-channel margin from 14c-T1 already computes this width.
- **Wirelength, kept but demoted.** One weighted term, ideally a star/Steiner
  estimate, optionally weighted by net class (power wider, diff-pair short).
- **Crossing estimate (2-layer).** Count net-bbox overlaps for nets that must
  cross; on 2 layers every crossing forces a via. Cheap planarity proxy.
- **Pin-escape congestion (local).** Per pad, is there a clear escape lane out
  of its footprint (a track+clearance corridor not blocked by a neighbour
  courtyard)? Generalizes the pad-gap idea to the footprint boundary.

**Deliverable:** `board_score.routability_cost(...)` (or a new
`pcb/routability.py`) + a swap-in objective for Pass G. Keep `(lex_tuple, …)`
on top (overlap/off-board/keepout stay HARD); replace the HPWL tie-breaker with
the weighted routability cost.

### B. Connection-aware orientation (cheap, high leverage)

Rotate/mirror each part (0/90/180/270 + flip) so its pins face their nets'
centroids — directly shortens routes and frees escape lanes. Pass G already
rotates, but driven by HPWL; add an explicit "orient toward net centroid" move:
for a 2-pin passive, align its axis with its connection; for an IC, rotate so
the side carrying the most net endpoints faces the connected cluster. Slots
into `_gen_board_move` as a new move kind.

### C. Force-directed global placement with density spreading

The cascade's shelf-pack is a weak *global* start. Add a force-directed
relaxation: attractive spring per net connection (toward connected pads) +
a **spreading force from the congestion field** (idea A's RUDY gradient) so the
board doesn't collapse (this is the 14c "compression erodes routability" failure
mode made explicit — the density gradient is the cure, exactly as in analytic
VLSI placers). Iterate to equilibrium → legalize → existing cascade polish.
Use as the *initial* placement feeding the cascade, default-off behind a flag.

### D. Connectivity-weighted clustering + cluster-level placement

Today clustering keys on the `subsystem` hint. Extend: cluster by **net-graph
connectivity** (community detection / min-cut on the `NetGraph` —
`circuit_to_netgraph` from 14d-C already builds it) so tightly-connected parts
land together (short intra-cluster routes; few inter-cluster nets carry the
long ones). Then place clusters as opaque rectangles minimizing inter-cluster
wirelength + crossings (small force-directed / QAP at the cluster level). This
is the "cluster real-estate" idea in `memory/project_cluster_real_estate.md`.

### (DEFERRED) E. Multi-layer / via-aware placement

On ≥4 layers, crossings matter less (vias escape inward) but via count + BGA-
style escape matter more. Needs a layer-assignment model. Mark research-grade.

---

## The empirical gate (NON-NEGOTIABLE — this is where the schematic side bled)

A placement proxy is worthless unless it predicts the oracle. Before shipping
any objective term:

1. **Build a fixture corpus** with the place→route→DRC oracle as ground truth:
   `buck` + `dense` (exist in `scratch/route_probe.py`), plus a multi-cluster
   board and a 4-layer board. For each, generate many placements (seeded
   hill-climb snapshots / random perturbations).
2. **Measure correlation.** For each candidate `routability_cost`, compute the
   Spearman ρ between the proxy and the **routed outcome** (clearance + unconnected
   count, via count, total routed length) across the placement population, each
   routed across ≥3 Freerouting runs (non-determinism → average/median).
3. **Only promote terms that correlate.** The sch_gd R1 forward-proxy was killed
   at ρ=0.059 — a position-only proxy that didn't predict the gold gap. Don't
   repeat it. If no cheap proxy correlates well, the honest fallback is
   oracle-in-the-loop on finalists only (slow but real) — say so, don't ship a
   pretty-but-blind metric.
4. **Final acceptance metric:** does the new placer route **cleaner (fewer
   clearance/unconnected), shorter, and/or with fewer vias** than the current
   cascade, on the corpus, across runs? Report the delta per fixture.

## Discipline carried from 14c / sch_gd
- **Render + eyeball every board change** (repo cardinal rule). Date-stamp
  `renders/phase15/<label>-YYYY-MM-DD/`. Use `export_board_layers_pdf` (new) to
  inspect per-copper-layer after routing.
- **Deterministic + default-off byte-identical.** Seed every search; the
  `test_default_off_is_byte_identical` canary and `place_board` opt-in stay green.
- **In-process score for search, real route only on finalists, across runs.**
- **Don't trust the lex tuple alone** — measure against the oracle, not the proxy.

## Environment (re-establish each session — see `memory/reference_kicad_bundled_python_dsn.md`)
```
export KICAD_BUNDLED_PYTHON=~/.local/opt/AppDir/bin/python3.11
export FREEROUTING_JAR=~/.local/share/kicad/10.0/3rdparty/plugins/app_freerouting_kicad-plugin/jar/freerouting-2.2.4.jar
export FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java
```
Run the gate from `kicad_mcp/` with `.venv/bin/python -m pytest`. Freerouting
e2e tests are `@pytest.mark.freerouting` (skipped by default). Smoke harness:
`scratch/route_probe.py` (`python scratch/route_probe.py buck refine` →
place→route→DRC). ~25 full-suite failures are PRE-EXISTING/env (stash-prove new
ones against HEAD).

## Critical files (index)
- `kicad_mcp/authoring/pcb/board_score.py` — the objective (`score_board`,
  `board_hpwl`); add `routability_cost` here or in a new `pcb/routability.py`.
- `kicad_mcp/authoring/pcb/board_placer.py` — the cascade + Pass G
  (`_gen_board_move`, `_refine_once`, `_min_cross_net_pad_gap`,
  `_resolve_routing_channel`). New moves (orientation, force-directed) + the
  new objective wire in here.
- `kicad_mcp/authoring/pcb/footprint_geom.py` — courtyard/pad world geometry.
- `kicad_mcp/authoring/circuit_to_netgraph.py` — NetGraph for connectivity
  clustering (idea D).
- `kicad_mcp/autorouter/freerouting.py` — the oracle backend.
- `scratch/route_probe.py` — fixtures + place→route→DRC harness (extend into
  the corpus).
- NEW `tests/test_board_routability.py` — proxy-vs-oracle correlation +
  cleaner-than-baseline acceptance.

## Recommended first slice
Build the corpus + the **proxy-validation harness** (A.1–A.2) BEFORE writing any
new objective: generate N placements per fixture, route each ×3, and measure
which candidate terms (RUDY, pad-gap, crossings) actually correlate with routed
DRC/via count. The winning terms define `routability_cost`; everything else
(orientation moves, force-directed) optimizes *that*. Ship the validated
objective first, measured against the oracle, default-off.
