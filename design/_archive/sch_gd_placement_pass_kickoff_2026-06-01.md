# sch_gd legibility-aware PLACEMENT pass — next-session kickoff (2026-06-01)

## ✅ RESOLVED (2026-06-01, session-8): bq collinear=1 → 0. Full gate **228 passed / 0 failed**.

The ONE remaining defect is fixed — but the corrected diagnosis below (and the doc's
"placement-caused" framing) was WRONG. The overlap was NOT placement- or router-hop-induced.

**Real root cause (measured, not theorized):** `orthogonalize_wires` — the LAST wire actor —
rewrote a VBUS *diagonal* `(199.39,129.54)→(201.93,134.62)` into an L-dogleg whose vertical
leg landed at the midpoint column x=200.66, exactly on PMID's riser → a **different-net**
collinear overlap. `dedup_collinear` is net-scoped so it can't merge it; `reroute_dirty_hops`
never sees it (the overlap doesn't exist until orthogonalize runs, after reroute). Instrumenting
the pipeline showed `diffnet_before=[]` → `diffnet_after=[(VBUS,PMID,2.54)]` AT orthogonalize.

**Fix (`wire_cleanup.orthogonalize_wires`, one function):** added a `diff_overlap` term to the
dogleg-selection key, ranked just under `body_cut`: `(body_cut, diff_overlap, cross, len)`. It
counts legs that collinear-overlap a DIFFERENT net's segment (same-net is fine — dedup merges
it; `avoid_segs` power stubs carry net `None` so they're "different"). Picks the other elbow
(bq: bends at x=214.63, the rail wraps the bypass caps — eyeballed clean, reads as a normal
power rail, no false-short). **BYTE-NEUTRAL by construction**: when no candidate doubles a
foreign net the term is 0 for all → identical argmin/tie-break to the old key.

**Verified:** (1) bq `collinear_wire_overlap` 1→0, full hygiene clean, `wire_over_pin_stub`
14→13 (under ceiling, no ratchet taken). (2) a divergence probe (old-key vs new-key dogleg
choice, run through `run_on_spec` = all candidate combos) shows **0 divergences on all 7
non-bq fixtures incl. signal_bus** — its 2 power×power overlaps come from `_rail_power_net`,
NOT orthogonalize, so the new term never fires there (ceiling 2 untouched). (3) full
scaffold+scorecard gate **228 passed / 0 failed** (was 227+1). Render:
`renders/sch_gd/bq-placement-slice-2026-06-01/bq_fixed.png`.

**NEXT:** merge `sch-gd-placement-wip` → `sch-gd-flow-order` (now bq fully green), then the
remaining placement-pass threads below (opamp Cvn-on-V−-path, power-glyph orientation, R13
crowding). Lesson: a "placement-caused" symptom can be a LAST-ACTOR artifact — instrument the
pipeline stage-by-stage before rewriting placement.

---

**START HERE for the placement work.** This is the frontier after the 2026-06-01 kickoff's
Tasks 1–3 (selector / R12 fixture / R6-R10-R13 defer — all shipped+pushed on
`sch-gd-flow-order`). User feedback steered here: the remaining VLM defect classes
(wire-overlap, power-glyph orientation, crowding) are all **placement-caused**, and the
concrete entry point is **bq25622's LED cluster**.

## Branches
- **`sch-gd-flow-order`** — GREEN, Tasks 1–3 (selector `bff7323`, R12 fixture `f8f3ca4`,
  R6/R10/R13 defer `97f3fb5` — pushed; findings `d39e0ed` not pushed). The shippable base.
- **`sch-gd-placement-wip`** (off `d39e0ed`) — the placement slice, **KNOWN-RED on bq only**:
  - `7daaf5e` support-block merge + band-seed-on-merge
  - `f99f1a4` slice-2 design notes
  - `f8a6dce` refine wtb-guard + bq floor
  Full scaffold+scorecard = **227 passed, 1 failed** (only `test_exp_d_no_collinear_wire_overlap[bq25622_charger]`).

## What's DONE + verified (the slice)
1. **`grouping._merge_support_blocks`** — folds a SUPPORT-ONLY block (every member ≤2-pin;
   no multi-pin IC) into its strongest-net-coupled neighbour + propagates `part.subsystem`.
   Fires on EXACTLY bq's `led`→`charger` corpus-wide (signal_bus/dual_ldo/3block all have an
   IC per block). Delivers the user's ask: one `charger` cluster with the LED, no far box.
