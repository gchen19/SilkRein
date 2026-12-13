# PCB pipeline walkthrough on a fresh part: TPS62130 (2026-08-27)

**Epic:** SR-1221 · **Why:** review the agent-facing lane datasheet → footprint →
placement → layout end-to-end on a part the repo has never seen, and record
what an agent actually gets at each step. Every number below was measured on
`main@6631d9bb` on this box (KiCad 10.0.0, Freerouting 2.2.4 / JDK 25,
KRT v0.18.2) unless the row says "PR SR-1222".

## The part

TPS62130 — TI 3 V–17 V, 3 A step-down, VQFN-16 **RGT** (3 × 3 mm, 0.5 mm
pitch, EP 1.68 mm), datasheet SLVSAG7F (rev. Nov 2021). Not in
`recipes/library/`, no gold, no `IntentRef`. The circuit is the datasheet's
Figure 9-1 / Table 9-1: L1 2.2 µH XFL4020, C1 10 µF **1210**, C3 22 µF 0805,
C5 3.3 nF, C7 100 nF, R1/R2 FB divider, R3 100 k PG pull-up. 9 parts, 7 nets.

## Step by step

### 1. Datasheet → rules
`curl` of `ti.com/lit/ds/symlink/tps62130.pdf` (43 pages); `pdftotext -layout`
+ grep locates §6 Pin Functions (p3), §9.2 Typical Application (p13), §11.1
Layout Guidelines (p28), §11.2 Layout Example (p29), RGT0016C package
outline (p40). The agent reads §11.1 itself and transcribes:

| rule | type | cite |
|---|---|---|
| input loop | `loop_min` VIN/PGND | "loops which conduct an alternating current should outline an area as small as possible" |
| CIN / COUT at the pins | `decouple` VIN bulk 2.0 / VOUT output 2.0 | "input and output capacitance … as close as possible to the IC pins" |
| AVIN bypass, SS cap | `decouple` VIN decouple 1.0 / SS 1.5 | "capacitor on the SS/TR pin and on AVIN … kept close to the IC" |
| FB away from SW | `isolation` FB↔SW 2.0 mm | "Sensitive nodes like FB and VOS … not nearby high dv/dt signals (for example, SW)" |
| short power paths | `path_short` VIN/VOUT | "paths conducting the switched load current … short and wide" |
| SW copper small | `node_min` SW | "low capacitive paths … for wires with high dv/dt" |
| ground plane | `plane` PGND | "common ground connection … to the ground plane is mandatory" |
| EP vias | `thermal` EP | §11.3 "internal ground layers can connect to vias directly under the IC" |

plus `pin_map`, 8 `companions` with side hints read off Fig. 11-1, `hot_loop`,
`wide_nets`, `keepout SW→FB`, `pours B.Cu PGND`, `tight_decaps`. ~100 lines of
JSON, all by hand: **no MCP tool does this** (`recipe_extractor` has no
wrapper; `extract_datasheet_layout` is the superseded figure-angle path) → SR-1232.

### 2. Footprint + symbol
Stock KiCad has both `Package_DFN_QFN:VQFN-16-1EP_3x3mm_P0.5mm_EP1.68x1.68mm`
and `Regulator_Switching:TPS62130`, so this part is the easy tier (the
`generate_footprint_qfn` / `fetch_footprint` tiers were not needed). Two
frictions, both loud:

* `Inductor_SMD:L_Coilcraft_XFL4020` does not exist (`XxL4020` does) —
  `FootprintResolutionError` names the path it tried. Fine.
* `"footprint": "1210"` → `UnregisteredFootprintError`: the parametric
  passive table stops at 1206 → SR-1227. Worked around with
  `Capacitor_SMD:C_1210_3225Metric`.

### 3. Placement — three arms

