# Phase 4c-keepout — Layout-quality keepout strategy

Drafted 2026-04-25 in response to the solar_charger 4c-text-3
round-trip render. Companion to `phase_4c_intent_scope.md` (rule
engine R1..R25), `phase_4c_text_strategy.md` (text-driven layer),
and `phase_4c_known_issues.md` (running-issues table).

This doc is **strategy only** for the un-implemented slices, and
**status of record** for the keepout-related work that already
shipped under other phases.

## Why this exists

The placer (`_place_parts` in `kicad_mcp/authoring/sch_writer.py`)
landed in 4c-1c as a force-directed pass with role-zone clamping.
4c-1c shipped K11 (decoupler-following), K13 (subsystem-bbox
separation), K14 (lane-based X zones), K15 (intra-subsystem
cohesion). Those passes work well on small spec-roled designs
(`role_grammar_minimal`, ~12 parts). They break down on larger
sheets and on un-roled inferred specs:

- The 57-part `subsystem_1` sheet from the 4c-text-3 solar_charger
  round-trip rendered as a tight cramped cluster in the upper-left
  corner of an A3 page (see
  `design/phase_4c_text_3_model_selection.md` § Render verdict).
- The 4c-text-1 `avoid_right` canary showed R1's body-bbox
  overlapping U7's body even though the placer's point-distance
  metric thought they were 8 mm apart.
- Several spec runs surfaced label stubs crossing through neighbor
  symbol bodies (cosmetic but legibility-killing).

The shipped K-passes treat each part as a point in the FR loop and
each subsystem as a single bbox in the spread loop. Body-into-body
overlap, label-into-body overlap, and intra-subsystem part
separation are all unsolved. **None of them are bugs in any single
slice — they're a missing layer of the placer.**

This phase scopes that missing layer.

## Current state inventory

### What's shipped (and works)

| Mechanism | Phase | What it solves |
|---|---|---|
| Force-directed point-repulsion (`k²/dist`) | 4c-1c | Coarse part separation when parts are sparse |
| Role-zone seed positions + hard clamps | 4c-1c | Power_in at top, GND at bottom, MCU central, etc. — *only when ``role`` tags are present* |
| K11 — decoupler-following snap | 4c-1c | Caps land at fixed `DECOUPLER_PROXIMITY_MM = 6.0` from their consumer IC |
| K13 — subsystem-bbox separation pass | 4c-1c | Iteratively shifts overlapping subsystem bboxes apart with `SUBSYS_SPREAD_GAP = 4.0 mm` |
| K14 — lane-based X zones (left-to-right power flow) | 4c-1c | Within-sheet horizontal layout convention |
| K15 — intra-subsystem cohesion edges (weight 0.6) | 4c-1c | Same-subsystem parts cluster tighter regardless of net topology |
| Spec-pinned `at_mm` (caller authority) | 4c-1c, 4b-8 | Author intent always wins |
| `criticality="high"` exact-coord pin | 4c-text-2 | R23 — pins `at_mm` like a caller-pinned ref |
| `placement_hint` hard-clamp pass | 4c-text-1 | R22 — top/bottom edge, avoid bands, adjacent-to-pad |

### What's missing (the keepout gap)

| Gap | Symptom | Why current passes don't catch it |
|---|---|---|
| **Per-symbol-bbox-aware repulsion** | 12-pin SOIC and 0603 cap repel each other equally; bodies can land < clearance apart | FR uses point distance; body bbox not in the loop |
| **Intra-subsystem part separation** | 57-part sheet renders as a tight pile; K13 only spreads subsystem-level, not part-level | K13 walks subsystems, not pairs of parts within one |
| **Label-stub vs neighbor body crossing** | Wire stubs from a part's pin can pass through an adjacent part's body | Stub direction is set by pin side; placer doesn't know wire routes |
| **Free-text / annotation vs body crossing** | R3/R15/R21 annotations land on top of parts when placer puts a part where the annotation was anchored | Annotation pass runs after placement; no second-pass collision check |
| **Power symbol vs body** | `power:GND` / `power:+3V3` symbols hang off pin tips; can land on top of a different part's body when parts are tightly packed | Power symbol position = pin tip + outward unit × 5.08 mm; no body-overlap check |
| **Subsystem-bbox crowding when too many parts** | K13 runs but `SUBSYSTEM_PIN_ALLOWANCE = 7.5 mm` undersizes for long-net-label parts; subsystems "look separate" but pins/labels still cross | Bbox computation uses fixed allowance, not measured label widths |

