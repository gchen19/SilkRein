# Channel-aware power-rail router — scope & kickoff (2026-06-06)

## Why this exists
The decap-anchored rail grouping (Slice A, sessions 2–3) is the *proven* lever for the
overlay-short family: pairing each multi-pin IC power pin with its bank decap into a 2-pin
rail dissolves the chip-edge per-pin glyph cluster that decap wires were crossing (mcu
overlay 6→2). But it **trades overlay shorts for wire×stub crossings** (mcu faithful
`wire×segment cross` 1→3) and the faithful gate correctly rejects it. The root cause is
architectural, and a router rework — not another lever — is the fix.

See `design/sch_gd_decrowd_placement_kickoff_2026-06-05.md` (sessions 1–3) and
`memory/project_sch_gd_overlay_short_lethal_20260605.md` for the lever history.

## Root cause (grounded in the code)
Power-net geometry is produced by **two sequential passes that don't know about each other**:

1. **Rails** — `glue._rail_power_net` routes the wire(s) joining a power group's pins via
   `routing.Router.route(a, b, obstacles)`. Obstacles = part bodies + foreign pin keepouts
   (and, in the reverted Slice C, already-emitted foreign *wires*). It then places ONE
   `PowerSym` per group (`_add_symbol`).
2. **Glyph stubs** — each `PowerSym` needs a short wire from its pin (`ps.at`) out to the
   drawn glyph (`ps.sym_at`); that polyline is `ps.stub`. It is resolved AFTER routing, in
   `glue._place_power_keepout` (in-memory) and again at serialize time
   (`serialize._relocate_crossing_stubs`). The faithful gate reads the **serialized** stubs.

The stub placer's escape is **narrow and single-axis** (`serialize._pwr_stub_candidates` /
`glue._PWR_STUBS_MM`×`_PWR_LATS_MM`): it only tries the glyph's own `outward` axis × 4 stub
lengths × 5 lateral offsets — *every candidate points the same way*. And:
- `glue._PWR_SEG_HARD_KINDS = {body, pin, pwrstub}` — **"wire" is NOT hard**, so the
  in-memory placer doesn't even avoid foreign rails (only a SOFT tiebreaker,
  `_PWR_SOFT_KINDS`).
- `serialize._relocate_crossing_stubs` *does* treat wire as hard (`_SEG_HARD` includes
  "wire") and re-tries the candidates — but it can only **relocate within that same narrow
  fan**; it cannot move a rail. In a dense decap-rail field every outward candidate is
  blocked, so the crossing stub survives (mcu's 3).

So: **rails are routed greedily into space the glyph-stubs will need, and the stub placer
has nowhere to escape.** Two passes optimizing in sequence ⇒ the second is boxed in.

The hand-wired gold proves it's solvable on the same parts (`_HAND_GOLD`: mcu `(0,2,11,1)`,
four_sided `(0,0,10,1)` — 0 overlay, 0 crossings): gold lays the bank's rails AND glyphs in
coordinated planar lanes (each pin→decap rail and each glyph-stub in its own corridor).

## Goal
A power-net geometry step that **co-plans rails and glyph-stubs** so that, for a decap-bank
IC, neither the rails nor the stubs cross (different-net), AND the per-pin glyph cluster is
gone. Target: the decap-anchored grouping lands a *faithfully*-clean win (overlay ↓ AND
`emitted_segments` wire×{wire,stub} crossings NOT up) on mcu, then four_sided.

Anti-Goodhart: measure on **`emitted_segments` (wires + power-stubs)** — the faithful gate
`test_exp_d_wire_cross_no_regression` — NOT `geometry.wires` (which hid the stub crossings
and made Slice C look clean). Gold ≤ ours per metric. Default-off byte-identical.

## Design options
### A. Reserve stub channels before routing (cheapest, partial)
Before `_rail_power_net` routes a decap-bank's rails, compute each power pin's and each
decap-glyph's intended **stub channel** (a thin bbox along `outward` for the chosen tier)
and add them to the rail router's obstacle set. Rails then route *around* the reserved stub
lanes. Reuses the existing `Router.route` obstacle model — no new router.
- Pro: small, local to `_rail_power_net`; directly supported.
- Con: a fixed pre-reservation (one tier, one axis) may over-constrain and force a rail to
  not route → fallback to per-pin glyph → overlay returns. Needs the reservation to match
  the tier the stub placer will actually pick (couple the two).

### B. Widen stub escape (multi-bend / multi-axis stubs)
Let a glyph-stub route as a real multi-bend path (via `Router.route`) around rails, and add
alternate-cardinal candidates to `_pwr_stub_candidates` (not just the `outward` axis). The
existing `_relocate_crossing_stubs` becomes a true router call instead of a fixed-fan
re-enumeration.
- Pro: stubs can thread a dense field; reuses the router.
- Con: a long bent stub reads worse (and may rake pin-text); only helps if a corridor
  exists at all. Partial on its own.

### C. Joint comb-router for a decap-bank cluster (the real fix)
Treat one IC's power bank as a single planar routing problem: assign each (pin, decap, VCC/
GND) to a **lane** and emit rails + glyph-stubs together so they nest like a comb (gold's
arrangement). Concretely: order the decaps along the bank axis to MATCH the pin order
(planar pairing, not nearest — the session-3 greedy pairing is what crossed), put each
side's VCC rail and GND rail in separated channels, and place each glyph at the lane's
outboard end so its stub runs *along* its own lane (never across a neighbor's rail).
- Pro: reproduces gold; solves overlay + wire×wire + wire×stub together.
- Con: most work; a real per-cluster planner (lane assignment + ordering + channel
  separation). This is the "channel-aware router" proper.

## Recommended slicing
1. **S0 — measurement harness (fast).** A standalone script that, for a given combo, emits
   each fixture and prints `emitted_segments` wire×wire AND wire×stub crossings + overlay,
   so iteration doesn't pay the 25–63 min selector gate. (The selector slowness — orient
   O(N²) — is a separate cleanup; see below.) This is the per-iteration oracle.
2. **S1 — planar pairing (part of C, cheap, testable alone).** Replace session-3's
   greedy-nearest `_decap_anchored_groups` with an **order-matching** pairing: sort IC power
   pins and bank decaps along the bank's principal axis and pair in order. Measure: does
   mcu's wire×stub drop with pairing alone (rails no longer cross each other ⇒ fewer stub
   conflicts)? Likely necessary-not-sufficient.
3. **S2 — reserve + couple (A, coupled to the stub tier).** Reserve each glyph's stub lane
   at the tier the placer will pick, add to rail obstacles, and route rails around them.
   Validate on the S0 harness: mcu wire×stub → 0 with overlay still ↓ and no route-fallback
   overlay regression.
4. **S3 — channel separation (C finish).** Separate each side's VCC/GND lanes so the two
   rails to the same decap don't cross (the four_sided holdout: 8 power pins / 4 decaps).
