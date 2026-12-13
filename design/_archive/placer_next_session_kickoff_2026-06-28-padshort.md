# Next-session kickoff — pad-short guard shipped (tps65263 + tps59124 shorts → 0)

**Branch:** pcb-pipeline-dev (committed `27d0dde9`, **NOT pushed**).
**Read first:** this doc + `design/pad_short_guard_2026-06-28.md`.

## What shipped this session (committed `27d0dde9`, NOT pushed)
| commit | what |
|---|---|
| `27d0dde9` | **pad-short guard** — `_resolve_pad_shorts` slides apart any DIFFERENT-net pad overlap the crowded multi-rail packing left behind, as the final step of `place_board`. tps65263 shorting 2→0 (+clearance 2→0, mask-bridge 2→0); tps59124 shorting 1→0. No-op on short-free boards ⇒ 8/10 corpus parts + all golds byte-identical. +6 regression tests. |

### The mechanism (verified)
- Root cause: per-channel `side_hint` fans a whole channel onto one IC edge; the
  row overflows the courtyard corners (the placer warns `side_hint row [...]
  overflows the courtyard corners by N mm — row relaxed toward the pins`) and the
  packer relaxes pads onto the IC pin ring. The courtyard legalizer misses it
  (frozen rows skipped; grid snap re-collides).
- Fix runs LAST on settled geometry; slides the **movable** part (not anchor ICs /
  frozen rows / connectors / regions) to clear EVERY other part's different-net
  pads by `COURTYARD_CLEARANCE_MM`. Global avoid → no oscillation / no new shorts.
- **Gold safety = the no-op fast path** (`if not pairs: return []`). A corpus scan
  proved only tps65263 + tps59124 have different-net pad AABB overlaps; everything
  else is untouched. `validate_placer_vs_golds` scores unchanged.

### Standing lessons (reinforced)
- A correct manufacturability guard is **no-op-when-clean** → byte-identical golds
  for free; prove the trigger set with a corpus scan before trusting "only X changes".
- Pad-clearance is **pair-wise by net**, not by net set (a cap's SS pad must clear
  a neighbour's GND pad even when the cap also owns a GND pad — the first cut slid
  C12 off C2's VOUT pad straight onto C2's GND pad).
- Slide candidates against **all** parts, not just the triggering partner, or a
  boxed-in part oscillates (tps59124 C5/R8 between C5 and R6).
- The catalog-pad **AABB** is conservative vs KiCad's rounded-rect copper: a frozen
  tight-tuck can AABB-graze (reported `pinned pad-overlaps (review)`, NOT warned)
  while DRC sees only *clearance*. Don't action both-pinned grazes blind.

## ▶ Next items (priority order)
1. **tps65263 per-channel spoke placement** (the real multi-cluster frontier). The
   guard is the manufacturability FLOOR (no shorts); the recipe still over-stuffs
   each IC edge. The recipe's own `_multi_rail_note` calls per-channel spoke
   placement "the gold board's job". Research-grade; likely multi-session.
2. **tps59124 pre-existing clearances** (3): `C5.1[VBST1]/U1.21[DRVH1]` (frozen
   hot-loop boot-cap tuck) + `L1/Q2`, `L2/Q3` (inductor vs FET `<no net>` pads).
   Pre-existing (present before the guard); a half-bridge-cluster clearance pass.
3. **tps546c23 BOOT residual** — placement-bound (BOOT pad south of U1, BST pin on
   the congested west column, walled by U1's GND pad row). Kickoff-sanctioned
   ACCEPT (2→1, VOUT closes with local power pours). A real fix needs relocating C5
   to U1's west edge — itself a crowding problem. `scratch/diag_boot_corridor.py`.
4. **local_power_pours into the MAIN `orchestrator.autoroute`** — still gallery-only
   (`render_nogold_wiring._apply_local_power_pours`); architectural (orchestrator
   doesn't know recipes).

## Pre-existing working-tree state (NOT mine — left untouched)
- `design/placer_vs_nonswitcher_golds_2026-06-22.md` (M) — device-pin tightening doc.
- KRT submodule + `kicad_mcp/.../sch_gd/verification/legibility_floor.py` +
  `tests/test_legibility_floor.py` (untracked) — a prior session's uncommitted work.
- `solar_charger/Components/tps22917.pdf` (untracked).

## Harnesses (gitignored, `kicad_mcp/scratch/`)
- `_padshort_scan_all.py` — every corpus part's different-net pad overlaps (the
  trigger/no-op proof).
- `_padshort_geom.py <part>` — exact overlapping pad rects for one board.
- `diag_resnap_drc.py <part>` — placed-board DRC by violation type (ground truth).
