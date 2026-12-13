# U3 R1/R2 body pierce — diagnosis + next-session scope (2026-06-27)

## What it is

The last U3 lethal (oracle-selected build): a `wire_through_body` where the **TS-divider top
leg crosses the ILIM pull R1's body** — the wire the user flagged as "TS_BIAS going through R1."

- The TS_BIAS net is `Net-(R2-Pad1)` = U3.5 ↔ R2.1.
- **R2/R3 are an fb_divider**: `TS_BIAS ─R2─ Net-(J7-Pad1) ─R3─ GND`, with the J7 dev header
  tapping the mid (`Net-(J7-Pad1)`). The pierced wire is the divider's **top leg** (top_net →
  rtop top pad).
- Geometry (geom frame, oracle strat `divider_lane=deepest, route_vconf=relocate,
  lane_order=conflict_outer`): U3.5 @ (143.5, 33.0); R1 (ILIM pull) vertical at x≈117;
  **R2** vertical at x=106.7, body (105.7, 29.2)–(107.7, 34.3), **R2.1 (drive pad) @ (106.7, 27.9)
  — ABOVE its own body**. The leg arrives at the IC-pin row (y=33 = body mid-height) and goes
  **up through R2's body** to reach R2.1, after lifting over R1.

## Root cause = placement density, NOT routing

The left edge is the oversubscribed divider+pull cluster (R1 ILIM, R2/R3 TS divider, R11, J7).
The deep fb_divider's top leg must traverse the shallower ILIM pull R1. The pad R2.1 sits above
its own body, so any approach from the IC-pin row threads the body.

**Routing-only fixes trade the body pierce for crossings** (verified this session):
- Made `_route_obstacles` include the leg's own-block bodies + added a Z-approach template to
  `_route_leg_2d` (reach P along P's own row from a clear lane) + a body-pierce term in the
  relocate solver `_leg_lane_cost`. These DO drive the route_legs build to `body=0`.
- BUT on U3's dense edge the route-around then introduces **2 new lethals**: an
  `inter_net_wire_crossing` (the divider top leg's Z column crosses R1's leg at ~(115.6,116.8))
  AND a `wire_over_power_glyph` on the right edge (a separate route_legs side-effect). Net
  lethal **1 → 2**, so the oracle correctly keeps the body-pierce strategy.
- Conclusion: the changes were **reverted** (no net win on the selected corpus; route_legs
  carries its own unrelated regressions). The committed tree stays the session-10 baseline.

Strategy landscape (score_schematic lethal, with `detect_overlay_short`):
- best non-route_legs: **lethal=1** (just the R1 body pierce), all route_legs variants ≥2.

## Next-session fix (placement-level)

The genuine fix is to give the divider top leg a clean path by **placement**, one of:

1. **Block-slot search in the global relocator** (the deferred idea in
   [[greenfield_vconf_relocation_20260627]] — "extend the global solver `cands`"): let the
   relocation solver vary the fb_divider's *block position / lane depth* (not just leg lanes) so
   its top leg doesn't sit behind the ILIM pull. This is the right substrate — it already
   minimises (shorts, crossings, [add: body_pierces]) jointly. Add body bboxes to its cost
   (the reverted `_leg_lane_cost` body term is the seed) once block slots are candidates.
2. **Re-orient R2** so its drive pad (R2.1) faces the incoming leg at the IC-pin row (body grows
   away), turning the final approach into an edge-graze instead of a body thread.
3. **De-densify the left edge**: move the ILIM pull R1 off the divider top-leg's row (one-row
   nudge when a sibling's leg would cross its body).

When placement is fixed, RE-APPLY the reverted routing foundation (own-block bodies as
obstacles + the `_route_leg_2d` Z-approach template + relocator body-pierce term) so the now-clean
leg routes to R2.1 from the open side. Those changes are correct generalizations; they just
need a placement that doesn't force a competing crossing.

## Remaining U3 items (also next session)

- **2 control crossings** (the other out-of-scope-buck U3 lethals) — placement-side, same edge.
- **C2/C3 → PMID decap fanout**: user noted these render as a fan-out, not parallel decaps —
  a decap-motif gap (the two PMID decaps should be a parallel bank).
- **W6 `cluster_bbox_overlap` seam-stitch** — the only structural HARD class left corpus-wide.
