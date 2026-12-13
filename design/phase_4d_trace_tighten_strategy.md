# Phase 4d-trace-tighten — Trace-solver tightening strategy

Drafted 2026-04-29 after running the full pipeline (subsystem
inference → PMARS stitch → multi-sheet emit + trace solver) on
solar_charger and observing residual quality gaps. Companion to
`phase_4d_trace_solver_strategy.md` (which shipped as
`use_trace_solver=True` opt-in). This doc is **strategy only** —
no code shipped yet.

This phase ships **6 small sub-phases** that close concrete gaps
observed in the today's solar_charger render. None require
corpus authoring; all are algorithmic refinements to the
shipped trace-solver pipeline.

## Why this exists

Today's `renders/phase_4d_pmars/solar_charger_full_pipeline/`
render shows the full opt-in pipeline working end-to-end:
subsystem_0 (MCU + display, 58 parts) and subsystem_1 (charger
+ USB-PD, 57 parts) each laid out by FR + K-series + role
inference, wired by MST + parallel-shift + smart labels +
cleanup. But ERC reports **106 total violations across the
two sheets** (57 + 49) and the rendered output has six visible
quality gaps:

| Gap | Visible symptom | Root cause |
|---|---|---|
| **Cross-sheet wire dangling** | Pins on cross-sheet nets show no drawn stub to their hierarchical_label; ERC flags `label_dangling` | MST skips cross-sheet nets (Decision #3); but the pin tip still needs a short wire to the label anchor, which isn't being emitted |
| **Collision-fallback labels** | 3 nets emit "couldn't avoid hard obstacles; falling back to labels" | 5 elbow variants per edge; none avoid all bodies on dense sheets; no detour fallback before bailing |
| **Degenerate-pad SINGLE_LABEL** | USB-C 4-pad clusters at coincident coords emit unnecessary labels | Zero-length MST edges trigger SINGLE_LABEL via the >3-pin rule |
| **Root-sheet rail labels** | ~9 cross-sheet rail labels visible on root sheet | Root-sheet visualizer emits per-rail labels outside `decide_labels` scope |
| **Stub-on-bus crossings** | 152 stub-on-bus crossings residual from R2A (cosmetic) | Stub-reconnect Z-shape needed to keep ERC stable, creates new perpendicular crossings |
| **Label cluster near IC body** | Multiple single-labels stack near MCU pin area | Smart-label anchors at "wire endpoint farthest from cluster centroid" — but several labels can collide at that same anchor |

The shipped 4d-trace-solver is a complete pipeline; these are
the residual quality gaps visible at production density (115-part
real design). The current ERC ceiling is the highest-priority
gap to close; cosmetic gaps follow in impact order.

## Phasing

Six sub-phases, ranked by impact-on-render-or-ERC. Ship in
order; each is independent and self-contained.

### 4d-trace-tighten-1 — Degenerate-coordinate handling (**shipped**)

**Scope:** detect zero-length / near-zero-length MST edges
(multiple pins at coincident world coords — e.g. USB-C SHIELD
pads, multi-pad symbols that lib_symbol exposes at the same
geometric point) and skip both their MST emission and any
SINGLE_LABEL fallback triggered by them.

**Why this is Round 1**: investigation after the first R1
attempt (commits `9c7c501` then reverted at `c75d379`) showed
the baseline `wire_dangling: 31` ERC errors on solar_charger
are **not** missing cross-sheet stubs (the legacy hier/global
path at `sch_writer.py:1067-1121` already emits stub + label
correctly with matching endpoints). The dangling wires are
**micro-segments** (0.0254-1.55 mm, often at coincident pad
coords) emitted by the trace solver's MST when pads share a
world point. Closing this single class of bug closes the
biggest ERC residual on solar_charger.

**Implementation:**

- In `solve_mst_pairs` (`mst_pair_solver.py`): filter MST edges
  where `manhattan(a, b) < DEGENERATE_EPS_MM` (proposed 0.01).
- In `emit_wire_segments` (`trace_lines_emitter.py`): skip any
  emit where the pin anchors coincide post-rounding — never
  produce micro-segments.
- In `decide_labels` (`label_placement.py`): when a net's MST
  edges all filtered as degenerate AND the net has all pins at
  coincident coords, treat as a single virtual pin →
  `LabelPolicy.NO_LABEL`. (Coincident pads electrically connect
  via lib_symbol-internal logic; no schematic-level wire/label
  needed.)

**Tests:**

- 4-pad cluster canary: 4 pads at one world coord on one net.
  Expected: 0 MST edges; 0 emitted segments; `NO_LABEL`.
- Mixed canary: 4 coincident pads + 1 separated pad. Expected:
  1 MST edge to the separated pad; SINGLE_LABEL at outer
  endpoint.
- Threshold canary: pins at exactly `DEGENERATE_EPS_MM` apart vs
  just below — verify boundary behavior.
- Solver-off byte-identical preserved.

**Exit criteria:**
- Solar_charger ERC drops from 106 → ≤ 75 across both sub-sheets
  (closes the ~31 micro-segment `wire_dangling`).
- USB-C pad clusters emit no spurious labels (-3 to -5 labels
  on solar_charger).
- `solve_mst_pairs` + `emit_wire_segments` stay pure +
  deterministic.

**Closes:** the biggest ERC residual on solar_charger AND the
USB-C label-drop gap documented in R2B's ship report.

### 4d-trace-tighten-X — Cross-sheet wire-stub fix (DEFERRED / DROPPED)

**Original premise (wrong):** that the trace solver's
MST-skip-cross-sheet path leaves pins on cross-sheet nets
without a stub to their hier_label / global_label anchor,
causing label_dangling errors.

**Investigation outcome (2026-04-29):** the legacy hier/global
strat path in `sch_writer.py:1067-1121` already emits both a
stub wire from `pin_world` to `stub_end` AND a label at
`stub_end` — they share the same endpoint coordinate. The
path is correct.

**Actual cross-sheet label_dangling on solar_charger today: 0.**
The 3 `label_dangling` errors observed are on single-pin local
orphan nets (`Net-(J4-Pad7)`, `Net-(U6-Pad3)`, `Net-(U6-Pad4)`),
not cross-sheet — a different small fix (single-pin orphan
stub emission, considered for a future micro-slice if other
work needs it).

**Action:** DROPPED. Brief at
`design/phase_4d_trace_tighten_1_subkickoff.md` is **replaced**
with the new Round 1 above (degenerate-coord handling). First
attempt landed at `9c7c501` and was reverted at `c75d379` per
the orchestration brief's "if any check fails, do not proceed"
rule when solar_charger ERC went 106 → 121 (worse).

### 4d-trace-tighten-2 — Detour-aware elbow chooser (**shipped**)

**Scope:** extend `generateElbowVariants` to include U-shape
detours (3-segment route around obstacles). Eliminates "couldn't
avoid hard obstacles; falling back to labels" warnings.

**Implementation:**

- In `emit_wire_segments`'s elbow generator: after the 5 baseline
  variants (straight, L×2, Z×2), generate U-shape detours:
  - U-up: route up-and-over the obstacle's top edge
  - U-down: route down-and-under the obstacle's bottom edge
  - U-left / U-right: symmetric for vertical primary axis
- Score each U-detour same as the baseline variants (length +
  bend penalty + body collision); pick lowest.
- If **all** 5 baselines + 4 U-detours collide: micro A* fallback
  on a 1.27 mm grid through the placement bounding box.

**Tests:**

- 2-pin connection with an obstacle directly in the natural
  straight + L + Z paths. Expected: U-detour picked; no
  collision.
- All-blocked canary: connection where every variant + detour
  collides. Expected: micro A* finds a route OR emits a
  best-effort warning with the chosen straight-line fallback.

**Exit criteria:**
- Zero "couldn't avoid hard obstacles; falling back to labels"
  warnings on solar_charger.
- No new ERC errors introduced.

**Closes:** the 3 collision-fallback warnings observed today.

### 4d-trace-tighten-3 — (MERGED INTO 4d-trace-tighten-1)

Degenerate-coordinate handling was promoted to Round 1 after
the 2026-04-29 investigation. See **§ 4d-trace-tighten-1**
above.

### 4d-trace-tighten-4 — Root-sheet rail-label suppression (**shipped — dormant on solar_charger**)

**Scope:** extend `decide_labels` policy to the root-sheet
hierarchical-rail emission, so cross-sheet rails on the root
sheet don't always emit per-pin labels.

**Implementation:**

- The root-sheet emitter (in `build_multi_sheet_project`) loops
  over cross-sheet nets and emits per-rail labels. Refactor to
  use `decide_labels` policies:
  - Power rails → `POWER_SYMBOLS_ONLY` (root sheet rarely needs
    rail labels when power symbols are present).
  - Other cross-sheet rails → `SINGLE_LABEL` per rail (one anchor
    in clear space).
- Preserve hierarchical-label emission on each sub-sheet
  (unchanged).

**Tests:**

- Root-sheet rail canary: 4 cross-sheet rails (2 power, 2
  signal). Expected: root sheet shows 0 power-rail labels + 2
  signal-rail SINGLE_LABEL.

**Exit criteria:**
- Solar_charger total label count crosses the 80% threshold
  (currently 78.2%, was the strategy doc target).

**Closes:** the root-sheet visualizer gap documented in R2B's
ship report.

### 4d-trace-tighten-5 — Stub-on-bus shift placement (**shipped**)

**Scope:** when `shift_parallel_overlaps` chooses a shift
direction, prefer the side whose reconnect-stubs land in clear
bus-free zones rather than crossing other segments.

**Implementation:**

- In `shift_parallel_overlaps`: build a per-axis density map of
  emitted segments. For each shift candidate (positive vs
  negative orthogonal), score the resulting stub positions
  against the density map.
- Pick the shift sign that minimizes stub-on-bus crossings.

**Tests:**

- 3-segment stack canary: middle segment must shift; one side
  has neighboring traces, the other is clear. Expected: shift
  to the clear side.
- Deterministic output: same input → same output.

**Exit criteria:**
- Solar_charger stub-on-bus crossings drop from 152 → ≤ 50.
- No new ERC errors introduced.

**Closes:** R2A's known cosmetic gap (documented in pmars-shipped
memory as "R2A's stub-on-bus crossings ... pure-shift would
orphan endpoints, so this is the ERC-stability path").

### 4d-trace-tighten-6 — Label-cluster anchor spread (**shipped — dormant on solar_charger**)

### 4d-trace-tighten-7 — Chainless-SINGLE_LABEL fallback (scoped 2026-05-11; brief at `phase_4d_trace_tighten_7_subkickoff.md`)

Added after the 2026-05-11 measurement-artifact investigation
corrected the parent-project ERC scope (`scripts/benchmark_solar_charger_tighten.py`).
At correct scope the trace-solver pipeline has 0 wire_dangling
and 69 total violations; +5 vs the hand-authored source baseline
of 64. The +5 is entirely from 25 `isolated_pin_label` errors
where `LabelPolicy.SINGLE_LABEL` emitted a single label but the
trace solver's elbow-chooser fully failed (collision-fallback
on every variant) OR partially succeeded leaving some pins
isolated.

