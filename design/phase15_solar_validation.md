# Phase 15 — validating the routability objective on solar_charger

**Status: COMPLETE.** Branch `phase-15-placement-routability`. The slice-2
acceptance proved the routability objective wins on a synthetic crowded fixture;
this validates it on the real **115-part solar_charger** design. Raw numbers:
`exp_results/phase15_solar_validation.txt`. Harnesses (gitignored `scratch/`):
`solar_extract.py`, `solar_subset.py`.

## How solar_charger reaches the placer

The placer/scorer/routability read pad geometry from a small synthetic
`FOOTPRINT_CATALOG`; solar uses real KiCad library footprints. So
`scratch/solar_extract.py` parses `solar_charger.kicad_pcb` **offline** (the
repo's `sexpr` reader), **injects each real footprint's pad layout into
FOOTPRINT_CATALOG** (pad `(at px py)` are footprint-local — the catalog
convention), and builds a CircuitSpec from the real nets + sheet-based subsystem
hints (115 parts, 89 nets, 28 real footprints injected, 7 connectors).

**Fidelity caveat:** footprints are injected as SMD-on-F.Cu (pad centres + sizes
faithful; THT drill / layer / pad-shape simplified). The **placement + scoring
geometry (pad centres) is faithful**; routing is approximate (all pads on top ⇒
via-heavy). Crucially, the hpwl-vs-routability comparison uses the *same seed and
same emit path*, so the simplification cancels out of the delta.

## Findings

### 1. The objective integrates with the real 115-part board ✅
Offline extraction + `place_board` (0.0 s, clean floorplan: 0 overlaps, 0
off-board, 83×62 mm) + scoring all work end-to-end on real solar.

### 2. The cascade is already routability-comfortable — generalises slice 2 ✅
The full-board cascade has **escape_deficit(2.0) = 0.0** (gap_min 2.72 mm, mean
nearest-foreign 4.71 mm). The 14c routing-channel packing keeps cross-net pads
comfortable **even at 115 parts**. So from the cascade seed the routability
objective has *no gradient* — it is **identical to hpwl**: no regression, no
headroom on the production path. The slice-2 result holds at real scale.

### 3. ⭐ Decisive oracle win on real solar footprints (mcu subset, crowded) ✅
The full board can't be routed (see #4), so the oracle test runs on the routable
`mcu_touch_display` subset (47 parts, 46 nets — real solar footprints/topology;
its comfortable cascade routes clean in 36 s). From a crowded seed (gap_min 0.50,
routes dirty=11), route ×2 median:

| refine | dirty | via | len | escape_deficit | gap_min |
|---|---:|---:|---:|---:|---:|
| crowded seed | 11 | 90 | 1560 | 47.4 | 0.50 |
| **hpwl-refine** | **18** | 93 | 1511 | 50.4 | 0.88 |
| **routability-refine** | **3** | 100 | 1597 | 20.0 | 1.21 |

**routability-refine routes 6× cleaner than hpwl-refine (3 vs 18 unrouted).**
hpwl-refine makes it *worse than the unrefined seed* (18 > 11) — it compacts for
shorter wires and erodes routability (the 14c trap, on a real board). Rendered +
eyeballed (`renders/phase15/solar-mcu-crowded-recovery-2026-06-03/`): the hpwl
board is a jammed core with ~18 blue ratsnest lines; the routability board is
visibly more spread with ~3. The synthetic-fixture win generalises to real solar.

### 4. Scalability limits (honest) ⚠
- **Full-board Freerouting is infeasible** — the 115-part / 89-net board timed
  out at 420 s. Large-board acceptance must use the in-process escape_deficit
  proxy (slice-1 validated, ρ≈−0.56), not real routing.
- **The local hill-climb refine can't de-crowd a large board.** From an
  over-compressed 115-part seed it steers the *right way* (routability lowers
  escape_deficit 188→162; hpwl raises it →215) but only marginally — 0.5 mm local
  moves + a bounded budget can't globally rearrange 115 parts. Phase 15's
  refine-objective is a **small/medium-board polish lever**; large crowded boards
  need a **global** placer (kickoff ideas C force-directed / D connectivity
  clustering), which would then optimise this same validated objective.

## Bottom line
On the real solar_charger the routability objective **never regresses** (the
cascade is comfortable, so it ≡ hpwl) and **wins decisively where a board is
crowded** (6× fewer unrouted nets on the routable subset), confirming the
synthetic result on real footprints/topology. Its reach is bounded by the
refine's locality + Freerouting's runtime on large boards — motivating a global
placement stage (ideas C/D) as the next slice, optimising `routability_cost`.
