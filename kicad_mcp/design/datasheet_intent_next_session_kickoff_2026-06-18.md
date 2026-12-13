# Next-session kickoff — datasheet-intent rubric (written 2026-06-18)

## Where we are (this session's result)
The `score_datasheet_intent` rubric is **complete and every check is now
gold-independent** — the Class-2 circularity the no-gold ADP5052 test exposed is
closed. Branch `phase19-krt-closure-kickoff`, all pushed:

| Commit | What |
|---|---|
| `e5a9792` | conductor-sizing archetype (IPC-2221 first-principles width τ) |
| `05c43e1` | SW inner-drop via stamping (WQFN-HR) |
| `7187524` | pour-aware conductor + format-robust copper parser → the gold reads as full copper ground truth (copper 1.0 / agg 0.933) |
| `829e282` | BTST boot cap to the back side by default (placement 0.774→0.874) |
| `3810905` | **bq25622 closed off** — build ≥ gold on every tier |
| `2a951be` | **no-gold ADP5052** + 2 multi-rail schema fixes (multi-aggressor keepout; buck-output-cap anchoring) |
| `7e29fd3` | **first-principles loop + proximity τ** (inductance budget; courtyard packing) |
| `44c7996` | side-of-IC pin-octant fix (the footprint was never the lever) |

Every τ now derives from physics/geometry/datasheet-text, NOT a hand gold:
conductor (IPC-2221), loop (switch-node overshoot budget L_max=ring·VIN·t_edge/I),
proximity (courtyard packing), side-of-IC (true pin octant), over-reach (text).

**The strategic insight** (this session + `project_datasheet_sensitivity_20260617`):
the rubric is now an honest, transferable instrument. The highest-leverage next
investment is **datasheet → recipe** (so the pipeline scales beyond hand-transcribed
recipes), NOT the placement solver.

## Next-session slices (prioritised)

### P1 — PDF → recipe auto-extraction (the upstream research problem, highest leverage)
Every recipe today is hand-transcribed from the datasheet. That doesn't scale. The
hand-bound recipes (bq25622, adp5052, tps25810, tps61235, + the ADI set) are the
**oracle / seed corpus**: build an extractor that reads the datasheet PDF's "Layout
Guidelines" §-text + the pin table + the typical-app circuit and emits a draft
recipe (pin_map, companions, hot_loop, wide_nets+current_a, keepout, electricals,
side_hints), then score the draft recipe's rubric against the hand recipe's.
Start narrow: extract just `pin_map` + `wide_nets.current_a` (the electricals
table is structured) before the prose guidelines. Success = a draft recipe that
binds 0-unresolved and scores within ε of the hand recipe on a held-out part.

### P2 — more no-gold parts (cheap, builds transfer confidence)
Run the full pipeline on 1-2 more cold parts to stress the rubric's transfer. Good
candidates with a datasheet present: `tps546c23` (TI buck — note tps546c25 sibling
has a recipe, so it's a near-transfer), or a genuinely new archetype. Reuse the
ADP5052 method (`tests/test_adp5052_genuine.py`, `_investigate_adp5052_nogold_*`).
Report which checks fire + the honest Class-1/Class-2 split (should now be all
Class-1 since the bands are first-principles).

### P3 — output-cap placement spread (tractable; the residual side-of-IC miss)
The ADP5052 buck output caps (C4/C8/C11/C14, Fix-2 inductor-anchored) drift to the
bottom edge (S) instead of their channel's side (E/W) — the remaining side-of-IC
misses. Investigate the placer/Fix-2 interaction: the output cap should follow its
inductor's side, but the placer spreads them. A placer-side fix (anchor the output
cap to the inductor's octant) or accept-and-document.

### P4 — EMS/PDN field-solve loop check (research; retire the proxy)
The loop check uses the 1-D `mounting_loop_inductance` (μ₀·h·ℓ/w). The faithful
check is the EMS/PDN field solve. Validate the proxy against the solver on a couple
of placements, and either bless the proxy (with the measured error bound) or grade
the solver's L directly. (`analysis/pdn`, `analysis/ac_pdn`, openEMS provisioned.)

### P5 — per-part `switch_edge_ns` (minor; the one loop-τ assumption)
The loop budget assumes 5 ns FET edges (neither datasheet states it). Source the
actual rise/fall from datasheet switching-characteristics tables where given;
otherwise keep 5 ns documented. Low effort, tightens the absolute loop margins.

## Carry-overs / not-mine
- **bq25622 follow-ons (deferred):** the backside BTST via (for tight-config
  routing; the 6-layer routing-stress test is pinned to front-C8 until then), and
  the GH SR-67 silk-declutter pass (render legibility, board-wide).
- **Guard-ring / lt3045 (USER's parallel WIP — uncommitted, untouched):** the
  precision-LDO SET-shield guard_ring primitive lives interleaved in
  `datasheet_intent.py` / `schema.py` / `test_datasheet_intent.py` +
  `library/lt3045.json` + the `_*_lt3045_2026-06-17.py` scripts. My commits were
  patch-split to exclude it. Do NOT sweep it into a datasheet-intent commit.

## Pointers
- Design: `datasheet_intent_nogold_adp5052_2026-06-17.md` (the no-gold + first-
  principles-τ write-up), `datasheet_intent_rubric_R1_status_2026-06-17.md` (R1-R5
  + the bq close-off scorecard), `datasheet_rubric_placement_kickoff_2026-06-17.md`.
- Code: `authoring/recipes/datasheet_intent.py` (the scorer), `schema.py`
  (Electricals, multi-keepout, GuardRing[WIP]), `binder.py` (downstream-net
  fallback, keepout_nets_all, electricals), `library/{bq25622,adp5052}.json`.
- Memory: `project_datasheet_nogold_adp5052_20260617` (this session's spine),
  `project_datasheet_intent_R1_20260617`, `project_datasheet_sensitivity_20260617`
  (the "invest in datasheet→recipe not solver" finding).
