# #220: the krt arm consumes routing-intent soft costs, net order and via cost

`route_with_intent(engine="krt")` now hands KRT's `route.py`:

| intent field | KRT argument | where |
|---|---|---|
| corridors, soft keep-outs | `--soft-costs <routed>.intent_soft_costs.json` | new fork flag (`py_router/intent_costs.py`) |
| `net_order` (+ net-class `priority`) | `--ordering original`, the ordered nets first in `--nets`, `KICAD_DIRECT_FIRST=0` | existing flags |
| `objective` vias / length | `--via-cost round(50 × vias / length)` | existing flag |

`intent_applied["krt"]` lists each KRT run's flags. Hard corridors and keep-outs,
`protected_nets`, per-net preferred layers, length matching and bends stay in
`intent_ignored` with their reasons.

## Fork change (KRT `silkroute` line)

- `intent_costs.py` loads the regions once per process, so KRT's reconcile and repair
  sub-runs price them too. It rasterizes them per (grid step, layer stack) as int32
  rows, boundary cells included. `global_plan.add_plan_source` folds them in first,
  keyed `('intent', i)`, so all three single-ended routing-context build sites price
  them in the same `merge_track_proximity_costs` pass as the global plan's
  reservations.
- **Octolinear smoothing now refuses a connector that crosses a region charging its
  net.** Without this, the live check below found the router's detour intact in A*
  and then straightened back through the region by the post-route smoothing pass,
  which ignores soft costs on purpose. Example: board 0089, a two-pad net, keep-out
  cost 5. With smoothing off, A* gave 5 segments around the box; with smoothing on,
  one straight segment ran through it. Even a cost of 500 did not change that.
- **No `--soft-costs` file: same copper as before.** Checked on 0062 against the
  previous pin 5b913024; only the random track uuids differ.

## Live check: 4 D3 boards, `engine="krt"`

**Method.** The four boards (0062, 0069, 0089, 0097) are the same set as the #142
check on PR #189. Each board is stripped and routed by `route_with_intent`.
`base` and `base_repeat` take no intent and give identical copper on every board.
The regions are placed from the baseline's own copper:

- **keep-out**: a 1 mm square on the middle of the target net's longest baseline
  track, with no pad inside it. It charges the target net 5 mm-eq per cell.
- **corridor**: the same kind of square on another (non-power) net's longest track,
  owned by the target net, so every other net pays 5 mm-eq per cell.

Lengths are track centreline mm inside the square. Every arm on every board finished
with 0 unconnected.

| board | keep-out: target net inside | corridor: other net inside | via cost ×4: vias | net order: first net routed |
|---|---|---|---|---|
| 0062 | 1.45 → **0.00** | 1.04 → **0.00** | 1 → **0** | target (base: another) |
| 0069 | 0.99 → **0.00** | 1.00 → **0.00** | 5 → **3** | target |
| 0089 | 1.05 → **0.00** | 1.40 → **0.00** | 0 → 0 | target (same totals: 451.0 mm, 0 vias) |
| 0097 | 1.05 → **0.00** | 1.00 → 1.00, **0.00** after #355 | 3 → **2** | target |

**DRC.** 0062, 0089 and 0097 are DRC-clean in every arm. On 0069, KRT's baseline has
18 `clearance` errors, and the keep-out, corridor and via-cost arms carry the same 18;
the order arm is clean. The intent adds no error anywhere.

**Total track length** moves by at most 0.7 mm on the keep-out and corridor arms.
The via-cost arm adds up to 10.8 mm (0069: 128.2 → 139.0), trading length for vias.

## Follow-up: the 0097 corridor miss (#355, 2026-12-19)

This note first blamed tap segments laid outside the search. That was wrong: KRT
routes those edges with A* too, at the same soft costs. The cause was the fork's
own rule that a corridor retires once all its owners are routed, copied from the
global plan's reservations. On 0097 the owner N-000008 routes third and N-000002
fourth, so N-000002 was never charged. On the other three boards the displaced net
routes before the owner.

A reservation predicts copper, so real copper supersedes it. A declared corridor is
an instruction, so it now charges every other net whatever has been routed. All four
boards were re-run with the fix: the corridor square is clear on each, 0 unconnected,
with the same DRC errors as the baseline (none on three boards, 18 on 0069). 0097's
corridor arm goes from 360.3 to 360.7 mm of track, with 3 vias either way.

## Not yet

- **A corridor only repels.** KRT composes non-negative costs, so a corridor cannot
  draw its own nets in. It makes the region dearer for everyone else. The target
  net's share inside its corridor does not rise on these boards; other nets' copper
  leaves it.
- **A hard corridor or keep-out** still has no KRT input and stays in
  `intent_ignored`.

Scripts: the A/B harness is a scratch script (not committed); the arms and metrics
are as described above.