**Scope**: in `decide_labels`, detect SINGLE_LABEL nets with
incomplete wire-chain coverage; demote to PER_PIN_LABEL so the
legacy per-pin stub-and-label path bonds each pin to a named
net. In `sch_writer.py`, honor the demoted policy by routing
those nets through `strat="label"` even though MST partially
populated `drawn_nets`.

**Target**: `isolated_pin_label` 25 → ≤ 10; total ERC 69 → ≤ 55.

**Trade-off**: re-introduces label clutter near the MCU on the
chainless subset (the visual problem R2B + tighten-6 were
trying to clean up). ERC cleanliness wins over visual
density on a per-net basis.

### 4d-trace-tighten-8 — lib_symbol_issues investigation + fix (scoped 2026-05-11; brief at `phase_4d_trace_tighten_8_subkickoff.md`)

After tighten-7 shipped and the parent-project ERC dropped to
37 violations (under hand-source's 64), the next-most-fixable
residual is the 4 `lib_symbol_issues` errors on U2 TPS61235P,
U3 BQ25622, U4 MAX38641, U5 TPS25810 — all custom-library TI/
Maxim ICs whose inlined `(lib_symbol …)` blocks pass through
our extract→emit path. The hand-authored source has 0
`lib_symbol_issues` on these same parts, so the bug is
entirely in our round-trip.

**Scope**: investigation-first (read ERC detail, diff source vs
emitted lib_symbol blocks for each IC, inspect sym-lib-table
references in our emitted `.kicad_pro` vs source) → pick fix
path → ship. Possible paths: re-emit byte-identical (Path A),
suppress via `rule_severities` (Path B), strip stale
`sym-lib-table` reference (Path C), or A+C combo.

**Target**: `lib_symbol_issues` 4 → 0. Total ERC 37 → ≤ 33.
The 3 `lib_symbol_mismatch` errors are inherited from source
and **out of scope** for this slice.

### 4d-trace-tighten-9 — Annotation-vs-annotation collision walk (scoped 2026-05-11; brief at `phase_4d_trace_tighten_9_subkickoff.md`)

The first two slices targeting **visible quality** (not ERC)
after the parent-ERC measurement correction. 4c-keepout-4
shifted free-text off body bboxes; tighten-6 walked
SINGLE_LABEL anchors along wire chains. Neither deconflicts
annotations against OTHER annotations — so PER_PIN_LABEL
clusters, power-symbol-vs-label collisions, and free-text
overlap-with-label cases all still produce visible stacks.

**Scope**: new `resolve_annotation_collisions` post-pass in a
new module `sch/annotation_collisions.py`. Treats every emitted
text item (labels, hier/global labels, power-symbol text,
free-text) as one obstacle pool. Iteratively shifts non-pinned
items off each other in 4 cardinals × 5 distances, with pinned
items (cross-sheet bonded, R23 `criticality=high`) as fixed
anchors that lower-priority items navigate around. Refactors
`build_sch`'s emission tail to gather annotation items before
emitting strings.

**Target**: text-text overlap pair count ≤ 5 on solar_charger
(baseline today is higher; exact number to measure during
implementation).

### 4d-trace-tighten-10 — Wire-crossing-aware elbow scoring (scoped 2026-05-11; brief at `phase_4d_trace_tighten_10_subkickoff.md`)

The other visible-quality slice. The trace solver's elbow
chooser scores body collision with ∞ but doesn't penalize
crossing OTHER nets' wires — so dense regions (MCU pin
cluster on subsystem_0) emit perpendicular X-crossings.
ERC stays clean (KiCad treats unjunctioned crossings as
electrically separate) but the render looks busy.

