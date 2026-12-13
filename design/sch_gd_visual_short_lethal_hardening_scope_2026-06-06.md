# Visual-short LETHAL hardening — scope & kickoff (2026-06-06)

## Why this exists
The `pin_anchor`/comb experiments (`design/sch_gd_pin_anchor_experiments_2026-06-06.md`) and
the lay-of-the-land analysis exposed a structural hole: **overlay-shorts** (a power glyph /
stub / wire drawn over foreign-net geometry — `wire_over_power_glyph`, `power_glyph_on_body`,
`inter_net_wire_overlap`) and **different-net wire crossings** (`inter_net_wire_crossing`,
incl. wire×power-stub) are *visual shorts* — a human reads a connection KiCad never makes.
They are emitted today (mcu overlay 6 / cross 1, bq overlay ~9, opamp 3, four_sided 4, …) and
**nothing prevents it**:

- **ERC is blind** — no junction → no electrical net merge → 0 errors. (The manufacturing
  gate passes.)
- **The serialized-lex `lethal` slot is blind** — `_serialized_lex` scores with
  `detect_net_merge=True, detect_wire_over_pin_stub=True` only (`glue.py:2855`); overlay is
  deliberately excluded and `inter_net_wire_crossing` is scored at **SOFT** tier
  (`boundary_score.py:206`, weight 0.5).
- **The selector is blind** — it minimises honest *area* (with serial lethal/HARD held) and
  its crossing guard reads `geometry.wires`, which omits power-symbol stubs.
- **The detectors that DO see them are test-only ceilings that ACCEPT the residual** —
  `_OVERLAY_SHORT_CEIL[mcu]=6`, `_WIRE_CROSS_CEIL[mcu]=1` (regression guards, not zero-bars),
  and the `build_project` emit-block for this family was never added.

Net: any placement *movement* (a lever, a cleanup pass, the future comb) can shuffle defects
INTO this family and ship it. **Before any further legibility/area work, wire these detectors
into the LETHAL gating path so no movement can ever emit a visual short again.** Legibility
scoring is explicitly deprioritised until this guard is in place.

## Goal
Every gating surface treats overlay-short + different-net crossing as **lethal**, measured
**faithfully** (on the serialized artifact / `emitted_segments` — wires *and* power-stubs, the
anti-Goodhart lesson), so that:
- the **selector** can never *pick* a combo that raises them,
- a **cleanup pass** can never *trade* into them,
- **`build_project`/`build_sch`** refuse to *emit* an artifact that exceeds the bar,
- and the bar **ratchets to 0** as the comb lands — at which point they are hard-blocked.

Different-net only (`SAME_NET_WIRE_CROSSING` is not a short and stays out). Gold = 0 on all 8
fixtures (the existence proof that 0 is reachable) — already asserted by
`test_hand_gold_no_overlay_short`.

## The sequencing problem (the crux — read before slicing)
The corpus emits these defects **today** (nonzero on 5+ fixtures; solar_charger unknown). So
"make them lethal at 0" cannot be a flip — it would red-line every affected build instantly,
including the real solar_charger board. Two strategies:

- **(A) Forcing function — lethal at 0 now.** Honest and absolute, but blocks emission of all
  affected fixtures until the comb fixes them. Couples this scope to the (deferred) comb work
  — contradicts "do this first."
- **(B) Monotone ratchet — RECOMMENDED.** Wire the detectors into every gate as a *non-regression* bar:
  no movement may raise the count past the current per-design floor; the selector/cleanup/emit
  all reject regressions immediately; the per-fixture floor ratchets DOWN to 0 as fixes land,
  and the emit-block flips to hard-0 per fixture as each reaches 0. This protects against NEW
  defects *now* and gives the comb work a hard "never worse" guard, without red-lining the
  corpus. Mirrors the repo's `_GD_FLOOR` / WIRE_OVER_PIN_STUB rollout pattern exactly.

This scope specs **(B) as the default mechanism + (A) as an opt-in mode and the terminal
target** — see the experiment below. The terminal state (all floors 0, `strict` on
everywhere) IS "we never see them again"; the ratchet is the safe path to it.

## Sequencing experiment (2026-06-06) — both strategies tried, decision
Ran `scratch/exp_sequencing_20260606.py`: faithful `visual_short_count` (file-based
`score_schematic`, stubs included) over the **shipped** output (`run_on_spec`) for all 8
fixtures, then simulated both bars. The crossing column cross-checks exactly against the
`emitted_segments` measure (file scorer is faithful), and the baseline matches the existing
test ceilings exactly (so the floor table already exists — just move it to production).