K22, K23, K24, K25, K26 in the known-issues table track these
individually (see Phase 4c-known-issues table additions).

## The closed loop, in one diagram

```
       ┌──────────────────────┐
       │ rule engine emits    │
       │  spec → primitives   │
       │  (parts + nets)      │
       └──────────┬───────────┘
                  │
                  ▼
       ┌──────────────────────┐
       │ placer assigns       │
       │  at_mm + rotation    │  ← 4c-1c K-series passes
       └──────────┬───────────┘
                  │
                  ▼
       ┌──────────────────────┐
       │ keepout passes       │ ◀── this phase
       │  (body, stub, text,  │
       │   power symbol)      │
       └──────────┬───────────┘
                  │
                  ▼
       ┌──────────────────────┐
       │ render PNG +         │
       │  ERC + visual review │
       └──────────────────────┘
```

The novel piece is **putting keepout between placement and render**
as its own pass-set, rather than trying to bolt overlap-prevention
onto the FR loop or onto the K-series.

## Phasing

Each sub-phase ships independently. None requires the later
sub-phases to land first. Test fixtures are designed so each pass
can be validated in isolation.

### 4c-keepout-1 — body-aware repulsion in FR (**shipped**)

**Scope:** replace the point-repulsion in `_place_parts` with
bbox-edge repulsion. For each pair of parts, compute the
overlap-or-distance between their effective bboxes (body + pin
extent + a small clearance), then push them apart by an amount
proportional to the overlap (or zero when separated).

**Implementation:**

- Add `_effective_bbox(part, lib_id, catalog) → (x0, y0, x1, y1)`
  helper. Already exists in `_subsys_bbox` — extract the
  per-part variant.
- In the FR loop, replace `dist = sqrt(dx² + dy²)` repulsive
  term with bbox-edge distance:
  ```
  edge_overlap_x = max(0, min(a.x1, b.x1) - max(a.x0, b.x0))
  edge_overlap_y = max(0, min(a.y1, b.y1) - max(a.y0, b.y0))
  if edge_overlap_x > 0 and edge_overlap_y > 0:
      # Bodies overlap — push apart by the smaller-overlap-axis amount
      ...
  else:
      # Bodies don't overlap — use bbox-edge distance for soft repel
      ...
  ```
- Keep the FR loop iteration count + temperature — only the
  per-pair force calculation changes.
- Pinned refs (lock / honor_spec_positions / criticality=high)
  contribute force but don't absorb it (existing behavior).

**Tests:**

- 2-part canary: two SOIC-8s + zero attractive edges. Expected:
  bodies separate by ≥ `MIN_PART_CLEARANCE_MM` (3.0 mm proposed).
- 4-part canary: 2 ICs + 2 0603 caps with one attractive net edge.
  Expected: ICs separate but caps can sit close (their bbox is
  small).
- Density canary: 30 parts on an A4 page with no roles. Expected:
  no body overlaps; layout still fits.
- Regression: existing canaries (`role_grammar_minimal`,
  `voltage_divider`, etc.) still produce byte-identical output
  unless they had latent body overlaps (in which case the diff is
  expected and reviewed).

