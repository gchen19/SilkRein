# Cluster-clearance nudge — frozen half-bridge members backed off a graze (2026-06-28)

**Branch:** pcb-pipeline-dev. **Change:** `board_placer._min_clear_slide` (shared) +
`_resolve_cluster_clearances` + call in `place_board`; `_resolve_pad_shorts`
refactored onto the shared helper. Follows `design/pad_short_guard_2026-06-28.md`.

## The bug (measured, tps59124)

The external-FET buck's commutation-loop seating (`_place_half_bridges`) packs the
boot cap at the controller boot pin and the inductor on the FET switch node, then
**grid-snaps** them (0.5 mm). The snap lands a pad a hair *under* the design
clearance (0.15 mm) from an adjacent different-net pad — not overlapping, so the
pad-short guard leaves it; and the parts are **frozen**, so the legalizer never
re-opens the graze. kicad-cli DRC, before:

| pair | gap | rule |
|---|---|---|
| `C5.1[VBST1]` / `U1.21[DRVH1]` (boot cap vs gate-drive pin) | 0.000 | 0.15 |
| `L2.1[LL2]` / `Q3.4[<no net>]` (inductor vs FET tab) | 0.050 | 0.15 |
| `L1.1[LL1]` / `Q2.6[<no net>]` | 0.050 | 0.15 |

A corpus scan found different-net pad **grazes** in the frozen cluster only on the
half-bridge boards; integrated converters and all golds have none.

## The fix

`_resolve_cluster_clearances(parts, …, movable, clearance)` runs last in
`place_board`. For each ref in `movable` (the half-bridge **frozen** set —
`hb_frozen`) that sits within `clearance` of any other part's different-net pad, it
slides the member to the nearest pose that restores clearance. Only the boot
cap / inductor move; the controller and FETs stay put. `clearance` = the board's
resolved `default_clearance_mm` + 0.03 mm margin.

The minimal axis-aligned search is a new shared helper `_min_clear_slide(m_pads,
avoid, clearance, …)` — also adopted by `_resolve_pad_shorts.slide_clear` (the
pad-short guard) so both the overlap and the graze pass use one tested search.

**Gold safety = no-op contract, twice over.** The pass only touches `hb_frozen`,
and a board with no recognized half-bridge has `hb_frozen = ∅` ⇒ the pass never
runs ⇒ every integrated / gold board is byte-identical. Even on a half-bridge
board, `_min_clear_slide` returns `(0,0)` for a member that already clears ⇒ no
move. Verified: `validate_placer_vs_golds` scores unchanged (ams1117 1.056 /
lm2662 4.407 / lmr33630 4.916); tps65263 (integrated triple buck) DRC unchanged.

After (kicad-cli DRC, tps59124): `clearance` **3 → 0**, `shorting_items` 0,
`solder_mask_bridge` 0.

## The cost (honest)

Moving the boot cap 0.20 mm and each inductor ~0.10 mm shifts the placed board's
strategic-via / silk bookkeeping: `silk_overlap` +1 (4→5, persistent cosmetic) and
each unrouted-board via metric (`annular_width` / `drill_out_of_range` /
`via_diameter` / `via_dangling`) +1 — one extra strategic via from the moved part.
The via metrics are **transient**: every strategic via reads "dangling" on an
unrouted board and the router reworks them. The trade is **3 real, persistent
inter-component clearance violations for ~1 persistent cosmetic silk overlap** — a
net manufacturability win (clearance is placement-determined and carries to fab;
the via noise does not).

## Not verified here

The heavy half-bridge boards (bq25622 6L, tps61235, solar) also have `hb_frozen`
members; the pass fires there too but only when they graze (else no-op). Their
`@freerouting` route suite is the check; not run this session. The placed-board
strategic-via spec mismatch (`annular_width` / `via_diameter` nonzero at all) is a
separate pre-existing item, untouched.

## Harnesses (gitignored, `kicad_mcp/scratch/`)

- `diag_resnap_drc.py <part>` — placed-board DRC by violation type (ground truth).
- `_padshort_scan_all.py` — corpus different-net pad overlaps (the pad-short scan).
