# sch_gd — Status & Orchestration Analysis

**Date:** 2026-05-26
**Branch:** `schematic-gd` (additive; `sch/` production path untouched by default)
**Purpose:** Honest status of the schematic-generation redesign, and a root-cause
analysis of the *"1 step forward, a couple steps back"* pattern — **which modules
are the problem, and how the orchestration causes it.**

---

## 1. What the redesign achieves (verified)

The new `sch_gd` package runs end-to-end on real specs and **self-emits valid
KiCad schematics**:

- **8/8 hand-authored fixtures are ERC error-clean** (warnings are the expected
  `isolated_pin_label` + cosmetic generic-symbol kinds).
- **Deterministic** — identical placement + net-render across `PYTHONHASHSEED`
  (guarded by a subprocess test).
- Placement broadly tracks the references: subsystems grouped + separated,
  decouplers at their pins, sheet-centered, sparse label/power-dominated wiring.
- A **diagnostics layer** records every threshold decision + fragile/anomaly
  surfacing; the **evaluation gate** is self-emit → `kicad-cli sch erc` → render →
  eyeball vs `hand_wired.png`.

This is real: the architecture (4 layers + glue + diagnostics + templates +
serializer) is built, tested (56 sch_gd tests), and the solar_charger regression
on the production path still passes.

**But** per-fixture *visual* quality is plateauing, and the development has shown a
distinct churn pattern. That pattern — not any single fixture — is the subject of
the rest of this doc.

---

## 2. The "1 forward, a couple back" — incident log (this session)

Each row: a fix landed, and what it broke or exposed.

| Fix (forward) | Regression/exposure (back) | Class |
|---|---|---|
| Step-5 oscillator template | template ran *before* recenter/snap → chip moved → crystal `pin_not_connected` | **orchestration order** |
| Whitespace + sheet-centering | lex tuple shifted → 2 fixture tests failed; net_render flipped | **metric ≠ goal** |
| Router own-body (pin-tip registration) | made scoring faithful → **exposed hidden LETHAL foreign-pin shorts** | **no occupancy model** (latent) |
| Naive power-symbol stub | opposing VCC/GND stubs collided → **GND/VCC short** | **no occupancy model** |
| Keepout-aware power placement | short **flickered** by hash seed | **nondeterminism (reused module)** |
| Determinism fix (global) | solar `charger_and_usb_pd` **0→7 LETHAL** → forced opt-in flag | **shared-module coupling** |
| Power-rail routing | **GND/VCC short again (3rd time)** on dense pin-columns → scoped down | **no occupancy model** |
| Decoupler determinism (stable_order) | `dual_ldo` caps now stack tightly (5 mm sibling gap) | **emergent from stage interaction** |

Four distinct failure *classes* recur. They are not bad luck — they are
structural. Sections 3–4 name the modules.

---

## 3. Root cause: the orchestration, not the algorithms

### 3a. The pipeline is a long mutating sequence over shared state — and execution order ≠ layer order

`glue.run_on_spec` runs, in this actual order:

```
Step 8 group → Step 6 place(seed) → block-pack → grid-snap → Step 5 templates
→ Step 4 classify(wire/label) → Step 7 route → complete-geometry(power-rail,
keepout-power, no-connects) → Step 2 legibility → (serialize)
```

Two problems:

1. **The layer numbers are not the execution order.** "Step 5 templates" runs
   *after* "Step 6 placement" and the snap; "Step 4 classify" runs after Step 7's
   pre-reqs. The clean L3→L2→L1→L0 story in the README is *not* how the glue
   executes. The real dataflow is a bespoke 10-stage sequence.