**Exit criteria:**
- For an N-part fixture where N is too dense for clean placement,
  the placer either:
  (a) finds an arrangement with no body overlaps, or
  (b) emits a warning ("could not satisfy keepout for N parts on
      sheet X — consider splitting") and falls back to best-effort.
- Eyeball check on the 4c-text-3 solar_charger round-trip render:
  fewer body collisions vs current.

**Closes:** K22 (per-symbol-bbox-aware repulsion in FR).

### 4c-keepout-2 — intra-subsystem part separation pass (**shipped**)

**Scope:** mirror K13/K15's subsystem-separation logic but apply it
*pairwise within each subsystem*. Runs **after** K11 + FR + K13,
before snap+offset.

**Implementation:**

- New `_intra_subsystem_separate(positions, parts_by_ref, catalog)`
  helper. For each subsystem with ≥ 2 parts:
  - Compute each member's effective bbox at its current position.
  - Detect overlapping pairs. Push the part further from the
    subsystem centroid (so the cluster tightens around its center).
  - Iterate up to `MAX_INTRA_SEPARATE_ITERS = 6` passes.
- Skip parts in `pinned_positions`, `criticality="high"`, or with
  hard `placement_hint` constraints (those win over keepout).
- Skip subsystems where all members are individually placed by
  K11 or by `at_mm` (the human author's choice survives).

**Tests:**

- Canary: 8 ICs all in one subsystem, no roles. Without intra-sep
  pass: cramped cluster. With pass: spread to non-overlapping.
- 4c-text-3 round-trip re-render: subsystem_1's 57 parts should
  spread legibly across the available sheet area.

**Exit criteria:**
- Within-subsystem part bodies don't overlap (pin-extent
  clearance ≥ `MIN_PART_CLEARANCE_MM`).
- Subsystem boundary box from R1 still wraps all members
  correctly.

**Closes:** K23 (intra-subsystem part separation pass).

### 4c-keepout-3 — label-stub vs body crossing (medium, ~1-2 sessions)

**Scope:** detect when a label stub (`(label …)` + the short wire
from pin tip to label anchor) crosses through a neighbor's body
bbox; reroute the stub.

**Implementation:**

- After placement converges and label positions are computed
  (existing path: `pin_x + PIN_STUB_LENGTH`, `pin_y`), walk each
  label-bearing wire segment.
- For each segment, check `_segment_crosses_bbox` against every
  *other* part's body bbox.
- On collision: shift the label outward along the pin's outward
  direction by `LABEL_STUB_DETOUR_MM` (~5 mm) until it clears.
  If still colliding, flip the label to the opposite pin side
  (rare; only for densely-packed parts).

**Tests:**

- Canary: place a 4-pin part with one pin's net having a label,
  surround it with adjacent parts whose bodies sit on the natural
  stub path. Expected: stub detours; no `_segment_crosses_bbox`
  hits in the emitted file.
- Solar_charger re-render: visibly cleaner label routing on
  subsystem_1.

**Exit criteria:**
- For every emitted `(label …)` block, the wire from its anchor
  to the connected pin doesn't cross any non-self part's body
  bbox (verified by post-emit walk).

**Closes:** K24 (label-stub vs body crossing).

### 4c-keepout-4 — annotation / text-callout vs body crossing (**shipped**)

**Scope:** R3 / R15 / R21 / R22 / R23 / R24 / R25 emissions land
their text at coordinates derived from the part centroid or first
label endpoint. When the placer has packed parts tightly, a text
callout can land on top of a different part's body. Detect and
shift along the placer's least-occupied axis.

**Implementation:**

- After all annotation `(text …)` / `(text_box …)` blocks are
  built but before `out.write_text`, do a collision walk.
- For each annotation: check overlap with every part's body bbox.
  On collision: shift outward (away from the nearest collision
  centroid) until clear, or until `MAX_ANNOTATION_DETOUR_MM`
  (10 mm) exhausted.
- Same iterative escape pattern as label-stub detour.

**Tests:**

- Canary: 4-part fixture with a `notes:` annotation per part.
  Without keepout: some annotations land on neighbors. With
  keepout: all annotations sit in clear space.
- Solar_charger round-trip with `extracted_with_purposes.json`
  fed through (purpose annotations land cleanly).

**Exit criteria:**
- For every emitted free-text / text-box block, no overlap with
  any part body bbox.

**Closes:** K25 (text-callout vs body crossing).

### 4c-keepout-5 — power symbol vs body (small, ~1 session)

**Scope:** `power:GND`, `power:+3V3`, etc. hang off pin tips at
`pin_pos + outward_unit × 5.08 mm`. When two parts share a pin-
adjacent corner, two power symbols can collide; either of them can
also land on top of a different part's body.

**Implementation:**

- After power-symbol positions are computed (existing
  `_emit_power_symbol` path), do a collision walk.
- Power-symbol vs power-symbol: shift one along the outward
  direction by `POWER_SYMBOL_DETOUR_MM` (~3 mm).
- Power-symbol vs other-part body: same.

**Tests:**

- Canary: 4 parts each with a GND pin in close proximity. Without
  keepout: some `power:GND` symbols overlap. With keepout: all
  spaced cleanly.

**Exit criteria:**
- For every emitted `power:*` symbol, no overlap with any part
  body bbox or any other power symbol's body bbox.

**Closes:** K26 (power-symbol vs body).

### 4c-keepout-6 — keepout-aware role inference (**shipped**)

**Scope:** the root cause of the 57-part cramp on 4c-text-3
solar_charger was *no role tags*. Without roles, the placer falls
back to FR-default seeding and the K-series passes can't engage.
Inferring roles from `lib_id` + net membership patterns means
role-driven layout works on auto-inferred specs too.

**Implementation:**

- New `infer_roles_from_topology(circuit) → dict[ref, role]`
  helper. Rules-based, deliberately conservative:
  - `Connector:USB_C_Receptacle_*`, `Connector:Conn_*` → `connector`
  - `Device:R/C/L` with one endpoint on a `power_in` net + other
    on GND → `decoupling`
  - `Device:R/C/L` with both endpoints on signal nets → `passive`
  - Anything matching a curated MCU lib_id list → `mcu`
  - Anything matching a curated regulator/charger list → `power_mgmt`
  - LEDs (`Device:LED`) → `indicator`
  - Test points → `test_pad`
  - Everything else → `None` (placer fallback)
- Integrate into `infer_and_partition_subsystems_to_sheets` as a
  side-effect step (subsystem inference + role inference together).
- Surface confidence: each role assignment gets a flag for whether
  the lib_id matched a curated list (high confidence) or fell into
  a heuristic (lower confidence).

**Tests:**

- Canary: 12-part synthetic spec with no roles. Expected: roles
  inferred for ≥ 80 % of parts; rendered output looks like the
  hand-roled `role_grammar_minimal`.
- Solar_charger round-trip with role inference enabled: the
  57-part subsystem renders with ICs central, decouplers adjacent,
  connectors edge — visually closer to the human author's layout.

**Exit criteria:**
- Auto-inferred specs render *visibly more legibly* than they do
  today. Acceptance bar: not "as good as the human" but "obviously
  better than a 57-part cramp."
- ≥ 80 % role coverage on solar_charger after inference.

**Closes:** K20 (categorizer collapses without roles — already
half-closed by 4c-text-3 subsystem inference; this closes the
visual / layout half).

## Testing strategy

Each sub-phase ships:

1. **Per-pass canary** — synthetic fixture designed to exercise
   the specific keepout type. Stays small (≤ 12 parts) so eyeball
   review is fast.
2. **Negative test** — same canary with the new pass disabled
   (toggle via `layout_options.disable_keepout=True` or per-pass
   flag). Output should reproduce today's broken layout. Confirms
   the pass is doing the work, not coincidence.
3. **Density canary** — 30+ parts in a single subsystem to verify
   the pass scales.
4. **Regression** — existing canaries (`role_grammar_minimal`,
   `voltage_divider`, etc.) re-emit byte-identical UNLESS the
   keepout pass would have moved a part. Diffs are reviewed
   manually before they're accepted.
5. **Solar_charger re-render at every sub-phase close** — track
   the legibility delta over the 4c-text-3 round-trip baseline.
   The aspirational target: by 4c-keepout-6 close, the inferred
   solar_charger layout looks comparable to the human author's.

Every sub-phase logs to `renders/phase_4c_keepout_<n>/` with
`baseline` (before the pass) and `current` snapshots, plus a
per-canary surface report.

## Locked decisions

| # | Decision |
|---|---|
| 1 | **Body bbox = lib_symbol body + pin extent + 1 mm clearance.** Same convention `_subsys_bbox` uses today; extract for reuse. |
| 2 | **Pinned refs (lock / honor_spec_positions / criticality=high) win over keepout.** Author intent overrides legibility — if the human pinned two parts to overlapping coords, the placer reports a warning but emits the requested layout. |
| 3 | **Hard placement_hint constraints (R22) win over keepout.** Same reasoning as #2. |
| 4 | **Soft placement_hint cues + `criticality="medium"` weights interact with keepout via the FR loop** (their attractive edges still pull, keepout's repulsive edges still push; equilibrium is a tradeoff). |
| 5 | **Iterate, don't optimize.** Each keepout pass is an iterative refinement (max 6 passes per K13's pattern). When it can't converge in 6 passes, emit a warning and ship best-effort. Beats hanging or producing worse layouts via global optimization. |
| 6 | **Body collision is an error; label / annotation collision is a warning.** Body collisions break ERC indirectly (text overlap rendering bugs in KiCad); label / annotation collisions just look bad. Severity matches consequence. |

## Open questions

- **What's the right `MIN_PART_CLEARANCE_MM`?** 3.0 mm is the
  proposed default. Need to validate on solar_charger and a 12-pin
  IC fixture. Pull into `layout_options` per-spec override.
- **Greedy single-pass vs iterative for label-stub detours?**
  Greedy would be faster but may not converge on dense designs.
  Match K13's iterative pattern unless a measured speed problem
  surfaces.
- **Should keepout failures hard-fail the build or warn?** Decision
  #6 says body=error, label=warning. But in 4c-text-3 inference
  context, hard-failing means the agent's first emit is unusable.
  Recommended: warn + emit best-effort, surface `keepout_violations`
  in the build result so the agent can iterate.
- **How does keepout interact with the 4c-3a partitioner's pack
  threshold?** Today the partitioner decides "subsystem A + B
  share a sheet if they fit in 25 parts." Keepout adds a constraint:
  even if they fit by part count, they may not fit by spread area.
  Recommended: defer; address only if a real testbed surfaces it.
- **Per-role keepout overrides?** A `decoupling` cap is OK 2 mm
  from its consumer's body (it's *meant* to be there); a `mcu`
  IC isn't. Per-role minimum-distance overrides would tighten
  the layout. Recommended: ship the global default first; add
  overrides only when the global tuning runs out of headroom.

