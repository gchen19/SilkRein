# Draft — NEW upstream issue (drandyhaas/KiCadRoutingTools)

**Title:** `route.py: routed tracks violate clearance to PRE-EXISTING foreign-net through-vias by ~3 cells (obstacle under-sized, not the SR-70 sub-cell floor)`

---

## Symptom

On a board with pre-existing **locked** copper on some nets (wide-net power
links: F.Cu↔B.Cu through-vias + In2 tracks), routing a *different* net produces
clearance violations against those pre-existing vias that are **far larger than
one grid cell** — so this is distinct from SR-70 (sub-cell pad floor/ceil).

KRT v0.15.11, dense 4-layer 0.4 mm-pitch WQFN board, `--grid-step 0.05
--clearance 0.2 --track-width 0.2` (B.Cu default class). After routing, two
`check_drc` clearance violations:

| violation | actual edge-to-edge | rule | shortfall |
|---|---|---|---|
| `Track [BTST] on B.Cu … | Via [VBUS]` | **0.0490 mm** | 0.2 mm | 0.151 mm |
| `Track [BTST] on B.Cu … | Via [VBUS]` | **0.0852 mm** | 0.2 mm | 0.115 mm |

0.151 mm at a 0.05 mm grid is **~3 cells** of under-blocking — an order of
magnitude past SR-70's `≤ 1 cell` sub-cell overlaps.

## Geometry (why it's an under-sized obstacle, not rounding)

The offending VBUS via: `(size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu")` at
`(146.9725 103.5870)` and `(144.5975 102.3625)`. The BTST track is on B.Cu,
width 0.2 (half-width 0.1). Required center-to-center separation:

```
via_radius (0.30) + track_half (0.10) + clearance (0.20) = 0.60 mm
```

The routed BTST track centre sits **0.449 mm** from the via centre (0.30 + 0.10
+ 0.049). The router treated the via as if its blocked radius were ~0.15 mm
smaller than copper-radius + track-half + clearance.

## Not SR-70, and not "ignored pre-existing copper"

- **Not SR-70:** that's pad clearance using `floor` instead of `ceil`, bounded by
  one cell. These are 2–3 cells, on **vias**, which SR-70 notes already use the
  `to_grid_dist_safe` (ceil) path.
- **Not ignored:** KRT *does* load pre-existing copper — `obstacle_map.py:37`
  ("static obstacles (BGA zones, pads, pre-existing tracks/vias)"), and the
  via shows up as the named obstacle in the DRC pairing — so it's in the map,
  just expanded too small for a track on one of the layers the via spans.

## Suspected cause (pointer, not a fix)

`add_vias_list_as_obstacles` (`obstacle_map.py:897`) — the via's blocked-cell
radius for a *foreign-net track on a spanned copper layer* looks like it omits
the routed track's half-width and/or the clearance term (blocking roughly the
copper annulus only, not `copper_radius + track_half + clearance`). Vias use the
ceil path, so this is a missing-term issue in the expansion radius, not floor
rounding.

## Why it matters

This surfaces specifically in **incremental / constrained routing** — routing a
subset of nets on a board that already carries hand-placed or pre-stamped locked
copper (a common LLM-in-the-loop and "finish what the human started" flow). The
pre-existing copper is exactly what must be respected, and here it's the thing
under-cleared.

## Reproducer

Observed on a pre-stamped reference board (BQ25622 4-layer); I can attach the
`.kicad_pcb` + exact `route.py` invocation, and am happy to try to reduce it to
a minimal 2-layer case (one locked through-via on net A, route net B past it) if
that's more useful. Let me know which you'd prefer.

---

### Notes for our own review (not part of the issue text)

- Verified the offending coords are pre-route, `(locked yes)`, in the input
  board (`scratch/krt_bench_20260612/base/bq.kicad_pcb`); both are F.Cu/B.Cu
  through-vias. Evidence in `design/autorouter_bench_krt_2026-06-12.md`.
- This bug does **not** affect our `diagnose_routability` use (we discard the
  routed output) — filing it is the upstream-responsiveness probe, and it would
  matter if we ever used KRT for constrained/incremental *routing*.