2. **Every stage mutates shared state in place** — `parts[ref].at_mm` and the
   single `geometry` object are rewritten by place → pack → snap → templates.
   Each later stage assumes the exact output of the earlier one. This is why
   ordering bugs recur (template-before-snap moved the chip out from under the
   template's wires). There is **no immutable hand-off** between stages, so a
   reorder silently changes behavior with no contract to catch it.

**The glue is the problem module.** It's ~700 lines doing grouping seeding, block
packing, recentering, grid-snapping, template application, classification,
routing, power-rail grouping, keepout power placement, no-connect synthesis, and
scoring — all mutating `parts`/`geometry`. The "layers" (`layer1_geometry`,
`layer2_templates`, …) are clean and tested *in isolation*, but the glue
**re-orchestrates them in an order they don't enforce**, and adds substantial
logic of its own (power-rail, keepout, packing) that lives nowhere else.

### 3b. The recurring GND/VCC short: there is no single occupancy/connectivity model

The short appeared **three times** (naive stub, keepout placement, power-rail),
each from a *different* stage, because **each stage re-derives "what occupies
space / what connects to what" ad hoc**:

- the router has its own obstacle list (bodies + foreign-pin keepouts);
- `_place_power_keepout` has its own footprint + placed-pin/stub tracking;
- power-rail routing reuses the router but the *keepout* step doesn't know about
  the rail wires it drew.

So a power symbol can be placed clear of bodies and other *symbols*, yet its stub
lands on a rail *wire* of another net → bridge. No stage has the *whole* picture.

Contrast the production path: `build_sch` funnels **everything** (bodies, pin
tips, labels, wires, power symbols) into **one `ObstaclePool`**, and collision +
placement decisions query that single source of truth. `sch_gd` has an
`ObstaclePool` adapter *only for final scoring* — placement/emit decisions don't
use it. That asymmetry is the bug generator: we keep re-implementing partial
collision logic and missing cases.

### 3c. Reuse of production modules carries hidden assumptions → coupling

`sch_gd` reuses production `sch/*` modules heavily (good for not-forking), but two
bit us:

- **`decoupler_snap._resolve_consumer`** returned the "first" subsystem-mate in
  *set* order → hash-nondeterministic. Fixing it globally regressed solar
  (`build_sch`'s dense layouts are tuned against that accidental order) → we added
  an opt-in `stable_order` flag. So `sch_gd` and `build_sch` now share a module
  but need *different* behavior from it.
- **`boundary_score`** names bodies by lib_id, not ref — so the net-aware
  whitespace term couldn't run on it; the glue's ref-keyed adapter exists only
  because the shared module wasn't built for this use.

Pattern: **shared mutable production modules tuned against `build_sch`'s
particular (sometimes accidental) behavior resist reuse** — every "fix for
sch_gd" risks a "regression for build_sch," mediated only by the solar test.

### 3d. The score doesn't measure the goal

`boundary_score`'s lex tuple is the machine signal, but it is **blind to
legibility** (it measures ~24 collision/overlap kinds, none of which is
"pins/labels visually crowded"). Repeatedly: lex tuple `(0,0,…)` while the render
is a pile (four_sided), or a whitespace change that *improved the render* shifted
the lex tuple and **failed tests**. We are optimizing/gating on a proxy that
doesn't track the objective, so "forward" on the metric and "back" on the eye
(and vice-versa) are *expected*, not surprising.

---

## 4. Module-by-module assessment

**Solid (isolated, tested, low-churn):**
- `ir.py` — the data contract. Clean.
- `layer0_invariants/{invariants,gate,legibility}` — gate/score split is sound.
- `layer1_geometry/wire_label.py` — pure, deterministic, well-tested.
- `layer1_geometry/placement.py` (`solve_layout`) — pure IPSep-CoLa core, deterministic.
- `layer1_geometry/routing.py` — pluggable routers, pure, tested.
- `layer2_templates/{primitive,oscillator}` — recognize-then-draw, reuse-based.
- `diagnostics.py` — the observability layer; consistently useful.
- `serialize.py` — Geometry→.kicad_sch; the artifact-maker.

**Problematic (the churn lives here):**
- **`glue.py`** — the orchestration bottleneck (§3a). Too much logic, mutating
  shared state in a bespoke order. Power-rail + keepout-power + block-pack +
  snap + recenter all live here as inline passes, not isolated/tested units.
  *Every* incident in §2 touched the glue's ordering or its inline collision logic.
- **Power-symbol/rail placement** (currently inside the glue) — the GND/VCC-short
  factory (§3b). Needs a single occupancy model, not per-stage ad hoc checks.

**Coupling hazards (shared with `build_sch`):**
- `decoupler_snap` (hash-order + build_sch tuning), `boundary_score` (lib_id
  naming, legibility-blind). Reused but not designed for this consumer.

---

## 5. Recommendations (structural, not more per-fixture polish)

In rough priority. These target the *bug generators*, not individual renders.

1. **Make the orchestration an explicit, immutable-hand-off pipeline.** Replace
   the in-place-mutating 10-stage glue with stages that each take an input state
   and *return* a new one (`PlacementResult → GeometryDraft → …`). The order
   becomes a contract; reorders fail loudly; each stage is independently testable.
   This directly kills the §3a class (the most frequent).

2. **One occupancy model for placement + emit.** Build the `ObstaclePool` (or an
   equivalent) *during* placement/emit, not just for final scoring, and route the
   power-symbol/rail/keepout decisions through it. Every "X lands on Y" check
   queries one source. This kills the §3b class (the GND/VCC short, 3× so far).

3. **Stop sharing tuned production modules for divergent needs.** For
   `_resolve_consumer`-style helpers, either (a) fork a small deterministic
   `sch_gd`-owned version, or (b) keep the opt-in-flag pattern but document the
   contract. Reduces the §3c coupling (solar-regression roulette).

4. **Add a legibility metric the gate can use.** A cheap "pin/label crowding"
   term (e.g., count label/symbol glyph-bbox overlaps with bodies and each other)
   so the machine signal correlates with the eye. Until then, *the render is the
   only truth* and every numeric "win" must be eyeballed (§3d).

5. **Only then** resume cosmetic items (cap sibling-gap, dense IC power columns,
   label placement) — on top of a pipeline that doesn't regress when poked.

---

## 6. Decisions for you (RF/PCB + product owner)

- **Refactor vs. ship-as-is:** Is the goal a *robust* generator (do #1–#2 — a
  real refactor of the glue + occupancy model, ~a focused arc) or a
  *demonstrator* (freeze sch_gd at "ERC-clean, deterministic, decent placement"
  and move to integration)? The churn says: more per-fixture polish on the
  current glue will keep costing a step back per step forward.
- **Integration timing:** `sch_gd` is additive and `build_sch` is untouched. Do
  we wire `sch_gd` into `build_project` behind a flag now (real-usage feedback),
  or after the refactor?
- **Where "good enough" is:** the references accept 2–4 HARDs for tight
  clustering (per project memory). Should the gate target *match-the-reference*
  (HARDs OK) rather than *zero-everything*? That reframes several "regressions"
  as non-issues.
- **The genuinely-hard, possibly-out-of-scope items:** legible label placement is
  unsolved in the literature (per the Phase-1 review); the 3-pin all-power LDO is
  physically tight. Are these worth bounded effort, or accept-and-document?

---

## Appendix — commit trail (this session, branch `schematic-gd`)

`72242b9` plan · `3a5360b` scaffold · `f2204d1` S1-2 · `9b5ff0f` S3 ·
`cafa01b` S4+diagnostics · `b9ee160` S6-7 · `e824665` glue+sweep · `d707ba1` S8 ·
`ca219e2` router own-body · `645f866` settle+label-fallback · `c5aa19a` S5 ·
`15e1b40` serializer · `d46b5b9` S5b decoupler · `072842e` ERC 8/8 ·
`55c6cb6` legibility · `56d1284` band-gap · `b4defb4` power text · `1c561f9`
keepout power · `a5d68c4` determinism · `cbac75c` power-rail.