## Out of scope for this phase entirely

- 3D / mechanical clearance (Phase 10c if/when 3D-aware placement
  lands).
- PCB-side keepout (DRC's job; PCB autoroute already handles it
  via netclass clearances).
- Auto-resizing the sheet to fit a too-dense layout. Today the
  paper size is selected by part count (4c-1c); if keepout can't
  fit a sheet, the right answer is a bigger sheet OR splitting the
  subsystem, not magic.
- Annotation styling (font size, italic, etc.). Keepout just
  prevents collision; aesthetics stay where they are.

## Recommended ordering

4c-keepout-1 → 4c-keepout-2 → 4c-keepout-6 → 4c-keepout-3 →
4c-keepout-4 → 4c-keepout-5

Rationale:

- **4c-keepout-1 is the foundational fix** — body-aware repulsion
  in the FR loop catches most overlaps for free. Smallest visible
  win and unblocks meaningful regression-testing of later passes.
- **4c-keepout-2** layers cleanly on top — once FR doesn't
  generate overlaps, the post-pass sweeps are simpler.
- **4c-keepout-6 (role inference) jumps ahead** because it
  multiplies the value of the existing K-series passes. Without
  roles, even perfect keepout produces flat-blob layouts; with
  roles, the K-series + keepout together produce structured
  layouts.