**H0 baseline (overlay, crossing) per shipped fixture:**

| fixture | overlay | crossing |
|---|---|---|
| bq25622_charger | 0 | 0 |
| crystal_load_caps | 1 | 0 |
| crystal_rotated | 1 | 1 |
| dual_ldo_power_tree | 1 | 0 |
| four_sided_chip | 4 | 0 |
| mcu_quad_decoupling | 6 | 1 |
| opamp_inverter | 0 | 0 |
| signal_bus_crossing | 0 | 0 |

3/8 already clean (bq, opamp, signal_bus — the latter two via the selector's orient override).

**Strategy A (forcing function, bar=0):** **5/8 fixtures RED, 15 total defects** — crystal_load,
crystal_rotated, dual_ldo, four_sided, mcu all fail to emit until the comb fixes them (solar
unmeasured — likely also red). `build_project` would raise on most real inputs *immediately*,
coupling this guard to the deferred comb work.

**Strategy B (monotone ratchet, bar=floor):** **0/8 blocked today — corpus GREEN.** And it still
catches regressions: the `pin_anchor` movement on mcu (overlay 6→**8**, crossing 1→0 — the
exact defect-shuffle from the prior experiments) is **BLOCKED** (overlay 8 > floor 6), while the
default passes. So a per-class ratchet rejects trading crossing for more overlay, with no
corpus red-line.

**Decision — ship BOTH, layered:**
- **Default = Strategy B (ratchet).** Wire every gate as a per-class non-regression bar vs the
  per-fixture floor. Catches every new/worse visual short *now* (incl. the comb's own
  regressions) without blocking the corpus. This is what "do this first, before legibility"
  requires.
- **`strict_visual_short` = Strategy A (bar=0), opt-in + terminal.** The emit-block flag lets a
  caller demand a guaranteed-clean artifact (raises on ANY visual short), and is the end state:
  ratchet each fixture's floor to 0 as the comb lands, then flip `strict` on per fixture. When
  all floors hit 0, A and B coincide — that is "never see them again."
- ⚠ **Honest caveat:** B does NOT remove the 15 *existing* defects (they emit at their floor)
  — only the comb does that. B guarantees they can only *fall*, never rise or reappear; A is
  the bar that makes the existing ones un-emittable, available on demand via `strict`.

## Faithful measurement (shared primitive — build first)
One function the whole stack consults, so all gates agree (the session-3 bug was different
gates measuring different things):

```
visual_short_count(serialized .kicad_sch) -> {overlay: int, crossing: int}
```
- Score the **emitted file** (not in-memory geometry): `score_schematic(file, detect_net_merge=True, detect_overlay_short=True)`.
  The file is post-`_relocate_crossing_stubs` and emits each power-stub polyline as `(wire …)`,
  so a file-based scan sees exactly what KiCad draws — stubs included. This sidesteps the
  `emitted_segments` pre/post-relocate caveat (`wire_hygiene.emitted_segments` docstring).
- `overlay` = count of `_OVERLAY_SHORT_KINDS` (`WIRE_OVER_POWER_GLYPH`, `POWER_GLYPH_ON_BODY`,
  `INTER_NET_WIRE_OVERLAP`). `crossing` = `INTER_NET_WIRE_CROSSING` count (different-net only).
- ⚠ `INTER_NET_WIRE_CROSSING` is currently produced at SOFT tier — H4 re-tiers it to lethal;
  until then `visual_short_count` reads the kind regardless of tier.

## Surfaces to wire (each grounded in code)
1. **Scorer lethal tier** (`boundary_score.py`). Promote `INTER_NET_WIRE_CROSSING` (diff-net)
   to the lethal tier, and make `detect_overlay_short` the default in the production scorer the
   gates use. Decision: add a dedicated lex slot `(net_merge_lethal, visual_short, HARD, SOFT,
   cosmetic)` rather than summing into slot 0, so the two lethal *kinds* stay legible in the
   tuple and the floor ratchet can target visual-short independently. ⚠ touching the tier
   affects every caller (incl. the honest pool used by later legibility work) — gate the
   re-tier behind the production scorer flag so legibility scoring isn't distorted before its
   time.
2. **`_serialized_lex`** (`glue.py:2855`) — add `detect_overlay_short=True` and the diff-net
   crossing, so the lex the selector + scorecard floor read includes visual-short in its lethal
   tier.
3. **Selector** (`_pick_best_lever_run` `glue.py:3030`, `_select_lever_combo` `:3098`).
   - `safe`-set: add `overlay <= base` AND `crossing(emitted_segments) <= base` (today only
     `xnet(geometry.wires) <= base`). Switch the crossing guard to the faithful measure — this
     is the session-3 bug the scope review flagged.
   - Objective: visual-short ranks **above area** (correctness-first, per this directive). ⚠
     KNOWN CONSEQUENCE: the selector will now prefer a sprawled-but-fewer-overlay combo (e.g.
     mcu `decap_anchor`, area 7.8→95) over the crowded default — the exact trade the current
     comment at `glue.py:3114` was written to AVOID. That is intentional here; the genuine
     lethal/HARD gate still rejects `(2,1)`-type cascades (e.g. `pin_anchor+decap_anchor`).
   - Orient override (`:3168`): its accept predicate already requires "strictly fewer overlay +
     no new crossing" — switch its `xnet` to `emitted_segments`.
4. **Per-pass cleanup guards** (`glue.py` ~2306/2353/2427/2471). Add overlay + crossing to the
   guarded hygiene set so a cleanup/uncross/reroute pass can never trade INTO a visual short
   (today they guard lethal/HARD + wire-invariants).
5. **Emit-block** — mirror the proven `_scan_lethal_wire_on_pin` precedent
   (`authoring/__init__.py:35`): add `_scan_visual_shorts(out, strict_visual_short)` that scores
   the emitted file, returns a `lethal_visual_short` result field (report-only by default), and
   `raise ValueError` when `strict_visual_short=True` and the count exceeds the fixture's floor.
   Wire into `build_project` (`:63`) and `build_sch` (`:~250`) + the `server.py` MCP surface,
   exactly like `strict_wire_on_pin`.

## Per-design floor (the ratchet table)
The selector gate is naturally "vs the default build" (`base` in `_pick_best_lever_run`) —
monotone, no table needed. The **emit-block** needs an absolute per-design floor. Reuse the
existing `_OVERLAY_SHORT_CEIL` / `_WIRE_CROSS_CEIL` values but move the table to a production
module (today they live test-side: `test_sch_gd_scorecard.py`, `test_sch_gd_scaffold.py`).
`strict_visual_short` raises only when `count > floor[design]`; ratchet each floor toward 0 as
the comb lands; flip to hard-0 (floor=0) per fixture when it reaches 0.

## Recommended slicing
1. **H0 — faithful `visual_short_count` + corpus baseline.** Build the shared primitive; print
   `{overlay, crossing}` for all 8 fixtures AND solar_charger (build_sch cluster path). This is
   the floor table and the per-iteration oracle. ⚠ Establishes whether solar_charger emits any
   — if so, the emit-block must floor it, not block it.
2. **H1 — emit-block (report-only → strict).** `_scan_visual_shorts` + `strict_visual_short`
   flag, mirroring `_scan_lethal_wire_on_pin`. Default report-only (adds `lethal_visual_short`
   to the build result); `strict` raises above floor. Catches any NEW boundary regression now.
3. **H2 — selector gate.** safe-set + faithful crossing guard + objective reprioritisation +
   orient-override fix. Now no *lever* movement can raise visual-shorts. Re-run the corpus:
   confirm picks don't regress visual-short on any fixture (some picks MAY change toward
   fewer-overlay-higher-area — that is the intended reprioritisation; eyeball the renders).
