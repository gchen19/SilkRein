# Kickoff — datasheet-driven placement ("MCP derives layout from a datasheet")

**Session brief.** Written 2026-06-13 at the end of the Phase-19 S2/S3 session
(branch `phase19-krt-closure-kickoff`, PR SR-59). Read top-to-bottom before
touching code. This continues the Phase-19 datasheet-fidelity arc; the new
north star is the **user's stated vision**: *"MCP should be able to derive
layout from a datasheet for placement."* The datasheet-placement **oracle** (the
scoring kernel) is built; this session builds the **driver** (make the layout
actually match), the **VLM extractor** (derive the reference from the figure),
and the **MCP surface**.

## Mission and the bar
Datasheet-equivalence ([[feedback_datasheet_equivalence_is_the_bar]]): the
generated PCB should look + connect like the datasheet's recommended layout. The
user reviewed the tps61235 board against **SLVSCK4A Figure 39** and it was "far
from it" — the generated placement is a tight generic cluster, the datasheet is
a spread, plane-dominated, zonal layout. CRITICAL META-LESSON from this session:
**do not judge datasheet-match by eyeball** (the assistant mis-diagnosed twice).
Use the quantitative oracle (below).

## What's DONE — do not re-derive (all on PR SR-59, branch `phase19-krt-closure-kickoff`)
- **S0** KRT integration merged to main (PR SR-60). **S1** floor-1 = BQ 4-layer
  placement optimum (PMID-17 package-bound), re-validated against KRT `9cb019b`.
  **S3** placement-fidelity grader v2 (KRT routability axis, opt-in, probe
  @0.20). Full ledgers in `design/phase19_s1_ledger_2026-06-13.md`,
  memory [[project_phase19_s1_floor_one_optimal_20260613]].
- **S2 tps25810** datasheet top layer shipped (`local_power_pours [OUT,IN1]`).
- **S2 tps61235 2-LAYER variant** (`tps61235_2layer.json` +
  `tests/test_tps61235_2layer.py`): the Fig-39 native stack (B.Cu GND plane, top
  VOUT/VIN power islands, SW on F.Cu). `@freerouting` capstone routes to floor 1
  (DRC-clean). Power-pad island scoping productized
  (`local_power_pour_specs` excludes high-Z `R*` taps). Companions re-mapped to
  Fig-39 side_hints (inductor W, VOUT N, VIN SW, control S/SE). Ledger
  `design/phase19_s2_tps61235_2layer_2026-06-13.md`.
- **⭐ DATASHEET-PLACEMENT ORACLE** —
  `kicad_mcp/authoring/recipes/datasheet_placement.py` +
  `tests/test_datasheet_placement.py`. `DatasheetRef` encodes a figure as each
  component's (angle, normalized-radius) from the IC; `grade_datasheet_placement`
  returns weighted mean angular deviation + per-component breakdown.
  `TPS61235_FIG39` encoded. **Measured: tps61235_2layer = 22.2° (vs 60.8°
  pre-datasheet).** Corpus floor ratchet at 25°.
- **Fab bundle**: `scratch/s_fab_bq_floor1_20260613.py` → BQ floor-1 full
  `export_fab_package` (gerbers/drill/P&P/BOM/PDF/STEP/manifest+zip).

## Slices (each = implement → oracle-measure → render-eyeball → ledger → ship)

### D1 — oracle-driven placement (THE PAYOFF: drive 22° → ~0)
The octant `side_hint`s plateau at ~22° — they can't hit the datasheet's exact
angles. Add **precise per-component angle targets** + an **oracle-scored search**:
- Extend the placer so a companion can be anchored at a target angle (not just
  N/E/S/W octant) relative to the IC — use the rel-anchor `relative_offset_mm`
  (the placer respects it) computed from the reference (angle, radius·ic_half).
- Or a search: perturb side_hints / offsets, score with
  `grade_datasheet_placement`, keep the min-deviation placement (cheap — pure
  geometry, no FR).
- ACCEPT: tps61235_2layer mean_angle_err ≤ ~8° AND the `@freerouting` floor-1
  capstone still passes AND the render visibly matches Fig 39.

### D2 — VLM reference extraction (the "derive from a datasheet" half)
Build the step that reads a datasheet layout figure (e.g. the Fig-39 image) and
emits a `DatasheetRef` automatically (component → angle/radius from the IC),
instead of hand-encoding. Use a VLM (the Phase-17 VLM-evaluator protocols are the
prior art — memory [[project_phase17_datasheet_fidelity_exps_20260609]]). Keep it
opt-in + verifiable: VLM proposes the reference, the oracle + a human render-check
confirm. The figure for tps61235 is the user's screenshot
`~/Screenshot 2026-06-13 at 1.24.31 PM.png` (SLVSCK4A Fig 39) and the
datasheet PDF `kicad_mcp/tests/datasets/slvsck4a.pdf` (layout = page 27, §11.2).

### D3 — MCP tool surface
Expose the capability as MCP tools (server.py `@mcp.tool()`):
`grade_datasheet_placement` (score a board vs a named/extracted ref),
`extract_datasheet_layout` (D2), `place_to_match_datasheet` (D1 driver). Interface
note: scoring needs (pcb, bound, circuit) — derive bound/circuit from
(spec, recipe_name) the agent already has from `build_project`.