5. **S4 — land via the per-board selector** (the session-3 override is already written and
   correct *except* its crossing guard used `geometry.wires`; switch it to the faithful
   `emitted_segments` measure). Then ratchet `_OVERLAY_SHORT_CEIL` down on the cleared
   fixtures + the build_project emit-block (WIRE_OVER_PIN_STUB rollout pattern).

Stop after any slice that doesn't move the faithful metric — each is independently measured
on S0. S1+S2 may already clear mcu; S3 is for four_sided.

## Validation contract (every slice)
- **Faithful metric only:** `emitted_segments` wire×wire AND wire×stub (the scaffold
  `test_exp_d_wire_cross_no_regression` / `_emit_and_detect`), plus overlay-short count and
  the `_orient_override_metrics` family (wofp/wops/wtb). A win must lower overlay WITHOUT
  raising any crossing class.
- Gold ≤ ours; the 6 clean fixtures hold `(0,0)` lethal/HARD; default-off byte-identical.
- The selector override's crossing guard MUST use `emitted_segments`, not `geometry.wires`
  (the session-3 bug that let the regression through).
- Targets: mcu overlay 6→≤2 with wire×stub ≤1 (its floor); then four_sided overlay 4→0.

## Non-goals / risks
- NOT a general autorouter — scoped to power-net rails + glyph-stubs for a decap-bank IC.
- Route-fallback risk: over-reserving channels can make a rail un-routable → per-pin glyph
  fallback → overlay returns. Couple reservations to the actual stub tier; prefer failing
  to NOT-apply (selector rejects) over shipping a regression.
- ⚠ Selector is SLOW for iteration (orient O(N²) gate + per-candidate builds: scorecard
  suite ~25 min, scaffold ~63 min). Do NOT iterate through the full gate — use the S0
  harness. A separate worthwhile cleanup: the in-memory honest-pool re-score for the orient
  gate (see `project_sch_gd_connection_aware_orient_20260602`) would cut this dramatically.

