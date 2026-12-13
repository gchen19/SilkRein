# Phase 19 S1 ledger — KRT-scored placement search vs the BQ slot economy

**Outcome: STOP-rule met — floor-1 is the measured 4-layer placement optimum.**
The BQ25622 golden board's last airwire (PMID pad-17) is not resolvable by any
reachable 4-layer placement; closing it needs a topology/layer/fab change, which
is out of S1 (placement) scope. Per the kickoff STOP rule, the phase pivots to
BREADTH (S2 + S3 + fab bundle).

Written 2026-06-13. Scripts: `kicad_mcp/scratch/s1_bq_baseline_diagnose_20260613.py`,
`s1_bq_placement_search_20260613.py` (vacuous — see below), and the corrected
`s1_bq_sidehint_search_20260613.py`. All KRT-only (no FR time spent — the cheap
diagnostic found nothing for FR to decide on).

## Method
KRT `diagnose_routability` as a ~1.3 s placement fitness function (vs a 15-30 s
FR loop). The signal: per failed net, the blocking nets + a placement/congestion
classification. Target: does PMID(17) leave the failed set under any reachable
placement perturbation?

## Finding 1 — the placement_bound signal is probe-clearance-sensitive
On the raw golden placement, the diagnosis depends strongly on the clearance KRT
routes against (`s1_bq_baseline_diagnose`):

| probe clearance | failed | placement_bound | PMID(17) |
|---|---|---|---|
| 0.15 (board's real Default rule) | 1 (SYS only) | [] | routes (over-optimistic) |
| 0.20 | 7 | {BAT,VBUS,SDA,SCL,SW} | failed, blockers {SW,VBUS} |
| 0.25 | 8 | +REGN | failed, blockers {SW,VBUS} |
| 0.30 | 9 | +BTST | failed, blockers {SW,VBUS} |

At the board's literal 0.15 mm clearance KRT's grid router **under-blocks** the
0.4 mm-pitch corridor (the known grid-quantization weakness) and "routes" the
middle pins FR refuses — copper that would fail KiCad DRC. The FR-equivalent
probe is **0.20 mm** (track 0.2 + corridor math), where KRT reproduces FR's
refusal pattern. *Lesson for S3:* a placement_bound axis must probe at the
FR-equivalent clearance, not the board's Default rule, or it reads everything as
routable.

Across 0.20-0.30, PMID(17) is invariantly `failed`, `kind=unknown`, blocked by
**exactly {SW, VBUS}** — its two package-adjacent north-edge neighbours. SYS(9)
is blocked by BAT. This is the slot economy, independently named by KRT.

## Finding 2 — the first search was VACUOUS (recorded so it isn't repeated)
`s1_bq_placement_search` swept U1 `pcb_rotation_deg` (0/90/180/270) and
`BoardPlacerConfig` density/corridor knobs and got byte-identical diagnoses for
all 10 candidates. A position check exposed why: **the golden RECIPE drives the
layout**, so when `layout_recipes` is passed, the placer config and the spec's
`pcb_rotation_deg` are overridden — all 10 "candidates" were the same board. The
real placement DoF lives in the recipe's `companions[].side_hint`, not the placer
config. (Carries [[feedback_dont_trust_lex_tuple_alone]]: a clean invariant
result must be validated — here, by confirming the parts actually moved.)

## Finding 3 — companion side reassignment is a measured NO-GO
`s1_bq_sidehint_search` mutates the recipe `side_hint`s (the lever that DOES move
parts — validity check: 7 distinct PMID-cap positions) and re-diagnoses @0.20:

| candidate | C1(PMID) pos | failed | PMID escapes? | PMID blockers |
|---|---|---|---|---|
| baseline (PMID caps N) | (146.6,101.5) | 8 | no | SW,VBUS |
| PMID caps → E | (152.1,98.2) | 8 | no | SW,VBUS |
| PMID caps → S | (148.1,102.8) | 8 | no | SW,VBUS |
| PMID caps → W | (144.5,104.6) | 8 | no | SW,VBUS |
| VBUS cap → W | (146.1,101.5) | 8 | no | SW,VBUS |
| VBUS cap → E | (146.1,100.9) | 8 | no | SW,VBUS |
| PMID+VBUS → S | (147.6,102.8) | 8 | no | SW,VBUS |
| PMID split N/E | (146.6,101.5) | 8 | no | SW,VBUS |

Moving the PMID and VBUS caps to every edge of U1 never frees PMID and never
moves the failed count off 8. PMID's blockers are the package PINS SW(16)+VBUS(18),
not the caps — so cap placement is irrelevant to the pin escape.

## Finding 4 — rotation is a structural no-op
Companions are placed *relative* to U1 (side_hints, rel-anchors), so rotating U1
rigidly rotates the entire local neighbourhood. The routing problem is invariant
under a rigid rotation of an identical topology, so no k·90° (±mirror) changes
the slot economy. (Not separately built — the recipe pins U1 at 0°, and a rigid
transform is provably tautological; measuring it would re-confirm by construction.)

## Conclusion
PMID(17) sits between SW(16) and VBUS(18) on a fixed 0.4 mm-pitch WQFN-HR-18
north edge; all three must escape the same corridor, which holds ~2 inner-link
via slots. This is fixed by the PACKAGE, not by board placement — confirmed by
KRT (PMID ← {SW,VBUS} invariant across clearance and across 8 valid placements)
and consistent with the FR-verified floor-one capstone. **Floor-1 is the 4-layer
placement optimum.** Floor-0 requires a non-placement change (HDI/under-pad via,
a different layer assignment, finer fab rules, or a topology change) — out of S1
scope.

Per the kickoff STOP rule → pivot to BREADTH: S2 (generalize the datasheet top
layer across the corpus), S3 (placement-fidelity grader v2 with a routability
axis, probed at the FR-equivalent clearance per Finding 1), and a full
`export_fab_package` bundle on the floor-1 board.

Links: [[project_phase18_p1_nogo_slot_economy_20260612]],
[[project_autorouter_landscape_20260612]],
[[feedback_datasheet_equivalence_is_the_bar]],
kickoff `design/phase19_krt_layout_closure_kickoff_2026-06-13.md`.
