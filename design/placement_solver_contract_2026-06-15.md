# The placement ↔ EMS/PDN-solver contract (trace distance, orientation, the last micron)

**Written 2026-06-15.** Closes the two problems raised in
`design/trace_distance_metric_kickoff_2026-06-15.md`, with the measurements that
settled them. It states **what component placement freezes and what a later
EMS/PDN solver may nudge** — the division of labor for trace length, orientation,
and hot-loop/ground-pour trades. This is the same **local (datasheet) vs global
(SI/PDN) authority** boundary from
`design/layout_design_architecture_si_pdn_scope_2026-06-13.md`, viewed through the
trace-distance metric instead of cluster pose.

---

## 1. Problem 1 settled — trace distance is **edge of pad**, not center

The connecting copper runs **edge to edge** — pad boundary to pad boundary — not
center to center. Center-to-center (what we used) overstates the trace by ~half
each pad's span and, worse, **mis-ranks orientation**: a wide pad has a far
*center* but a near *edge*, so the center is an artifact of pad size.

**Shipped (this session):**
- `footprint_geom.pad_rect_world` / `rect_gap` / `pad_edge_gap` — rotation-aware
  rect-to-rect minimum distance (exact for pads at 0/90/180/270; an AABB
  over-estimate off-grid — the honest first cut). Unit-tested in
  `tests/test_pad_edge_gap.py` on the wide-pad facing-vs-broadside case and a
  1206 at 0° vs 90°.
- The metric suite (`placement_suite.extract_poses`) computes `active_gap` /
  `nearest_gap` **edge to edge**; `m3_orient` therefore decides facing by the
  near *edge*, not the far center. Frozen references regenerated; the
  anti-Goodhart gate (GOOD ≻ loose/misorient/scramble) still holds.
- The placer's orientation pick (`board_placer._orient_min_trace`) is edge-based.

### The measurement that proves it (L1, tps61235)

At the **gold board's own L1 position**, scored four rotations:

| metric | rot-0 | rot-90 (gold) | picks |
|---|---|---|---|
| center-to-center, SUM(SW+VIN) | **5.36** | 5.94 | rot 0 — **wrong** (inverts the gold) |
| **edge**, SUM(SW+VIN) | 2.55 | **2.26** | **rot 90** — matches the gold |
| **edge**, MAX(SW,VIN) (balance) | 2.38 | **1.73** | **rot 90** — matches the gold |

Center-to-center ranked the gold's chosen 90° **below** rot 0 — the exact
inversion. The **edge** metric (sum and max) ranks the gold's balanced 90° first.
Center-to-center hid the VIN cost; the edge metric exposes it. *(Repro:
`scratch/_trace_edge_measure_20260615.py`.)*

---

## 2. Problem 2 settled — placement balances the inductor's *orientation*; the solver does the *position*

The kickoff asked for a balanced, multi-pad orientation so the inductor sits like
the gold's 90°. The measurement showed two distinct degrees of freedom that split
cleanly across the boundary — **rotation is placement's, the remaining position
gap is the solver's**:

1. **Rotation — placement's, and it must use the FULL grid.** A 180° flip of a
   collinear two-pad bridge only *swaps* which pad it sacrifices; it can never
   balance. At the shipped-intent L1 position, over `{base, base+180}` only: rot 0
   gives SW-edge 1.36 / VIN-edge **4.43**, rot 180 gives SW-edge 4.36 / VIN-edge
   1.43 — there is no balanced option. The balanced rotation is **perpendicular**:
   rot 90 gives SW 2.58 / VIN **2.94** (lowest worst-gap *and* lowest sum). So for
   a current-carrying series bridge the orienter evaluates **{0,90,180,270}** and
   picks the balanced one — L1 → **90°**, matching the gold. (This was the only
   thing blocking issue SR-64; the old `{base, base+180}` restriction existed for the
   retired D1 angle oracle, and 90/270 pads are DRC-clean since Phase 16 A1.)
