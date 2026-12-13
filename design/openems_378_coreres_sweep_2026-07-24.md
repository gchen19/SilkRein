# openEMS SR-378 — core-resolved sweep re-run: the εeff excess is a mesh artifact

2026-07-24. Follow-up to the SR-302 lane-A validation
(`design/openems_302_lane_a_validation_2026-07-23.md`), executed the moment the
productized corridor-keyed mesh cap (PR SR-450, `min_core_cells`) made a
core-resolved solve reachable through the normal `rf_net_sparams` surface.

**Verdict: the entire SR-378 coupon-sweep εeff "excess" surface is a mesh
under-resolution artifact. It converges away at ≥2 cells across the core gap.
1 cell/gap is insufficient.**

## What was run

Re-ran the decisive configs of the SR-378 two-length Δτ/ΔL de-embed sweep
(`scratchpad/sweep_302_run.py`, the same harness as `sweep_302_results.json`),
this time with `min_core_cells` set so every coupon is meshed at N cells across
its signal→reference core instead of the trace-capped default. Idle box,
pad-anchored ports, MUR. All legs below are `health.trusted` (the `eps_th045`
leg was dropped — `under_integrated` at 60k timesteps on its 0.078 mm mesh;
needs the 120k bump).

Every leg's `core_gap_basis` came back `"corridor"` — i.e. the cap was driven
by PR SR-450's corridor-keyed `_corridor_core_gap_mm`, end-to-end through
`rf_net_sparams`, not a scratchpad override.

## Result 1 — default-mesh vs 1 cell/gap (the sweep configs)

| config | w/h | t/h | εeff default | εeff mcc=1 | excess default → mcc=1 | Δres |
|---|---|---|---|---|---|---|
| base       | 2 | 0.35 | 3.933 | 3.265 | +0.521 → −0.146 | 0.2→0.1 (0.5→1.0 cell/gap) |
| wh3_th035  | 3 | 0.35 | 4.250 | 3.785 | +0.710 → +0.252 | 0.283→0.1 (0.35→1.0) |
| eps_th018  | 2 | 0.18 | 4.004 | 3.996 | +0.592 → +0.585 | 0.283→0.194 (0.69→1.0) |
| wh1_th035  | 1 | 0.35 | 3.565 | 3.565 | +0.334 → +0.329 | 0.1→0.1 (1.0→1.0, no change) |

`base` and `wh3` (which got a large vertical refinement) dropped hard; `eps_th018`
and `wh1` (little/no refinement at mcc=1) barely moved. **1 cell/gap does not
converge** — decisive tell: `base` and `eps_th018` are geometrically-similar
w/h-2 microstrips whose *true* εeff must be identical (~3.4), yet at mcc=1 they
read 3.265 vs 3.996. Pure resolution.

## Result 2 — the convergence ladder (eps_th018, the killer test)

`eps_th018` is w/h 2, so it must converge to base's ~3.3 if the excess is
resolution. It does:

| mcc | cells/gap | res (mm) | εeff | excess | slope err vs analytical |
|---|---|---|---|---|---|
| default | 0.69 | 0.283 | 4.004 | +0.592 | — |
| 1 | 1.0 | 0.194 | 3.996 | +0.585 | +8.2 % |
| **2** | **2.0** | 0.097 | **3.374** | **−0.038** | **−0.55 %** |
| 3 | 3.0 | 0.065 | 3.334 | −0.078 | −1.15 % |

**mcc=2 and mcc=3 agree to 1.2 %** and both sit on the analytical thin-conductor
value (3.411) minus the −2.7 % FDTD absolute-scale offset lane A measured on the
stripline known-answer. The +0.59 excess — the sweep's largest "below-knee"
excess, the one that most contradicted the shipped SR-375 model — is **entirely a
mesh artifact.**

## Conclusions

1. **SR-378: close as "artifact — no εeff generalization."** The measured
   2-D surface (`excess ≈ +0.188·w/h − 0.572·t/h + 0.341`) was fit to
   under-resolved (trace-capped, ~0.5–0.7 cell/gap) solves; its slopes are
   cells-per-core-gap artifacts. There is no thin-core εeff term to ship.
2. **Ship the mesh cap instead (PR SR-450), with the corrected requirement:
   ≥2 cells across the core gap.** `min_core_cells=1` is *not* enough — it
   bounds the grossest under-resolution but can still read ~15 % high (eps_th018
   3.996 at mcc=1). The recommended opt-in value is **2** (3 for margin). Stays
   opt-in (default None = byte-identical); ungated it would shift εeff ~15 % on
   every thin-core microstrip, so global-default remains a separate call.
