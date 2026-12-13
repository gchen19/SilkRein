# sch_gd schematic-resolver experiment backlog — ROUND 2 (soft/cosmetic gap)

**Branch:** `schematic-gd` (HEAD `835ec5b` after Round-1 wins)
**Date:** 2026-05-28
**Predecessor:** `sch_gd_resolver_experiments_2026-05-28.md` (Round 1: EXP-1..8).
Round-1 landed 4 wins (EXP-1/2/3/4) in commit `835ec5b` — see
`exp_results/SUMMARY.md`.

## 1. Where things stand after Round 1 (read first)

**The HARD axis is essentially solved on this corpus: 8/8 fixtures now
match-or-beat the hand-authored GOLD on HARD** (was 6/8). crystal_rotated now
matches gold (HARD 2), signal_bus beats it (HARD 1 vs 2). Per the Round-1
playbook §5, crossing this threshold is the trigger to chase the soft/cosmetic
gap — which is what Round 2 is about.

Current floor (HEAD `835ec5b`):

| fixture | floor | GOLD(hand) | HARD vs gold |
|---|---|---|---|
| bq25622_charger | (0,0,18,12) | (0,0,10,3) | match |
| crystal_load_caps | (0,1,12,5) | (0,4,7,2) | beat |
| crystal_rotated | (0,2,10,8) | (0,2,6,0) | match |
| dual_ldo_power_tree | (0,0,8,9) | (0,0,7,3) | match |
| four_sided_chip | (0,0,13,8) | (0,1,10,7) | beat |
| mcu_quad_decoupling | (0,0,15,9) | (0,2,11,1) | beat |
| opamp_inverter | (0,0,10,5) | (0,0,5,0) | match |
| signal_bus_crossing | (0,1,15,9) | (0,2,6,4) | beat |

## 2. The gap analysis (what Round 2 must respect)

Scoring all 8 OURS vs all 8 GOLD and aggregating residual violation kinds:

| kind | tier | ours | gold | gap | note |
|---|---|---|---|---|---|
| `wire_over_pin_text` | soft | 75 | 60 | +15 | **~80% INHERENT** — gold accepts 60. EXP-7 already proved chasing it net-negative (spreading parts lengthens wires → MORE pin-text crossings). **Do not chase head-on.** |
| `label_over_pin_text` | soft | 11 | 0 | **+11** | label placement — fully beatable |
| `inter_net_wire_crossing` | soft | 9 | 0 | **+9** | router — fully beatable |
| `inter_net_label_overlap` | soft | 6 | 0 | **+6** | label placement — fully beatable |
| `sub_threshold_graze` | cos | 42 | 17 | +25 | partly inherent; fine-tuning |
| `structural_pin_label` | cos | 18 | 1 | **+17** | label/power-symbol at pin tips inside body bbox — beatable, needs diagnosis |

**Cardinal Round-2 lesson:** the biggest *count* (`wire_over_pin_text`) is NOT
the gap. The leverage is in kinds where GOLD scores ≈0: soft label overlaps
(`label_over_pin_text` + `inter_net_label_overlap` = 17) and
`inter_net_wire_crossing` (9), plus the `structural_pin_label` cosmetic gap (17).

All Round-1 cardinal rules still apply: protected HARD-0 targets
(bq25622/dual_ldo/four_sided) must never gain HARD; bq25622 cosmetic ≤12; adapt
the last stage, don't perturb power upstream; one geometry; don't edit
`../sch/boundary_score.py`; render+eyeball every change.

## 3. The backlog

### R2-1 ⭐ · Generalize the guarded label anchor-slide to SOFT label overlaps
- **Hypothesis:** EXP-4 shipped a guarded per-pin net-label anchor-slide (slide
  the anchor along the net's wire to a pool-clear spot, draw a same-net stub,
  revert via real serialize+score if it raises lethal/HARD) — but it only acts
  on HARD `label_over_annotation`. The same machinery, with the acceptance test
  widened to also accept a strict SOFT reduction (no HARD/lethal increase),
  should clear `label_over_pin_text` (11) and `inter_net_label_overlap` (6),
  both of which GOLD achieves 0 of.
- **Files:** `glue.py` (the EXP-4 label-completion / slide pass).
- **Target:** −17 soft across the corpus; zero HARD regression.
- **Risk:** LOW — extends a shipped, guarded mechanism. The guard already
  reverts cascades; widen it to score SOFT and keep the ERC-on-wire invariant.

### R2-2 · Diagnose + fix `structural_pin_label` (18 vs gold 1)
- **Hypothesis:** ours emits 18 `structural_pin_label` cosmetics vs gold's 1.
  This kind = a label/power symbol anchored at a pin tip that falls *inside* the
  body bbox (demoted from `LABEL_INSIDE_BODY`). Diagnose which fixtures/symbols
  produce them (per-fixture breakdown first), then fix at the source — likely
  net-label or power-symbol placement choosing a pin whose tip is interior, or a
  body-bbox/keepout fidelity issue.
- **Files:** investigate first (`occupancy.py`, label/power placement in
  `glue.py`/`serialize.py`); the fix location depends on the diagnosis.
- **Target:** structural_pin_label ≈ gold (1); cosmetic gap −15+.
- **Risk:** MEDIUM — diagnosis-dependent; a clean "library-structural, not
  fixable without symbol edits" is a valid INFEASIBLE verdict.

### R2-3 · `inter_net_wire_crossing` reduction in the router
- **Hypothesis:** different-net wires cross 9 times (gold 0). When the router
  produces two crossing segments on different nets, an alternate L/Z-route for
  one of them (or a channel/track-order pass) removes the crossing.
- **Files:** `layer1_geometry/routing.py`.
- **Target:** −9 soft; zero HARD regression; no new lethal (wire-through-pin).
- **Risk:** MEDIUM — the router is the trickiest stage; rerouting can introduce
  wire_over_pin_text or shorts. Guard with a real re-score.

### R2-4 (deferred, low priority) · `sub_threshold_graze` fine-tuning
- 42 vs gold 17. Partly inherent. Fine cosmetic tuning of glyph clearances.
  Run only after R2-1..3 land.

## 4. Protocol & deliverable
Same as Round 1 (`sch_gd_resolver_experiments_2026-05-28.md` §3): isolate in a
worktree, baseline-match the floor, change, re-measure with
`scripts/sch_gd_scorecard.py`, gate with the pytest suites (the ratchet test +
solar regression if `../sch/*` touched), render+eyeball, update `_GD_FLOOR` only
on a measured win. Use venv python `kicad_mcp/.venv/bin/python`. When several
land, re-measure **combined** in one worktree (they interact), then commit.