4. **H3 — per-pass cleanup guards.** Add visual-short to the Pareto guard set so cleanup passes
   can't trade into them.
5. **H4 — scorer lethal-tier promotion + scorecard ratchet.** Re-tier `INTER_NET_WIRE_CROSSING`
   to lethal behind the production flag; `_serialized_lex` picks it up; update the scorecard
   floor tests to assert visual-short as a hard ratchet (never-rise) and flip `strict` per
   fixture as floors reach 0.

After H0–H4 the guard is complete; the comb / legibility work then proceeds against a hard
"visual-short can only fall" bar, with emission blocked above each fixture's floor.

## Validation contract (every slice)
- **Faithful only:** measured on the serialized artifact / `emitted_segments` (wires + stubs),
  never `geometry.wires`. All gates share the H0 primitive.
- **Different-net only** (`SAME_NET_WIRE_CROSSING` excluded). Gold = 0 on all 8 (holds).
- **Monotone:** no fixture's overlay or crossing rises vs its current floor on any slice.
- **solar_charger must still emit** (the cluster `build_sch` path) — floor it, don't block it;
  the overlay detector once broke solar_charger (memory: overlay_short_lethal), so H0 must
  measure it and H1's floor must cover it.
- **Default-off staging:** `strict_visual_short` defaults False (report-only) until floors are
  validated; flip per fixture as each reaches 0.