3. **SR-375 (shipped thick-core εeff term) is calibrated to the under-resolved
   anchor** (εeff 3.933 at 0.5 cell/gap) and has the wrong sign vs
   finite-thickness physics — a mesh artifact. It improved the solar S21 gate
   only because solar's *real* excess is launch + coplanar fringing (lane C),
   not bulk εeff. **Its fate is decided by the solar-gate re-derivation**
   (re-derive with a core-resolved coupon + the launch term alone; the residual
   is lane C, not εeff) — pending.

## Part 2 — the solar-gate re-derivation (SR-375's fate) + an axis surprise

Measured solar τ (S21 phase slope, 1.2–4.0 GHz, `scratchpad/solar_375_*.py`)
against two analytical predictions:

* **SR-375-bump prediction** (shipped): `delay_ps`(with the +15 % εeff bump) +
  launch = **80.10 ps**.
* **launch-alone** (thin-conductor εeff, no bump) + launch = **75.36 ps**.

| solar mesh | τ (ps) | vs launch-alone | vs SR-375-bump | vs default |
|---|---|---|---|---|
| default (res 0.2) | 86.09 | +14.2 % | +7.5 % | — (reproduces the gate) |
| in-plane res 0.1 (trace 2 cells) | 84.69 | +12.4 % | +5.7 % | **−1.6 %** |
| core z-cells 1→2 (Lane A zcheck) | ~86 | — | — | ≈ −1 % |

**Solar τ (~85–86 ps) is ROBUST to mesh refinement on both axes** (in-plane
−1.6 %, z ≈ −1 %) — unlike the *coupon*, which dropped −17 % under the same
refinement. The difference is physical: the coupon is a *plain* microstrip; the
solar net runs over a **carved coplanar B.Cu pour**, and the solar recipe already
resolves the trace to 3 cells via the corridor keep-lattice. So solar's excess
over the plain-microstrip launch-alone prediction (75.36 → measured 86, +14 %) is
**real coplanar/routed-structure physics (lane C), not a mesh artifact.**

### SR-375 recommendation (maintainer's call — numbers, not an action)
The SR-375 εeff bump adds ~4.7 ps of **fake bulk-εeff** that is really coplanar,
and even so leaves solar +7.5 % short (measured 86 > bumped-pred 80.1 — the
gate's own documented residual). It is a mesh artifact of the wrong physical
mechanism (bulk εeff), calibrated on an under-resolved coupon (Part 1). It
"helps the number" only because solar's real coplanar excess is same-signed, and
it will **over-predict εeff ~15 % for any thin-core plain microstrip without a
coplanar pour** (all impedance/width-solve outputs). Recommend: **do not keep it
as a bulk-εeff term.** The correct fix is a coplanar/launch term (**lane C**) that
carries the full +14 %; revert the εeff bump and re-widen the solar gate to its
pre-SR-375 tolerance in the same change. Not reverted here — user's call.

### Two open threads for the cap (PR SR-450)
1. **Axis:** the coupon convergence is driven by lowering `res` (in-plane/field
   resolution), NOT core-gap z (Lane A zcheck −1 %; a `mesh_override`-z probe was
   a silent no-op — those lines are *best-effort* and get merged, only
   `keep_lines` are forced). `min_core_cells` keys on the core gap but *works* by
   lowering global res — conceptually the wrong dimension.
2. **Over-refinement:** keying the cap on the core gap lowers **global in-plane**
   res, which blew the solar solve's cell budget (needed 24M; even then 32M at
   solve-time). A real-board cap should refine the corridor field region
   *locally*, not lower global res. The coupon-vs-solar asymmetry (coupon
   mesh-sensitive, solar not) is unresolved and worth a dedicated probe.

PR SR-450's cap stays a **functional, coupon-validated opt-in** (it converges the
known-answer); these are follow-ups, not blockers.

## Artifacts (branch `feat/378-core-mesh-cap`)

* `scratchpad/sweep_302_run.py` — instrumented with `MIN_CORE_CELLS` +
  `NR_TIMESTEPS` env knobs and per-mcc output files.
* `scratchpad/solar_375_rederive.py` / `solar_375_inplane.py` /
  `solar_375_zrefine.py` — the solar re-derivation (analytical preds + the
  axis-isolation sweeps).
* `scratchpad/sweep_302_coreres_mcc1_results.json` — the 5-config mcc=1 run.
* `scratchpad/sweep_302_coreres_mcc{2,3}_ts120k_results.json` — the eps_th018
  convergence ladder.
* `scratchpad/coreres_run.log`, `coreres_ladder.log` — run logs.
