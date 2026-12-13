# Phase 4c-keepout-tighten — micro-fixture-driven keepout closure

Drafted 2026-04-29. Companion to `phase_4c_keepout_strategy.md` (the
shipped 4c-keepout-1/2/4/6 work) and `phase_4d_trace_solver_strategy.md`
(the shipped drawn-trace layer). This doc is **scope only** — no code
shipped yet.

## Why this exists

The shipped keepout work converged the solar_charger render's body-overlap
audit to "zero residuals on inferred-role specs," but the
`renders/phase_4d_trace_solver/integration_final/subsystem_{0,1}.png`
artifacts still show:

- Part bodies visibly overlapping
- Net labels (`(label …)`) clipping into neighbor part bodies
- Trace wires crossing through unrelated symbols
- Power symbols landing on neighbor pins

Each one maps cleanly to a layer the existing keepout machinery doesn't
cover. solar_charger is too dense to debug them in isolation — the
right move is to step back, build minimal fixtures that exercise one
pathology each, and close the gap on those before re-rendering the big
testbed.

## The four micro-fixtures

Committed under `kicad_mcp/tests/datasets/keepout/`. Each spec is < 10
parts, fits on a single sheet, and isolates a specific keepout pair.

| Fixture | Parts | Pathology isolated |
|---|---|---|
| **A_row_of_socs** | 4 × SOIC-8 | label-vs-neighbor-body when long net names project past clearance; un-grouped (no subsystem) parts so K23 doesn't engage |
| **B_ic_plus_decouplers** | 1 × SOIC-14 + 4 × 0603 | per-pin power-symbol cascade; K11 decoupler-following interacting with bbox keepout |
| **C_two_ics_long_net** | 2 × SOIC-14 + 2 × 0603 | wire-crossing-body when a multi-endpoint trace must route around an intervening symbol |
| **D_two_subsystems** | 2 subsystems × 3 parts | K13 (subsystem separation) and K23 (intra-subsystem) interaction at the boundary |

A fifth fixture should be added later for the rotation-aware case
(parts at `rotation_deg=90` / `180` / `270`) — deferred until A–D close
since rotation interacts with every layer below.

## What's currently wired

Recap of the four-layer keepout in `kicad_mcp/authoring/sch_writer.py`
(see `phase_4c_keepout_strategy.md` for the design rationale):

1. **`_keepout_half_extents`** (line ~774). Per-part effective bbox =
   library body bbox ∪ pin tips, padded by `MIN_PART_CLEARANCE_MM = 3.0`.
   Symmetric around the anchor.
2. **FR-loop body-aware repulsion (K22)** (line ~1108). In-iteration
   smaller-overlap-axis escape force, capped at `k`.
3. **Intra-subsystem separation (K23)** (line ~1427). Post-FR pass,
   ≤ `MAX_INTRA_SEPARATE_ITERS = 6` outer / `4 × cluster_size` inner.
   **Only fires within a subsystem.**
4. **Final body-overlap audit** (line ~1661). Walk-and-warn at final
   post-snap coords.
5. **Annotation collision shifter (K25)** (line ~408). Cardinal-step
   detour for free-text / text-box annotations only — does **not**
   run on `(label …)` blocks or power symbols.
6. **Trace solver self-keepout** (in `kicad_mcp/authoring/trace_solver/`).
   Elbow chooser scores body-collision penalty against the trace's own
   endpoints; **no global obstacle list**.

## The seven keepout pairs

Each pair's current handling and proposed slice. Scope is "land one slice
at a time against the matching fixture, eyeball the render, audit the
diff."