**Scope**: extend `_score_variant` in `emit_wire_segments`
with a `WIRE_CROSSING_PENALTY_MM = 5.0` term times the count
of perpendicular crossings with already-emitted segments of
OTHER nets. Iteration order matters — maintain a running
obstacle index keyed by net; emit nets in deterministic
order. When a chosen variant unavoidably crosses, set
`WireSegment.is_crossing=True` per Locked Decision #7 (the
crossing is declared intentional).

**Target**: wire-crossing count drops ≥ 50% on solar_charger
(measure baseline first).

**Scope:** when multiple SINGLE_LABEL anchors would land within
`LABEL_CLUSTER_RADIUS_MM` of each other (e.g. clustered at the
same MCU pin area), spread them along the trace chain to find
clear anchors.

**Implementation:**

- In `decide_labels`: after computing the per-net anchor, run a
  post-pass that detects label-anchor clusters within
  `LABEL_CLUSTER_RADIUS_MM = 4.0`.
- For each cluster, walk each anchor outward along its net's
  wire segments until it lands ≥ `LABEL_CLUSTER_RADIUS_MM` from
  any other label.
- Skip if the wire chain is shorter than the required walk.

**Tests:**

- Cluster canary: 4 SINGLE_LABEL nets all routing to the same
  MCU pin area. Expected: 4 labels spread along their respective
  wire chains; pairwise distance ≥ `LABEL_CLUSTER_RADIUS_MM`.

