# Phase 15 Slice 2 — the routability objective, built on the slice-1 verdict

**Status: COMPLETE (opt-in).** Branch `phase-15-placement-routability`. Builds
directly on `design/phase15_slice1_proxy_validation.md` — only the terms that
predicted the oracle there are used here.

## What shipped

- `authoring/pcb/routability.py`:
  - `nearest_foreign_dist` — per-pad distance to the nearest cross-net pad (the
    validated signal, in continuous per-pad form).
  - `escape_deficit(target_mm)` — `Σ max(0, target − nearest_foreign_dist)`: the
    continuous, **saturating** routability penalty. Slice 1 killed the
    hard-threshold pad-gap terms (inert at the 0.5 mm trace channel) and
    validated the continuous distance, so the hinge sits at a **soft comfort
    target** (~2 mm, above the trace width) and saturates — supplying
    anti-compaction force without spreading to infinity.
  - `routability_cost = w_route·escape_deficit(target) + w_len·hpwl` — the
    objective. HPWL is kept but **demoted** (it predicts length, ρ=+0.71, not
    failure). RUDY and the threshold terms are deliberately absent (refuted).
- `authoring/pcb/board_placer.py`: opt-in `BoardPlacerConfig.refine_objective`
  (`"hpwl"` default | `"routability"`), with `refine_target_mm` / `refine_w_route`
  / `refine_w_len`. The refine's acceptance key becomes
  `(lex_tuple, objective)`; `"hpwl"` reproduces `BoardScore.acceptance_key()`
  **byte-for-byte**, so the default path and the `test_default_off_is_byte_identical`
  canary are untouched. The existing cross-net pad-gap floor guard stays.
- `tests/test_board_routability.py`: +3 tests (escape_deficit saturation &
  monotonicity, routability_cost composition). Full board gate 33✓.

## Acceptance — measured against the oracle (not the proxy)

`scratch/route_accept.py`, route ×3 median, on crossbar/dense/bus. Two regimes;
raw log in `exp_results/phase15_acceptance.txt`. (dirty = clearance+unconnected.)

**No-regression (refine from the cascade seed).** The 14c routing-channel cascade
already keeps cross-net pads ≳2 mm apart (escape_deficit≈0 at the seed), so the
routability objective has no gradient and is **identical to hpwl**:

| fixture | cascade | hpwl-refine | rout-refine |
|---|---|---|---|
| crossbar | 0 / 2 / 170 | 0 / 0 / 68 | **0 / 0 / 68** (==hpwl) |
| dense | 0 / 2 / 154 | 1 / 0 / 174 | **1 / 0 / 174** (==hpwl) |
| bus | 0 / 8 / 256 | 0 / 8 / 234 | **0 / 8 / 234** (==hpwl) |

**Crowded-seed recovery (refine from a deliberately compressed seed in a generous
outline — where the objective actually bites).** dirty / via / len:

| fixture | crowded seed | hpwl-refine | rout-refine |
|---|---|---|---|
| crossbar | 3 / 4 / 102 | **0 / 0 / 39** | 0 / 0 / 47 |
| **dense** | 7 / 2 / 119 | 2 / 6 / 167 | **0 / 0 / 151** |
| bus | 0 / 7 / 188 | 0 / 6 / 217 | **0 / 6 / 198** |

**Verdict — the objective earns its place, opt-in:**
- **Decisive win in the failure regime (dense crowded-seed):** rout-refine routes
  **clean (0)** where hpwl stays **unroutable (2)**, *and* with fewer vias (0 vs 6)
  *and* shorter (151 vs 167). The HPWL objective is happy to leave the board
  crowded; the routability objective spreads it just enough to route. Rendered +
  eyeballed (`renders/phase15/dense-crowded-recovery-2026-06-02/`): the hpwl board
  shows blue ratsnest (2 unrouted nets) in a jammed cluster; the routability board
  has the same parts spread out and **fully routed**.
- **Never regresses:** identical to hpwl wherever the board is already comfortable.
- **Mild win/tie elsewhere:** bus crowded → shorter; crossbar crowded → both clean,
  hpwl shorter (the extra clearance was unnecessary there).

**Honest limitation (recorded, not hidden):** on the dense *cascade* seed, BOTH
refines regress a clean cascade (dirty 0→1). escape_deficit was already 0 (pads
≥2 mm) so it cannot see this failure — it's a non-pad-gap mode (a crossing/channel
the compaction introduced) that the slice-1 study also showed the proxy doesn't
capture above the comfort target. So: escape_deficit is **necessary but not
sufficient**, and the refine (under either objective) can still erode an
already-clean cascade. This is a pre-existing refine fragility (the gap-floor
guard isn't airtight), *not* introduced by this change.

## Why opt-in (not default-when-refining)

The objective strictly dominates hpwl on routability and ties elsewhere, so a
case exists to default it on when `refine=True`. Kept opt-in for now because
(a) the discipline is conservative / default-off byte-identical, and (b) the real
proving ground is a design dense enough that the *cascade itself* crowds — the
synthetic corpus's cascades are already comfortable (the 14c channel packing).

## Next
- Validate on a design where the **cascade** crowds (a crammed single-cluster
  fixture, or solar_charger) — then consider promoting to default-when-refining.
- Address the refine's clean-cascade regression (dense 0→1): either an
  oracle/escape **no-regress guard** on the final refine result, or fold a
  crossing-aware term — but only after it passes the slice-1 ρ gate (RUDY didn't).
- Ideas B/C/D from the kickoff (orientation moves, force-directed, connectivity
  clustering) now optimise *this* validated objective.