### D4 (separate, smaller) — SW→0 on tps61235_2layer
Floor-1's lone residue is the SW airwire. **Floor 0 IS reachable** (measured): a
pre-stamped SW node (U1.2→L1.2 fixed F.Cu) gives unconnected=0, but not DRC-clean
yet — pin 2 (SW) is wedged between pin 1 (GND, NW) and pin 9 (VOUT, NE), so the
straight escape shorts VOUT and the L-path clips a GND return via. Needs a clean
fine-pitch dogleg escape (or D1 placing L1 tight so the node is trivial). See the
SW→0 section of `design/phase19_s2_tps61235_2layer_2026-06-13.md`.

## Key levers + facts (MEASURED — do not re-derive)
- **The oracle is the datasheet-match metric.** Eyeball is unreliable (cost 2
  wrong diagnoses). `grade_datasheet_placement(pcb, bound, circ, ref)`.
- **`rotation_deg` is respected by the placer for the anchor IC; `pcb_rotation_deg`
  is NOT.** The placer OVERRIDES companion rotation (connection-aware orient via
  `_orient_toward`, which is CORRECT — verified against `geom.pad_world_positions`).
- **Geometric orientation checks MUST apply the footprint rotation**
  `geom._rotate2(px,py,frot)` / `geom.pad_world_positions` — parsing `(pad at x y)`
  as world coords inverts every rotated part (this caused the 2 wrong "orientation
  bug" diagnoses).
- **Companions are placed by recipe `companions[]`**: matched to parts by
  `(net_role, role)` (role→ref-prefix). Parts with NO companion get orphaned far
  away by the generic placer (this was the real tps61235 "rotation" complaint — the
  FB-divider/EN-pullup resistors had no companion). `side_hint` (N/E/S/W/NW/SE…)
  sets the edge; `between` (a second net_role) orients a 2-pin-bridge part between
  two pins (`_orient_between`) but tested WORSE for the inductor.
- **KRT**: pin `9cb019b` (silkroute) at `~/.local/opt/KiCadRoutingTools` (the
  `diagnose_routability` default) AND as a submodule `references/KiCadRoutingTools`
  (empty until `git submodule update --init`; opt-in via `KICAD_ROUTING_TOOLS_DIR`).
  `diagnose_routability` probe-clearance-sensitive — probe @**0.20** (FR-equivalent),
  not the board's 0.15.
- **FR env**: `FREEROUTING_JAR=~/.local/share/kicad/10.0/3rdparty/plugins/app_freerouting_kicad-plugin/jar/freerouting-2.2.4.jar`,
  `FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java` (the BINARY, not the dir),
  `KICAD_BUNDLED_PYTHON=~/.local/opt/AppDir/bin/python3.11`. tps61235_2layer routes
  in ~25 s; BQ capstones ~5 min.

## Traps
- A concurrent **KRT-tooling session** also commits to `phase19-krt-closure-kickoff`
  (KRT submodule bumps, e.g. `edec2c0`). Expect `references/KiCadRoutingTools` to
  show as modified — DON'T commit the submodule pointer as a side effect; pull
  before pushing if a push is rejected.
- Default `pytest` skips `@freerouting`; run `-m freerouting` with the env above.
- Render to a DATE-STAMPED `renders/<phase>/<label>-YYYY-MM-DD/` (renders/ is
  gitignored). Eyeball every shipped placement change AS A SECONDARY check to the
  oracle.
- Run `tests/test_solar_charger_regression.py` before any placement-change commit.
- The tps61235 datasheet spec keeps control pins OFF the power rails (FB divider
  R5/R6, EN pull-up R7) — required so the VOUT/VIN power islands stay compact.

## Measurement discipline
- **Datasheet-match = the oracle's mean_angle_err (+ radius_err), not eyeball.**
  Ratchet it; render-eyeball confirms. A skewed reference must score worse (the
  meaningfulness guard already in the test).
- One variable per round; ledger every round incl. NO-GOs.

## Links
- Oracle: `kicad_mcp/authoring/recipes/datasheet_placement.py`,
  `tests/test_datasheet_placement.py`.
- tps61235 2-layer: `tps61235_2layer.json`, `tests/test_tps61235_2layer.py`,
  ledger `design/phase19_s2_tps61235_2layer_2026-06-13.md`.
- Renders: `renders/phase19/tps61235-2layer-datasheet-2026-06-13/`,
  `…-routed-2026-06-13/`; fab `renders/phase19/bq-floor1-fab-2026-06-13/`.
- Datasheet figure: `~/Screenshot 2026-06-13 at 1.24.31 PM.png`,
  PDF `kicad_mcp/tests/datasets/slvsck4a.pdf` (Fig 39, p27).
- Memory: [[project_phase19_s1_floor_one_optimal_20260613]],
  [[project_autorouter_landscape_20260612]],
  [[feedback_datasheet_equivalence_is_the_bar]].
- Open tasks: #8 (derive-layout-from-datasheet: D1/D2/D3), #6 (SW→0 = D4).
