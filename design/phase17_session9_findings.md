# Phase 17 session 9 — metric depth + budget honesty: what shipped, measured

Continues `design/phase17_session8_findings.md`. Branch
`phase17-session8-placement` (session 9 work committed onto it per the user's
direction — the kickoff's "cut a new branch" is superseded). Scope from
`design/phase17_session9_kickoff.md`: Tier A (metric depth), Tier B (budget
honesty). Tier C (routing) stays a separate session; Tier D is polish.

> **Discipline.** Opt-in / default-off byte-identical for the build paths — every
> new gate is a flag on `compare_grades` (mirrors T2a's `require_proximity`); the
> grader is read-only (reads placed pads/vias/zones), so nothing here changes an
> emitted board. Each metric ships only when it **measurably improves a gradeable
> electrical figure** on the genuine geometry. **Anti-Goodhart:** grade the
> electrical outcome (loop area / proximity / ordering), never pixel similarity.

---

## T2b — commutation-loop AREA metric (Tier A headline)

`hot_loop_inductance_nh` is a Σ of *per-cap* 1-D mounting loops (pin→cap run +
cap→via run). A layout can shrink that sum while the **enclosed** commutation
loop the datasheet figures are about (TPS §10.1 "minimise the loop area formed by
the bypass-cap connection, the power pin, and the GND pin") stays large or
ill-formed — e.g. a cap touching the power pin but oriented with its ground pad
facing *away* from the IC ground pin.

**The metric (route-free).** For each hot-loop companion, approximate the enclosed
loop as the quadrilateral

    IC power pin pad → cap power pad → cap ground pad → IC ground pin pad → (close)

from placed pad centres only. `RecipeGrade.hot_loop_area_mm2` is the Σ over
hot-loop companions (parallels `hot_loop_inductance_nh`); `loop_perimeter_mm` is
a secondary. `compare_grades` always reports `hot_loop_area_mm2`,
`loop_area_improved`, `loop_area_reduction_pct`; `require_loop_area=True` folds it
into `beats_baseline` (default-off ⇒ existing relative loop/pour verdict
unchanged). Threaded through MCP `grade_layout_recipe`.

**Documented assumptions / why it's defensible:**

1. **The IC ground vertex is the IC ground pad nearest the *power* pin** — a
   package-fixed return point, *independent* of where the cap lands. So the area
   measures how well the cap straddles the IC's power↔ground pins, not a
   cap-chosen short return (which would be gameable by dropping a via under the
   cap, the exact hole the 1-D `cap_to_via` term has).
2. **Area = Σ |triangle| fan, not signed shoelace.** A self-intersecting
   ("bowtie") loop — a *reversed* cap whose power pad sits by the IC ground pin
   and vice-versa — cancels to ≈0 under signed shoelace, which would falsely
   score the worst orientation as ideal. Fan-triangulating with absolute areas
   makes a reversed/ill-formed loop score *larger*, penalising it.
   (`test_loop_area_bowtie_does_not_cancel`.)
3. Route-free: pad centres only, no trace geometry — it runs in the inner loop
   like the rest of the grader. It is a *placement/orientation* figure of merit,
   not a field solve.

**Measured (genuine parts, recipe vs unconstrained free placement):**

| part | Σ loop area recipe → free | reduction | (cf. Σ mounting L) |
|---|---|---|---|
| TPS25810 | 8.07 → 30.43 mm² | **−73.5 %** | −22.3 % |
| BQ25622 | 11.16 → 33.06 mm² | **−66.2 %** | −30.1 % |

The area reductions are *larger* than the 1-D inductance reductions — the metric
is more discriminating because it captures the 2-D orientation + return geometry
the 1-D sum is blind to. Both `loop_area_improved` and (`require_loop_area=True`)
`beats_baseline` hold. Conservative regression floors locked at −40 % (TPS) /
−35 % (BQ) — ~2× margin below observed, so a placement/orientation regression
that loosens or flips the input-cap loop is caught.

Tests: `test_recipe_grader.py` (helper area/perimeter, bowtie non-cancellation,
report + opt-in gate mechanics) + `test_{tps25810,bq25622}_genuine.py`
(`test_input_hot_loop_area_beats_baseline`). Probe:
`scratch/s9_loop_area_probe_20260608.py` (gitignored).

---

## Tier B — floor-aware proximity (budget honesty)

Session 8 proved BQ's 1.0 mm decap budgets are *physically unreachable* for the
spec's 0805/1206 caps on the 2.5 mm WQFN-HR-18, so `companions_within_budget =
0/N` reads like failure but is geometry. Tier B computes the **package-intrinsic
proximity floor** and reports a floor-aware count so a board stops being penalised
for doing the best the cap size allows.

**The floor (route-free, package-intrinsic).** Mirrors the placer's
`_pin_local_target` courtyard-clear floor: the cap escapes the IC courtyard along
the edge normal nearest its pin, so the minimum pin→cap distance is
`pin_to_IC_courtyard_edge + gap + (comp courtyard reach + face-pad offset toward
the pin)`. Computed in the grader from the emitted board's footprint poses +
catalog courtyard half-extents (`_escape_floor_mm`, `_parse_footprint_placements`,
lazy `courtyard_half_extents`; graceful None when a footprint isn't in the
catalog). **`gap = 0`** ⇒ courtyards just touching = the absolute DRC-min any
placer could achieve (bodies still ≥0.5 mm apart from the 0.25 mm courtyard
margins). A budget *below* this floor is unreachable for the cap size, full stop.

**Anti-Goodhart definition.** `floor_limited` requires **both**: the budget is
sub-floor (`max_dist_mm < proximity_floor_mm`) **and** the placer actually landed
the cap at the floor (`pin_to_cap ≤ floor + _FLOOR_REACH_MM`, `0.75 mm` = the
placer's routing gap + courtyard slack). So an absurdly tight budget can't
auto-pass — a cap the placer *lanes far* stays a genuine miss even though its
budget is also impossible. `within_budget_or_floor = within_budget OR
floor_limited`; `RecipeGrade.companions_within_budget_or_floor` aggregates it;
`compare_grades` reports `proximity_or_floor_fraction` +
`meets_datasheet_proximity_or_floor` (the raw `require_proximity` gate is
unchanged for back-compat). Threaded through MCP `grade_layout_recipe`.

**Measured (recipe board, gap=0 floor):**

| part | raw within | floor-aware | floor-limited companions |
|---|---|---|---|
| TPS25810 | 1/5 | **2/5** | R1 (REF, 1.0 mm budget < 1.12 floor) |
| BQ25622 | 0/10 | **3/10** | C1/C5/C6 (sub-floor budget, placed at floor) |

The honest picture, *not* the kickoff's pre-measurement "8/8": floor-aware lifts
the count by recognising the order-0 decaps the placer packs at their floor
(C1/C5/C6 on BQ; R1 on TPS), but the bulk/secondary/output caps (C2/C3/C4/C7,
2–3.6 mm out) keep reading as genuine misses — they have sub-floor budgets *too*,
but the placer lanes them well past their floor. That residual is a real
placement gap (the order-1+ caps don't get the tight escape line), surfaced not
hidden — a candidate for a session-9+ placer follow-up (2-D ring / tighter
laning), distinct from the impossible-budget question Tier B answers.

Tests: `test_recipe_grader.py` (`_escape_floor_mm` decomposition, floor-fraction
report + unit gate) + `test_bq25622_genuine.py`
(`test_floor_aware_proximity_recognizes_subfloor_budgets` — pins C1 floor-limited,
C2 *not* excused despite a sub-floor budget) + `test_tps25810_genuine.py`
(`test_floor_aware_proximity_recognizes_subfloor_ref_resistor`). Probe:
`scratch/s9_floor_probe_20260608.py` (gitignored).

---

## T2c — grade the ungraded datasheet points

Additive, route-free grades on `RecipeGrade`. Of the kickoff's four points, one
ships as a measured win; the other three are documented deferrals (the boards
don't satisfy them, or the route-free check is trivial).

### Shipped: cap ordering (BQ §11 pt 1 / TPS §10.1)
On a net where the recipe pairs a **bulk** reservoir with an **inner** decoupler,
the bulk (larger capacitance) must sit *farther* from the pin than the inner cap.
**Graded by capacitance, not the bound `order`** — a key finding: the binder fans
a multi-cap net to *every* companion role (PMID binds both C1 and C2 as decouple
*and* as bulk), so the bound `order` can't tell inner from outer. Capacitance can:
`parse_capacitance` (reused from `ac_pdn`) sorts the caps; the smallest is the
inner decoupler, the largest the bulk reservoir. `RecipeGrade.cap_orderings`
(`CapOrderGrade` per bulk-net) + `cap_orderings_respected/_total`.

Measured — **both parts respect it (1/1)**:
- BQ PMID: inner C1 (10 µF) @ 2.12 mm < outer C2 (22 µF) @ 3.03 mm ✓
- TPS IN1: inner C2 (10 µF) @ 1.67 mm < outer C1 (120 µF) @ 2.76 mm ✓

Tests assert the specific inner/outer refs + ordering on both genuine boards (a
regression that swaps the inner/outer placement is caught). Restricted to
bulk-paired nets so it's not mis-applied to a 2×output net (BQ SYS C4/C5, no
inner/outer distinction).

### Deferred (documented, not shipped)
- **inductor ↔ SYS-cap adjacency (BQ §11 pt 5).** Measured: L1's SYS pad lands
  **9.2 / 10.1 mm** from the SYS output caps (C4/C5) — the packer lanes the big
  1206 inductor to the cluster edge, *not* adjacent to the output caps. Grading it
  would only report a known-bad number; it's the **same laning gap** Tier B
  surfaced (the order-1+/secondary companions don't get the tight escape line).
  Belongs with a placer follow-up (place the inductor on the output-cap edge), not
  a grader-only metric. Probe value recorded here so the follow-up has a baseline.
- **REF_RTN isolated from GND (TPS §10.1).** Route-free this reduces to "REF_RTN
  is a distinct net carrying no pour" — trivially true on the emitted board (the
  recipe pours only GND/B.Cu; REF_RTN is its own net with no zone). A meaningful
  isolation check (no GND copper stitched under REF_RTN near the part) needs a
  *routed* board — the same Freerouting tail as Tier C. Deferred there.
- **BTST-on-backside (BQ §11 pt 6).** N/A — true backside still deferred
  (session 8); near-side fallback shipped. Re-grade if/when T1c lands.

Tests: `test_recipe_grader.py::test_cap_ordering_needs_two_caps` +
`test_{bq25622,tps25810}_genuine.py::test_cap_ordering_*`. Probe:
`scratch/s9_caporder_probe` inline in the session transcript.

---

## Not done this session (per kickoff scoping)
- **Tier C (T4 routing)** — the standing Freerouting/E1/E3 tail; its own session.
  The biggest *visual* gap (datasheet figures are routed; our boards aren't) but
  A/B don't depend on it.
- **Tier D (T3b margin, T1c backside, 2-D packer)** — polish; T3b is small if the
  next session wants it.

The honest residual surfaced this session — the packer lanes order-1+/secondary
companions (bulk, output, inductor) well past their floors (BQ C2/C3/C4/C7 at
2–3.6 mm, L1 at 5+ mm) — is the highest-value placement follow-up: it's what keeps
the floor-aware proximity at 3/10 and the inductor 9 mm from the output caps.