| arm | call | placement_mean | HPWL | DRC at placement (in place, `.kicad_pro` beside it) |
|---|---|---|---|---|
| bare cascade | `build_project(place_board=True)` | 0.412 | 53.1 mm | 0 errors, 26 unconnected |
| "rules requested", no recipe bound | `+ place_considerations=True, use_library_recipes=True` | 0.412 | 53.1 mm | identical board — **silent no-op**, `layout_recipes: {}` → SR-1224 |
| hand recipe | `+ layout_recipes=[rec], place_considerations=True` / `place_by_rules(n_seeds=6)` | 0.786 | — | **3 shorting_items** (FB↔GND, FB↔VOUT, SS↔VOUT), 1 clearance, 1 courtyards_overlap, 3 solder_mask_bridge → SR-1222 |
| hand recipe, **PR SR-1222** | same | 0.752 | — | 0 shorts, 0 clearance, 0 bridges; 1 courtyards_overlap (U1↔L1, SR-1236) |

Observations on the way:

* The bare cascade's report: `clusters: {misc: [all 9]}`, `decouplers_snapped: []`.
  Nothing infers `decouples` from the netlist → SR-1230. The board is a
  height-sorted grid.
* All four objective arms (`place_intent`, `place_considerations`,
  `+refine_anneal`, none) emit the byte-identical board — the Gen-2 objective
  is inert here; the placement is the recipe cascade's side-hint stamping.
* `_apply_relative_anchors` freezes companion **and** IC for every hard
  anchor; three 0603s anchored to pins 4/5/9 at 0.5 mm pitch landed
  pad-on-pad and the legalizer skipped them. The final `_resolve_pad_shorts`
  guard saw both parties as pinned and wrote "pinned pad-overlaps (review)"
  into a report `build_project` does not return. `place_by_rules` selected
  the board because its `_physical_quality` gate (whose `_has_pad_short`
  returns True here) only ran with `refine_anneal=True`. Bisect of the recipe:
  `tight_decaps: true` is the trigger — dropping it clears the shorts on main.
* Chip passives at −120.44° / −135° from `_orient_toward` (unsnapped on the
  companion path) → SR-1223.
* Grader: `isolation FB↔SW = 1.41 mm` on **both** arms — that is the IC's own
  pin 5 ↔ pin 3 distance → SR-1225. `decouple VIN role=decouple` →
  `applicable=False: no bypass cap on VIN` because both VIN caps bound to the
  first (`bulk`) spec → SR-1226. `thermal → 0 GND vias under the EP` although
  the recipe says `_thermal_via_field: true` — the flag needs
  `build_project(thermal_via_field=True)`, which the MCP tool does not
  expose → SR-1228.
* `n_seeds=6` → six identical `placement_mean` values (seeds are not a
  diversity axis on the strict path; known).
* Wall: `build_project` 48.9 s fresh / 61.3 s with the lock present (99 %
  sch_gd lever selection); `engine="legacy"` 0.5 s; `place_by_rules` 1.3 s → SR-1231.

### 4. Routing — `autoroute()` on both arms (FR alone, then KRT finish)

| arm | wall | unconnected | DRC errors after (by type, in place) | `ok` |
|---|---|---|---|---|
| bare cascade | 33.2 s | 26 → 0 | **18 track_width** (0.127 mm under a 0.2 mm board min; `sub_rule_rescued: [VOUT]`, `adopted: true`) | true → SR-1229 |
| hand recipe (main) | 42.8 s | 41 → 0 | the 3 shorts + 1 clearance + 1 courtyard + 3 bridges carried through; 15 via_dangling warnings (5 mm stitch grid with no F.Cu GND copper) | true |

KRT `diagnose_routability` on the bare board: 7/7 nets routed, 0
placement-bound, 2.2 s — correct and cheap.

### 5. What worked

Datasheet download and page location; stock-library resolution of footprint
and symbol; the two footprint errors are loud and name the remedies;
`place_by_rules` refuses a rule-less recipe loudly; `grade_layout_considerations`
discriminates (0.41 → 0.79) and its `checks[].detail` strings are exactly
what an agent needs to act on; KRT is 2 s and right; Freerouting closes both
arms to 0 unconnected in under a minute; `review_board.py` renders are how the
grid, the diagonal passives and the stacked pads were actually *seen*.

