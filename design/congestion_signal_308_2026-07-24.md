# SR-308 congestion-signal class — pin-ring escape-corridor occupancy

**Branch:** `feat/308-congestion-signal` · **Date:** 2026-07-24 · Follow-on to
`design/routability_selection_308_2026-07-18.md` (PR SR-321), which measured the
KRT oracle DEAD as an arm arbiter and left exactly one alternative signal class
on the table: "corridor occupancy / congestion pressure".

## The signal (geometric, router-free, deterministic, ~ms/board)

`routability_oracle.score_placement_escape_occupancy(pcb, route_nets=…)`:

- For every pad of every footprint with ≥ 6 pads (`ring_min_pads`), cast one
  outward **escape ray** — the normal of the nearest footprint-bbox edge,
  starting at the pad's own copper edge. Interior pads (EPAD) and pads on
  excluded nets (the `!NET` patterns of `route_nets`, e.g. GND on
  plane-poured boards) cast no ray; excluded-net copper still *blocks*.
- Free run = distance to the first other-net pad rect on the same layer
  (inflated 0.25 mm ≈ clearance + half a trace), capped at `reach_mm` = 5.
- Per-pad occupancy = `1 − free/reach` ∈ [0, 1].
- **Board score = the worst footprint's mean occupancy** (max over per-ref
  means; lower = better).

Worst-ring, not board-mean, is load-bearing: congestion is local — FR fails at
the most crowded pin ring. The board mean measurably INVERTS on tps59124
(keep 0.510 vs strip 0.448: U1's 23 rays dilute the strip arm's crowded FET
ring Q2 = 0.650) while the worst ring ranks it correctly. tps546c23 ranks
correctly under both (single ring). The Phase-15 isotropic `escape_deficit`
(nearest-foreign-pad hinge, all pads) INVERTS on tps546c23 (keep 13.5 vs strip
8.9–11.2 — it penalises the keep arm's crammed companion *rows*, which are
exactly FR's most-routable spot) — directionality (rays out of the pin ring)
and locality (worst ring) are both required.

## Measured on the SR-297/SR-321 ground-truth arm pairs (candidates = {seeds 0–3} × {keep, strip}, gallery route plan, `route_nets=["*","!GND"]`)

| board | arm | worst-ring occupancy (s0/s1/s2/s3) | intent | FR unrouted (SR-297 ×3) |
|---|---|---|---|---|
| tps546c23 | keep | **0.3812** all seeds (sha-identical) | 0.7488 | **7** ✅ |
| tps546c23 | strip | 0.4661 / 0.4549 / 0.4332 / 0.4332 | ≤0.8264 | 8 |
| tps59124 | keep | **0.5944** all seeds (sha-identical) | 0.7899 | **8** ✅ |
| tps59124 | strip | 0.6500 all seeds (sha-identical) | 0.8152 | 14 |

(The arm reproduction is faithful: intent scores match the SR-321 doc's table
exactly — keep 0.7488/0.7899, strip best 0.8264/0.8152.) The lowest-score
candidate is a **keep-arm** candidate on both boards (margins 12% / 9%), and
the simulated lexicographic selector (`_routability_sort` with
`arbiter="occupancy"`, key = (acceptable, −occupancy, intent)) picks
`s0_keep` on both — refusing the +0.08/+0.03 intent-score bait exactly where
the KRT oracle inverted (tps546c23) and was blind (tps59124). KRT-as-arbiter
stays dead; this is the new signal class the SR-321 comment asked for, with no
router in the loop.

Sanity (gate-silent boards): tlv70033, max38641, adp5052 — keep/strip arms
byte-identical per seed (sha-verified), so the signal ties and the tie-break
keeps the shipped board. Note the signal is continuous, so on gate-silent
boards it CAN re-rank *seeds* (adp5052: picks s0 at 0.450 over the
intent-preferred s1 at 0.503) — same behaviour class as the FR-probe arbiter,
but unlike the probe it is not router truth; another reason it ships opt-in.

## What ships (opt-in, default OFF, byte-identical when off)

`select_by_routability="occupancy"` — a third arbiter mode next to `"fr"`
(live, router-truth) and `"krt"` (research, measured-negative): same
lexicographic key, same plumbing (`place_best_by_*`,
`_best_seed(routability_select=)`, `ROUTABILITY_SELECT=occupancy`). Cost is
~ms per candidate vs the FR probe's 30–60 s. Unit tests pin the ray algebra
(blocked vs open, same-net non-blocking, layer separation, `!NET` exclusions,
worst-ring-not-mean, determinism) + the mode dispatch.

## Honest status / pending validation

- The aggregate (worst-ring mean, reach 5 mm, inflate 0.25 mm) was CHOSEN on
  these two boards — n=2 ground truths. The standing lesson binds: judge by
  FR ×3 interleaved; nothing here is router truth until then.
- Ready-to-run validation (FR reserved by another workstream today):
  `cd kicad_mcp && FANOUT=0 ROUTABILITY_SELECT=occupancy
  FREEROUTING_JAVA=<jdk25> .venv/bin/python scripts/fr_residual_count.py
  tps546c23 3` (and `tps59124 3`), interleaved with `ROUTABILITY_SELECT=0`
  baseline runs — acceptance: selector lands 7/7/7 and 8-9/×3, never the
  strip-arm 8/14.
- If FR validation holds, the interesting unlock is *pre-filtering*: use
  occupancy to prune the candidate set and spend the FR probe only on the
  top-2 — probe cost stops scaling with candidate count.