**Exit criteria:**
- Solar_charger subsystem_0 (the MCU sheet) renders without
  visible label stacking near the STM32 body.

**Closes:** the label-cluster-near-IC-body gap visible in today's
render.

## Testing strategy

Each sub-phase ships:

1. **Per-pass canary** — synthetic fixture isolating the
   specific gap. Pure-function unit test where possible.
2. **Solar_charger benchmark** — full pipeline run after each
   sub-phase close; track total ERC errors, total label count,
   visible-cluster count. Pinned reference render captured at
   `renders/phase_4d_trace_tighten/<sub-phase>/`.
3. **No regressions** — solver-off byte-identical preserved
   across every sub-phase.
4. **Composition with PMARS** — once a PMARS template lands
   that matches solar_charger, re-verify: tightening fixes
   should apply identically to the matched-block + residual
   composition.

## Locked decisions

| # | Decision |
|---|---|
| 1 | **Tightening preserves opt-in nature.** Every sub-phase still gates on `use_trace_solver=True`. Default-off canaries stay byte-identical. |
| 2 | **ERC is the success metric, not label count.** Sub-phase 1 (cross-sheet stub fix) is the highest priority because it produces real errors. Cosmetic gaps follow. |
| 3 | **Composition with PMARS is preserved.** Stitched matched-blocks have pinned positions via `criticality="high"`; tightening passes treat those positions as fixed obstacles. |
| 4 | **Detour generator stays bounded.** Even with U-shape variants + micro A*, total per-edge time stays O(few hundred candidates). No global optimization. |
| 5 | **Iterate, don't optimize.** Same Decision #5 from 4c-keepout and 4d-trace-solver — every pass converges in ≤ 6 iters or warns + falls back. |
| 6 | **Pure functions stay pure.** Each sub-phase's solver consumes input, returns output, no shared mutable state. |

