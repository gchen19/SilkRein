# Phase 17 session 10 — E6 (completeness grader/gate) + E7 (router-fulfils-remainder) + E8 (generalise to TPS)

**Status: DONE + validated.** Branch `phase17-session8-placement`. Written
2026-06-09. Follows `design/phase17_session10_e3_e5_findings_2026-06-09.md` (E3/E5).
E6 turns the §4 Phase-C contract ("is the strategic copper PRESENT") into a
recipe-aware, route-free gate; E8 proves the whole ground-truth pipeline is
recipe-driven by running it on two more genuine parts (TPS25810 2-layer, TPS61235
4-layer); E7 (router fulfils only the remainder) is folded into the E3 BQ capstone +
a new TPS61235 freerouting capstone.

---

## 0. TL;DR

- **E6 — strategic-copper completeness grader + gate.** New
  `grade_strategic_completeness(pcb, bound, circuit)` (route-free, recipe-aware) →
  `StrategicCompleteness` with per-element PRESENCE + an overall `complete` bool:
  planes (E1), layer count (E1), under-IC via field (E2), per-cap return vias (E4),
  hot-loop wiring (E3), SW inner-layer drop (E5). `complete` = AND over every
  *applicable* element (a recipe with no inner-layer wide net isn't failed for a
  missing SW drop, etc.). It checks PRESENCE, not electrical quality (that stays in
  `grade_recipe_compliance` / the ground-truth runner). Gate tests: the full
  strategic BQ build reads complete; a flag-less build (planes only) reads NOT
  complete and names every missing element — the gate has teeth.
- **E8 — generalises to TPS25810 + TPS61235.** Same `build_project` strategic flags
  + the E6 grader on two genuine parts with different topology/stack:
  - **TPS25810RVCR** (USB-C switch, **2-layer**): planes (GND@B.Cu), under-IC field
    (the exposed pad hosts **32** vias), per-cap returns, hot loop — all present; SW
    inner drop N/A → **complete**, **0 DRC errors**.
  - **TPS61235PRWLR** (boost, **4-layer**): PGND In1+B planes, SW inner drop (In2 +
    vias), per-cap returns, hot loop — all present; the under-IC field is
    **package-limited to 0** on the tiny 9-terminal RWL0009A (no room for a GND via
    grid — the package-honest analogue of the BQ's limited-to-3) → complete with the
    field floor at 0, **0 DRC errors**.
- **⭐ E8 keep-out fix (real bug).** The hot-loop **escape** filter's violation set
  omitted `items_not_allowed`, so on the TPS61235 the VOUT hot-loop escape trace
  **tunnelled through the `ko_L1_VOUT` switcher keep-out** (VOUT barred from the SW
  quiet zone) and shipped **3 `items_not_allowed` DRC errors**. Two-part fix: (1) add
  `items_not_allowed` to the escape filter's `_HOT_LOOP_VIOLATIONS` AND the via
  filter's `bad_kinds` (the strategic-copper generators are now uniformly
  keep-out-aware); (2) **emit the `.kicad_dru` BEFORE the strategic stamps** + have
  the DRC-oracle probes **copy the `.kicad_dru`** — otherwise the keep-out rules
  don't exist / aren't seen when the filter runs. Now 0 errors; the VOUT escape
  truncates out of the keep-out.
- **E7 — router fulfils only the remainder.** Folded in: the BQ E3 capstone
  (`test_hot_loop_ground_truth_survives_the_route`) + a new TPS61235 freerouting
  capstone (`test_tps61235_strategic_board_routes_and_hot_loop_survives`) both route
  the strategic board to **0 unconnected / 0 error** with the deterministic hot loop
  **surviving** on the final board — the router only adds the non-strategic
  remainder.

## 1. What shipped (code)

| change | file |
|---|---|
| `grade_strategic_completeness` + `StrategicCompleteness` (E6) | `recipes/grader.py` |
| export both | `recipes/__init__.py` |
| hot-loop escape filter + via filter are keep-out-aware (`items_not_allowed`) | `recipes/hot_loop.py` |
| DRC-oracle probes copy the `.kicad_dru` (escape + via filter) | `recipes/hot_loop.py` |
| emit `.kicad_dru` BEFORE the strategic stamps (flat + hierarchical) | `authoring/__init__.py` |
| E6 gate tests (complete / missing) | `tests/test_bq25622_genuine.py` |
| E8 generalization + keep-out regression + E7/E8 freerouting capstone | `tests/test_strategic_copper_generalizes.py` (new) |

