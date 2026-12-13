# Config-pin pull-up re-snap — R8/SMB_ALERT pulled to its pin

**Date:** 2026-06-28 · **Branch:** pcb-pipeline-dev · Continues
`design/placer_clearance_kickoff_2026-06-29.md` (the R8/SMB_ALERT deferred item) and
`design/cooperative_main_pipeline_2026-06-28.md` §2.

## TL;DR
The SMB_ALERT pull-up R8 was stranded ~6.5 mm south of its pin (U1 pin 6) in the
overcrowded W-edge resistor column — the genuine cooperative `needs_placement`
residual. New re-snap `_place_config_pullups` (board_placer.py) tucks each config-pin
pull-up (recipe role `pullup`) adjacent to its IC pin: **R8 6.5 mm → 2.6 mm, score
0.710 → 0.749, FR-alone routability 15 → 11, DRC-clean.**

**Honest caveat (the standing lesson):** the *cooperative* routed count — the metric
that ships in the fab bundle — is **unchanged, 3 → 3**. R8 closing SMB_ALERT just
shifts the residual to BOOT; the 3-floor is the VIN/VOUT In2-plane fragmentation, which
this lever doesn't touch. Shipped (user call) as a **placement-quality + FR-alone
routability** improvement and a prerequisite for the plane fix to pay off — *not*
claimed as a cooperative-count win.

## The bug
R8 binds `role=pullup, net=SMB_ALERT, ic_pin=6, side_hint=SW`. Pin 6 sits in the
*middle* of U1's W edge (y≈101.4), but the **SW hint drags R8 south** to y≈106.6 — the
same "side-hint is a misaligned proxy on synthetic footprints" class as the leverc
finding. The W edge already carries R1–R7 (FB/COMP/RT/ADDR + the other PMBus pull-ups),
8 resistors that overflow the edge ("side_hint row … overflows by 5.32 mm"), so R8
sorts into the far-west multi-column blob.

## The lever
`_place_config_pullups(rel_anchors, by_ref, positions, rotations, cfg)` — grouped by
(IC, edge-normal), re-seats each IC's `pullup` resistors as a cohesive 1-D stack one
`cluster_gap` outboard of the edge their pins sit on, then freezes. Three details were
load-bearing (each found by measurement):

1. **Orient THIN** — long axis along the edge (`_orient_toward(comp, None, perp)`), not
   pad-toward-pin. The wide 0805 turned pad-toward-pin (nhalf 1.05 mm) is too fat for
   the ~2 mm channel between the IC and the analog column; turned flat (nhalf 0.57 mm)
   it fits.
2. **SLIDE the stack tangentially, don't back off outboard** — the normal direction is
   bounded by the divider column (backing off walks *into* it). The W-edge channel is
   blocked at the south by the inductor L1, so the rigid stack centred on the pin
   centroid put R8 (southmost pin) on L1. Sliding the cohesive stack along the edge
   (±`_CLUSTER_BACKOFF_STEP_MM`) finds the clear window — north here — keeping each
   pull-up near its pin. Revert if no slide clears.
3. **Clearance guard + revert** — reuses `_placed_obstacle_aabbs`; if nothing clears,
   leave the pull-ups columned (DRC-safe) rather than ship a short.

## Gating (golds + corpus safe)
Inside the `cluster_output_caps AND not bridges AND _n_rails<=1` block (alongside the
input-cap re-snap): no-gold single-rail only. Verified byte-identical / no-op:
- **max38641** (single-rail, no movable pull-ups) — score 0.953, pull-ups don't move.
- **adp5052 / tps65263** (multi-rail) — gated out; tps65263 reverted 0.732 → **0.735**
  (its baseline) once single-rail-gated (multi-rail gets no benefit, the move only
  perturbed packing −0.003).
- gold corpus — `cluster_output_caps` defaults False.

## Validation (real Freerouting + KRT 0.16.2, seed 0, `scratch/eval_pipeline_coop.py`)
| | FR-alone | cooperative | needs_placement |
|---|---|---|---|
| baseline (no lever) | 15 | 3 | AVIN, SMB_ALERT |
| with R8 lever | **11** | 3 | BOOT |

SMB_ALERT leaves `needs_placement`; FR-alone improves 15 → 11; cooperative flat at 3
(plane-floored). DRC on the placed board: 0 placement-class shorts (the 4 residual are
intra-U1 synthetic footprint). tps65263's pre-existing 4 placement shorts (L2 inductor
on U1 pads — a *separate* placement bug) are unchanged and were surfaced by the new
`drc_triage` guardrail, not introduced here.

## Tests
`tests/test_config_pullups.py` (+3): R8 tight to pin 6 (<4 mm), DRC-clean (no pull-up
short), off-flag leaves it columned (gold path untouched). Suites green:
config_pullups + input_cap_cluster + board_placer + drc_triage (36),
datasheet_placement + dense_corpus + output_cap_anchor + layout_considerations (44).

## Next — the actual cooperative-count blocker
**VIN/VOUT In2-plane fragmentation** (cooperative 3-floor). With R8 now correct, closing
the plane islands should let the count finally drop below 3. Likely the all-layer
switcher keep-out splitting In2; a pour/keep-out fix, not placement.

## Harnesses (gitignored, `kicad_mcp/scratch/`)
- `eval_pipeline_coop.py <part>` — cooperative=False vs True unrouted.
- `diag_resnap_drc.py` / `score_nogold.py` — placed DRC triage + score.
