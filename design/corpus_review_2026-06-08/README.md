# sch_gd corpus review — gold (human) vs current output (2026-06-08)

Side-by-side renders of every corpus fixture: the **human hand-authored reference**
(`*_gold.png`, the target) vs the **current sch_gd auto-selected output** (`*_current.png`,
post P1 pin_anchor-bus + P3 centralized-GND on `sch-gd-decrowd`). Purpose: eyeball the
remaining gap and pick next items.

## Serialized-lex gap (lethal, HARD, SOFT, cosmetic)
From `tests/test_sch_gd_scorecard.py` (`_HAND_GOLD` vs `_GD_FLOOR`). Lethal/HARD are the
hard contract; SOFT/cosmetic is the legibility tail (report-only).

| fixture | gold (L,H,S,cos) | current (L,H,S,cos) | read |
|---|---|---|---|
| bq25622_charger | 0,0,**10,3** | 0,0,**11,12** | biggest real-IC gap: cosmetic 3→12 (dense QFN crowding) |
| crystal_load_caps | 0,**2**,7,1 | 0,**0**,8,3 | current HARD-cleaner than gold; small soft/cos tail |
| crystal_rotated | 0,**2**,6,0 | 0,**0**,7,3 | current HARD-cleaner; small cos tail |
| dual_ldo_power_tree | 0,0,7,3 | 0,0,**6,7** | soft better, cosmetic 3→7 |
| four_sided_chip | 0,0,10,**1** | 0,0,**12**,1 | comb radial = gold-clean; soft +2 (spread-lane wiring) |
| mcu_quad_decoupling | 0,**2**,11,**1** | 0,**0**,12,**4** | comb auto-lands, HARD-cleaner than gold; cosmetic 1→4 |
| opamp_inverter | 0,0,5,**0** | 0,0,5,**4** | identical soft; cosmetic 0→4 (pin-text grazes) |
| **signal_bus_crossing** | 0,0,6,**1** | 0,0,12,**9** | **P1 win** (aligned bus) but biggest cosmetic gap: label crowding (scoped: `sch_gd_bus_label_decrowd_scope_2026-06-08.md`) |

Notable: sch_gd is **HARD-cleaner than the human gold** on crystal_load / crystal_rotated /
mcu (HARD 2→0). The whole remaining gap is **SOFT/cosmetic legibility**, concentrated in:
1. **signal_bus** cosmetic 9 vs 1 — bus-column annotation/net-label crowding (the P1 trade).
2. **bq25622** cosmetic 12 vs 3 — dense-QFN crowding (the comb-vs-bypass / dense-emit work).
3. **opamp / dual_ldo / four_sided** cosmetic — pin-text grazes + spread-lane wiring.

## Candidate next items (from the visuals + table)
- **Bus-label de-crowd** (signal_bus + generalizes to comb lanes) — scoped doc ready.
- **Dense-QFN comb emit** OR confirm bypass_rail owns dense QFNs (bq cosmetic gap).
- **Pin-text graze reduction** on opamp / dual_ldo (cosmetic-only, placement-bound).

Renders: `<fixture>_gold.png` (human target) and `<fixture>_current.png` (sch_gd output).