## 2. Honest numbers

```
                       BQ25622 (4L, WQFN-HR-18)   TPS25810 (2L, RVC0020A)   TPS61235 (4L, RWL0009A)
planes                 3/3 (PGND In1+B, SW In2)   1/1 (GND B.Cu)            3/3 (PGND In1+B, VOUT isl)
layer_count            4                          2                         4
under-IC via field     3   (package-limited)      32  (exposed pad)         0   (package-limited, 9-term)
per-cap return vias    >=2 (golden requests 2)    1   (recipe = 1/cap)      1   (recipe = 1/cap)
hot-loop traces        3   (PMID x2 / VBUS)       2   (IN1)                 3   (VOUT)
SW inner drop          1 via                      N/A (2-layer)             2 vias
completeness gate      complete                   complete                  complete (field floor 0)
DRC errors             0                          0                         0  (was 3, ko_L1_VOUT)
routed (freerouting)   0 unconn / 0 err           — (offline)              0 unconn / 0 err
```

- **Completeness floors are per-recipe/package**, exactly like the rubric
  thresholds: BQ field floor 3, TPS61235 field floor 0 (package can't host one),
  return-via floor defaults to **1** (presence; the multi-via ≥2 is a per-recipe
  assertion only where the recipe sets `gnd_stitch_vias>1`, i.e. the BQ golden).

## 3. Rubric layer-mapping re-check (kickoff §6, the E8 prerequisite)

Both TPS rubrics are **clean** of the bq off-by-one ("In2/In3" → corrected In1/B):
- `tps25810.json` is **2-layer** (F.Cu + B.Cu GND) — no inner layers, so no mapping to
  get wrong.
- `tps61235p.json` prose target_stack is "In1 PGND / In2 SW / B PGND" — the *correct*
  4-layer mapping (no In3). The `tps61235.json` recipe pours PGND on **In1.Cu+B.Cu**
  and the SW inner drop on In2 — matches. No fix needed.

## 4. Design notes / boundaries

- **E6 reads the EMITTED board** (numeric `(net N "name")` form). On a *routed* board
  pcbnew re-serializes to the name-only `(net "X")` form and the hot-loop traces
  would not count via `_segment_net_counts` — by design (completeness gates the
  pre-route ground truth; routed survival is the E7 capstone's geometry check).
- **The keep-out-aware via filter is byte-identical on current fixtures** (BQ/TPS
  return/thermal/wide vias don't land in any keep-out today) — it's defensive
  generality. The confirmed offender was only the hot-loop escape trace.
- **TPS61235 under-IC field = 0** is honest, not a failure: the 2.5 mm 9-terminal
  RWL0009A has no room for a GND via grid at the board's min via. The completeness
  test sets the field floor to 0 and asserts `via_field_count == 0` explicitly.

## 5. Tests + regression

- New: 2 E6 gate tests (`test_bq25622_genuine.py`); 5 offline + 1 freerouting
  (`test_strategic_copper_generalizes.py`).
- Regression: BQ + TPS (25810/61235) + keepout + ground-truth + force-path + wide-net
  + hot-loop + pour + route-grader + compiler all green (81 + the focused runs).
  Default-off byte-identical preserved (the `.kicad_dru` reorder only changes *when*
  the dru is written relative to the strategic stamps — which only run under the
  opt-in flags). The 10 `test_authoring_hierarchical` failures remain PRE-EXISTING on
  clean HEAD (multi-sheet emission, unrelated).

## 6. Next

The E1-E8 strategic-copper arc is complete on all three genuine recipes. Optional
follow-ups (none blocking): fix `stamp_fixed_wiring._net_name_to_id` to accept the
name-only `(net "X")` form (kills the post-SES stamp no-op noted in the E3/E5
findings); E5b per-layer SW island margin if the top-SW-island area is ever shown to
matter on a routed board; wire the strategic flags into a single
`build_project(strategic_copper=True)` convenience that turns them all on per recipe.
