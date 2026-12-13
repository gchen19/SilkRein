# PCB Layout Pipeline — State of Progress & Scope (2026-06-20)

> **RECONCILED 2026-06-21** (PR SR-72) for the Stage-4 / routing items. Net change:
> the autorouter strategy loop ran to a verdict — **FR stays the production
> full-board router; KRT = fine-pitch escape + diagnosis only.** This sharpens the
> next-steps below: **P0 (close the placement↔routing loop) is the standing
> highest-leverage item** and is unchanged; **P2 (recipe-aware routing) now
> clearly targets KRT, not FR**; **P3 KRT-polish (de-loop / `/MA9`) is downgraded
> to wrong-tool** (KRT's DRC gap is a completion gap, not litter). Stages 1–3 are
> unchanged. See `krt_fr_router_evaluation_`, `k1_fanout_prepass_`,
> `n1_n2_netclass_route_`, `k4_k5_drc_repair_diagnosis_2026-06-20.md`.

One document spanning the four pipeline stages that several parallel sessions
have been building. It records *where each stage actually is in code* (verified
against `phase19-krt-closure-kickoff` HEAD `e334ead` + the live worktrees), the
seams between stages, and the prioritized next steps.

```
  ┌─────────────┐   ┌──────────────┐   ┌─────────────┐   ┌──────────────┐
  │ 1. Datasheet│──▶│ 2. Layout    │──▶│ 3. Component│──▶│ 4. Autoroute │
  │   → recipe  │   │   scoring    │   │  placement  │   │   + routing  │
  │ (extract)   │   │  (rubric)    │   │  (placer)   │   │ (FR + KRT)   │
  └─────────────┘   └──────────────┘   └─────────────┘   └──────────────┘
        ▲                  │ scores               │ probes       │
        │                  └──────────────────────┴──────────────┘
        └──────── recipe is the shared contract; placement↔routing loop NOT closed
```

The recipe (`LayoutRecipe`, board-agnostic, pin-function-keyed) is the spine:
stage 1 produces it, stage 2 scores against it, stage 3 places to satisfy it,
stage 4 routes the result. The biggest *structural* gap is at the 3↔4 seam: a
closed placement↔routing feedback loop does not yet exist.

---

## Stage 1 — Datasheet information extraction → recipe

**Status: working end-to-end as agent-as-VLM; live API path unexercised in CI.**

### Where it is
- `authoring/recipes/recipe_extractor.py` — orchestrator. Two modes:
  - **Live**: `extract_recipe(pdf)` → `anthropic.Anthropic().messages.parse()`
    with `RecipeExtraction` output schema (gated on `ANTHROPIC_API_KEY`).
  - **Agent-as-VLM**: `recipe_from_payload(payload)` — pure parser, the tested
    contract. The human/agent reads the PDF and hands in a `RecipeExtraction`.
- `authoring/recipes/datasheet_extract.py` — figure → `DatasheetRef`
  (angle+radius placement slots); same dual path. Not yet integrated into the
  build flow.
- `authoring/recipes/binder.py` — binds a generic recipe to a concrete
  `CircuitSpec`. Dual net-role resolution: pin_map (authoritative) → net-name
  fallback → ground-alias → downstream-net fallback. Reports unresolved roles.
- `authoring/recipes/library/*.json` — 25 recipes. **Only one is
  auto-extracted** (`tps546c23.json`, `_status: AUTO-EXTRACTED`); the other 24
  are hand-authored.

### What is automated vs hand-done
| Field | Auto-extract reliability | Notes |
|---|---|---|
| `pin_map` | high (text table) | binds 0-unresolved on held-out c23 |
| `companions` (identity/role) | high (app/design-procedure text) | |
| `currents` (IPC-2221 input) | high (electrical table) | |
| `keepout`, `pours` | med-high (guideline text) | |
| `figure_type` gate | deterministic | labelled vs artwork vs none |
| `side_hint` octants | **labelled figures only** | stripped on artwork by design |
| `max_dist_mm`, `between`, `order`, `conditional` | hand-verified | schematic/judgment-driven |

### Held-out validation (the P1 result)
Blind read of **TPS546C23** (`tests/tps546c23_build.py`) → recipe **binds
0-unresolved**. Transfer split vs sibling c25: architecture transfers
(companions 10/14 shared roles, keepout, pours 1/1) but **pin_map 0/19 and
side_hint 3/15 do not** — proving each part needs its own read. Tests:
`tests/test_datasheet_recipe_extraction.py` (10 passed, all hermetic).

### Gaps / next
- **Live path is unmeasured.** `extract_recipe` with a real API call is never
  run in CI. *Next:* run it on one part, diff live read vs the hand read — this
  measures the actual extractor, not the agent proxy.
- **Corpus is 1 auto / 24 hand.** Scaling needs more parts through the
  blind-read → bind → grade loop (each new `*_build.py` + library entry).
- **No true ε.** c25 is a sibling, not a c23 gold; a hand-authored c23 gold
  would convert near-transfer agreement into a real error number.
- **Figure orientation** is not reported by the extractor; `verify_extraction`
  grid-searches rotation downstream but the initial read has no "which way is up."

---

## Stage 2 — Layout/placement scoring rules (the rubric)

**Status: placement tier complete & first-principles; copper tier mostly done;
calibration constants have geometry-derived defaults with gold fallbacks.**

### Where it is
- `authoring/recipes/datasheet_intent.py` (`score_datasheet_intent`) — the
  rubric. **Two tiers**: *placement* (scorable from poses alone, rotation- &
  position-invariant) and *copper* (needs vias/zones, marked `applicable=False`
  on placement-only boards so they aren't unfairly failed).
- `authoring/recipes/grader.py`, `placement_suite.py` (M1–M5 metrics),
  `authoring/pcb/footprint_geom.py` (IPC-derived pad/courtyard geometry).

### The checks (and what calibrates them)
| Archetype | Tier | τ type | Calibration |
|---|---|---|---|
| hot-loop inductance | placement | **first-principles** closed-form mounting L vs overshoot budget `L_max = ring·VIN·t_edge/I` | gold-independent; area-band fallback only when no electricals |
| companion proximity | placement | **geometry-derived** (courtyard floor + one-cap-body chain step + isolation relax) | gold-independent |
| side-of-IC | placement | octant match + adjacent half-credit | from `side_hint` |
| isolation | placement | physical pad↔pad clearance ramp | first-principles |
| placement-relation | placement | layer match (boot cap opposite side) | structural |
| via-stitch | copper | min-via threshold | structural |
| conductor sizing | copper | **IPC-2221** width vs stated current | first-principles |
| guard-ring | copper | placement-proxy adjacency | ring-zone check deferred |

The **class-2 circularity is closed** (per memory + code): every placement check
is now gold-independent (first-principles loop τ + proximity τ + side-octant
fix), so the rubric can grade a cold part without a reference board.

### Gaps / next
- **Guard-ring copper-tier ring-zone check** is a placement proxy only;
  faithful check needs zone emission + ring-finding.
- **Conditional antecedents** (`"split plane not needed if analog placed away"`)
  are parsed but not auto-graded in the scorer.
- **Fallback constants** (loop area band, chain-step, isolation-relax) still
  exist for when geometry/electricals are missing — not yet corpus-calibrated.
- **Only 3 trustworthy gold boards** (bq25622, tps25810, tps61235); the other
  ~14 corpus boards are auto-placed placeholders, not gradeable references.

---

## Stage 3 — Component placement

**Status: deterministic cascade + opt-in intent-objective hill-climb shipped;
intent objective beats HPWL on side-fidelity; route feedback is read-only.**

### Where it is
- `authoring/pcb/board_placer.py` — deterministic cascade (A anchor → B cluster
  → C intra-pack → D inter-arrange → E critical-snap → F legalize) + opt-in
  Pass G hill-climb. Three `refine_objective`s: `"hpwl"`, `"routability"`,
  `"intent"`.
- `authoring/pcb/intent_objective.py` — in-memory placement-tier objective
  (`build_intent_plan` from a `BoundRecipe`); cost = `1 − placement_score`.
  Resolves once at bind time; inner loop is pure arithmetic on candidate coords.
- `authoring/pcb/routability_oracle.py` — escape-deficit proxy (ρ≈−0.56 vs
  routed failure); `routability.py` — placer-internal keepout/via-keepout edge
  inflation driven by recipe `companions`/`keepout`/`side_hint`.
- `intent_gap_mm` selective-tightness concept: loosen only high-Z taps while
  keeping the hot loop tight (shipped on tps61235 per memory; not a general knob
  in code yet).

### Results
- `refine_objective="intent"` on bq25622: intent 0.723 **beats** hpwl 0.663;
  HPWL *degrades* side-fidelity 0.81→0.56 while intent improves it →0.88.
  Default remains byte-unchanged (opt-in).
- **Wired into the build path (2026-06-20).** `build_project(..., place_intent=True)`
  now builds the intent plan from the bound recipe and runs the placer's
  intent-refine, instead of the objective living only in `board_placer`. Measured
  a uniform lift across all three genuine recipes (placement_score):
  bq25622 0.738→0.791 (+0.053, side-of-IC flips satisfied), adp5052 0.716→0.743
  (+0.027), tps25810 0.961→0.965 (+0.004). Default (`place_intent=False`) stays
  byte-identical; regression `test_place_intent_lifts_placement_score` +
  solar_charger + bq genuine suites green.
- **Making it the default — NEGATIVE result (2026-06-21,
  `design/place_intent_default_finding_2026-06-21.md`).** Flipping the default
  regresses real quality the rubric is supposed to capture: a DRC clearance
  violation (intent-moved pad into a locked pour tie), datasheet-figure angle
  fidelity (3°→6°), and — the killer — **commutation-loop inductance** (bq
  32.5%→14.6%). A figure-anchor regularizer fixed DRC + figure + orientation but
  there is **no anchor weight that both protects the real hot loop and keeps a
  meaningful gain** (low → wrecks loop; high → no gain). The intent rubric is
  anti-correlated with the real loop in its "gain" regime.
- **RESOLVED → default flipped (2026-06-21).** Added a hard **real-loop gate**
  (`intent_loop_gate`: refine never raises hot-loop inductance above the seed,
  using the recipe-grader's `mounting_loop_inductance`, not the rubric). The gate
  protects the loop *independently*, so the figure-anchor (0.2) can fix
  figure+DRC while the loop stays safe — breaking the tension. `place_intent`
  default is now **True** (anchor 0.2 + loop gate). Measured: bq loop 32.5%→41.9%,
  score 0.738→0.758; adp 0.716→0.728; tps61235 fig 1.78°, DRC 0. Full
  recipe-build sweep + solar_charger: 263 passed, 0 failed. Pending: `@freerouting`
  routability capstones (placement shifted). See
  `design/place_intent_default_finding_2026-06-21.md`.

### Gaps / next
- **`intent_w_route` is net-negative** (measured): the route-seeking term on the
  intent objective hurts more than it helps — don't ship it on by default.
- **Rotation is fixed** (V1 keeps authored rotation); rotation hill-climb is V2.
- **Layer-aware legalization**: backside parts (BTST boot cap on B.Cu) are
  seeded but the legalizer push-apart isn't layer-aware.

---

## Stage 4 — Autorouting + routing tools

**Status: Freerouting headless is production; KRT is the diagnostic backend +
cooperative finisher; KRT completion-gap work largely NO-GO on current fixtures.**

### Where it is
- `kicad_mcp/autorouter/` — `orchestrator.py` (DSN export → backend → SES import
  → DRC delta), `freerouting.py` (headless JAR, Java 21+, load-bearing flags),
  `cooperative.py` (FR routes full board → KRT diagnoses residuals → KRT
  finishes congestion-class nets with FR copper locked), `routability.py` (KRT
  read-only diagnostic probe, ~1–2 s vs 15–30 s FR), `dsn*.py` (round-trip +
  SI-rule augmentation), `fixed_wiring.py` (stamp hot-loop force-path as locked).
- KRT submodule `references/KiCadRoutingTools` @ `silkroute` HEAD **`e012c11`**.
  Capabilities: per-net routing, guide-corridor, diff-pair, plane-stitch, and
  the key one — **`diagnose` (placement-bound vs congestion classification)**.
  KRT cannot cleanly route a whole board (`full_board: False`).

### Router quality (bq25622, measured)
- **Freerouting**: 1 unconnected (PMID-17) / 0 DRC — production router.
- **KRT**: 4 unconnected / 11 DRC but 15–30× faster — diagnostic + finisher, not
  production.

### What the KRT backlog settled (don't redo)
From `krt-next-kickoffs` worktree + `design/krt_improvements_kickoff_2026-06-15.md`:
- Shipped on KRT `silkroute`: dogbone fine-pitch fanout (#4), region-aware DRC
  enabler (#3), escape-scoped clearance (#2/#3), prune detector fix (#1),
  shove-lite (#5).
- **REFUTED / NO-GO**: push-and-shove on kit (pad-pitch-bound, not
  movable-copper-bound); cost-knob tuning on kit (byte-identical); MPS stub
  layer-swap (zero gain); kit placed-but-failed nets are congestion-bound.
- **shove-lite verdict**: mechanism works but win condition is narrow — at fat
  default rules the binding constraint is pad fields, not movable copper.

### Worktrees in flight
- `SilkRoute-krt-kickoff` (`krt-next-kickoffs`) — clean; 13 commits ahead of
  origin/main, all the T3a–T3d / KRT-pointer-bump experiments above.
- `.claude/worktrees/autorouter-bench` (main) — benchmark scratch; submodule not
  init'd, only `freerouting.log` untracked. Effectively idle.

### Gaps / next
- KRT's real value is **diagnosis feeding placement**, not completion — that's
  the unclosed loop (see below).
- Genuine completion gains need a **track-congested** fixture (movable-copper-
  bound), which the corpus doesn't yet have for SilkRoute boards; the stress
  corpus (`spirit_cm5`, `hackrf_one`, …) exists off-repo for KRT-side testing.
- Tier-1 KRT polish remaining: de-loop / self-intersection pass and the
  `/MA9`-over-VCC-plane via defect (takes interf_u to 0 DRC).

---

## The cross-stage gap (highest-leverage structural work)

**There is no closed placement↔routing loop.** Today:
1. `build_project` emits an unrouted board (placement done).
2. `autoroute` routes it.
3. If FR leaves placement-bound residuals, `cooperative_route` returns them in
   `needs_placement` — but **nothing re-runs the placer**. The agent must notice
   and manually re-place.

`grade_placement_fidelity` *can* call `diagnose_routability` (opt-in
`routability=True`), but it's a read-only score, not steering. There is no tool
that turns "net SDA is boxed by U3" into a placement delta.

This is the seam where the four stages stop being a pipeline and become four
tools a human chains by hand.

---

## Review instrument (shipped 2026-06-20)
Before iterating on any stage you must be able to *see* the board — the PCB analog
of the schematic render+eyeball loop CLAUDE.md mandates. `render_pcb(...,
crop=True, per_layer=True)` (already an MCP tool) emits a cropped composite plus
**one PNG per copper layer** (F.Cu / In*.Cu / B.Cu) — a routed-on-top net leaves
B.Cu empty, making the via story explicit. `kicad_mcp/scripts/review_board.py`
wraps it for one-command review: `--recipe bq25622` builds a placed board through
the pipeline (recipe→bind→place) then renders it, or pass a built `.kicad_pcb`
directly; output lands in a dated `renders/review/<label>/` with an `INDEX.md`.
Verified on the routed bq25622 (all 4 copper layers legible) and a freshly
placed bq25622. This is the instrument for reviewing P0's place/route output.

## Prioritized next steps

### P0 — Close the placement↔routing loop (the structural unlock)
### P0 — Close the placement↔routing loop (the structural unlock) ⟦⬜ STILL #1⟧
Make `diagnose_routability`'s placement-bound classification drive a placement
iteration: score a placement by `n_placement_bound`, and when residuals are
placement-bound, perturb the offending refs and re-probe (cheap: KRT probe is
1–2 s). This is the single change that turns the four stages into one pipeline.

**FIRST CLOSE LANDED (2026-06-21)** — `authoring/pcb/route_feedback.py`
(`refine_pcb_by_routability`) + `tests/test_route_feedback.py`. Greedy
hill-climb, accept gate = the real KRT probe key `(n_placement_bound,
unconnected_pads)`; file-level footprint moves on the emitted board (bare
re-emit doesn't reproduce the recipe-copper boxing); escalating step sizes
(0.5→1→2 mm). Measured on genuine bq25622: placement-bound **2→1** (SYS closed
by moving L1 +1 mm, KRT-validated), no hard DRC (cosmetic silk only). Residual
VPULL is a fine-pitch escape = router/fanout job, not placement. **Wired into
`build_project(..., route_feedback=True)`** (default off ⇒ byte-identical; runs
after emit, before via-stamps; delta under `result["layout_recipes"]
["route_feedback"]`). See `design/placement_routing_loop_p0_2026-06-21.md`.
**Next:** hard-DRC guard, rotation moves, validate more recipes.
*Design-only today (was "Phase 19 S3".)* **Reaffirmed 2026-06-21:** this == K3 in
the strategy doc, and it leans on `diagnose_routability` — the KRT capability the
routing arc validated as KRT's genuine value. It is the highest-leverage open
item; start here.

### P1 — Grow the auto-extracted recipe corpus + exercise the live path
- Run `extract_recipe` against the real API on ≥1 part; diff live vs hand read.
- Push 2–3 more no-gold parts through blind-read → bind → grade; each grows the
  corpus and stress-tests the binder on new package/config shapes.

### P2 — Recipe-aware routing
- Export recipe `keepout`/`side_hint`/hot-loop force-paths as KRT
  guide-corridors + locked copper so the router respects datasheet intent
  instead of rediscovering it.
### P2 — Recipe-aware routing ⟦⬜ next; == strategy K2⟧
- Export recipe `keepout`/`side_hint`/hot-loop force-paths as KRT
  guide-corridors + locked copper so the router respects datasheet intent
  instead of rediscovering it.
- **Reaffirmed 2026-06-21:** target **KRT's** `set_attraction_path`/obstacle map
  (FR only takes the generic DSN subset, and the routing arc showed FR is the
  bulk router while KRT owns the steered/escaped fine-pitch nets).

### P3 — Rubric completeness
- Copper-tier guard-ring ring-zone check; conditional-antecedent auto-grading;
  corpus-calibrate the fallback constants (or remove them once geometry/
  electricals coverage is universal).

### P3 — KRT polish (demand-driven)
- De-loop pass + `/MA9` via defect → interf_u 0 DRC. Only pursue push-and-shove
  again on a genuinely track-congested fixture.
### P3 — KRT polish (demand-driven) ⟦❌ WRONG TOOL — downgraded 2026-06-21⟧
- De-loop pass + `/MA9` via defect → interf_u 0 DRC. Only pursue push-and-shove
  again on a genuinely track-congested fixture.
- **Superseded:** KRT's DRC gap to FR (235 vs 17 real defects on kit_n3) is a
  routing-**completion** gap, not litter. A connectivity-gated dangling-via prune
  was built + tested and is net-neutral-to-harmful (85% of dangling vias are
  incomplete-route stubs; pruning trades via_dangling→track_dangling). Don't ship
  a repair pass as a quality fix. See `k4_k5_drc_repair_diagnosis_2026-06-20.md`.

---

## Branch / worktree map (as of 2026-06-20)
- `phase19-krt-closure-kickoff` (this checkout, HEAD `e334ead`) — datasheet-intent
  + extraction + KRT pointer; **unpushed beyond origin**. The PCB pipeline lives here.
- `SilkRoute-krt-kickoff` / `krt-next-kickoffs` — KRT experiment results (NO-GOs).
- `feat/cross-net-power-symbol-gate` (PR SR-71), `greenfield-sch-motifs`,
  `sch-gd-streamline-phase0` — **schematic** generation/legibility work, a
  separate parallel thread (not this PCB pipeline).
- KRT submodule: `silkroute` @ `e012c11`.
