# Input-cap re-snap clearance guard — the GOODHART short, closed

**Date:** 2026-06-28 · **Branch:** pcb-pipeline-dev · Continues
`design/placer_clearance_kickoff_2026-06-29.md` (START HERE item (a)).

## TL;DR
`_place_input_cap_cluster` (the VIN hot-loop input-cap re-snap, `board_placer.py`)
re-seated caps to maximise the proximity score but had **no clearance guard**, so on
tps546c23 it shorted C1 onto U1's exposed pad and C2 onto the BP cap — the textbook
GOODHART the standing lesson warns about (scorer up 0.728, DRC broken). Fixed with two
changes, validated against **DRC on the placed board**, not the score:

| | shorting_items | clearance | solder_mask_bridge |
|---|---|---|---|
| before | 5 | 4 | 8 |
| after | **2** | **2** | **4** |

The residual 2+2 are all **intra-U1 synthetic-footprint** pad shorts (SW↔GND, GND↔VIN,
RT↔40, 32↔VOUT — adjacent IC pads ~0.5 mm apart on the no-gold catalog land pattern);
no arrangement fixes them (kickoff item (b), data issue, separate). **Every cap-caused
short is gone.**

## The two bugs and the fix

**(1) Direction — the raw `side_hint` pointed into the IC.** tps546c23's VIN pin
(pad 21) sits on the IC's **SE corner**; the recipe `side_hint` is **N**, so
"N-outboard from a corner pin" pointed UP into the IC body / exposed pad. The old
fallback (when no shared hint) used the IC-centre→pin **radial**, which for this corner
pin points **diagonally SE — straight into the south output-cap/inductor cluster**,
forcing a large clearance back-off.

Fix: the outboard direction is now the **outward EDGE NORMAL** of the IC edge the VIN
pin sits on (axis-aligned, away from the body; the dominant fractional pin offset
`(vp-centre)/half_extent` picks the edge). The `side_hint` is honoured only when it
agrees with that normal (`dot > _OUTWARD_MIN`). For tps546c23 the normal is **E** —
caps push cleanly east into open space. (max38641's pin is near the NW corner; its
edge normal N seats its caps clean too — 0.950→0.953, stays 0/0 DRC.)

**(2) No clearance guard.** Even with a correct direction the row could still overlap a
neighbour. Added a courtyard back-off: seat the row one `cluster_gap` outboard, then
step the WHOLE row further out (`_CLUSTER_BACKOFF_STEP_MM`, capped at
`_CLUSTER_BACKOFF_MAX_MM`) until no cap courtyard overlaps the IC (its courtyard covers
the exposed pad) or an already-placed neighbour. If nothing clears within the cap,
**REVERT to the legalizer spot** (DRC-safe, unfrozen) rather than ship a short. New
helper `_placed_obstacle_aabbs`.

## Scope / gating (golds + corpus safe)
- Gated on the no-gold `cluster_output_caps AND not bridges AND _n_rails<=1` path, so
  the gold corpus is **byte-identical** (`cluster_output_caps` defaults False).
- Only **single-rail integrated bucks** hit this function: tps546c23 (fixed) and
  max38641 (unaffected, 0/0). Multi-rail (adp5052/tps65263, `_n_rails>1`) and
  external-FET bucks (tps59124, `bridges`) **never call it** → untouched.

## Score impact (honest, expected)
tps546c23 intent-rubric **0.728 → 0.713**: the ~0.015 drop is the genuine cost of
seating the caps clear of the body instead of on it. The 0.728 was the GOODHART number.
max38641 **0.950 → 0.953** (edge normal slightly better than the old radial fallback).

## Sibling re-snaps — audited, clean
The placed-board DRC showed input caps were the **only** cap-involved offenders. The
output-cap row (`_place_output_cap_row`), BP/decap snaps, and `_place_fb_trip_dividers`
freeze produced no short/clearance violations on the corpus, so no guard was added
there (adding one would risk changing their byte output for no DRC benefit).

## Tests
`tests/test_input_cap_cluster.py` +1: `test_input_cap_resnap_is_drc_clean_no_cap_shorts`
— builds placed, runs DRC, asserts no `shorting_items`/`clearance` violation names an
input cap. Full suites green: test_input_cap_cluster + test_board_placer (24),
test_layout_considerations + test_route_feedback + test_board_placer_api +
test_corpus_pipeline (78), test_output_cap_anchor.

## Harnesses (gitignored, `kicad_mcp/scratch/`)
- `diag_resnap_drc.py <part>` — build placed → DRC → group shorting/clearance, print
  each violation's items + pos (how before/after was measured).
- `diag_resnap_geom.py` — dump the input-cap-cluster geometry (IC centre, VIN pad,
  edge normal vs radial, pre/post cap positions).
- `score_nogold.py <parts...>` — intent/considerations score + short count for the
  single-rail no-gold bucks.

## Follow-on shipped: kickoff (b) — the placed-board DRC short guardrail (`026ae62c`)
The routing `unconnected_items` metric is short-BLIND, so a clustering regression like
the one above could "route to N" while shorting pads. New
`authoring/pcb/drc_triage.triage_placement_drc` partitions a placed board's
short/clearance violations into **PLACEMENT-actionable** (>1 component, or a passive/via
short — the GOODHART class) vs **intra-IC FOOTPRINT** (all pads of one IC — the
synthetic land-pattern data issue). `render_nogold_wiring` runs it on every placed board
and loudly flags placement shorts (🛑 in INDEX + stderr); footprint shorts are reported
separately so they don't mask a regression. Validated on tps546c23 (0 placement / 4
footprint post-fix; would have surfaced the pre-fix 5). +8 triage unit tests
(`tests/test_drc_triage.py`).

## Next (unchanged priority)
- **R8 / SMB_ALERT placement** — the genuine `needs_placement` residual.
- **VIN In2-plane fragmentation**; gallery `_route_best` → orchestrator cooperative.