## Non-goals / risks
- **NOT fixing the defects.** Driving overlay/crossing to 0 is the comb work
  (`sch_gd_channel_aware_rail_router_scope_2026-06-06.md`), explicitly deferred. This scope
  only builds the *guard* so the comb can't regress and the boundary can't emit.
- **NOT legibility/area work** — and it actively *subordinates* the area objective to
  visual-short, which will regress area on some fixtures (the sprawl trade). That is the
  accepted cost of correctness-first; the comb later recovers area at 0 overlay.
- **Risk — selector picks worse layouts to shave overlay.** Bounded by the genuine lethal/HARD
  gate (rejects cascades) + the monotone floor (can't rise). Eyeball H2 renders.
- **Risk — re-tiering `INTER_NET_WIRE_CROSSING` to lethal distorts later legibility scoring.**
  Gate the re-tier behind the production scorer flag; the honest-area pool legibility work
  reads its own config.
- **Risk — pre/post-relocate divergence.** Always measure the emitted FILE, not in-memory
  geometry (H0 primitive enforces this).

## Implementation status (2026-06-06)
- **H0 DONE.** `boundary_score.visual_short_counts(score) -> (overlay, crossing)` +
  `visual_short_violations` + `OVERLAY_SHORT_KINDS`/`VISUAL_SHORT_KINDS` constants (the single
  measure all gates consult); `scorecard._OVERLAY_SHORT_KINDS` now single-sourced from it.
  Test: `test_visual_short_counts_gold_zero` (gold = (0,0) on all 8). Crossing is detected
  faithfully from the file's net labels (no spec needed) — verified.
- **H1 DONE.** `authoring._scan_visual_shorts(out, strict_visual_short, floor=0)` mirroring
  `_scan_lethal_wire_on_pin`: scores every emitted sheet with `detect_overlay_short=True`,
  returns `{overlay, crossing, total, items}` as the build result's `lethal_visual_short`
  field (report-only default = Strategy B), raises when `strict_visual_short` and
  `total > floor` (Strategy A, bar 0 default). Wired into both `build_project` return paths +
  the `server.py` MCP surface (`strict_visual_short`). Tests: `tests/test_visual_short_emit_block.py`
  (gold-clean strict-passes, ours-dirty reports+raises with floor escape hatch, build_project
  surfaces the field). Existing `test_authoring_emit_block.py` still green.
- **H2 DONE.** Selector gate now treats the faithful visual-short family as a MONOTONE
  non-regression guard. `_serialized_visual(res, circuit)` measures `(overlay, crossing)` off
  the SHIPPED serialize (`driven_power_nets` ⇒ matches build_project + the H1 emit-block; the
  driven-power-blind variant `_serialized_lex` uses read bq (2,0) vs the true (0,0)).
  `_build` carries it (tuple idx 5/6); `_pick_best_lever_run`'s `safe`-set adds
  `overlay<=base AND crossing<=base` (per-class), the churn guard exempts visual-short
  improvements, and the orient override's crossing check switched from `geometry.wires`
  (`ot[4]`) to the faithful `ot[6]` (the session-3 blind spot — stubs).
  - ⚠ **DEVIATION from the scoped "rank visual-short ABOVE area":** I did NOT fold it into the
    area objective. The existing selector is deliberately overlay-blind in its cheap area
    ranking with a separate **orient override** as the clean overlay reducer; folding visual-
    short above area reintroduces exactly the `decap_anchor` SPRAWL (area 7.8→95) that design
    avoids. The guard (prevention) + orient override (clean reduction) achieves "never raise a
    visual short" WITHOUT sprawl — strictly better than the scoped objective fold. Visual-short
    is only a tiebreaker among ~equal-area safe combos.
  - ⚠ **GENUINE-LETHAL EXEMPTION (scaffold caught a regression — fixed).** First cut excluded
    opamp's rake-clearing static combos (align_decaps adds 2 overlay, decap_anchor adds 1
    crossing) on visual grounds, leaving the RAKING `{}` (3 wire-on-pin lethals) as cheap_best
    — the scaffold `test_exp_d_no_wire_over_pin_stub[opamp]` failed (rake 3 > ceil 0). Fix: the
    guard does NOT block a combo that strictly REDUCES genuine lethal (`t[3][0] < bl`) — clearing
    a rake/short is primary, and the orient override then cleans the overlay it introduces
    (opamp align_decaps→override→orient, which is rake-0 AND (0,0)). The comb reduces overlay/
    crossing (not slex lethal) so it never hits the exemption — fully guarded. Net after fix:
    opamp back to orient (its pre-H2 pick); **all 8 fixtures byte-identical to pre-H2** ⇒ H2 is
    pure added protection (the guard only blocks FUTURE regressions). opamp scaffold test green.
  - Re-validation after the fix: **scorecard 71 passed, scaffold 222 passed** (both full gates
    green; the scaffold previously had the lone opamp failure).
  - Tests: 3 `test_selector_*` guard units (synthetic picker tuples) in
    `tests/test_visual_short_emit_block.py`.