## Status
Scoping only — no code. Built on `sch-gd-decrowd` (`9154001`, off `5bde03a`). The session-3
lever implementation (decap-anchored grouping + outboard glyph + foreign-wire obstacles +
selector override) is reverted out of `sch-gd-decrowd` HEAD and is the S1/S2/S4 starting
point. ⚠ **Recoverability (corrected 2026-06-06 review):** it is NOT in the `sch-gd-decrowd`
history — the session-3 commits (`9154001`, `b229fbe`) touched design markdown ONLY, the
code was never committed there. The implementation lives on **`470276d`** ("experiment base:
carry uncommitted sch-gd-decrowd rail-grouping WIP", parent `b229fbe`), reachable ONLY from
the **local-only, UNPUSHED** branch `sch-gd-bend-penalty` (an unrelated bend-penalty
experiment). It is GC-vulnerable. **Before relying on it: `git tag` or push `470276d`.**
Rediscover via `git log --all -S _decap_anchored_groups`.

## Review notes (2026-06-06)
Independent review against the code on `sch-gd-decrowd`. **Verdict: approve the direction —
the root-cause analysis is accurate (every load-bearing claim verified against source) and
the anti-Goodhart contract is right — but tighten 1–3 before writing code.**

### Verified accurate (the doc is honest about the code)
- Two-pass architecture: rails first via `Router.route`, obstacles = non-member bodies +
  foreign pin keepouts (`glue.py:1016-1018`); stubs after (`_place_power_keepout` →
  `serialize._relocate_crossing_stubs`).
- The hard/soft asymmetry: `_PWR_SEG_HARD_KINDS = {body,pin,pwrstub}` (`glue.py:194`, wire
  SOFT) vs serialize `_SEG_HARD` includes "wire" (`serialize.py:334,453`).
- Single-axis stub fan: `_pwr_stub_candidates` only steps along `ps.outward`; the "fan" is a
  perpendicular jog, not a direction change (`serialize.py:278-287`). "Every candidate points
  the same way" is literally true.
- `_HAND_GOLD` mcu `(0,2,11,1)` / four_sided `(0,0,10,1)`; `_OVERLAY_SHORT_CEIL` mcu `6` /
  four_sided `4`; faithful gate `test_exp_d_wire_cross_no_regression`/`_emit_and_detect` over
  `emitted_segments` — all match the numbers in this doc.

### Concerns to resolve (ordered by importance)
1. **The target concedes the router-vs-placement question instead of testing it.** On the
   metric this scope optimizes, gold mcu is **0 overlay / 0 crossings** (overlay+crossing are
   tracked OUTSIDE the lex 4-tuple — gold's HARD=2 is something else). The target "≤2 / ≤1,
   its floor" is never *derived*. A comb-router (C) can reorder pin↔decap pairing and place
   the power glyphs (`_add_symbol`) but CANNOT move the decap part **bodies** — those are
   fixed upstream by the placer; gold reaches 0/0 partly because gold *places* decaps in
   lanes. So ≤2 may be the placement cap leaking through — the exact router-vs-placement
   oscillation in the memory trail. **FIX:** make S0/S1's FIRST step the cheap geometric
   test "given mcu's current decap placement, is a 0-crossing comb possible at all?" If yes,
   drop the hedge and target 0/0. If no, the scope is mis-aimed — router gets 6→2, the last 2
   are placement-bound → escalate to the placer, do NOT grind S3.
2. **S4's emit-block contradicts the ≤2 target.** S4 bundles a per-fixture test-ceiling
   ratchet (fine at ≤2) with a global `build_project` emit-block (hard). Per the
   WIRE_OVER_PIN_STUB precedent, a global emit-block needs **0** on every fixture or it blocks
   the offending fixture's own emit (`test_dense_fixture_has_no_lethal_shorts`). At ≤2 the
   emit-block is unreachable. **FIX:** split S4 — ship the test-ceiling ratchet, DEFER the
   emit-block until 0 (or commit to 0, which folds into concern 1).
3. **Recoverability claim was wrong (corrected in Status above).** `470276d` on the unpushed
   local-only `sch-gd-bend-penalty`; tag/push it before relying on it.
4. **Option B dropped without measurement — against the doc's own "measure everything"
   ethos.** The slicing is actually hybrid A (S2) + C (S1,S3); B (alternate-cardinal stub
   candidates + make `_relocate_crossing_stubs` a real router call) is silently omitted. B is
   the cheapest lever, orthogonal to A/C, and is the natural fallback for the doc's stated
   route-fallback risk. **FIX:** measure B on S0 as an S1.5 before discarding, or hold it
   explicitly as the route-fallback mitigation.
5. **"Principal axis" pairing (S1) breaks on four_sided.** It is a 1-D model; four_sided has
   8 power pins / 4 decaps on FOUR sides — no single principal axis. The comb/lane
   abstraction is implicitly per-side. **FIX:** make lanes (and S1's axis) per-side, or
   four_sided's S1 is ill-defined (and four_sided is the S3 holdout).
6. **S0 must replicate the selector's ACCEPTANCE PREDICATE, not just its measurements.** The
   selector (`_orient_override_metrics`, `glue.py:2795`) gates on honest-area + the lex tuple,
   not only crossings. A crossings-only S0 can greenlight a config the 25–63 min selector then
   rejects. **FIX:** S0's output must include everything the selector's accept/reject reads,
   and the selector's crossing guard + S0 must share ONE `emitted_segments` code path.
7. **No top-level kill criterion.** Given the family's NO-GO history, name the condition that
   falsifies the router hypothesis → escalate to placement. Concretely: "if S1+S2 don't get
   mcu to overlay↓ with wire×stub ≤1, the residual is placement-bound — do NOT start S3;
   re-place mcu's decaps." (Same decision as concern 1, stated as a stopping rule.)

### Keep
Anti-Goodhart `emitted_segments` contract (the precise Slice-C lesson); gold-as-existence-
proof (valid IFF the target equals gold's 0/0 — see #1); S0-first; default-off byte-identical
+ "prefer failing to not-apply over shipping a regression."

## Experimental validation (2026-06-06) — concern #1 resolved: the comb IS required

Concern #1 asked for the cheap falsification test *before* coding. It was run (feasibility
probe + a 3-experiment campaign: `design/sch_gd_pin_anchor_experiments_2026-06-06.md`,
renders `kicad_mcp/renders/sch_gd_pin_anchor_20260606/`). Findings that change this scope:

**1. mcu's floor crossing is ONE defect, placement-induced, and NOT topologically forced.**
The post-relocate floor is a single `nRESET wire × C4 VDD-glyph` crossing, caused by the
placer leaving the nRESET pull-up **R1 ~50 mm from the pin2 it serves** (gold places it
adjacent). So the "≤1 floor" in the Targets line is a placement artifact, not an irreducible
router floor — **drop the ≤1/≤2 hedge; the honest target is gold's 0/0.**

**2. Placement alone is NOT the answer (the "escalate to placement instead" branch of concern
#1 / #7 is wrong).** Relocating R1/R2 adjacent to their pins (the existing `pin_anchor` lever)
*does* kill the crossing (1→0) — but it jams the resistors' power glyphs into the pin column,
exploding the honest area-weighted legibility cost **7.8 → 90** (one stacked-glyph overlap +
pervasive pin-text crowding). `power_glyph_refine` recovers the overlaps (90 → 19.5) but
**plateaus at ~2.5× gold** on irreducible pin-column crowding. So placement fixes the wire
but exposes a glyph-placement problem placement can't close.

**3. The comb is required — gold dominates every reachable config.** On the `(crossing,
overlay, honest-area)` frontier, **gold = (0, 0, 12) and NO generated config reaches it**
(best crossing-0 generated point is overlay 4 @ area 85, or overlay 7 @ area 19.5). The gold
render shows the mechanism: gold **spreads the decaps into separated lanes down the full pin
column, each glyph dropped into its own whitespace corridor.** This confirms the comb (C) is
the real fix — not placement-alone, not router-alone.

### Consequences for the slicing
- **S1/S3 — lane separation is load-bearing for mcu too, not just four_sided.** The slicing
  note "S1+S2 may already clear mcu; S3 is for four_sided" is wrong: order-matched *pairing*
  (S1) does not produce gold's cleanliness — the **lane separation + per-glyph corridor** (S3)
  is what gold uses, and mcu needs it. Promote S3 from "four_sided finish" to the core of the
  comb. Pairing alone is necessary-not-sufficient (as the doc already hedged).
- **The comb must co-plan GLYPH lanes, and probably DECAP SPACING.** Gold's lanes use empty
  pin-row gaps between decaps (it *spaces* the decap bodies to leave glyph corridors). A comb
  scoped to "rails + glyph-stubs, decap bodies fixed" (Non-goals line) hit a 2.5×-gold
  crowding wall in E2 precisely because the default decap spacing leaves no glyph-lane room.
  **OPEN SCOPE QUESTION:** either widen the comb to re-space decap bodies (it becomes a joint
  placement+routing pass), or confirm the placer already leaves enough channel — untested.
- **S4 will NOT auto-select the comb as written — NEW BLOCKER (extends concern #6).** The
  selector's objective is honest **area**, which is BLIND to the overlay-short and crossing
  tiers, AND a gold-like spread *costs more area* than the crowded default (gold 11.99 >
  default 7.78). Verified end-to-end: wiring `pin_anchor` into `_AUTO_LEVER_CANDIDATES` was a
  **byte-identical no-op corpus-wide** (scorecard gate 63✓, 27.5 min) — it is never picked
  because it only raises area. So a *correct* comb would be rejected by the selector the same
  way. **S4 must add an overlay/crossing term to the selector objective** (not just switch the
  crossing guard to `emitted_segments`), or the comb only ever works as a forced lever. This
  is the single biggest addition to the plan.

### Net verdict
Proceed with the comb (C), but: (a) target gold's 0/0, not ≤1/≤2; (b) make **lane separation**
the core, not an S3 afterthought; (c) resolve the decap-spacing scope question early (it may
make this a joint placement+routing pass); (d) treat the **selector-objective fix as a
prerequisite for S4**, since area-minimization actively rejects gold-like layouts.

## Comb work — session start (2026-06-06)

The visual-short hardening (H0–H2 + H4) is **shipped** (`a02303f` on `sch-gd-decrowd`): the
selector won't *pick* a movement that raises a visual short, the emit-block can *refuse* one,
and the ratchet *locks* every fixture's floor. **So the comb can now iterate safely** — any
regression it introduces is caught by the guards, and the ratchet records each gain.

**S0 — oracle DONE.** `kicad_mcp/scratch/comb_oracle.py`: for a lever combo, emits each fixture
via a single `_run_once` (no slow auto-selector) and prints faithful `(overlay, crossing)` +
lethal/HARD vs the baseline floor. The per-iteration tool for every comb slice. Usage:
`python scratch/comb_oracle.py [lever ...] [--fx <fixture> lever ...]` (main-venv +
`PYTHONPATH=worktree`). Validated: reproduces the floors.

**Grounding — no existing lever cleanly fixes mcu (oracle-measured):**

| combo | mcu (ov,cr) | four_sided (ov,cr) |
|---|---|---|
| floor | 6, 1 | 4, 0 |
| `decap_power_hop` | 5, **4** ⛔ (hops cross) | 4, 1 |
| `decap_anchor` | 5, 1 (honest-area 7.8→95 sprawl) | 5, 0 |
| `connection_aware_orient` | 6, 1 (no-op) | **2, 0** ✓ (but historic hidden `wire_over_foreign_pin`) |

Confirms the feasibility verdict: **mcu is placement-coupled** — hops cross, decap_anchor
sprawls, orient is a no-op; nothing reaches gold's `(0,0)`. four_sided's `orient` (overlay 4→2)
is a partial win modulo the `wire_over_foreign_pin` the selector's override correctly rejects.

**Revised slice plan (supersedes the original S1–S4 order):**
- **S0 ✓** oracle.
- **S1 — lane-ordered pairing — IMPLEMENTED (lever `lane_pairing`, default-off byte-identical).**
  `_decap_anchored_groups` recovered from `470276d` with the greedy-nearest pairing REPLACED by
  **axis-sorted (planar) rank pairing** (sort IC power pins + bank decaps along the pin column's
  principal axis, pair in order); routed through `_rail_power_net`'s existing 2-pin rail logic.
  ⛔ **Oracle result: net-NEGATIVE alone** — mcu (6,1)→**(7,3)** (overlay +1, crossing +2),
  four_sided (4,0)→(4,0) but **+1 HARD**. Forming the cap→pin rails WITHOUT lane separation to
  give them room makes the rails cross each other and the glyph stubs. So pairing is not just
  necessary-not-sufficient — it REGRESSES on its own; it only pays off with S3 (lane separation
  + decap re-spacing). **Kept default-off (lever-only foundation for S3), NOT a candidate.**
  Confirms S3 is the load-bearing slice.
- **S3 (promoted) — lane separation + decap re-spacing (THE core).** This is where mcu gets
  fixed: spread the bank decaps into separated lanes down the pin column and drop each glyph
  into its own corridor (gold's mechanism). This is **joint placement+routing** — the comb must
  influence decap *body* spacing, not just rails/glyphs (the resolved "open scope question").
- **S2 — reserve stub lanes** folds into S3's lane assignment.
- **S4 — land.** The H2 guard + H4 ratchet are the prerequisite (now shipped); flip
  `strict_visual_short` per fixture as each floor reaches `(0,0)`.

**Concrete next step:** S1 — recover `470276d:_decap_anchored_groups`, swap greedy→lane-ordered
pairing behind a default-off lever, measure mcu/four_sided wire×stub on S0. Then S3 (the core).

### S3 — WIP progress (2026-06-06): channel separation validated, planner needed

S3 mechanism added under the same `lane_pairing` lever (default-off, byte-identical confirmed
all 8 + scorecard 81✓): (1) route each power net's rails AROUND the other net's already-routed
rails (thin-bbox obstacles) so VDD/GND get separate channels; (2) keep the member multi-pin IC
body a keepout so the re-routed spine doesn't cut through the chip.

Oracle progression on mcu (floor (6,1)):
- S1 alone: (7,3) — rails added, no channels → overlap+cross.
- S1 + channel-sep: **(3,1)** overlay −4 ✓ BUT **+4 wire_through_body HARD** (GND spine pushed
  into U1 body).
- S1 + channel-sep + IC-body keepout: **(5,1) HARD 0** — clean, a modest win over the floor.

**Two findings that define the remaining S3 work:**
1. **Channel separation is the right mechanism** — it drops mcu overlay 6→3 (the
   `inter_net_wire_overlap` spine collisions). Confirmed.
2. **Obstacle-avoidance is too crude** — there's an overlay↔HARD tension: tight separation gets
   overlay to 3 but routes through the body (HARD); the body keepout trades it back to overlay 5
   (clean). And four_sided REGRESSES ((4,0)→(6,1)) — global obstacle-avoidance is not per-SIDE
   lanes for a radial IC. Reaching (0,0) cleanly + handling four_sided needs the **deterministic
   per-cluster lane planner**: assign each (net, side) an explicit x/y channel and route rails +
   drop glyphs into reserved corridors (gold's layout), instead of routing-around-obstacles.
   Plus mcu's residual crossing (1) is the nRESET pull-up (R1 far from pin2) — placement, needs
   `pin_anchor`-style adjacency, not the rail router.

**State:** `lane_pairing` carries S1 + S3-obstacle-channel-sep as a default-off WIP foundation
(mcu modest clean win; four_sided regresses → lever-only, not a candidate). NEXT = the
deterministic per-side lane planner (assign channels + corridors) + couple pull-up adjacency.

**⚠ EYEBALL (renders `renders/sch_gd_comb_s3_20260606/`): the WIP is NOT yet a visible win.**
The metric moved (mcu overlay 6→5) but the RENDER is a wash — mcu trades the overlay for
mid-section LABEL CROWDING (`C2`/`Cbulk`/`R1` overlap), and four_sided is visibly WORSE (the
radial QFN center is an unreadable knot). Gold (`renders/sch_gd_pin_anchor_20260606/gold.png`)
is the visible target (spread lanes + glyph corridors + adjacent pull-ups, legible, (0,0)).
**Do not mistake the metric nudge for a win** — only the deterministic planner (steps 1–3)
produces a gold-like render. The eyeball is the real acceptance test, per CLAUDE.md.

## Next-session plan (2026-06-06 handoff)

The remaining comb work is the **deterministic per-cluster lane planner** — replace the crude
route-around-obstacles channel-sep (the WIP) with explicit channel/corridor assignment, gold's
mechanism. Everything below is default-off under `lane_pairing` (or a new `comb_planner` lever)
until it's a clean win; the H0–H2/H4 guards + the `scratch/comb_oracle.py` oracle make iteration
safe and fast (iterate on the oracle; run the full scorecard+scaffold gates only before commit).

### The planner algorithm (per decap-bank IC, single-column first = mcu)
Geometry recap (mcu): pins in one column at x≈134.6 pointing LEFT; cap region to the left
(x≈115–128); the rail channel is the gap between (x≈128–134).
1. **Lane-order pairs (S1, done):** each power pin ↔ its bank decap, axis-sorted.
2. **Assign per-NET rail channels (explicit, not obstacle-avoidance):** reserve a VDD spine at
   x = pin_x − dV and a GND spine at x = pin_x − dG, with dV ≠ dG separated by ≥1 grid (1.27).
   Each cap's rail = cap_pad → (horizontal into its net's channel) → (vertical along its net's
   own spine x) → (horizontal to the IC pin). Two nets ⇒ two non-overlapping channels ⇒ the
   `inter_net_wire_overlap` (S3's overlay) goes to 0 by construction, and no body crossing
   (spines sit in the reserved gap, left of the body).
3. **Glyph corridors:** drop each glyph into a y-lane in the whitespace beside its cap (VDD up /
   GND down per orientation), at an x clear of both rail spines — so glyph stubs never cross a
   rail (the original 6 `wire_over_power_glyph`). One glyph per net-driver (not per pin).
4. **Decap re-spacing (placement-coupled — the resolved open question):** if a bank's decaps are
   too crowded for step-3 corridors, spread the decap BODIES along the column axis (gold uses
   empty pin-row gaps) so each cap+glyph gets a clear lane. The planner MUST be allowed to move
   decap bodies — it is joint placement+routing, not rails/glyphs-only.

### Concrete steps (ordered, each measured on the oracle)
1. **Single-column planner → mcu overlay/crossing-rail to 0.** Implement steps 2–3 above for a
   one-sided IC, replacing the WIP obstacle-channel-sep inside `_rail_power_net`'s `lane_pairing`
   branch. Target: mcu `(0,1)` (overlay 0; the lone crossing is the nRESET pull-up, step 2 below).
2. **Pull-up adjacency → kill mcu's residual crossing.** Couple `pin_anchor` (place the
   nRESET/BOOT0 2-pin R flush at its IC pin) WITH the comb so its glyph-crowding side effect
   (the H2 finding: honest-area 7.8→90) is absorbed by the step-3 glyph corridors. Target: mcu
   `(0,0)` clean, honest-area near gold (~12), HARD 0.
3. **Per-side generalization → four_sided.** Run steps 2–3 per SIDE (each side's pins + decaps
   get channels in that side's outward direction; the axis is per-side). Handle corners. Target:
   four_sided `(0,0)`.
4. **S4 — land.** Add the comb to `_AUTO_LEVER_CANDIDATES` (now a clean win, so the selector
   picks it; the H2 visual-short guard + min-area objective accept it since gold-like area ≈
   default). Re-measure honest-area so it isn't sprawl-rejected. Then **ratchet
   `_VISUAL_SHORT_FLOOR` to (0,0)** on the cleared fixtures and **flip `strict_visual_short`**
   per fixture (the H1 emit-block then hard-blocks any reappearance — "never see them again").

### Validation loop (per the hardening)
Oracle (`python scratch/comb_oracle.py [combo]`) for every change; full gates
(`pytest tests/test_sch_gd_scorecard.py tests/test_sch_gd_scaffold.py`) before each commit;
keep default-off byte-identical until step-4 lands it. The scaffold gate is the one that catches
rail/rake regressions (it caught H2's opamp and would catch a planner that rakes pins).

### Risks / decisions for next session
- **Channel widths/offsets** must be grid-aligned (1.27 mm) and fit the cap-to-pin gap; if the
  gap is too narrow, step-4 decap re-spacing must widen it.
- **Glyph-corridor assignment** for dense banks (mcu's 4 VDD + 5 GND) — may need >1 corridor
  column; the H4 honest-area metric is the guardrail against re-crowding.
- **four_sided corners** (a pin near a corner belongs to which side's channel?) — pick by the
  pin's outward cardinal.
- **Selector area objective (S4):** confirm the gold-like comb layout's honest area is ≤ the
  default's so the selector doesn't reject it (the H2 deviation note); if it's higher, the
  selector needs the visual-short term promoted above area (the deferred objective change).
- **Scope creep:** the planner touches the decoupler PLACEMENT pass (`_spread_decoupler_caps` /
  decoupler-snap), not just `_rail_power_net` — budget for a joint placement+routing change.

## ✅ comb_planner IMPLEMENTED — deterministic single-column planner (2026-06-07)

The deterministic per-cluster lane planner is **built** as a default-off lever `comb_planner`
(glue.py): `_comb_replace_decaps` (placement) + `_emit_comb_teeth` (routing) + a
`_place_power_keepout` pre-placed-glyph respect. It reproduces gold's comb mechanism for the
**single-column** case (mcu) and is the closest any approach has gotten to gold.

### What it does (the resolved mechanism)
1. **Decap RE-SPACING (placement)** — for the dominant decap-bank IC whose power pins form ONE
   ±X column, re-place each bank cap into a pin-adjacent lane: VDD pad level with its IC VDD pin
   (straight rail), oriented so the GND pad faces the adjacent IC GND pin (pad order matches pin
   order ⇒ the two rails of a tooth never cross — the comb invariant). One tooth per IC VDD pin;
   extra caps sharing a tooth stack OUTBOARD in X (not Y), sharing the tooth's two horizontal
   rails (gold's Cbulk-beside-C1).
2. **Bespoke co-planned tooth EMISSION** — `_emit_comb_teeth` draws each tooth's two rails +
   exactly one VDD + one GND glyph on the OUTERMOST cap, stubbed OUTBOARD with an EXPLICIT
   ≥5 mm stub (clears the cap body — the narrow corridor defeats the generic placer's
   shortest-tier pick). It claims those pins so the per-net `_rail_power_net` skips them. This
   was the load-bearing fix: the independent per-net router CANNOT co-plan rails+glyphs (every
   tweak traded overlay↔crossing↔HARD); the comb must emit both rails of a tooth together.

### Result (mcu, FAITHFUL scorer w/ driven_power_nets, renders `renders/sch_gd_comb_planner_20260606/`)
| combo | overlay | crossing | lethal | HARD | note |
|---|---|---|---|---|---|
| floor (selected) | 6 | 1 | 0 | low | |
| `comb_planner` alone | 4 | 0 | 20 ⛔ | 2 | R1/R2 still in the column → lethal |
| + `pin_anchor`, naive rails | 1 | 0 | 2 | 11 | rails cut R1 body + foreign pin |
| **+ obstacle-aware rails + 10.16 glyph stub** | **1** | 1 | **1** | **2** | ⭐ near-gold |

`comb_planner` is **COUPLED to `pin_anchor`**: alone it leaves the nRESET/BOOT0 pull-up resistors
(R1/R2) IN the cap column → lethal shorts (20). `pin_anchor` moves them flush to their signal pins.
Together with obstacle-aware rails + a 10.16 mm glyph stub: **mcu (overlay 1, crossing 1, lethal 1,
HARD 2)** — the render is essentially **gold's comb** (4 spread teeth, GND glyph above / VDD glyph
below each, outboard; R1/R2 flush at pins 2/32; clean rails). This is by far the closest to gold's
(0,0) in project history (the floor was (6,1) with low HARD).

Two fixes landed this session got there from the first naive emission (lethal 2, HARD 11):
- **Obstacle-aware rails** (`_emit_comb_rail` routes via `Router.route` with the non-tooth bodies +
  foreign pins as obstacles, naive-L fallback) — eliminated ALL `wire_through_body` (4) and
  `wire_through_foreign_pin` (1). The remaining lethal/crossing is the C4 GND rail DETOURING wide
  around R1 (still pin-anchored INTO its channel) — the residual pin_anchor↔comb coupling.
- **10.16 mm outboard glyph stub** (was 5.08) — pushed the comb glyphs clear of the cap captions,
  dropping `label_over_annotation` 7→2.

### Remaining residue (lethal 1 + HARD 2) — the last coupling
- **pin_anchor↔comb coupling** (the lethal + the crossing): R1 (anchored to nRESET/pin2) lands in
  C4's GND-rail channel; the rail detours wide around it → 1 overlay + 1 crossing. Fix = place
  R1/R2 WITHIN the comb (aware of the rail channel) instead of via the uncoordinated `pin_anchor`.
- **2 residual caption grazes** + **`critical_attach_far` C3** (bulk cap on the BOTTOM tooth;
  gold puts it on the TOP) + a **`same_net_power_symbol_overlap`** — minor placement refinements.

⚠ A correctness bug found+fixed this session: the shared-tooth emission first picked the INNERMOST
cap as the rail/glyph anchor (`min` of the outboard projection), leaving the outer (bulk) cap
FLOATING (claimed-but-unrouted — an ERC `pin_not_connected` the visual scorer misses). Fixed to
`max` (outermost) so the rail spans every cap.

### UPDATE 2026-06-07 (cont.) — the coupling slice: mcu now electrically CLEAN at HARD 2 = gold
Two more fixes drove the residual from (lethal 2, HARD 11) → **(overlay 1, crossing 0, lethal 0,
HARD 2)** — HARD now MATCHES gold (0,2,11,1), zero electrical shorts, render = gold's comb:
- **Straightest-gnd-rail claiming + orientation** (`_comb_replace_decaps`): jointly pick the cap
  flip AND the gnd pin that minimize the GND rail's VERTICAL run (align the gnd pad to its gnd
  pin). This kills the residual **crossing** — the nRESET wire's jog used to cross C4's GND rail
  because C4 claimed the NEARER gnd pin (pin3, below nRESET) and the gnd-up pad (above nRESET) made
  the rail straddle the nRESET row; claiming the ALIGNED gnd pin (pin1, above nRESET) keeps the
  rail straight and clear. (crossing 1→0, overlay→0.)
- **Comb rails are HARD in the power-symbol-placement occupancy** (`occ.add_segment(... pwrstub)`
  for `comb_rail_wires`): a LEFTOVER in-band IC gnd pin's standalone glyph (mcu pin3, the gnd pin
  stranded by the straightest-claim) was jogged ONTO C4's VDD rail → a real `wire_through_foreign_pin`
  VDD↔GND short. Feeding the comb rails as hard obstacles stops that: the glyph stays at its pin →
  the short becomes a mere visual `wire_over_power_glyph` (overlay 1, no electrical connection).

**Honest call: shipped the electrically-correct state (overlay 1, lethal 0), NOT the prettier
(overlay 0, lethal 1).** The latter games the anti-Goodhart visual metric while leaving a real
VDD↔GND short — exactly the Goodhart trap the scope warns against. The 1 residual overlay is pin3
(the leftover GND pin in the congested top band: pin1-GND/pin2-nRESET/pin3-GND/pin4-VDD within
7.6 mm). The TRUE root is the **nRESET wire's jog** — `pin_anchor` centers R1 ON pin2 so its
connecting pad lands 3.81 mm off → the wire jogs through the band. **The clean finish = straighten
that wire** (align the pull-up's connecting PAD to the IC pin, not its center), so C4 can claim the
adjacent gnd pin (gold's assignment, leftover pin1 at the clean top edge) with no jog to cross.
That's a `pin_anchor` change (shared with bq25622 → needs its own byte-id validation), deferred as
the next slice. Default-off byte-identical preserved (scorecard 79✓; corpus oracle: other 7 fixtures
byte-id with the lever ON, four_sided multi-side SKIPPED).

### Verdict + next steps
The comb is the **right mechanism, now proven**: decap re-spacing dissolves the overlay shorts
(6→1) and bespoke co-planned teeth hold crossing at 0 — confirming the scope's central thesis
end-to-end. It is **default-off, byte-identical when off, byte-identical on the other 7 fixtures
when ON** (four_sided is multi-side → SKIPPED, deferred; opamp etc. are score-neutral). Shipped
as a lever-only WIP foundation (NOT in `_AUTO_LEVER_CANDIDATES`); 4 new `tests/test_comb.py`.
**Obstacle-aware comb rails + straightest-gnd-claiming + comb-rails-hard are DONE** — mcu is now
(overlay 1, crossing 0, lethal 0, HARD 2 = gold), electrically clean.

### ✅ Per-side generalization DONE (2026-06-07) — four_sided now solved
`_comb_replace_decaps` / `_emit_comb_teeth` / `_emit_comb_rail` are now **axis-general**: the IC's
power pins are grouped by SIDE (outward cardinal), and one comb is built per side — cap oriented
along that side's edge (vertical for L/R = pads stack in Y; horizontal for U/D = pads stack in X),
placed OUTBOARD in the side's direction. The single-column case (mcu, all-L-side) falls out of the
general code **byte-identically** (verified: mcu still (overlay 1, crossing 0, lethal 0, HARD 2);
corpus byte-id on the other 6 fixtures; scorecard 79✓). four_sided (a radial QFN16, 1 VCC + 1 GND
pin per side, 4 decaps) result, faithful scorer:
- floor → `comb_planner` alone: overlay **4→2**, crossing 0, lethal 0, HARD 1.
- `comb_planner` + `connection_aware_orient`: **(overlay 0, crossing 0, lethal 0, HARD 0)** — the
  render is gold's radial comb (one decap per side), and it is *cleaner than gold* (gold has HARD 1).
The comb-alone residual (2 `power_glyph_on_body` on the L/R sides) is the serializer's
`_relocate_crossing_stubs` re-placing the L/R VCC glyph onto its cap (it doesn't yet respect a
pre-placed comb stub the way `_place_power_keepout` does); `connection_aware_orient` sidesteps it.

### ✅ S4 LANDED (2026-06-07) — four_sided auto-selects the comb; mcu stays lever-only
The comb is now **auto-selected by the lever selector** via a COMB OVERRIDE in `_select_lever_combo`
(mirrors the orient override): on a residual visual short + a comb-eligible bank, try the cheap comb
combos and accept ONLY a faithfully-clean win. Two refinements landed it:
- **Per-rail route-around-vs-through (`_emit_comb_rail`):** route AROUND the cap body (clean on a
  roomy IC); if that around-route would short a foreign pin (a DENSE column like mcu can't avoid the
  cap without clipping a neighbour pin), fall back to the through-cap jog (same-net, scorer-EXEMPT).
  This made four_sided comb-ALONE fully clean — (overlay 0, crossing 0, lethal 0, HARD 0) — so NO
  connection_aware_orient is needed (it was O(N²) — too slow to auto-select anyway).
- **Self-gating to the ANTI-GOODHART contract:** the override accepts only if the EXEMPTION-FREE
  hygiene (wofp/wtb/wops — the scaffold's faithful family) does NOT regress, not just the production
  scorer. So **four_sided lands** (`{comb_planner}`, faithfully clean) but **mcu's comb is REJECTED**
  (its dense cap↔IC channel clips a foreign pin, wofp 0→2 — production-exempt but faithful-flagged).
  Rather than relax the scaffold ratchet, the selector keeps mcu's comb LEVER-ONLY (still reachable
  via explicit `comb_planner`+`pin_anchor`). The selector only ships a comb the scaffold also calls
  clean.

Ratcheted (scorecard): four_sided `_OVERLAY_SHORT_CEIL` 4→0, `_VISUAL_SHORT_FLOOR` (4,0)→(0,0)
[STRICT-eligible], `_DECAP_GLYPH_ONLY_CEIL` 4→0, `_GD_FLOOR` (0,0,7,5)→(0,0,12,1) [lethal/HARD HELD
at gold's (0,0); soft 7→12 is the comb's spread-lane wiring, report-only Tier-2]. mcu + the other 6
fixtures byte-identical. Gold radial comb rendered `renders/.../4s_LANDED.png`.

Remaining next slices (priority order, oracle + eyeball):
1. **mcu dense-channel rail router (to auto-land mcu)** — mcu's comb is faithfully-dirty (wofp 2:
   the gnd-rail jog in the tight cap↔IC channel clips a foreign pin). A denser-channel rail router
   (or wider channel via decap re-spacing) that avoids the foreign-pin clip would make mcu's comb
   scaffold-clean → auto-landable. Today mcu's comb is production+render-clean (overlay 6→1) but
   lever-only.
2. **Straighten the pull-up wire (mcu's last overlay → perfect gold)** — align the pin-anchored
   pull-up's CONNECTING PAD to its IC signal pin (not the resistor CENTER). A `pin_anchor` change
   shared with bq25622 → comb-gate it or re-validate bq byte-id.
3. **Tooth assignment** — bulk cap on the TOP tooth (gold), killing `critical_attach_far`.

## ✅ Slice 1 worked (2026-06-07) — chain-rail fix + HARD-guard; mcu auto-land RE-SEQUENCED behind 2+3

Slice 1 was attacked. The scope's premise — "wofp 2 is the only thing keeping mcu's comb out of
auto-select" — turned out **incomplete**: the wofp was easy to fix, but two DEEPER blockers (a
`wire_on_body` and a `LABEL_OVER_ANNOTATION` HARD regression) keep mcu's comb genuinely worse than
the default on the lex, so it correctly stays lever-only. Net for the session: a clean correctness
improvement to the comb + a selector hardening, plus a re-sequencing of slice 1.

### What the wofp ACTUALLY was (not a foreign-component clip)
Diagnosed (`scratch/diag_mcu_wofp_20260607.py`): the wofp-2 is the **shared-tooth rail passing
straight THROUGH the intermediate bulk cap's OWN pads** — `Cbulk.1`(VDD) and `Cbulk.2`(GND), both
SAME-NET. C3 and Cbulk share the bottom tooth; the rail spanned C3(outer)→IC straight through Cbulk,
and the net-blind `wire_over_foreign_pin` flagged Cbulk's pads because they were mid-span, not segment
endpoints. (Plus a redundant per-cap connector that paralleled the span → `collinear_wire_overlap` 2.)

### Fix A — chain-rail (SHIPPED, clean win)
`_emit_comb_teeth`: emit each shared rail (supply, ground) as a **CHAIN through every cap pad** —
outermost → … → innermost cap → IC pin — so every cap pad is a wire ENDPOINT (never a mid-span clip),
and drop the redundant connector. Only the last hop (innermost cap → IC pin) routes obstacle-aware;
cap→cap hops are straight collinear. Result on mcu's comb: **wofp 2→0, colov 2→0**, overlay/crossing/
HARD/wob unchanged. Byte-identical for four_sided (1 cap/side ⇒ no shared tooth ⇒ chain = single hop)
and the corpus. 4 `test_comb.py` green; this is a general correctness fix for ANY shared-tooth comb.

### Why mcu STILL can't auto-land — the two real blockers (both placement-bound)
Once wofp=0 unblocked the override's faithful gate, the selector WOULD have auto-landed mcu — and that
exposed the deeper truth:
1. **`wire_on_body` (wob 1)** — the C4-tooth GND rail (to `U1.1` GND @ y64.77) **rides the nRESET
   pull-up R1's top edge**. R1 (vertical, body 64.77–69.85) straddles BOTH adjacent GND-pin rows
   (U1.1 64.77 / U1.3 69.85) and its own VDD pin sits one grid above (63.5) — so there is **NO clean
   grid lane** to detour the rail (up = clips R1.VDD different-net; down = through R1 body). The dense
   column is over-constrained; the rail router alone cannot fix it. (`scratch/diag_mcu_wob_20260607.py`.)
2. **`LABEL_OVER_ANNOTATION` HARD 2–3** — the comb rails cross the cap **value/reference captions**
   (`100nF`, `Cbulk`) in the shared C3+Cbulk tooth. The DEFAULT mcu is **HARD 0**; the comb is HARD
   2–3, so the comb REGRESSES the lex HARD tier (the scorecard `_GD_FLOOR[:2]` correctness contract).

Tried and rejected this session (renders `renders/sch_gd_comb_mcu_20260607/`):
- **Horizontal pull-ups** (`orient_along_pin`): clears wob (body fits its own pin row) but R1's VDD
  glyph lands in the GND rail's path → overlay 1→3. Net-worse render. Reverted.
- **Glyph-only-GND** (skip a rail that would ride a body; give the IC gnd pin a standalone glyph):
  clears wob (faithful family ALL 0) but adds a 2nd standalone GND glyph in the congested top band
  (overlay 1→2) and HARD 2→3. Net-worse for the lever-only comb. Reverted. (It DID make the selector
  auto-land mcu at overlay 2 / faithful-clean — but at HARD 3 > default 0, a lex regression.)

Both confirm the congested top band (pins 1-4 = GND/nRESET/GND/VDD within 7.6 mm + R1 + C4) needs
gold's hand-tuned per-glyph side-selection (pin-1 glyph UP, pin-3 glyph far-LEFT, R1 body shifted
AWAY from the pin rows) — i.e. **slices 2 + 3**, not a rail-router tweak.

### Fix B — strict HARD-not-up guard on the comb override (SHIPPED, selector hardening)
The override's accept condition allowed HARD to rise if visual shorts dropped more (`ct_ov+ct_cr+HARD
≤ cur…`). With wofp now 0, that would have auto-landed mcu's HARD-3 comb (regressing `_GD_FLOOR`).
Replaced the net-HARD term with a **strict `ct[3][1] <= cur_hard`** (HARD tier never rises) — matches
the scorecard's `_GD_FLOOR[:2]` ratchet. Effect: **mcu → `{}` (lever-only, comb correctly rejected on
HARD); four_sided → `{comb_planner}` (HARD 0 ≤ 0, still lands)**. Selected combos byte-identical to
pre-session for ALL 8 ⇒ corpus `run_on_spec` unchanged ⇒ scaffold + scorecard gates byte-identical.

### Net + RE-SEQUENCED plan
SHIPPED: chain-rail fix (comb wofp 2→0, colov 2→0) + strict HARD-guard (selector hardening). The
chain fix is a **necessary precursor** to mcu auto-land (it clears 2 of the ~4 blockers). The remaining
order is now: **do slices 2 (straighten pull-up / shift R1 body off the pin rows) + 3 (tooth/label
assignment — bulk cap to the top tooth, captions clear of rails) FIRST** to drive mcu's comb wob→0 AND
HARD→0; THEN slice 1's auto-land falls out (the HARD-guard + faithful gate will accept it). Slice 1 as
originally scoped (rail-router-only) is INSUFFICIENT — the blockers are placement-bound.

## ✅ Slice 3 SHIPPED + ⛔ Slice 2 found OVER-CONSTRAINED (2026-06-07)

Re-grounded the blockers against HEAD (`4da202b`, post chain-rail) — the scope's specifics had
drifted. Fresh diag (`scratch/diag_mcu_slice23_20260607.py`): mcu comb = lex `(1,0,15,6)` w/
overlay-detect (production lex `(0,2,15,6)`), **the lone override blocker is HARD 2**, and the
scaffold's separate blocker is **wob 1**. The 2 HARD are `wire_segment` (comb rail) crossing the
**C3 `100nF` value** + **Cbulk reference** in the shared bottom tooth. (Earlier "rides R1" framing
for the HARD was wrong — that's the wob; the HARD is the captions.)

### ✅ Slice 3 — shared-tooth caption tuck → HARD 2→0 (BEATS gold). SHIPPED.
Gold's own HARD is **2** (`VDD glyph over 100nF value` on the SOLO caps C2/C4) — so auto-landing the
comb needs it to BEAT gold (HARD < 2), since the override's strict ratchet is "HARD ≤ the default's 0".
The comb CAN: its solo-cap glyphs are stubbed 10.16 mm outboard (no glyph-over-value), so its ONLY
HARD is the shared-tooth rail-over-caption — and that is fixable. Mechanism (gold's): tuck each shared
cap's Reference into the gap between the upper rail and body-top, Value into the body-bottom↔lower-rail
gap (the generic `_annotation_overrides` can't — for a cap bracketed by two rails ONLY the outboard
side is fully clear, so it strands one caption on a rail). Implementation (default-off, lever-gated):
- `ir.Geometry.annotation_hints` — `{ref: ((rdx,rdy,rj),(vdx,vdy,vj))}` OFFSETS from `at_mm`
  (translation-invariant so they survive `_translate_geometry`'s page-centering).
- `glue._comb_shared_tooth_hints` (called from `_emit_comb_teeth`) computes the gap anchors for a
  SHARED tooth (>1 cap, horizontal rails oa==0); `_emit_comb_teeth` now takes `parts` for `at_mm`.
- `serialize._annotation_overrides` applies the hints last (overrides the occupancy search for those
  refs); `_translate_geometry` carries the dict.

Result (oracle `comb_planner pin_anchor` on mcu): **HARD 2→0**, overlay 1 / crossing 0 unchanged. The
render (`renders/sch_gd_comb_slice23_20260607/mcu_slice3_*.png`) shows the C3+Cbulk captions tucked in
the gaps, gold-like. **Rigorously byte-id elsewhere** (`scratch/canon_compare_20260607.py`, direction-/
order-normalised to defeat the serializer's pre-existing run-to-run nondeterminism): all 8 defaults +
four_sided's comb are CANONICAL-IDENTICAL; mcu's comb differs by `wires±0, lines±8` = ONLY the caption
text positions. four_sided has 1 cap/side ⇒ no shared tooth ⇒ no hints ⇒ unchanged. `test_comb.py`
now ratchets mcu comb HARD==0 (6 green).

### ⛔ Slice 2 — wob is GEOMETRICALLY OVER-CONSTRAINED (not a placement bug). Guarded, deferred.
The wob is the C4-tooth GND rail (to U1.1 GND @ y64.77) RIDING the nRESET pull-up R1's body edge. Proved
(`scratch/diag_mcu_slice23...` constraint check) it is **not fixable by moving R1 in the channel**:
R1's pad span (7.62 mm) EXACTLY equals the C4-tooth rail gap (64.77→72.39 = 7.62). Body-clear (R1 body
5.08 between the rails) ⇒ center ∈ (67.31, 69.85); the only grid center there is **68.58**, which lands a
PAD exactly on a rail (68.58−3.81=64.77 GND, 68.58+3.81=72.39 VDD). So EVERY in-channel position rides
a rail with body OR pad. Horizontal-R1 just moves it to the VDD glyph (the session-1 NO-GO). The rail
router can't route around either (detour shorts R1's different-net VDD lead). Gold dodges it ONLY by a
holistic rearrangement: top tooth on **pins 3-4** (not 1-4) with a **JOGGED** VDD rail, R1 placed
**outboard-above** the tooth, and pin-1 GND as a standalone glyph. That conflicts with the comb's
straight-rail invariant (load-bearing for four_sided + the rest of mcu) ⇒ a **separate architectural
slice**, NOT a rail-router tweak (confirming the scope's "rail-router-only is INSUFFICIENT").

**Guard shipped instead** (the honest "prefer not-apply over regression"): `_orient_override_metrics`
now also returns `wire_on_body`, and the comb override gates `ct_wob <= cur_wob` (mirrors the scaffold
`test_exp_d_no_wire_on_body` ceil 0 + Fix-B's HARD guard — wob is the same faithful family as
wofp/wops/wtb, it was an oversight that the override didn't check it). Effect: with slice 3 clearing
HARD, the override WOULD have auto-landed mcu — but the wob guard keeps **mcu lever-only** (verified:
selector → `{}`), while **four_sided still auto-lands** `{comb_planner}` (wob 0). Selected combos for
all 8 are byte-identical to pre-session ⇒ scorecard + scaffold gates byte-identical.

### Net
mcu's comb went from `(overlay 1, HARD 2, wob 1)` → `(overlay 1, HARD 0, wob 1)` — a genuine win
(now BEATS gold on HARD), still lever-only on the over-constrained wob. Remaining for mcu auto-land:
the **gold top-band rearrangement** (jogged pins-3-4 tooth + R1-outboard-above + pin-1 standalone glyph)
— a real placement+routing slice, not the originally-scoped rail router. Slice 3 + the wob guard are
default-off / selected-combo-byte-identical and gate-clean.

**Gates green (2026-06-07):** `test_comb.py` 6✓ (HARD==0 ratchet added), `test_sch_gd_scorecard.py`
**79✓**, `test_sch_gd_scaffold.py` **222✓** (incl. `test_exp_d_no_wire_on_body` on the selected outputs
— mcu={} wob 0, four_sided={comb_planner} wob 0). Changed files: `ir.py` (annotation_hints field),
`serialize.py` (carry + apply hints), `glue.py` (`_comb_shared_tooth_hints` + `_emit_comb_teeth` parts
arg + `_orient_override_metrics` 5-tuple + comb-override wob guard), `tests/test_comb.py`. **COMMITTED
`072fe7b` on `sch-gd-decrowd` (not pushed).**

**⛔ Slice 2 (mcu auto-land) — targeted-fix NO-GO confirmed by probe (2026-06-07).** Beyond the
over-constraint proof, an R1-relocation probe (`scratch/probe_r1_outboard_20260607.py`) showed moving R1
far-left-above leaves **wob=1 AND adds wtb=1** (the nRESET wire crosses C4's cap-pad lead — the comb's
caps sit AT the pin rows, unlike gold's spread y=76 layout that leaves a clean nRESET lane), and R1's
placement interacts with other passes (didn't honor the override cleanly → R1 wrapped to the right). So
mcu auto-land needs gold's HOLISTIC top-band re-layout — caps SPREAD off the pin rows + a JOGGED pins-3-4
tooth + R1 outboard-above + a pin-1 standalone glyph — a separate architectural slice that conflicts with
the comb's straight-rail invariant. Decision (user, 2026-06-07): ship slice 3 + guard; scope slice 2 as a
future re-layout slice. mcu's comb stays lever-only (now HARD-clean), four_sided auto-landed.