| # | Pair | Today | Proposed | Fixture |
|---|---|---|---|---|
| 1 | body ↔ body (un-grouped) | K22 + warn | extend K23-style post-pass to *all* parts, not just subsystem-grouped | A |
| 2 | body ↔ wire | trace-solver self-keepout only | give the trace solver a global part-bbox obstacle list; penalize crossings in elbow scoring | C |
| 3 | body ↔ net label | none | post-emit walk over `(label …)` anchors using `_collision_shift_annotation`'s machinery (K25 generalization) | A |
| 4 | body ↔ power symbol | partial (per-pin extension up to 5 grid units along pin direction) | extend search to lateral detour + try rotation flip on collision | B |
| 5 | label ↔ label | none | post-emit pass shift labels off other label bboxes (cascade of #3) | A |
| 6 | annotation ↔ body | K25 ✓ | keep | (existing) |
| 7 | annotation ↔ annotation | none | extend K25 obstacle list to include other annotation bboxes already emitted on this sheet | (synthetic later) |

## Proposed sub-phasing

Ship in the order below — each sub-phase has one fixture as its eyeball
bar plus a regression watchdog (the shipped 4 canaries in
`examples/phase_4b_2/` + `examples/phase_8/`). No new sub-phase opens
until the prior one's render passes review.

### 4c-keepout-tighten-1 — global body-body separation (Fixture A)

Promote K23's intra-subsystem post-pass to operate on **all parts**
when the final audit would otherwise fire. K13 (subsystem-bbox
separation) already runs unconditionally; the gap is K23 specifically
guarding `if len(members) < 2`. Either:
- **(a)** treat the un-grouped pool as a synthetic "loose" subsystem
  during the post-pass, or
- **(b)** add a second post-pass that operates on the global ref list
  but only triggers when the audit would warn.

Decision pending — (a) is simpler but mixes loose parts with grouped
ones in one push pass; (b) preserves K13/K23 boundaries cleanly but
needs a second loop.

**Exit:** Fixture A renders with no body-body overlap at audit. K-tracker
gets a closed K30 entry.

### 4c-keepout-tighten-2 — trace ↔ body global obstacle list (Fixture C)

Feed the trace solver a list of part-body bboxes as obstacles. The
elbow chooser already has a body-collision score; today it only
considers the trace's own endpoint parts. Pass the full sheet's
half-extent dict and re-score every candidate elbow against it.

**Exit:** Fixture C's TX_A→TX_B chain doesn't pass through U1 or U2
when an alternative routing exists. Audit on Fixture C reports zero
trace-body overlaps.

### 4c-keepout-tighten-3 — net-label collision shift (Fixture A)

Generalize `_collision_shift_annotation` to run on every emitted
`(label …)` block. The label's text + font size is already known at
emit time (the same data we use for `_annotation_text_bbox`). Walk
each per-net label, pass it the part-body bbox list as obstacles,
shift cardinally up to `MAX_ANNOTATION_DETOUR_MM`. Warn-and-retain on
non-convergence.

**Exit:** Fixture A's `ESP32_GPIO12_TOUCH9_LONG_NET_NAME` label
doesn't clip into U2/U3/U4 bodies.

### 4c-keepout-tighten-4 — power-symbol detour (Fixture B)

Extend the per-node power-symbol placement loop's pin-direction
extension search to also try (i) lateral steps perpendicular to the
pin, and (ii) a rotation flip (`+5V` symbol pointing down instead of
up when up-detour fails). Today's 5-grid-unit cap can be hit on dense
caps + IC clusters.

**Exit:** Fixture B's per-pin power symbols don't land on the
adjacent cap's pin envelope.

### 4c-keepout-tighten-5 — label ↔ label cascade

Once #3 ships, two labels can still land on each other. Add a second
pass on the post-shift label list: each label is an obstacle for
later labels in the same sheet. Order by emission rank so the result
is deterministic.

**Exit:** Fixture A's two cross-cutting bus labels don't overlap.

## Decisions to make before code

1. **Hard-fail vs. warn on audit.** Today the final audit emits
   `warnings.warn`. Strategy doc proposes promoting body-body to a
   hard error (block emit). For tightening to work without breaking
   solar_charger mid-flight, propose **opt-in strict mode** via a new
   `CircuitSpec.keepout_strictness` enum (`"warn" | "strict"`,
   default `"warn"`). Tighten-1 lands `"strict"` for the keepout
   fixtures only; solar_charger stays on `"warn"` until tighten-5
   converges.
2. **Clearance scaling.** `MIN_PART_CLEARANCE_MM = 3.0` is uniform.
   Should label-bearing pins reserve extra width based on label name
   length? Probably yes, but doing it via per-net heuristic adds
   complexity — start with the global constant and revisit only if
   tighten-3 leaves residuals.
3. **Rotation interactions.** All four fixtures use default rotation.
   A fifth rotation-aware fixture should land before tighten-1 closes,
   so we don't ship a tightening pass that breaks `rotation_deg=90`.
4. **K-tracker IDs.** Reserve K30..K34 for tighten-1..5. Append to
   `phase_4c_known_issues.md` as work begins.

## Out of scope

- solar_charger re-render — that's the *validation* run after all five
  sub-phases close, not a deliverable per sub-phase.
- The `4d-pmars` corpus-based placement work (`phase_4d_pmars_strategy.md`).
  Tightening assumes the existing generative emitter; PMARS is a
  separate axis.
- IPC / mutation surface — still externally blocked.
- Per-pad rotation. Today only footprint-level rotation is honored;
  pad-level rotation is rare and explicitly punted to later phases.

## Regression watchdog

Every sub-phase re-renders these 4 canaries and expects byte-identical
PNGs (or pixel-diff < 1% — TBD on tooling):

- `kicad_mcp/examples/phase_4b_2/voltage_divider.png`
- `kicad_mcp/examples/phase_4b_2/rc_filter.png`
- `kicad_mcp/examples/phase_4b_2/parallel_3.png`
- `kicad_mcp/examples/phase_8/two_stage_lpf.png`

If a watchdog regresses, the sub-phase doesn't close.