- **4c-keepout-3 / 4 / 5** are the cosmetic-cleanup tail. They
  ship in order of how often the failure mode surfaces in real
  designs (label-stub > annotation > power-symbol).

## Relationship to other phases

| Other phase | Relationship to 4c-keepout |
|---|---|
| 4c-1c (K11/K13/K14/K15) | Keepout is a layer ON TOP — doesn't replace these passes, runs after them |
| 4c-text-1 R22 (placement_hint) | Hard cues win over keepout (Decision #3); soft cues interact via FR equilibrium (Decision #4) |
| 4c-text-2 R23 (criticality) | high pins win over keepout (Decision #2); medium just adjusts FR weight |
| 4c-text-3 (subsystem inference) | Surfaces 4c-text-3's "57-part cramp" complaint; 4c-keepout-6 closes the visual half |
| 4c-2 (pin-side stub routing) | Different problem (stub direction, not keepout). Pin-side work assumes parts are already non-overlapping; 4c-keepout-1 makes that true. |
| Phase 6c (PCB constraints) | Independent layer — schematic keepout is about visual legibility on the .kicad_sch; PCB keepout is DRC clearance. No coupling. |

## Recommended next concrete action

Open the kickoff prompt for **4c-keepout-1** mirroring the
4c-text-1 / 4c-text-2 kickoff style. The implementation slice is
small enough to fit in one session — body-aware repulsion in the
FR loop, 3 canaries (2-part, 4-part, density), regression watchdog
on existing canaries, surface report.

Before kickoff, confirm:
- `MIN_PART_CLEARANCE_MM` default (3.0 mm proposed)
- Whether failures warn or hard-fail (recommended: warn)
- Where in `_place_parts` the body-aware repulsion replaces the
  point-repulsion (read existing FR loop to confirm clean swap point)