## PR SR-1222 — what changed and what it measured

1. `_resolve_pad_shorts` now pins only anchor ICs, connectors, user locks,
   region-clamped and backside parts; a **frozen companion is movable**, and a
   frozen-vs-frozen overlap is a warning, not a review note.
2. `place_best` gates every candidate on `_physical_quality` (strict path
   included); `place_by_rules` reports `pad_short` and a warning.
3. Toy **T10 `adjacent_pin_companions`** (TPS62130-shaped, `tight_decaps`,
   corner hints, three 0603s on adjacent S-edge pins): `main` → 4
   shorting_items; branch → 0, DRC clean; sabotage arm `stacked` rejected;
   ledgered with a KRT block.
4. Gold corpus (7 recipe-only builds, `test_corpus_pipeline` path):
   **byte-identical** to main. TPS62130 recipe build: 3 → 0 shorts,
   `placement_mean` 0.786 → 0.752 (the spread cost, reported honestly).

## Traps recorded

* `python some_script.py` puts the **script's directory** first on `sys.path`,
  so from a worktree it imports `main`'s package through the editable finder
  — every "branch" probe run that way was main. `python -m …` / `python -`
  from `<worktree>/kicad_mcp`, or `PYTHONPATH=.`, imports the worktree.
* DRC a board **in place** with its `.kicad_pro` (SR-1202); the `autoroute`
  output lands detached — copy the project file beside it before counting.
* A DRC `pos` is the marker position, not a pad centre; and `shorting_items`
  is a connectivity finding — reason from the rendered copper, not from the
  marker coordinates.

## Files

Scratch (session only): `scratchpad/tps62130/{spec.json, tps62130_recipe.json,
build_*, routed_*.kicad_pcb, route_arms.json}`. Renders:
`kicad_mcp/renders/pcb/2026-08-27/tps62130_{default,recipe,recipe_routed}/`.

## After — the same run on `main@0b506b78` (all six PRs merged)

Same spec, same recipe (+ `split_cap_roles_by_value: true`), `place_considerations=True`,
`thermal_via_field=True`; DRC in place; `autoroute()` FR + KRT finish; renders under
`kicad_mcp/renders/pcb/2026-08-27/tps62130_after_{bare,recipe}{,_routed}/`.

| arm | placement_mean (n_applicable) | DRC at placement | thermal vias | routed: unconnected / DRC errors |
|---|---|---|---|---|
| bare cascade | 0.407 (8) | 0 | — | 0 / 18 track_width (SR-1229, unchanged — sub-rule rescue still adopted) |
| recipe, **before** | 0.786 (9) | **3 shorting + 1 clearance + 1 courtyard + 3 mask bridge** | 0 | 0 / 26 |
| recipe, **after** | 0.747 (10) | 1 courtyards_overlap (SR-1236) | **19** | **0 / 1** (the same courtyard overlap) |

What changed and why the score went *down* while the board got *better*: the three
stacked companions were spread by the guard (SR-1222, −0.03 on the tightness terms); the
VIN decouple rule became applicable once `bulk`/`decouple` were split by value (SR-1226)
and reports C7's real 4.8 mm leg; the isolation rule now measures the divider, not the
IC's own pins (SR-1225; 2.9 mm, satisfied). The before-score was inflated by an
unsatisfiable check reading 1.41 mm on every board and an N/A check that never counted.

Still open on this board: SR-1236 (library inductor courtyard → the one DRC error),
SR-1229 (bare arm routes VOUT at 0.127 mm and reports `ok: true`), SR-1223 (C1/C5/C7 at
−120°/−135°), SR-1230 (bare arm is a grid), SR-1231 (60 s builds under sch_gd), SR-1232.