## Open questions

- **What's the right `LABEL_CLUSTER_RADIUS_MM`?** 4.0 mm proposed.
  Tune via solar_charger eyeball after sub-phase 6 lands.
- **Should micro A* in sub-phase 2 be opt-in?** Adds compute cost
  for the dense-board case. Recommended: ship as a fallback after
  baseline variants + U-detours fail; only fires when needed.
- **Composition with corpus-authored templates** — when a
  template lands that pin-pins 5-10 parts of an MCU subsystem,
  do the tightening passes still operate on the residual + cross-
  block routing correctly? Test this after the first template
  match on solar_charger.

## Out of scope

- Schematic *placement* — that's the placer + keepout. Tightening
  only changes the wire/label emission and the cross-sheet
  emission.
- New corpus authoring — that's 4d-pmars-6 (ongoing).
- PCB-side equivalents — schematic-only.
- Aesthetic styling (font, line weight, color) — emission
  preserves KiCad defaults.

## Recommended ordering

4d-trace-tighten-1 (cross-sheet stub) → 4d-trace-tighten-2
(detour-aware elbow) → 4d-trace-tighten-3 (degenerate coords) →
4d-trace-tighten-4 (root-rail suppression) → 4d-trace-tighten-5
(stub-on-bus shift) → 4d-trace-tighten-6 (label cluster spread)

Rationale:

- **Sub-phase 1** has the biggest ERC impact (drops 106 → ~30).
  Ship first; visible win that justifies the phase.
- **Sub-phase 2** removes the most visible "trace solver
  couldn't route" warnings. Ship second; cleans the render.
- **Sub-phases 3-4** push label count past the 80% target.
- **Sub-phase 5** is cosmetic + technically optional. Ship if
  visual eval after 1-4 still shows bus crossings.
- **Sub-phase 6** is the final polish. Ship last; cleans the
  MCU-area label clutter visible in today's subsystem_0 render.

Total scope: ~6-8 sessions of focused work. Smaller than 4d-trace-
solver itself; each piece independently shippable.

## Relationship to other phases

| Other phase | Relationship to 4d-trace-tighten |
|---|---|
| 4d-trace-solver | Direct parent — tightening builds on the shipped pipeline. Default-off behavior unchanged. |
| 4c-keepout | Composes: tightening runs after placement; keepout output is its input. |
| 4d-pmars | Composes: tightening fixes apply to both matched-block emission and residual-generative emission. Stitched blocks' positions stay fixed. |
| Boundary-aware partition refinement | Sibling, not coupled. That's a placement-side improvement; this is a wire/label-side improvement. Both ship independently. |

## Recommended next concrete action

Open the kickoff prompt for **4d-trace-tighten-1** (cross-sheet
wire-stub fix). Smallest, highest-ERC-impact slice. The
implementation slice is small enough to fit in one session —
walk cross-sheet nets, emit a `(wire …)` stub per pin to its
hierarchical_label anchor, route around bodies via the existing
elbow chooser, add 2 canaries (cross-sheet straight, cross-sheet
body-avoidance), confirm solar_charger ERC drops past 30 total.

Before kickoff, confirm:
- The "cross-sheet" pin set is exactly what `_cross_sheet_nets`
  in `build_multi_sheet_project` returns
- Whether to wire the new stubs through `decide_labels`
  (Recommended: yes, treat as another `LabelDecision` flavor so
  the policy stays unified)
- Whether to apply this fix on the root sheet too (Recommended:
  yes — root-sheet hierarchical labels need the same stub
  treatment)
