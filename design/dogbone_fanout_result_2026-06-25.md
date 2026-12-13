# Result: dogbone fan-out to planes — CLOSED (max38641 4-layer → 0 unrouted)

**Date:** 2026-06-25 · **Branch:** pcb-pipeline-dev
**Goal (from `dogbone_fanout_kickoff_2026-06-25.md`):** route max38641 to **0
unrouted** on its real **4-layer** stack by escaping the power/return pads to
PLANES, the way the hand `solar_charger` U4 layout does.

## Outcome

max38641 on the 4-layer stack (`generate_pours` + `pour_power_planes` +
`return_vias` + `wide_net_vias`, `cluster_output_caps` in-line chain) now routes
to **0 unrouted, 0 DRC errors**. Render:
`kicad_mcp/renders/pcb/2026-06-24/dogbone-fanout-routed-2026-06-24/` — In2.Cu is
a solid VOUT plane with the VOUT pads via'd into it, In1.Cu the GND plane, the
switch/signal nets on F.Cu — exactly the hand-reference fan-out-to-plane shape.

## The kickoff's diagnosis was wrong about the mechanism

The kickoff blamed the pour/via *emission* machinery ("orphan stubs", "FR won't
drop pads onto the pour"). That was a **measurement artifact**, not a real route
failure. Two genuine bugs, both elsewhere:

### Bug 1 (the big one): the autoroute verify was zone-BLIND

`autoroute(verify=True)` computed `drc_after` with a plain `kicad-cli pcb drc`
on the routed board **without refilling the zones** (`orchestrator.py:244`).
kicad-cli DRC does not fill pours, so a poured plane connects *nothing* in the
unconnected count — every GND/VOUT pad and via that relies on the plane reads as
an `unconnected_item`. That is the entire "every plane build routes worse than
bare 2-layer" table in the prior diagnosis: the 7/5/12 counts were phantoms.

Measured on the *stock* `full` config (no code change, just refill the routed
board before counting): **7 → 1 unrouted**. The planes were doing their job all
along; the verification couldn't see them.

Fix: `orchestrator.py` refills the routed board's pours before `drc_after`
(guarded to boards that actually carry a copper pour, so plane-less routes stay
byte-identical; stages the `.kicad_dru` so the refill reads the board's real
netclass rules, not kicad-cli's 0.2 mm default).

### Bug 2: the switcher keep-out trapped the inductor's flipped pad

The last residual (the 1) was the inductor's VOUT pad, sitting **inside** the
`switcher_ko_L1` keep-out (tracks AND vias `not_allowed`) — nothing could escape
it. Root cause: `_inductor_escape_clips` (which frees an inductor's pad corridors
out of the quiet zone) computed pad positions at the **schematic**
`part.rotation_deg`, ignoring the **placed** `pcb_rotation_deg`. `cluster_output_caps`
flips the inductor 180° so its VOUT pad faces the output-cap chain; the clip then
freed the *un*flipped (wrong) side and walled the real VOUT pad in.

Fix (principled, 2026-06-25 follow-up): `_inductor_escape_clips` now always
computes pad positions at the **placed** rotation (`_effective_pose`), fixing the
latent bug for *every* rotated inductor. A `_free_trapped_pads` corrective in
`_generate_switcher_keepout_zones` then frees any inductor pad still walled inside
the resolved zone — but only when its net has **no inner-layer plane escape**
(`inner_escape_nets`, the recipe's `inner_layer` wide-nets, threaded from
`build_project` → `build_pcb`). max38641 has no plane drop, so both its SW and
VOUT pads are freed → a central protective band `x[148.93,150.08]` → route closes.

## Why the inner-escape gate (and what bit the naive global fix)

bq25622's inductor is *also* rotated (270°) and *also* has both pads inside its
keep-out — yet bq routes fine because its SW node is an **`inner_layer`** wide-net:
it vias straight down to an In2 plane *under* the keep-out (`copperpour allowed`),
so the pad reaches copper without crossing the quiet-zone boundary. A *naive*
free-all-trapped-pads collapsed bq's keep-out to a 0.6 mm sliver and broke the
route-feedback loop + the tps61235 route. The fix distinguishes a real trap
(no plane drop — max38641) from a plane-escaping pad (bq/tps61235 SW), so the
calibrated golds keep their keep-outs (only the placed-rotation clip refines
their non-switch-pad corridor) and max38641 still closes.

## Route-feedback re-baseline (a clean side effect)

The corrected escape clip frees bq's **SYS pad** (the inductor's output) — which
the buggy schematic-rotation clip had walled in, *boxing SYS*. So bq's SYS is no
longer placement-bound: the route-feedback loop's "close SYS by moving L1" demo
was compensating for the keep-out bug. The 4 affected `test_route_feedback` tests
were re-baselined: a new `test_corrected_keepout_routes_bq_sys_without_a_move`
documents that bq now routes SYS without a move, and a pinned synthetic
placement-bound + movable fixture (`_movable_spec`: a 2-pad victim boxed by a
tight cap ring) preserves the move/relocate + DRC-guard coverage (closes 9→0).

## Verification

- max38641 4-layer: **0 unrouted, 0 DRC errors** (refilled).
- `test_route_feedback` + `test_switcher_keepout`: **24 passed** (restored).
- Build-path batch (keepout, pours, return_vias, force_path_return_vias,
  sw_inner_via_stamping, wide_net_vias, copper_pours, pour_specs,
  bq25622_genuine, tps61235_2layer): **94 passed**.
- Genuine gold + binder + max38641 suites: **71 passed**.
- bq route + autoroute `@freerouting` (test_board_autoroute, return_vias,
  phase_6b): green.
- ⚠ `test_tps61235_strategic_board_routes_and_hot_loop_survives` fails — but it
  **fails on baseline too** (pre-existing, env/FR-flaky around its `<= 2` floor),
  not in the kickoff's must-stay-green set.

## Follow-on (not done this session)

- Enable the 4-layer + plane path for the no-gold buck gallery
  (`render_nogold_wiring.py` routes 2-layer today) and re-render. The fixes are
  in the build/route path; the gallery just needs the 4-layer flags wired in.