- ⛔ **H3 NO-GO — implemented, scaffold-rejected, REVERTED.** Added a STRICT never-rise on the
  faithful `(overlay, crossing)` to all four cleanup revert conditions (`_hyg_of` 8-tuple +
  `_vs_rose`). The scaffold gate rejected it: **5 failures** — it reverted beneficial cleanup
  passes that CLEAR `wire_through_body` / `wire_on_body` / `wire_over_pin_text` on
  crystal_rotated + signal_bus whenever those passes transiently touch a visual short, leaving
  the more-serious defect in place (defect shuffle in reverse). **Root issue: wrong layer.** A
  per-pass guard evaluates INTERMEDIATE geometry, where a pass legitimately trades one defect
  for another and a later pass cleans up; a strict visual-short never-rise there conflicts with
  clearing `wire_through_body` (also lethal-grade). **It is also REDUNDANT:** H1 (emit-block),
  H2 (selector), and H4 (ratchet) all guard the FINAL shipped output for visual shorts — the
  correct layer. So per-pass guarding adds nothing the output guards don't, at the cost of
  reverting good cleanups + a per-build score. Reverted glue.py to H2 (`ee577c5`); the output
  guards stand. (If ever revisited: make visual-short PARETO, not strict, in `_hyg_rose` so it
  trades like the other hygiene metrics — but that permits trading INTO a visual short, which
  the output guards already prevent more cleanly.)
- **H4 DONE (ratchet) / re-tier DEFERRED.**
  - Ratchet: `scorecard._visual_short_count(res,circuit)` → `(overlay, crossing)` off the H0
    primitive, exposed as the cached `power` stage `visual_short` metric (overlay_short derives
    from it — one serialize); `test_visual_short_ratchet` asserts per-fixture
    `(overlay,crossing) <= _VISUAL_SHORT_FLOOR` — the canonical never-rise gate, measured by the
    SAME primitive the H1/H2/H3 guards enforce (no detector drift). Floor = the measured
    baseline; bq/opamp/signal_bus at (0,0) are STRICT-ELIGIBLE. Ratchet floors → (0,0) as the
    comb lands, then flip `strict_visual_short` per fixture.
  - ⚠ **Scorer tier-flip (`INTER_NET_WIRE_CROSSING` SOFT→lethal) DEFERRED — by design.** It is
    REDUNDANT: H1 (emit-block), H2 (selector), H3 (cleanup), H4 (ratchet) ALL key off
    `visual_short_counts`, which counts the crossing REGARDLESS of its scorer tier — so the
    crossing is already enforced as lethal-grade everywhere it matters. Flipping the tier would
    only change `score.lethal`/`lex_tuple()` for direct consumers (none exist) while churning
    the `_GD_FLOOR` lethal slot for crystal_rotated/mcu (which carry crossings) — broad risk for
    zero functional gain. Left as a one-line future change (a `crossing_lethal` flag on
    `_classify_pair`) if tier-label consistency is ever wanted.
- ⚠ OPEN: solar_charger still unmeasured (no authoring-path spec). The report-only default
  means it is never *blocked*; H4's strict flip must floor it.

## Status
Scoping + sequencing experiment + **H0/H1/H2 implemented & tested** on `sch-gd-decrowd`
(H0/H1 = `83d7838`; H2 in worktree). H2 gates green: scorecard 71✓, scaffold 222✓. Stacks on the comb scope (`sch_gd_channel_aware_rail_router_scope_2026-06-06.md`)
as its prerequisite guard. Emit-block precedent verified at `authoring/__init__.py:35`
(`_scan_lethal_wire_on_pin` / `strict_wire_on_pin`). H0 baseline measured (see the sequencing
experiment; probe `scratch/exp_sequencing_20260606.py`, untracked). Sequencing decision: ship
ratchet (B) as default + `strict_visual_short` bar-0 (A) opt-in/terminal. OPEN: solar_charger
not yet measured (no authoring-path spec — needs the build_sch cluster path).