2. **Position — the solver's.** The gold's L1 is also ~13 mm closer to the IC
   (gold SW 0.53 / VIN 1.73 vs the intent's 2.58 / 2.94 at the same 90°). Closing
   that distance trades the trace against the GND pour with the full EM picture —
   the *"a little more trace for a better hot loop"* call the hand author made. That
   pull-in stays the EMS/PDN solver's nudge, not a placement seed.

So the balanced *orientation* the kickoff wanted is realized in placement; only the
final *position* pull-in is deferred. Trace length on a high-Z **sense** net (the
FB/CC/EN taps) carries ~no current, so its length is electrically irrelevant —
those parts are **not** balanced (it would only risk the SR-65 FB routability the
selective-tightness knob protects).

### What the placer now does (`_orient_min_trace` + `_trace_conns`)

- **Series power bridge** (role in `_BRIDGE_BALANCE_ROLES`, currently the
  **inductor**, reaching ≥2 distinct *non-ground* IC pins — SW + VIN): evaluate the
  full grid `{0,90,180,270}` and pick the **balanced** rotation (min of the worst
  signal-pad edge gap, then min total). L1 → **90°**.
- **Everything else** (a cap/decap with one critical pad + a ground return, or a
  high-Z tap resistor): keep the authored datasheet axis `{base, base+180}` (a VOUT
  cap drawn horizontal stays horizontal); minimize the hot/anchor pad's **edge**
  gap, other pads as a bounded tie-break (`_ORIENT_BALANCE_TIE_MM = 0.3`).

Effect on the corpus (tps61235): **L1 → 90°** (the balanced bridge orientation, the
user-flagged fix). **C1 → 0°** because the edge metric corrects a center-distance
mis-rank (VIN-pad edge 2.40 < 2.41). The FB/CC tap resistors keep their datasheet
axis. All companions still face their pins (`m3_orient` = 1.0) and the board routes
to **floor 0** (FR 2.2.4 + JDK 25: `test_2layer_datasheet_routes_floor_zero/one` +
the SR-65 M5 gate, all green).

---

## 3. The contract

| layer | **optimizes** | **does NOT** |
|---|---|---|
| **placement** (this work; LOCAL / datasheet authority) | datasheet-faithful direction; **balanced orientation** of a current-carrying series bridge over the full grid (the inductor → 90°), edge-measured; hot/anchor pad short for caps/taps on their datasheet axis; routable to floor 0 | chase the global trace-length minimum; balance a high-Z **sense** net (no current → length irrelevant); move a part to shave trace against the ground pour; change the datasheet direction |
| **EMS/PDN solver** (later; GLOBAL / SI-PDN authority) | the last fraction with the full EM + PDN picture: small **repositioning** (the inductor's pull-in toward the IC); hot-loop area; return path; the *"a little more trace vs. overlap the GND pour"* call | change topology or datasheet direction, or the balanced orientation (placement froze those); reach inside a locked datasheet envelope |

**Composition** is the locked-envelope model of the architecture doc §3: placement
emits the datasheet-local cluster as a rigid, internally-frozen body; the solver
moves it and nudges within the global region it can justify, never reaching inside.
The openEMS FDTD engine (Phase 7c, provisioned) is the ground-truth the solver's
fast proxies are audited against (architecture doc §5a).

### The two open decisions, resolved
- **Balance objective** — for a current-carrying series bridge (the inductor),
  **min of the worst signal-pad edge gap, then min total**, over the full grid
  `{0,90,180,270}` — which picks the gold's balanced 90°. For caps/taps,
  hot-pad-first on the datasheet axis `{base, base+180}` (no benefit to rotating a
  cap off its drawn orientation, and a high-Z tap carries no current to balance).
- **Inductor seed (position)** — placement does **not** pull L1 tighter than the
  no-overlap floor. The remaining gap to the gold is *position*, and closing it
  trades against the ground pour with the full EM picture — **the solver's nudge**.
  Placement delivers datasheet direction + balanced orientation + routable; the
  solver delivers the pull-in.

---

## 4. Pointers
- Metric + tests: `authoring/pcb/footprint_geom.py` (`pad_edge_gap`, `rect_gap`,
  `pad_rect_world`), `tests/test_pad_edge_gap.py`.
- Suite (edge-based gaps + M3): `authoring/recipes/placement_suite.py`,
  `tests/test_placement_suite.py`; frozen refs under
  `tests/datasets/hand_authored_references/*/derived_reference.json`.
- Orientation: `authoring/pcb/board_placer.py` (`_orient_min_trace`,
  `_trace_conns`, `_ORIENT_BALANCE_TIE_MM`).
- Measurements: `scratch/_trace_edge_measure_20260615.py` (L1, center vs edge,
  4 rotations) and `scratch/_L1_trace_20260615.py` (the original center-only).
- Architecture this specializes: `design/layout_design_architecture_si_pdn_scope_2026-06-13.md`
  (layered datasheet/SI-PDN authority; the solver is the GLOBAL tier).
- Kickoff: `design/trace_distance_metric_kickoff_2026-06-15.md`.