2. **`LayoutPlan.merged_support`** → `glue` band-seeds the merged single block (else
   single-block mode keeps bq's poor spec seeds → lethal short + collinear + foreign). This
   cleared 3 of bq's 4 raw defects.
3. **`legibility_refine` wtb-guard** — both accept gates reject a nudge that INCREASES the raw
   `detect_wire_hygiene` total (wtb + wire_on_body + collinear + over_foreign — the lex-blind
   geometry defects) vs a running baseline, off `_score`'s OWN serialized artifact. Defensive
   keeper: refine can no longer manufacture a body cut on any fixture. **Byte-safe** (0
   regressions). ⚠ Use `detect_wire_hygiene`/`_seg_through_bbox(inset=0.3)` — NOT
   `segment_enters_bbox_interior` (it false-positives on crystal_rotated's Cvcc pin-graze and
   blocks a legit label slide → exp_g 6→7).

## The ONE remaining defect — and the corrected diagnosis
`test_exp_d_no_collinear_wire_overlap[bq25622_charger]`: **collinear=1**.

Measured `_run_once(bq, legibility_refine=False)` → **wtb=1**; refine ON → **collinear=1**.
So the defect is **INHERENT to the band-seeded VBUS routing**, NOT refine-induced — refine only
SHUFFLES it (wtb↔collinear, sum stays 1). Root: band-seeded **C2 sits on the VBUS trunk**
(VBUS = {U1/18, C1/1, C2/1}; the `U1/18→C1` trunk drops vertically through C2's body). C2 IS in
`small_2pin` (a router obstacle) yet a same-net VBUS segment still cuts it (the trunk taps C2.1
then continues through, or a rail/orthogonalize segment does).

## The fix (pick one) — the actual next task
- **(i) ROUTER dogleg (recommended first):** when a same-net trunk must pass a MEMBER cap in
  `small_2pin`, tap the pin and route the continuation AROUND the body. Where: the per-net hop
  router obstacle/endpoint handling (`layer1_geometry/routing.py` + the VBUS path in
  `glue.run_on_spec` ~line 1487, and the rail path `_rail_power_net` / the post-route
  `orthogonalize_wires`+`dedup_collinear` which can re-introduce the collinear). The endpoint
  exemption currently lets a route depart a cap pin straight through the body.
- **(ii) PLACEMENT — band-seed C2 off the trunk line.** Offset same-pin-sibling caps PERPENDICULAR
  to the bypassed pin's outward axis so the trunk taps the pin without the body on the line.

### Dead-ends already ruled out (don't repeat)
- Pre-route placement nudge keyed on the STRAIGHT P_c→member segment MISSES C2 (the cut is the
  router's orthogonal trunk, not the straight line).
- Naive post-route cap shift ORPHANS C2's pin connections (needs a per-net re-route).
- `segment_enters_bbox_interior` as the guard predicate false-positives (use `detect_wire_hygiene`).

## Validation loop
Per cycle: `_run_once(bq)` → `detect_wire_hygiene` (target collinear=0 AND wtb=0) → render-eyeball
→ full `scaffold+scorecard` gate (the OTHER 8 fixtures + signal_chain MUST stay byte-identical;
the merge/guard are bq-only today). Then update bq `_GD_FLOOR` + any bq scaffold ceiling, and
**merge `sch-gd-placement-wip` → `sch-gd-flow-order`** once bq is fully green.

## Env / gotchas
- Always `PYTHONPATH=~/sch-gd-review/kicad_mcp` + `kicad_mcp/.venv/bin/python` +
  `PYTHONHASHSEED=0`. The worktree `.venv` symlinks MAIN's editable install.
- The gate is ~20–30 min (the lever selector builds 5 candidates per bare call). Run in
  background; don't poll with sleep-loops (use `run_in_background` for a single completion ping).
- opamp/bq are pre-existingly nondeterministic in soft/cosmetic; the (0,0) lethal/HARD is stable.
- Renders: `renders/sch_gd/bq-placement-slice-2026-06-01/` (current one-cluster bq).

## Other open threads (not this task)
- Lever-selector cost: 5 builds + serialize per bare small build (~15–25 s). A shortlist-then-
  serialize optimisation is possible if the interactive MCP latency matters.
- The broader placement pass also targets opamp Cvn-on-V−-path (same class) + power-glyph
  stub-out orientation + crowding (R13, scorer-blind — needs a VLM-validated metric).
