# Datasheet intent rubric — scoring a layout against the guidelines, not the example figure

**Written 2026-06-16.** Companion to
`design/strategic_via_stamping_scoping_2026-06-16.md` (§0.5 established that the
layout considerations are spliced from the datasheet **text + figure**). This doc
scopes the harder follow-on the user raised: **how to construct a scoring rubric,
per datasheet, from the guidelines** — and why that must grade *intent*, not
matchup to the example layout.

## 1. The problem with matchup

Today's datasheet grading has two modes:
- **Matchup to the example layout** — `grade_datasheet_placement` (the D1
  angle-oracle: each companion's angle vs the figure) and
  `grade_placement_fidelity` (pose fidelity). 
- **A few intent checks already** — `grade_strategic_completeness` (E6: is the
  strategic copper present?), `_loop_area_mm2` (hot-loop area),
  `_grade_routability_axis` (does it route?), `grade_side_fidelity` (coarse side).

> **User, 2026-06-16:** "Matchup to the example layout is good — but **brittle**
> because different designs will have different PCB layer geometry. **Intent is
> more important.**"

The example layout in a datasheet is **one realization** on **one board** (its
outline, layer count, pin geometry, part set). A real design differs on all of
those, so the figure's absolute angles/positions don't transfer — the angle
oracle "lies" (memory `dont_trust_lex_tuple_alone`, the "D1 metric lies"
verdict). What *does* transfer is the **intent** behind each guideline: *minimize
the SW/PGND loop*, *via SW to an inner layer*, *keep I2C off the SW node*. Grade
that.

## 2. Reframe: guideline → intent → geometry-robust check

Each numbered §-layout guideline (provenance from the scoping doc §0.5) expresses
an intent that is checkable as a **parametric predicate on the candidate layout,
independent of absolute coordinates**. The rubric is the set of those predicates;
the score is per-guideline satisfaction (a signed margin), weighted by
criticality. Robustness comes from scoring a **relation or quantity** (area,
count, clearance, width, layer-presence) rather than a pose.

A corollary that makes this *correct*, not just robust: a 2-layer board simply
**fails / N/As** the inner-layer archetypes — which is the right verdict (the
design doesn't realize that intent / can't), not a brittle coordinate mismatch.

## 3. Check archetypes — the reusable core

A small archetype set covers the guidelines across the three parts we have
(BQ25622 §11, TPS61235 §layout, TPS25810 §10). Each guideline binds to an
archetype + a threshold derived from the **part's electricals / board design
rules — never the figure**:

| Archetype | Intent | Geometry-robust metric | Existing primitive |
|---|---|---|---|
| **Loop minimization** | small hot / commutation loop | enclosed loop area mm² of [cap pad → pin → return] | `_loop_area_mm2` ✅ |
| **Layer assignment** | net on inner / back layer | net has copper on the named layer-class | `_copper_layer_count`, `_zones` |
| **Via stitching** | low-R/L transition or return | #vias on net within a region ≥ N | `_parse_vias_by_net` ✅ |
| **Isolation / keepout** | aggressor away from victim | min clearance(aggr, victim) ≥ τ | keepout spec exists; metric new |
| **Conductor sizing** | IR-drop / ≥2× load current | trace width ≥ width(I_load) | current→width rule exists |
| **Placement relation** | side / proximity / opposite-side | side-of-IC octant, max-dist, layer-side | `grade_side_fidelity` (coarse) |
| **Length / pair match** | matched CC / diff pair | \|len(A) − len(B)\| ≤ τ | new |
| **Conditional** | "X not required if Y" | evaluate Y → item required or N/A | new (mini predicate) |

These recur: **loop minimization** appears in all three (BQ bypass loop,
TPS61235 output-cap loop, TPS25810 input-cap loop); **conductor sizing** ("wide +
short, ≥2× current") in all three. So the archetype layer is genuinely shared;
only the *bindings + thresholds* are per-datasheet.

## 4. Per-datasheet rubric assembly — worked for BQ25622

Bind each §11 guideline (provenance + quote from scoping §0.5) to an archetype,
threshold, and weight:

| Guideline (provenance) | Archetype(s) | Check | Weight |
|---|---|---|---|
| minimize bypass/PMID/SYS loop | Loop | hot-loop area ≤ floor τ_A | **high** |
| SW via'd to a second internal layer, wide trace, multi-via | Layer + Via + Sizing | SW copper on ≥1 inner layer ∧ ≥2 F→inner vias ∧ w ≥ 0.4 mm | **high** |
| caps' GND returns to IC GND via multiple vias under the IC | Via (+ Loop) | ≥3 GND vias inside IC courtyard on the inner GND plane | **high** |
| BTST cap opposite side, vias to BTST + SW | Placement + Via | BTST on B.Cu ∧ vias to BTST and SW | med |
| I2C SDA/SCL routed away from SW node | Isolation | clearance(SW, SDA/SCL copper) ≥ τ | med |
| separate analog GND not required *if* parts placed away | Conditional | evaluate antecedent; item N/A when satisfied | low |
| wide + short power traces ≥ 2× current | Sizing | width(VBUS/SYS/PMID/BAT) ≥ width(I) | med |

`score = Σ wᵢ · satisfyᵢ`, each `satisfyᵢ ∈ [0,1]` as a **margin** (how far inside
the intent), reported **per item** so a failure is legible, not a scalar
(`debug_output_early_phase`). The rubric carries each item's datasheet text quote
(auditable, per §0.5).

## 5. What changes in the grading architecture

- **Demote matchup to a weak tiebreak (or drop it).** The angle-oracle /
  placement-fidelity become at most a cheap sanity proxy, never the bar. Keep one
  *coarse* geometry-robust matchup — `grade_side_fidelity` (which *side* of the
  IC, not the exact angle) — because "right side, wrong angle" is still a real
  defect and side is transferable; drop exact-angle.
- **Promote the intent primitives to the backbone:** `grade_strategic_completeness`,
  `_loop_area_mm2`, `_parse_vias_by_net`, `_copper_layer_count`, the keepout
  clearance, the current→width rule. Most of the rubric is *assembly + reweight*
  of code that already exists.
- This realizes `datasheet_equivalence_is_the_bar` ("copper **intent** realized…
  honest floors are instruments, not the finish line") as an explicit rubric.

## 6. The genuinely hard parts (honest)

1. **Thresholds (τ).** "small loop," "wide enough," "enough vias," "far enough."
   Some derive cleanly (width from load current via the existing rule; via count
   from an R/N or L target). Others — loop-area floor, SW↔I2C clearance — have no
   first-principles number. Options, in order of honesty: (a) derive from board
   design rules + an electrical target; (b) **calibrate from the gold board as a
   FLOOR, not a target** (honest-floor framing — the gold proves an *achievable*
   value, the rubric asks "≥ as good," not "= the gold"); (c) leave a band and
   report the raw quantity. This is the part most likely to be research-grade.
2. **Conditional guidelines** ("not required if…") need a mini predicate engine
   to evaluate the antecedent (e.g. "non-power R/C placed away from power").
3. **Intent that really needs simulation.** Loop *inductance*, EMI, IR-drop under
   load are the true objectives; loop *area* / trace *width* are geometric
   proxies. Proxy now; the faithful check is the EMS/PDN solver's
   (`placement_solver_contract`). Don't overclaim the proxy is the physics.
4. **Auto-extraction** (scoping Slice 6) — prose → rubric items — is the upstream
   research problem. The hand-bound rubric here is its **oracle / seed corpus**.

## 7. Slices

- **Slice A — archetype set + rubric schema + BQ25622 hand-binding (SHIP).**
  Formalize the 8 archetypes and a per-item rubric schema (archetype, net(s),
  threshold, weight, provenance quote). Hand-bind BQ25622 from §0.5; score the
  current board; report per-item. Reuses `_loop_area_mm2`,
  `grade_strategic_completeness`, via/layer primitives — mostly wiring.
- **Slice B — bind TPS61235 (2L + 4L) and TPS25810 (SHIP-ish).** The 4-layer
  `tps61235` SW-inner item scores **"no text source"** (it has a figure but no
  guideline quote) — the rubric *surfaces the over-reach* mechanically, closing
  the loop with scoping Slice 5.
- **Slice C — threshold calibration (DEFER, research).** Honest-floor calibration
  from the gold boards + electrical-target derivation; the τ problem of §6.1.
- **Slice D — simulation-backed checks (DEFER, research).** Loop inductance /
  IR-drop via the solver, replacing the geometric proxies where they matter.

## 8. Definition of done (Slice A)

`score_datasheet_intent(pcb, recipe)` returns a per-guideline rubric for BQ25622
— loop area, SW-inner (layer+vias+width), under-IC GND return count, BTST side,
I2C isolation, power-trace width — each with its margin and datasheet quote, and
an aggregate. It scores the **current** BQ board, is **insensitive to board
outline / placement pose** (perturb the outline → same intent score), and the
angle-oracle is reported only as a demoted tiebreak. The bar becomes "did the
layout realize the datasheet's intent," not "does it look like Figure 11-2."

## Pointers
- Existing graders: `kicad_mcp/authoring/recipes/grader.py` — intent primitives
  `_loop_area_mm2` :48, `grade_strategic_completeness` :721, `_parse_vias_by_net`
  :247, `_copper_layer_count` :662, `grade_side_fidelity` :887; brittle matchup
  `grade_datasheet_placement` (`datasheet_placement.py`), `grade_placement_fidelity`
  :1055.
- Provenance / guideline source: scoping doc §0.5 + `tests/datasets/*.pdf`
  (BQ25622 p75, slvsck4a p27, tps25810 §10).
- Framing memories: `datasheet_equivalence_is_the_bar`, `dont_trust_lex_tuple_alone`,
  `layout_considerations_from_datasheet_text`, `under_ic_vias_are_loop_not_thermal`.
- Corpus to validate against: `design/datasheet_corpus_expansion_2026-06-16.md`
  (the rubric needs problem examples beyond BQ25622 — exposed-pad, multi-switcher,
  charge-pump, LDO negative control).
