# Next-session kickoff — pad-short guard + cluster-clearance shipped; multi-cluster spoke placement is next

**Branch:** pcb-pipeline-dev. **Supersedes:** `placer_next_session_kickoff_2026-06-28-padshort.md`.
**Read first:** this + `design/pad_short_guard_2026-06-28.md` + `design/cluster_clearance_2026-06-28.md`.

## ⚠ Branch / push state (READ before committing or pushing)
A **parallel session** layered sch_gd L1/L6 work + a device-pin doc on top of my
pushed pad-short guard. Current local linear history (newest first):
| commit | mine? | pushed? |
|---|---|---|
| `ddbd057d` feat(placer): cluster-clearance nudge | **yes** | **NO** |
| `acebf7c7` docs(placer): device-pin tightening DONE | no (parallel) | **NO** |
| `f3a2f9d8` Bump KRT submodule … | no | yes (origin tip) |
| `69610d15` / `e90355bc` / `ffec0eb4` / `ba2a6c6c` sch_gd L1/L6 | no (parallel) | yes |
| `066c7d76` / `27d0dde9` pad-short guard | **yes** | yes |

So **origin = `f3a2f9d8`**; locally we are **2 ahead** (`acebf7c7` parallel + `ddbd057d` mine),
both UNPUSHED. Pushing my work also pushes the parallel session's `acebf7c7` — coordinate first.
Untracked (not mine): `kicad_mcp/scratchpad_gatetrain.log`, `solar_charger/Components/tps22917.pdf`.

## What shipped (this session)
| commit | what | DRC |
|---|---|---|
| `27d0dde9`+`066c7d76` (PUSHED) | **pad-short guard** — `_resolve_pad_shorts` slides apart different-net pad OVERLAPS the crowded multi-rail packing left behind | tps65263 shorting 2→0 (+clearance 2→0, mask 2→0); tps59124 shorting 1→0 |
| `ddbd057d` (committed, NOT pushed) | **cluster-clearance nudge** — `_resolve_cluster_clearances` backs frozen half-bridge members (boot cap / inductor) off a sub-clearance graze the seating + grid-snap created; shares `_min_clear_slide` with the guard | tps59124 clearance 3→0 |

Both are no-op-when-clean ⇒ short/graze-free boards (8/10 corpus + all golds)
byte-identical; `validate_placer_vs_golds` unchanged. 8 tests in
`tests/test_pad_short_guard.py`. The guards are the **manufacturability floor**
(no pad shorts, design clearance), NOT the multi-rail aesthetic placement.

## ▶ START HERE — verify the heavy half-bridge boards, then push
`_resolve_cluster_clearances` fires on EVERY recognized half-bridge, incl. the heavy
boards (bq25622 6L, tps61235, solar) — but only when a member grazes (else no-op).
Not run this session. **Before pushing `ddbd057d`:** run the `@freerouting` suite
(`pytest -m freerouting`, ~slow, see `silkroute-machine` skill) to confirm no
regression on those boards, then coordinate the push with the parallel session.

## Next items (priority order)
1. **tps65263 per-channel spoke placement** — the real multi-cluster frontier. The
   recipe over-stuffs each IC edge via per-channel `side_hint` (the guards only stop
   shorts/grazes). The recipe's own `_multi_rail_note` calls per-channel spoke
   placement "the gold board's job". Research-grade; likely multi-session. Build the
   3 power stages (CH1→E / CH2→W / CH3→S) as physically-distinct spokes so the IC
   edges aren't over-stuffed in the first place.
2. **Cluster-clearance cosmetic cost** (small) — the nudge adds +1 `silk_overlap` on
   tps59124 (moving C5 0.2 mm pushes its ref-des silk). Optional: nudge the silk
   ref, or accept. The via-metric ticks are transient (unrouted-board strategic
   vias; router reworks).
3. **tps546c23 BOOT residual** — placement-bound (BOOT pad south of U1, BST pin on
   the congested west column, walled by U1's south GND pad row). Kickoff-sanctioned
   ACCEPT (2→1; VOUT closes with local power pours). A real fix relocates C5 to U1's
   west edge — itself a crowding problem. `scratch/diag_boot_corridor.py`.
4. **local_power_pours into the MAIN `orchestrator.autoroute`** — still gallery-only
   (`render_nogold_wiring._apply_local_power_pours`); the fab path doesn't apply
   recipe local power pours. Architectural (orchestrator doesn't know recipes —
   needs roles/nets passed in).
5. **Placed-board strategic-via spec mismatch** (separate pre-existing) — the
   stamped strategic/return vias trip `annular_width` / `drill_out_of_range` /
   `via_diameter` (~11-12 each) against the default netclass via rule. Out of scope
   for placement; surfaced while triaging tps59124. Fix = align stamped via specs to
   the resolved netclass, or widen the via rule.

## Standing lessons (reinforced this session)
- A correct manufacturability guard is **no-op-when-clean** → byte-identical golds
  for free; prove the trigger set with a corpus scan (`scratch/_padshort_scan_all.py`).
- Pad clearance is **pair-wise by net**, not net-set (a cap's SS pad must clear a
  neighbour's GND pad even when the cap also owns a GND pad).
- Slide candidates against **all** parts (global avoid), not just the partner, or a
  boxed-in part oscillates (tps59124 C5/R8).
- The catalog-pad **AABB** is conservative vs KiCad rounded-rect copper: a frozen
  tight-tuck AABB-graze (reported, not warned) can be a DRC *clearance*, not a short.
- **Measure the full placed-board DRC after a placement lever** — the routing
  unconnected metric is short- AND clearance-blind. And report the cosmetic cost
  honestly (the cluster-clearance nudge trades 3 real clearances for +1 silk).

## Harnesses (gitignored, `kicad_mcp/scratch/`)
- `diag_resnap_drc.py <part>` — placed-board DRC grouped by violation type (the ground truth).
- `_padshort_scan_all.py` — every corpus part's different-net pad overlaps (trigger/no-op proof).
- `_padshort_geom.py <part>` — exact overlapping pad rects for one board.
