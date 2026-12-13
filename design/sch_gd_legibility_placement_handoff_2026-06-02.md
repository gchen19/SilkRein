# sch_gd within-cluster de-crowding / legibility-aware placement — handoff

**Date:** 2026-06-02
**Branch:** `sch-gd-placement-wip` (worktree `~/sch-gd-review`), pushed → PR SR-26
**Head:** `470ce79` → `de927cf` → `7f9b7ae` (this session's three commits, all pushed)

## 1. Goal

Make the sch_gd authoring pipeline (`run_on_spec`, the legibility-optimized
schematic generator) emit schematics that look like the hand-wired **gold**
references — specifically, stop **within-cluster crowding**: decoupling caps and
rail/net labels jammed against IC pins. The 8 toy fixtures live at
`kicad_mcp/tests/datasets/hand_authored_references/<fx>/` with `spec.json` (input)
and `hand_wired.kicad_sch` (gold target). The worst offender is
`dual_ldo_power_tree` (two LDOs, label soup at U1/U2); gold lays the parts in
clean horizontal **rows**, ours stacks/crowds them.

`run_on_spec` is NOT wired into `build_project`/MCP (production emit uses the
legacy `build_sch` cluster path). It IS the path the toy corpus + the gold-gap
work targets. `solar_charger` is the `build_sch` path and is unaffected by
everything below.

## 2. What shipped this session

| commit | what | status |
|---|---|---|
| `7f9b7ae` | cluster-path (`build_sch`) wire-on-pin **rake fix** (solar_charger 4→0) | real win |
| `de927cf` | **page-centering** pass (`serialize center_on_page`) | real win |
| `470ce79` | **edge-agnostic BypassCapRail** (left-edge gold cap rows) | lever-only foundation |

**Page-centering (`de927cf`)** is the session's shipped *visual* win: the placer
emits from a fixed origin, leaving the left ~⅓ of A4 empty and clipping the title
block; `serialize_to_file` now rigid-translates content to page center (clears the
title block, grid-snapped → ERC-clean). Rigid translation ⇒ every `boundary_score`
metric is invariant (lex unchanged). See `kicad_mcp/authoring/sch_gd/serialize.py`
(`center_on_page`, `_center_translation`, `_translate_geometry`) and
`tests/test_page_centering.py`. Renders: `renders/toy-centered-20260602/`.

## 3. De-crowding investigation — three measured attempts

The crux finding: **within-cluster crowding is placement-bound and the scoring
infra has a gate-vs-emit mismatch that makes incremental levers unsafe.** This is
consistent with prior NO-GOs (`project_sch_gd_R1_nogo_20260530`,
`project_sch_gd_blind_gate_rootcause_20260530`). Diagnosis breakdown (the SOFT/
COSMETIC kinds, per fixture, from the centered emit):

- **`wire_over_pin_text`** dominates the *count* (mcu 10, bq 8, four_sided 7) —
  tiny 0.06 mm² grazes where connecting wires skim IC pin-NAME text. Visually
  ~sub-pixel; mostly scorer-bbox artifacts.
- **`label_over_pin_text`** is the visually *ugly* one (dual_ldo `VDD_3V3`×2 @7 mm²,
  bq `STAT_DRV`×3 @5 mm²) — rail/net labels sitting on pin names.

### Attempt A — bump part spacing (`solve_layout overlap_pad_mm`) → NO-GO
`placement.py:56` `overlap_pad_mm=2.54` is the "readable gap between body boxes".
Swept 2.54→4.0→6.0. **bq byte-identical across all three** (parts aren't
compaction-limited — the placer already spaces by `label_aware_half_extents`
≈6.8 mm, not the 0.8 mm body). 5/8 unchanged; four_sided/opamp/signal_bus each +1
(slightly worse — pure cascade). **The pad is not the lever**; crowding is in the
routing/labeling layer, not part compaction. Reverted.

### Attempt B — relax the label-slide gate (`legibility_refine` Phase 2) → BACKFIRES
`legibility_refine.py` already has a default-on label-slide pass targeting
`LABEL_OVER_PIN_TEXT` (`label_off_pin_text` rule, ~line 419). Its gate requires
**strictly fewer SOFT** (`lex1[2] < cur_lex[2]`). The outward slide that clears a
big-area `label_over_pin_text` drags a same-net stub back across the pin tip,
trading it for a tiny `wire_over_pin_text` — **SOFT-count-neutral**, so rejected.
I relaxed it to accept count-neutral-SOFT when area-cost strictly drops. **Measured
WORSE: bq SOFT 11→15, dual_ldo 6→7.** ⭐ Root cause: the gate's `_score()`
(`legibility_refine.py:145`) serializes with `destack_annotations=False` (intentional —
keeps the gate's lex byte-stable vs the final R4/R5 de-stack), but the actual emit
(`serialize_to_file`) uses `destack=True`. So the gate optimizes a *different*
SOFT baseline than what ships; the strict `soft <` conservatism is **load-bearing**
— it absorbs that mismatch. Reverted.

### Attempt C — edge-agnostic BypassCapRail (left-edge gold rows) → SHIPPED lever-only
This is the **emit-and-score** approach (don't predict positions — that was killed
at Spearman 0.059). The `BypassCapRail` motif
(`layer2_templates/bypass_rail.py`) lays a consumer's bypass-cap banks as gold
cap ROWS off a supply rail; V1 self-gated to RIGHT-edge banks (only bq fires).
Generalized to LEFT-edge banks (dual_ldo's input-side decaps) via an `edge_sign`
x-mirror behind the `bypass_rail_all_edges` lever. **The render proves the
approach** (`renders/leftedge-rail-attempt-20260602/dual_ldo_leftedge_rail.png`):
the VIN caps form the clean gold row left of U1.

**But kept LEVER-ONLY** (NOT in `_AUTO_LEVER_CANDIDATES`): see §4 blocker. The
whole change is default-off / byte-identical (scaffold+scorecard **236 passed**,
right-edge bq stays `[0,0,11,13]`). Tests: `tests/test_bypass_rail_all_edges.py`.

## 4. THE BLOCKER (this is the key thing to solve next)

dual_ldo's left side — where the VIN cap row goes — is occupied by the **shared
`VDD_3V3` caps C3/C4**. `detect_bypass_banks` (`bypass_bank.py:91`) requires a rail
with **exactly one** consumer pin; `VDD_3V3` has two (U1.out + U2.in), so C3/C4 are
**not banks** and the motif can't own them. Result: the left-edge row collides with
C3 → `wire_through_foreign_pin` LETHAL (`[1,2,7,15]` vs default `[0,0,7,9]`).

Also: as an *auto-candidate* the lever regressed **opamp** (Cvp/Cvn fire it; the
picker `_pick_best_lever_run` accepts on honest-AREA while COSMETIC rose 2→6 —
cosmetic isn't a hard gate). Hence lever-only.

**Selector cascade-safety (important, reusable fact):** `_pick_best_lever_run`
(`glue.py` ~2648) gates candidates on serial lethal/HARD/SOFT not regressing, so a
candidate that introduces a LETHAL is auto-rejected — adding a new arrangement as a
selector candidate **cannot cascade lethal/HARD**, but CAN trade cosmetic for
honest-area. Validate cosmetic too before making something an auto-candidate.

## 5. NEXT INCREMENT (well-scoped slice 2) — multi-consumer cap coordination

Make the left-edge motif own/position **all** of a consumer's bypass caps,
**including the shared-net ones (C3/C4)**, as additional **stacked rows** —
WITHOUT owning the shared net's connectivity.

Concrete plan:
1. In `bypass_rail.py` `_edge_clusters`, when `all_edges` is set, also pull in the
   consumer's adjacent **un-owned** 2-pin bypass caps on the same edge that
   `detect_bypass_banks` skipped because their rail is multi-consumer (C3 on
   VDD_3V3 at U1; C4 at U2). Add them as synthetic bank entries (one cap each) so
   `emit()` lays them in their **own stacked row** (the emit already stacks
   multiple banks top→down via `cur_top`/`BAND_GAP`).
2. **Do NOT add their net to `handled_nets`** — position the cap only; leave the
   `VDD_3V3` U1→U2 wiring to the generic Layer-1 router. (Owning VDD_3V3 would
   strand the inter-LDO link.)
3. Verify the generic router then wires VDD_3V3 cleanly to the repositioned C3/C4
   (this is the risk — the router might still graze; measure).
4. Re-measure dual_ldo via the harness (§6). Target: LETHAL gone, SOFT/area down,
   and visually the gold horizontal-row layout. If clean AND cosmetic doesn't
   regress, promote `{"bypass_rail_all_edges": True}` back into
   `_AUTO_LEVER_CANDIDATES` (it's currently commented out there with a pointer).
5. Also handle U2's left side the same way (C5/C6 bank + C4 shared).

Stretch: TOP/BOTTOM-edge banks (four_sided has caps on all four sides) — the emit
currently only mirrors in x; a 90° variant would need the rail to run vertical.
Defer until left/right is solid.

## 6. How to measure / verify (harness)

- **Lex + crowding kinds per fixture** (fast, ~5 min): build via `run_on_spec` or
  `_run_once(spec, **lever)`, `serialize_to_file(...)`, `score_schematic(out)`,
  count `v.kind.value` over `sc.soft`. (Pattern used in `/tmp/measure_railedge.py`
  this session — re-create as needed; key kinds: `label_over_pin_text`,
  `wire_over_pin_text`.)
- **Selector pick per fixture:** `_select_lever_combo(spec)` returns the chosen
  combo dict; `_AUTO_LEVER_MAX_PARTS=30` gates the auto-selector.
- **Diagnose a LETHAL/HARD:** dump `sc.lethal` / `sc.hard` (`.kind.value`,
  `.description`, `.location`) — that's how the C3 collision was pinned.
- **Render:** `from kicad_mcp.rendering import render_schematic`; date-stamp the
  output folder under `renders/` (gitignored). ALWAYS eyeball — the lex tuple is
  blind to visual crowding (`feedback_dont_trust_lex_tuple_alone`).
- **Gate before commit:** `pytest tests/test_sch_gd_scaffold.py
  tests/test_sch_gd_scorecard.py` (~29 min; 236 passing now). A rigid/relative
  change should be byte-identical (no rebaseline). Run from
  `~/sch-gd-review/kicad_mcp` with
  `PYTHONPATH=~/sch-gd-review/kicad_mcp`.

## 7. Operational notes for the next agent

- Worktree `~/sch-gd-review`, branch `sch-gd-placement-wip`. Its
  `.venv` is the one to use. `run_on_spec` builds are slow (~20-40 s each); the
  full scaffold gate is ~29 min — run it backgrounded.
- `run_on_spec` is nondeterministic on bq/opamp across processes — compare lex,
  not byte hashes, for those; pin `PYTHONHASHSEED=0` for reproducibility.
- The de-crowd NO-GO details (attempts A/B) are in memory
  `project_sch_gd_decrowd_nogo_20260602.md`; this slice in
  `project_sch_gd_legibility_placement_leftedge_20260602.md`; centering in
  `project_sch_gd_page_centering_20260602.md`.
- Don't relax the `legibility_refine` strict `soft <` gate without first making
  `_score()` faithful to the emit (serialize with `destack_annotations=True`, or
  re-score the final artifact) — see §3 Attempt B. That faithful-gate refactor is
  the *alternative* path to clearing the `label_over_pin_text` residuals if the
  cap-coordination path stalls.
