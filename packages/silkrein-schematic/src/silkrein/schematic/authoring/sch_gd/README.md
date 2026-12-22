# sch_gd — graph-drawing schematic generation (redesign scaffold)

This package is the **parallel, additive** re-architecture of schematic
generation. The existing emitter (`authoring/sch_writer.py` + `authoring/sch/*`)
remains the production path and is **maintained, imported, and wrapped here —
never forked**. Nothing in `sch/` is modified by adding this package.

Full rationale, literature synthesis, and migration plan:
**`design/schematic_redesign_plan_2026-05-25.md`**.

## The four-layer split

```
 spec (CircuitSpec)
   │
   ▼  Layer 3 — JUDGMENT  (layer3_judgment/)      LLM-eligible
   │    grouping → blocks; flow intent; sheets
   │    OUT: LayoutPlan (IR — constraints + block tree, NOT geometry)
   ▼  Layer 2 — TEMPLATES (layer2_templates/)     deterministic per match
   │    Primitive.detect → Primitive.emit (recognize-then-draw)
   │    OUT: placed LocalLayout instances + residual graph + handled nets/pins
   ▼  Layer 1 — GEOMETRY  (layer1_geometry/)      clean-math
   │    constrained placement · wire-vs-label · orthogonal/bend-min routing
   │    OUT: full Geometry (coords, wires, labels)
   ▼  Layer 0 — INVARIANTS (layer0_invariants/)   pure binary gate
        validate_invariants() = LETHAL+HARD only (pass/fail)
        legibility_score()    = SOFT/COSMETIC + flow + whitespace (preference)
```

**The one rule:** Layer 0 separates the binary correctness gate from the taste
score. The current production accept key `(lex_tuple, HPWL)`
(`sch/cluster_autoplacer.py:149`) fuses them, and `boundary_score` has no
anti-compaction / flow / whitespace term — that is the mechanical root cause of
over-compaction. `legibility_score` is where flow-alignment and whitespace terms
go; HPWL is demoted to (at most) a small regularizer.

## What is real vs. stubbed (scaffold status)

