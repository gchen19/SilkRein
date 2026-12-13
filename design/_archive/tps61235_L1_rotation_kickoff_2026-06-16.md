# Kickoff — tps61235 L1 STILL not rotating, even with edge-of-pad trace distance

**Written 2026-06-16.** Entry point for the next session. Raised by the user
right after the bq25622 route-flow fix shipped (`56ea5e6`, PR SR-59): on
**tps61235**, the inductor **L1 is still placed at rotation 0** — it has *not*
rotated to the gold board's 90° — **despite** the trace-distance-from-edge-of-pad
work that was supposed to fix exactly this (`c94ad59` + the full-grid bridge
rework, `e58c808` "rotate the inductor to its balanced orientation L1 → 90°").

## Why this is suspicious / what to distrust

The shipped story (memory `project_phase19_datasheet_derivation_20260613`, commit
`e58c808`) **claims L1 → 90° on tps61235** via the bridge path. The user is
looking at a board where **L1 is visibly at rot 0**. That is a
**metric-says-fixed vs render-says-not** gap — the exact failure mode the user
has caught repeatedly this phase (rotation SR-64 first cut; the "D1 metric lies"
verdict). **Do not trust the suite/oracle number — open the rendered board and
look at L1's actual rotation** (`render_pcb(..., per_layer=False)`;
`feedback_render_and_eyeball`, `dont_trust_lex_tuple_alone`).

First, **reproduce and localize** — establish WHICH path/board shows rot 0,
because there are several tps61235 entry points and the fix may have only taken
on one:
- **Which recipe?** `tps61235.json` (4-layer) vs the **bundled
  `tps61235_2layer.json`** (ships `intent_ref: "tps61235"` + `intent_gap_mm: 2.0`).
  The L1→90 fix was verified "on tps61235" — confirm it holds on the *2-layer
  bundled* recipe the user is most likely viewing, not just the corpus build.
- **Which placement path?** The orientation lever lives in the
  side_hint/datasheet anchor path (`_orient_min_trace` /
  `_apply_relative_anchors` in `board_placer.py`). **The intent-realizer path
  may not thread the same orientation logic** — intent uses a rot-0 footprint
  seed and relies on the legalizer to correct. If the intent driver doesn't call
  `_orient_min_trace` with the inductor's `_trace_conns`, L1 stays at the seed
  rotation (0). **Strong hypothesis: the bundled recipe ships intent, and the
  intent path never applies the bridge-balance rotation.**

## Where the rotation logic is (from the trace-distance arc)

- `_orient_min_trace(comp, pos, base_rot, conns, role=)` + `_trace_conns` in
  `kicad_mcp/authoring/pcb/board_placer.py` — a **current-carrying series bridge**
  (`role in _BRIDGE_BALANCE_ROLES = {inductor}`, reaching ≥2 distinct non-ground
  IC pins, e.g. SW+VIN) evaluates the **full grid {0,90,180,270}** and picks the
  balanced rotation (min worst signal-pad edge gap, then min sum). Everything
  else keeps the datasheet axis {base, base+180}.
- `footprint_geom.pad_edge_gap` / `rect_gap` / `pad_rect_world` — the edge-of-pad
  (not center) rect-to-rect distance the rotation is judged on.
- `role` is threaded Constraint → `_RelAnchor`; `_is_ground_net` excludes
  GND/AGND/PGND/VSS so only the SW+VIN signal pads drive the balance.

## Likely root causes (ranked)

1. **The intent path bypasses `_orient_min_trace`.** The bundled 2-layer recipe
   ships intent; if `intent_anchor_offsets` / the intent legalizer doesn't carry
   `role` + `conns` into the orientation step, L1 never enters the bridge path
   and stays at its rot-0 seed. *Most consistent with "edge-of-pad fix landed but
   L1 still rot 0 on the shipped board."* — check whether intent placement calls
   the same orient hook the side_hint path does.
2. **The bridge predicate doesn't fire for tps61235's L1.** `_orient_min_trace`
   only does the full grid when the inductor reaches **≥2 distinct non-ground IC
   pins**. On tps61235, confirm L1 actually connects SW *and* a second non-ground
   IC pin in the parsed circuit — if its second pin resolves to VOUT/a cap (not
   an IC pin) or to ground, the predicate fails and it falls to {base,base+180},
   where a 180° flip can't rotate to 90°.
3. **Position dominates and the gold's 90° needs reposition too.** The trace
   kickoff already noted intent L1 is ~13 mm too far; a balanced *rotation* at
   the wrong *position* may still score rot 0 best. Per the solver contract
   (`design/placement_solver_contract_2026-06-15.md`), perpendicular reorient +
   reposition is arguably the EMS/PDN solver's combined move — but the user wants
   the **placement** to at least seed the datasheet 90°.

## First moves (cheap → decisive)
1. **Build + render the bundled `tps61235_2layer` board and read L1's `(at … rot)`**
   directly from the `.kicad_pcb` (grep the L1 footprint line) — confirm it's 0,
   not 90, on the *shipped* recipe. Do the same for the intent-stripped D1
   baseline (`_loose_recipe`) and for `tps61235.json`. This tells you whether
   it's an intent-path gap (hypothesis 1) or universal.
2. **Trace the predicate**: in `_apply_relative_anchors`, log whether L1 enters
   `_orient_min_trace` and what `_trace_conns` returns (how many distinct
   non-ground IC pins). Confirms hypothesis 2.
3. If it's the intent path (1): thread `role` + `_trace_conns` through
   `intent_anchor_offsets` → the orientation step, mirroring the side_hint path,
   so the inductor gets the bridge-balance rotation under intent too. Re-verify
   with **both** @freerouting floor capstones + the M5 gate (rotating L1 changes
   the SW node geometry — watch routability) and **eyeball the render**.

## Definition of done
On the board the user actually ships/builds for tps61235 (the bundled
`tps61235_2layer`), **L1 renders at ~90°** (the gold orientation — SW≈VIN balanced
edge gaps), confirmed by eyeball + the `.kicad_pcb` rot value, with both
@freerouting capstones + the SR-65 M5 gate still passing. Close SR-64 *for real on the
shipped recipe*, not just the corpus metric.

## Pointers
- Rotation logic: `kicad_mcp/authoring/pcb/board_placer.py` (`_orient_min_trace`,
  `_trace_conns`, `_apply_relative_anchors`, `_BRIDGE_BALANCE_ROLES`); edge
  geometry `kicad_mcp/authoring/pcb/footprint_geom.py`.
- Intent path: `recipes/datasheet_placement.py` (`intent_anchor_offsets`),
  `recipes/compiler.py` (`intent_mode`), the `_RelAnchor.tight` legalizer.
- Recipes: `recipes/library/tps61235_2layer.json` (bundled, ships intent),
  `tps61235.json`; corpus `tests/datasets/hand_authored_references/tps61235/`
  (GOOD board has L1 @ 90°, SW pad→pin 2.96 mm).
- Prior arc + the metric-vs-render warnings:
  `design/trace_distance_metric_kickoff_2026-06-15.md`,
  `design/placement_solver_contract_2026-06-15.md`, commits `c94ad59`, `e58c808`,
  memory `project_phase19_datasheet_derivation_20260613` (the TRACE-DISTANCE
  KICKOFF EXECUTED entry — note its "⚠ FIRST cut kept {base,base+180} → L1 STAYED
  rot0" caveat; this report says it may have regressed or never took on the
  shipped path). Issue SR-64.
