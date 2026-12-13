# Phase 15 Slice 3 — force-directed global placement (idea C)

**Status: COMPLETE (opt-in).** Branch `phase-15-placement-routability`. Closes
the gap the solar_charger validation exposed: the constructive cascade + *local*
Pass-G refine cannot globally rearrange a board, so a crowded/poorly-arranged
design stays that way. Idea C replaces the cascade's constructive steps with a
force-directed relaxation that makes *global* moves.

## Design — the forces ARE the validated objective

`authoring/pcb/force_directed.py :: force_directed_layout(circuit, cfg, half, rotations)`:
deterministic grid init → relax to equilibrium → hand to the cascade's F legalize
+ G refine.

- **Attractive (springs).** Each net pulls its parts toward the net's pad
  centroid — the gradient of star-model quadratic wirelength, weighted
  `1/(degree−1)` so a 50-pad power net doesn't drag the board to its centroid.
  This is the **wirelength** force (slice 1: HPWL predicts routed *length*).
- **Repulsive (density spreading).** Parts whose routing-channel-inflated
  courtyards overlap push apart along the smaller-overlap axis — the spreading
  force that stops the springs collapsing the board (the 14c "compression erodes
  routability" failure, as an explicit force). The channel inflation *is* the
  clearance. **Not RUDY** — slice 1 refuted RUDY as a routability predictor, so
  the spreading is the validated pad/courtyard-clearance signal.

Connected parts cluster for free (idea D emerges), so this needs no `subsystem`
hint. Rotation is held fixed (that's idea B). Connectors stay pinned to the left
edge. Fully deterministic (grid init, no RNG).

Wired into `place_board` behind `BoardPlacerConfig.global_place` (default
**False** ⇒ byte-identical cascade; `test_global_place_default_off_is_cascade` +
the existing canary pin this). When True, force-directed replaces B/C/D/E; the
same F legalize + G refine follow. The intended pairing is
`global_place=True, refine=True, refine_objective="routability"`: FD finds the
global arrangement (low wirelength), the routability-refine recovers the pad
clearance FD's springs over-compact.

## In-process composition (no routing) — the mechanism

| fixture | config | hpwl | escape_deficit | gap_min |
|---|---|---:|---:|---:|
| buck | cascade+routref | 46.5 | 0.0 | 3.25 |
|      | **global+routref** | **30.3** | 0.0 | 2.10 |
| dense | cascade+routref | 85.1 | 0.0 | 2.30 |
|       | **global+routref** | **56.6** | 0.8 | 1.81 |
| crossbar | cascade+routref | 30.2 | 0.0 | 3.00 |
|          | **global+routref** | **17.2** | 0.7 | 1.84 |
| bus | cascade+routref | 82.0 | 0.0 | 2.78 |
|     | **global+routref** | **74.3** | 1.1 | 1.76 |

global+routref cuts HPWL **−9 % … −43 %** vs the (already refined) cascade. The
routability-refine clears most of the escape_deficit FD introduces (e.g. crossbar
9.0→0.7). Global trades a little clearance (gap_min ~1.8 vs cascade ~2.3–3.3) for
much shorter wires — the oracle decides whether that's a net win.

## Oracle acceptance (route ×3 median)

Cascade vs cascade+routability-refine vs **global+routability-refine** (the
intended pairing). dirty = clearance + unconnected; len = routed mm. Raw:
`exp_results/phase15_global_oracle.txt`.

| fixture | cascade | casc+routref | **global+routref** |
|---|---|---|---|
| buck (8) | 0 / 125 | 0 / 122 | **1 / 92** (−26 %) |
| dense (13) | 0 / 154 | 1 / 174 | **0 / 108** (−30 %) |
| crossbar (13) | 0 / 170 | 0 / 68 | **0 / 53** (−69 %) |
| bus (10) | 0 / 256 | 0 / 233 | **0 / 175** (−32 %) |
| **mcu subset (47)** | **0** / 2112 | **108** / 1239 | **118** / 572 |

The `fd_clearance_mm` band (repel before courtyards touch, so heavy connectivity
can't pack parts to contact) was added after the first oracle run exposed
over-compaction; it fixed the dense regression (5→0) and made global comfortable
on small boards. Rendered + eyeballed
(`renders/phase15/global-routed-2026-06-03/`): the global crossbar is a compact,
fully-routed cluster — no ratsnest — at a third of the cascade's length.

## Verdict — a clear WIN on small boards; does NOT yet scale

**Small boards (≤~13 parts): global+routref wins.** On dense / crossbar / bus it
routes **clean (dirty 0)** and **30–69 % shorter** than the cascade — the global
spring optimisation finds a far better arrangement than the constructive
left-to-right cluster order, and the clearance band + routability-refine keep it
routable. (buck has a marginal single clearance violation on its very tight
8-part layout — still −26 % length.)

**Does NOT scale to ~47 parts (honest).** Two compounding failures, both
in-process-measured and oracle-confirmed:
1. **Force balance over-compacts at scale.** On the 47-part mcu subset the
   accumulated spring pull overwhelms the pairwise repulsion (even with the
   clearance band): gap_min collapses to ~0.4 mm with residual courtyard overlaps
   the legalize can't separate (escape_deficit ~30 vs 0 on the cascade) → routes
   dirty 118. Naive O(n²) spring/repulsion with a fixed gain doesn't hold a large
   board apart; this needs scale-aware gains or an analytic quadratic solve +
   density-grid spreading (real VLSI placers), plus a stronger legalizer.
2. **The refine's wirelength term starves trace channels at scale.** Independent
   of global placement, `cascade+routref` *also* breaks the comfortable 47-part
   cascade (dirty 0→108): the demoted `w_len·hpwl` term compacts hpwl 1396→1251
   while escape_deficit stays 0 (pads still ≥2 mm) — but 2 mm pad clearance is not
   enough *trace-channel* room on a congested 47-part board. This is slice-2's
   "escape_deficit is necessary, not sufficient" amplified: the 2 mm comfort
   target and the pad-gap proxy don't see channel congestion. (`w_len=0` ⇒ the
   refine makes no moves ⇒ confirms the wirelength term is the driver.)

**Shipped opt-in, default-off byte-identical** (`global_place=False`;
`test_global_place_default_off_is_cascade` + the canary pin it). Validated as a
small-board lever; **not** promoted to default and **not** recommended above
~15 parts until the scale fixes land.

## Next
- **Scale the global placer:** analytic quadratic placement (linear solve) +
  density-grid spreading + a stronger legalizer, replacing the naive force
  iteration; or adaptive per-part-count force gains.
- **Channel-aware refine objective:** the 2 mm escape target / pad-gap proxy
  miss trace-channel congestion on large boards (the mcu 0→108). Either scale the
  comfort target with board density, or add a routing-channel-width congestion
  term — re-validated against the oracle (the slice-1 ρ gate; RUDY already failed
  it, so measure before adding).
- This caps the wirelength term's compaction so `cascade+routref` /
  `global+routref` stop eroding comfortable large boards.