| Module | Status |
|---|---|
| `ir.py` | **real** — the cross-layer data contract |
| `layer0_invariants/invariants.py` | **real** — wraps `BoundaryScore` (LETHAL+HARD gate) |
| `layer0_invariants/gate.py` | **real** — `is_better` accept criterion replacing `(lex, HPWL)` (Step 1) |
| `layer0_invariants/legibility.py` | **real** — SOFT/COSMETIC active; whitespace + flow implemented but **gated (weight 0)** pending calibration (Step 2 — see finding below) |
| `layer2_templates/primitive.py` | **real** — `Primitive` Protocol + registry |
| `layer1_geometry/wire_label.py` | **real** — unified wire-vs-label cost model (Step 4); reuses the Step-3 `cross_cluster` predicate; diagnostics-instrumented |
| `layer1_geometry/placement.py` | **real core** — pure-Python IPSep-CoLa `solve_layout` (Step 6: springs + flow/non-overlap projection); `place_residual` adapter pending size-from-catalog glue |
| `layer1_geometry/routing.py` | **real** — pluggable `Router` (Step 7): `LRouter` + `BendMinRouter`, `make_router(strategy)` to A/B; `route_nets` adapter pending pin-coord glue |
| `diagnostics.py` | **real** — the "second system": decision tracer + fragility/anomaly diagnosis (see below) |
| `glue.py` | **real (v1)** — `run_on_spec`: parse → catalog → grouping → place → classify → route → Geometry → light pool adapter + score. Runs the layers end-to-end on a real spec; diagnostics-instrumented. `use_plan` toggles Step-8 grouping for A/B. |
| `layer3_judgment/grouping.py` | **real** — `build_layout_plan` (Step 8): blocks from subsystem hints (Louvain fallback) + block order; flow constraints emitted where derivable |
| `layer2_templates/{primitive,oscillator}.py` | **real** — `Primitive` protocol + `TemplateContext` + `apply_templates` runner; `OscillatorPrimitive` wraps the proven `sch/oscillator_template` (Step 5) |
| `layer2_templates/decoupler.py` | **real** — `DecouplerPrimitive` (Step 5b): places each bypass cap at its power pin (GND down), wrapping the production `decoupler_snap` (pin-aware K11 + orientation) |
| `pipeline.py` | **real** — `generate` delegates to `glue.run_on_spec` (the runnable path) |
| `serialize.py` | **real** — `Geometry → .kicad_sch` (the new pipeline's OWN wires/labels/power); reuses `sch/emit.py` + the catalog; grid-snapped + PWR_FLAGs for ERC |

### The evaluation gate (the development standard)

The serializer is the key moment: it turns the pipeline from "scores a number" into
"produces a verifiable artifact". **The gate, run after every phase:
self-emit → `kicad-cli sch erc` → render PNG → eyeball vs `hand_wired.png`.** None
of the three is skippable (this is the CLAUDE.md build→ERC→render loop, which the
pipeline couldn't satisfy before). Per-phase standard: placement → `body_overlap=0` +
parts grouped/spread; templates → motif canonical; wire/label → mix ≈ reference;
routing → ERC-clean (no shorts); **emit → ERC-clean + renders + matches the Geometry.**

Self-emit (`scripts/render_sch_gd.py --self-emit`): **8/8 fixtures ERC ERROR-clean
(0 errors).** Remaining warnings are expected/cosmetic: `isolated_pin_label` on
interface pins (CLAUDE.md says expected), `lib_symbol_issues` + `pin_to_pin` from
generated generic symbols' `unspecified` pin types. Two error fixes got from 6/8→8/8:
(1) a single-pin net (`V_IN`→[Rin.1]) can't be a wire → classify `fanout<2 → label`,
so the pin becomes a named node instead of floating (`pin_not_connected`); (2) skip the
PWR_FLAG on a power net already driven by a `power_out` pin (BQ25622's GND pin is
declared `power_out`) — a flag there was a second driver (`pin_to_pin` conflict).
Notably the self-emitted wiring is SPARSE (power symbols + labels dominate) — confirming
the earlier "too much wiring" was `build_sch`'s emission, not the pipeline. Grid-snapping
to 1.27 mm was required (ERC endpoint_off_grid), matching the literature's "snap to grid".

Run the sample-problem harness: `python scripts/run_sch_gd_pipeline.py [--router bendmin|lroute] [--verbose] [--save]`.

### First sample-problem run (2026-05-26) — findings

Ran all 7 hand-authored fixtures through the glue. What it told us:

- **✅ Net-aware whitespace validated.** `ws_net ≈ 0` on every tight fixture while
  `ws_glob` is up to 3.7 — confirming the Step-2 model: these designs are
  legitimately tight (related parts), and the relatedness-guard correctly doesn't
  penalize them. (It works because the glue's pool adapter names bodies by *ref*,
  which the legacy pool couldn't.)
- **⚠ Tuning — placement leaves residual overlaps** (e.g. bq25622: 4 body pairs).
  The spring step re-pulls connected parts inside the non-overlap pad each
  iteration. Needs: a final hard non-overlap pass, larger `ideal_mm`, or damping.
- **⚠ Router self-crossing.** `wire_through_body` is inflated because `glue` gives
  the router obstacles *excluding the net's own member bodies*, so a route can cut
  through its own parts. Needs pin-aware own-body handling (exclude only the pin
  vicinity, like the legacy `endpoint_pads`).
- **➕ Another module IS needed (Step 8).** With springs+non-overlap only (no flow
  constraints, no subsystem separation) placement is cramped → `cluster_bbox_overlap`
  + 12 `wire_through_body` + 4 `cross_cluster_wire` on bq25622. Grouping + flow
  constraints (Step 8) are required to give placement the structure that makes
  routing feasible.
- **ℹ Router A/B inconclusive on this corpus.** `bendmin` and `lroute` produced
  identical totals (28 bends) — these designs are too simple to differentiate the
  strategies; need denser designs / obstacle-forced detours to see a difference.

### Step 8 result (grouping landed) — `--no-plan` vs default A/B

Grouping + per-block band seeding improves every **multi-subsystem** fixture and
never regresses (HARD lex tuple): bq25622 18→10, signal_bus 4→1, dual_ldo 7→5.
**Single-block** fixtures are kept on their spec seeds (band-seeding one block
would only discard good positions and can't reconstruct motif geometry), so they
tie — their residual HARD is the router-own-body issue + the oscillator motif,
i.e. Step-5 (templates) + the routing tuning, NOT grouping. Net: the judgment
layer does its job (separate subsystems); remaining single-block quality is the
next two items' responsibility.

### Router own-body tuning (2026-05-26) — two coupled fixes

The first run's inflated `wire_through_body` was diagnosed to TWO causes, both
fixed:

1. **Adapter faithfulness (pin tips).** `boundary_score` already exempts a wire
   that crosses a body when an endpoint is *that body's own pin* (`_wire_is_body_stub`)
   — but the exemption needs `PIN_TIP` obstacles, which the glue adapter wasn't
   registering. Registering net-pin tips fixed the mis-count AND made scoring
   faithful, which **exposed previously-hidden LETHAL `wire_through_foreign_pin`
   shorts** (routes raking foreign pins).
2. **Foreign-pin keepout.** The router now treats every non-own-net pin tip as a
   small keepout (`_PIN_KEEPOUT_MM = 1.0`), steering wires off foreign pin lines.
   Toggle with `run_on_spec(avoid_foreign_pins=…)` / `--no-foreign-pin-keepout`.

A/B under faithful scoring (LETHAL, HARD):
- hand-authored 8: keepout OFF (21, 9) → ON **(1, 11)**; 4 fixtures reach (0, 0).
- broader corpus (45 specs, 0 errors): OFF (59, 10) → ON **(3, 9)**; one residual
  (`C_two_ics_long_net` — a channel-starved long net that wants a label / better
  placement).

Residual LETHAL/HARD now concentrate in the dense (bq25622) and motif (crystal_
rotated oscillator) cases → the placement-overlap tuning + Step-5 templates.

### Placement-settle + label-fallback (2026-05-26) — LETHAL → 0

Two more tunings, both landed:

1. **Placement final-overlap pass.** The per-iteration spring step kept re-pulling
   connected parts back inside the pad, so `solve_layout` left residual overlaps.
   Added a springs-off settle loop (`settle_iters`) that runs non-overlap projection
   to convergence — non-overlap is a hard constraint, so it wins last. Result:
   **`body_overlap` = 0** across the corpus (no actual part collisions).
2. **Label-fallback for unroutable nets.** If the router finds no clean path for a
   net (any segment not clear), the glue now re-renders it as a **label** instead of
   emitting a body-crossing / foreign-pin-shorting wire (router-driven "give up to
   label", replacing the legacy length bail). Recorded as `label_fallback_unroutable`.

Combined corpus result (LETHAL, HARD): hand-authored 8 → **(0, 9)**; broader 45 →
**(0, 9)** — **zero LETHAL everywhere**. Residual HARD is now `cluster_bbox_overlap`
(3, a grouping band-gap refinement), `wire_through_body` (4, mostly the crystal_rotated
oscillator → Step 5), and `cross_cluster_wire` (2). 4 hand fixtures are fully (0, 0).

### Step 5 result (oscillator template) — hand-authored HARD 9 → 6

`OscillatorPrimitive` (Layer 2, post-placement) re-places the crystal + load caps in
canonical arrangement at the chip's OSC pins and draws the XTAL nets verbatim,
marking them handled so the generic router skips them. Toggle: `use_templates`.
Effect: `crystal_load_caps` (0,0,0,4)→**(0,0,0,0)** and `crystal_rotated`
(0,3,2,2)→**(0,0,0,0)** — the 3 oscillator `wire_through_body` HARDs cleared.
Now **5/8 hand fixtures are fully (0,0) LETHAL+HARD**; residual HARD = `cluster_bbox_overlap`
(3) + `cross_cluster_wire` (2) + 1 — i.e. the grouping band-gap + wire/label follow-ups.

### Legibility: pin/label-aware spacing + sheet-centering (2026-05-26)

Rendering the placements (see `scripts/render_sch_gd.py`) showed the lex tuple lies about
legibility: `four_sided_chip` scored (0,0,0,0) but rendered as a pile of overlapping
pins/labels, and dense layouts clipped off the top-left. Two fixes, both reusing existing
infra:

- **Whitespace = pin/label-aware spacing.** Placement now spaces parts by
  `keepout.label_aware_half_extents` (body ∪ pin tips, + label allowance) instead of the
  raw body bbox, so the non-overlap projection reserves room for the glyphs each part
  actually draws. (`ref_bboxes` stays the real body for scoring.) The scoring-only
  legibility whitespace term doesn't move a single-solve placement — this does.
- **Sheet-centering.** Post-placement the whole layout (parts + template wires) is
  translated onto the usable-page center via `placement.sheet.sheet_geometry_for` (the
  existing A4/A3/A2 paper geometry) — fixing the off-page clipping.

Effect: renders are legible — caps/resistors spread around the MCU, dense designs centered
with readable pins/values. Corpus HARD also improved 6 → 3 (more breathing room → fewer
crossings). NOTE the rendered *wiring* is still `build_sch`'s (the new pipeline's placement
emitted by the existing writer); a true Geometry→.kicad_sch serializer is the remaining
piece. Residual: MCU symbols with many pins are intrinsically dense; grouping band-gap now
interacts with the wider spacing (a follow-up).

### The diagnostics "second system"

`diagnostics.py` is the companion observability layer: any threshold/taste decision
can emit a `DecisionRecord` (component, subject, decision, rule, features, rationale,
and per-threshold margins) into an optional `Diagnostics` recorder. It's a no-op when
not passed, so it never changes behavior. When output is "almost right":
`diag.explain(net)` shows why one net was classified as it was; `diag.anomalies()`
surfaces *fragile* decisions (a feature within a small margin of the threshold that
flipped it) — the prime suspects; `diag.report()` dumps it all. Step 4's `classify_net`
is the first consumer; later steps wire in the same recorder.

### Step 1–2 finding (2026-05-25 corpus comparison)

Two results from comparing `legibility_score` across the 7 hand-authored
fixtures (hand_wired vs autoplaced):

1. **A *global* anti-compaction term is the wrong model.** The hand-authored
   references are intentionally ~4× tighter than the autoplacer — good
   schematics cluster *net-related* parts tightly. So tightness per se is not
   the defect; cramming *unrelated* parts (no shared net) is. The whitespace
   term is therefore relatedness-guarded.
2. **Net-aware whitespace needs ref→body identity that `ObstaclePool` lacks** —
   it names bodies by lib_id (`Device:C`), not ref (`C1`). The redesign's
   ref-keyed `Geometry` IR is what *enables* this term; the legacy pool
   structurally can't. Hence whitespace/flow ship implemented + unit-tested but
   weight 0 until the Layer-1 `Geometry` path (ref-tagged bodies) feeds them and
   the weights are calibrated against the corpus.

## Migration steps (from the design doc Part 4)

Each TODO in this package is tagged `TODO(stepN)`:

1. **Step 1** — split correctness from taste in the score *(Layer 0 — done in scaffold form)*.
2. **Step 2** — add anti-compaction + flow terms to `legibility_score`; demote HPWL.
3. **Step 3** — unify the two cross-cluster-wire definitions.
4. **Step 4** — unified pre-classification wire-vs-label cost model (`layer1_geometry/wire_label.py`). **DONE** + diagnostics-instrumented.
5. **Step 5** — `Primitive` protocol + `apply_templates`; `OscillatorPrimitive` (wraps `sch/oscillator_template`). **DONE**.
5b. **Step 5b** — `DecouplerPrimitive` (wraps `decoupler_snap`): bypass caps placed at their power pin in a row, GND down. **DONE** — mcu_quad caps now render as a tidy VDD-top/GND-down row; ERC unchanged (6/8 clean).

### Determinism + power-rail routing (2026-05-26)

- **Determinism (done):** `decoupler_snap._resolve_consumer` returned the "first"
  subsystem-mate in SET order → layout depended on `PYTHONHASHSEED`. Added an opt-in
  `stable_order` flag (net-node order); sch_gd uses it. build_sch keeps its tuned
  behavior (a global switch regressed solar `charger_and_usb_pd` 0→7 LETHAL). All 8
  fixtures now produce identical placement + net_render across seeds (subprocess test).
- **Power-rail routing (conservative):** a power net's pins are locality-clustered;
  a clean 2-pin pair on distinct parts (cap↔consumer) is railed with one wire + one
  symbol at the most-open pin. Railing 3+ pins / a multi-pin IC's own column bridges
  nets (GND/VCC short), so those stay per-pin keepout symbols. 10 rails, ERC-clean.
  Modest visual gain; the dense small-part case (3-pin LDO) and full IC-column rails
  need the production keepout/cell-claim machinery (follow-up).

### Grouping band-gap + power-symbol notes (2026-05-26)

- **Band-gap DONE**: a post-placement block-packing pass tiles subsystem blocks
  left-to-right with a 20 mm gap, so the drawn subsystem rectangles no longer
  overlap (dual_ldo's two boxes are now cleanly separated). Only x-origins shift;
  intra-block layout is preserved.
- **Power-symbol-vs-body overlap (partial)**: power symbols now send their Value
  text along the pin's real outward direction (away from the body). A naive
  "stub the symbol off the pin" attempt was REVERTED — opposing stubs from
  adjacent VCC/GND pins collided into a GND/VCC short. Fully de-overlapping power
  symbols (esp. all-power small parts like a 3-pin LDO at 2.54 mm pitch) needs
  keepout-aware power placement (a collision search, as `build_sch` has) — a
  follow-up. 8/8 ERC error-clean and deterministic (verified across hash seeds).
6. **Step 6** — constrained placement. **DONE**: pure-Python IPSep-CoLa `solve_layout` (decided Open Q4). Core done + tested; graph/catalog wiring is glue.
7. **Step 7** — orthogonal routing. **DONE**: pluggable `Router` — bend-minimal primary + L-router, `make_router` to experiment (decided Open Q5). Core done + tested; pin-coord wiring is glue.
8. **Step 8** — formalize `LayoutPlan` IR + Layer-3 boundary; optional LLM grouping (`layer3_judgment/`).

⚑ = needs a maintainer decision before implementation (see design doc Part 5 — Open Questions).

## How to develop here

Run the scaffold import/contract tests:

```
pytest kicad_mcp/tests/test_sch_gd_scaffold.py -q
```

Fill a stub, flip its test from `xfail` to a real assertion, and validate
against `tests/datasets/hand_authored_references/` + the solar_charger
regression before merging back toward `main`.
