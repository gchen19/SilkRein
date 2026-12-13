# Side-hint reliability gate — placer/scorer coherence on synthetic-footprint boards

**Branch:** `fix/side-hint-reliability-gate` · **Date:** 2026-07-17 · Follow-on to
`design/multirail_placement_frontier_2026-06-27.md` (lever B shipped there; this fixes
the twin incoherence it left) and `design/leverc_floorplan_scoping_2026-06-27.md`
(which added the scorer-side synthetic-footprint guard).

## The bug (measured on tps546c23, the 0.53–0.60 low-water intent board)

The intent scorer carries a **synthetic-footprint guard**: when a majority of a
part's `side_hint`s sit ≥2 octants off their anchor pin's true octant, the footprint
does not reproduce the datasheet pinout, the whole side map is a phantom, and the
side term is marked N/A (`recipes.datasheet_intent`, "footprint does not reproduce
the datasheet pinout"). tps546c23 (14/17 off) and tps59124 (9/11) are the named
systematic cases.

The **placer had no such guard**. `_hinted_escape_normal` honours each hint
per-pin, and a 2-octants-off hint names a *perpendicular* edge — always
corner-reachable, so the per-pin reachability tolerance never rejects it. On
tps546c23 the junk hints crammed all 8 resistors into one W-edge row (courtyard
overflow 5.32 mm) and 5 caps into an N row (6.20 mm): the placer spent its moves
chasing a side term the scorer refuses to grade, and tanked the proximity /
compactness terms the board IS graded on.

## The fix (two pieces, both scorer-coherent)

1. **`_strip_systematic_side_hints`** (`board_placer.py`, applied once where
   `rel_anchors` are built): the placement-side twin of the scorer's guard — same
   ≥2-octant / >50% majority vote, same population exclusions (boot-role +
   external-FET-inductor companions). A bad IC gets every hint dropped; companions
   fall back to `_escape_normal` (their pin edges). Hint-consistent boards return
   the anchor list object unchanged.

2. **Improvement guard on the input-cap re-snap** (`_place_input_cap_cluster`):
   the re-snap was a rescue for legalizer-stranded caps (6–8 mm) and never compared
   against the incumbent. Post-gate the caps arrive pin-tight, the pin's clear
   window is occupied, and the row only cleared 5.76 mm out — an accepted *worse*
   move (measured flag-path score 0.828 → 0.792). Now the row is kept only when it
   tightens the worst cap's VIN-pad→pin distance.

## Measured (seed 0–3, `score_datasheet_intent.placement_score`)

| board | pre | post | gate fires? | notes |
|---|---|---|---|---|
| tps546c23 | 0.603 (all seeds) | **0.828–0.836** | yes (13/16) | proximity 0.26→0.73, compactness 0.22→0.50, isolation 0.68→1.00, loop stays 1.00 |
| tps59124 | 0.802 | **0.835** | yes (5/7) | scorer already graded side N/A here (9/11 systematic) — coherent |
| tps65263 | 0.683 | 0.683 | no | byte-identical (integrated, hints consistent) |
| adp5052 | 0.710/0.752 | 0.710/0.752 | no | byte-identical per seed |
| gold corpus | — | — | no | placement battery green (266 passed incl. suite/genuine/golds byte-identity) |

Flag path (`cluster_output_caps=True`, tps546c23): 0.792/0.776 with the unguarded
re-snap → **0.818/0.802** with the improvement guard; VIN caps stay at 1.47/2.44–3.11 mm
instead of being re-seated at 5.76 mm.

## Downstream test updates (the old geometry was load-bearing in 4 tests)

- `test_input_cap_resnap_off_without_cluster_flag` / `test_pullup_resnap_off_without_cluster_flag`:
  their negative-control observable (flag-off strand >5 mm) was the hint-induced
  stranding itself — died with the root fix. Now assert the root-fix baseline
  (flag-off tight); gold-path leak protection lives in the byte-identity suite.
- `test_bootcap_escape_clip_frees_tps546c23_corridor`: rewritten from the pre-gate
  clip coordinate (`max_x ≤ 145.5`) to the placement-independent invariant — the
  BOOT run (C5 BOOT pad → U1 BST pin) never enters the switcher keep-out and the
  BOOT pad is outside. C5's SW pad now sits ~0.6 mm inside the SW quiet zone, which
  is the shipped adp5052 inside-cap pattern (C3.1 0.40 mm / C7.1 0.05 mm inside;
  they route via the zone's escape corridors) — measured before concluding no
  pcb_writer change was needed. Clip geometry keeps its unit coverage
  (`test_keepout_geometry_escape_clips`).
- New `tests/test_side_hint_reliability_gate.py`: majority-off strip, consistent
  hints untouched (same list object), boot-role vote exclusion, and the tps546c23
  end-to-end (gate warning + score > 0.75).

## FR routability verdict (2026-07-18, quiet box) — NEGATIVE ⇒ gate is opt-in, default OFF

Measured via `scripts/fr_residual_count.py` (`FANOUT=0` baseline variant, the
harness's own fairness mode), controlled **interleaved** A/B (pre-gate main
placer vs gate placer, A,B,A,B per round so load drift hits both arms), ×3
rounds, box idle (load 0.33). Counts were deterministic across all rounds:

| board | pre-gate unrouted | gate unrouted | delta |
|---|---|---|---|
| tps546c23 | 7 / 7 / 7 | 8 / 8 / 8 | **+1** |
| tps59124 | 8 / 8 / 8 | 14 / 14 / 14 | **+6** |

Both predicted tensions confirmed, tps59124 badly: the junk-hinted edges were
**accidentally FR-friendly** — spreading companions across wrong-but-spacious
edges leaves the IC's pin-ring escape corridors open, while the pin-edge
fallback crowds exactly the edges the escapes need. (Same mechanism as the
546c23 input-cap re-snap note: "the legalizer's 6-8 mm drift is FR's
most-routable spot".) It is NOT a courtyard-inflation issue — `_bare` tucking
is hint-independent; the regression is purely which edge the companions group
on.

**Decision** (repo convention for a lever that fails its FR gate — SR-192-S0 /
SR-232 precedent): the hint-strip ships **opt-in** as
`strip_unreliable_side_hints` (`build_project` kwarg → `BoardPlacerConfig`),
default OFF ⇒ every board byte-identical to main. Use it for intent-score-tier
placement work (lever-C floorplan studies, scorecard baselining). The
input-cap re-snap **improvement guard stays unconditional** — it only rejects
re-seats that worsen the worst cap's pin distance, so the pre-gate rescue path
is byte-identical by construction.

**Path to default-ON** (deferred): routability-aware selection (SR-65) — score
the gate-placed candidate against the hint-following candidate by FR/KRT
routability, not intent score alone; or pair the strip with escape-corridor
reservation on the fallback edges. The gap this leaves is honest: on
hint-systematic boards, intent score and routability currently pull in
opposite directions, and routability wins the default.
