# SR-308 routability-aware candidate selection — slice 1 + the KRT-arbiter verdict

**Branch:** `feat/308-routability-selection` · **Date:** 2026-07-18 · Lane A of
`design/pcb_placement_next_kickoff_2026-07-18.md`, follow-on to PR SR-297
(`design/side_hint_reliability_gate_2026-07-17.md`).

## What shipped (slice 1 machinery — opt-in, default OFF, byte-identical)

`place_best_by_rules` / `place_best_by_topology` gain `select_by_routability`
(+ `routability_kwargs`): the candidate set doubles to {seeds} ×
{`strip_unreliable_side_hints` off, on} and selection goes **lexicographic** —
physical acceptability, then KRT routability
(`score_placement_routability`, lower = better), then intent score — so the
intent score only arbitrates among equally-routable candidates. KRT-absent
degrades to score-only selection over the doubled arm set. Ties break toward
the keep (main-default) arm. 7 hermetic tests pin the algebra
(`tests/test_routability_select.py`); the default path emits the same tags
with the same kwargs and the same ordering (oracle never invoked).

Validation wiring: `render_nogold_wiring._best_seed(routability_select=)`
applies the same key over the same arms and folds the winning strip flag into
the returned `build_kw`; `scripts/fr_residual_count.py` reads
`ROUTABILITY_SELECT=1` and reports `seed` + `strip_arm` per run.

## The verdict: KRT cannot arbitrate this arm pair (measured, both boards)

Scratch harness: build {seeds 0–3} × {strip off, on} with the gallery route
plan, score each arm with `score_datasheet_intent` + the KRT oracle
(`route_nets=["*","!GND"]`, netclass rules auto-read). FR ground truth is
PR SR-297's ×3-interleaved deterministic cooperative-route counts.

| board | arm | intent | KRT score (pb / failed) | FR unrouted (SR-297, ×3) |
|---|---|---|---|---|
| tps546c23 | keep (s0–s3) | 0.7488 | **11** (1 / 1), all seeds | **7** ✅ better |
| tps546c23 | strip (best s2) | 0.8264 | **1–2** (0 / 1–2) | 8 |
| tps59124 | keep (s0–s3) | 0.7899 | **37** (3 / 7), all seeds | **8** ✅ better |
| tps59124 | strip (s0–s3) | 0.8152 | **37** (3 / 7), all seeds | 14 |

Two distinct failure modes, one per board:

- **tps546c23 — KRT INVERTS.** KRT strongly prefers the strip arm (score 1 vs
  11; it clears the `AVIN` placement-bound pad) — the exact arm FR routes
  *worse*. KRT's cooperative grid router (rip-up 8, 0.05 mm grid) happily
  routes the pin-tight fallback placement that crowds FR's escape corridors;
  it does not model FR's congestion dynamics.
- **tps59124 — KRT is BLIND.** Identical score 37 on every arm (same 3
  placement-bound gate-driver nets DRVL1/PGND1/DRVH1, same 7 failed) while FR
  degrades 8→14. The KRT tie hands the decision to the intent score, which
  picks the strip arm.

Net effect: the KRT-lexicographic selector picks **exactly the SR-297 gate-arm
candidate on both boards** (546c23 strip-s2, 59124 strip-s0 — the same
candidates SR-297's score-only flag path selected), i.e. the FR-worse arm both
times. Slice 2's acceptance ("auto-picks the 7/8-unrouted arm") fails by
construction — no new FR run needed; the chain is closed by SR-297's
deterministic counts.

This sharpens the standing lesson: **KRT diagnoses, FR routes** — and now,
measured: KRT's *diagnosis* does not rank candidates by FR-routability even
directionally on the boards where it matters. `placement_bound` remains a
useful absolute signal (boxed-in pads are real); it is not an FR-preference
oracle between viable placements.

## FR-probe scout: plain FR ranks the arms CORRECTLY on both boards

Since production routing IS Freerouting, the fallback arbiter is FR itself —
a plain `autoroute(route_nets=["*","!GND"])` probe (no fanout search, no KRT
cooperative finish) into a discarded copy, scored by the refill-aware
`unconnected_items` count. Measured on the arm finalists (one route each; the
cooperative flow was ×3-deterministic):

| board | arm finalist | FR-probe unrouted | secs | cooperative (SR-297) |
|---|---|---|---|---|
| tps546c23 | keep s0 | **10** ✅ | 28.9 | **7** |
| tps546c23 | strip s2 | 12 | 24.3 | 8 |
| tps59124 | keep s0 | **9** ✅ | 53.9 | **8** |
| tps59124 | strip s0 | 14 | 33.2 | 14 |

Direction matches the cooperative verdict on both boards (and the magnitudes
track closely: 9≈8, 14=14), at 25–55 s per probe — cheap enough to arbitrate
a candidate set at ship time.

## What shipped (second half): FR-probe as the default arbiter

`score_placement_fr_probe` (routability_oracle.py) — same contract as the KRT
scorer ({ok, available, score lower=better}, graceful-absent). The selection
flag is now a mode: `select_by_routability=True|"fr"` arbitrates with the FR
probe; `"krt"` keeps the KRT oracle for research/reproduction only (its
measured failure is this doc's table above). Same plumbing in
`_best_seed(routability_select=)` and `ROUTABILITY_SELECT=1|fr|krt`.

## Slice-2 validation (×3 interleaved, FANOUT=0, serial, quiet box)

Baseline (shipped score-only selection) vs `ROUTABILITY_SELECT=fr`, arms
alternating per round per board, 3 rounds — every count deterministic:

| board | baseline unrouted ×3 | selector unrouted ×3 | selector's arm pick ×3 | strip arm would land |
|---|---|---|---|---|
| tps546c23 | 7 / 7 / 7 | **7 / 7 / 7** | keep, every round | 8 (SR-297 ×3; probe 12) |
| tps59124 | 9 / 9 / 9 | **9 / 9 / 9** | keep, every round | 14 (SR-297 ×3 = probe) |

**Acceptance MET**: the selector auto-picks the FR-better arm on both
hint-systematic boards (12/12 runs keep, zero strip picks), refusing the
+0.07/+0.03 intent-score bait each time, at ~2.5 min (546c23) / ~8 min
(59124) selection overhead (8 probes per selection, N_SEEDS=4 × 2 arms).
The "keeps the score win where FR-neutral" half is pinned by the hermetic
tie-break test (equal probe scores → higher intent wins); on gate-silent
boards (tps65263, adp5052) the arms are byte-identical so the tie-break
trivially yields the shipped board.

Honest footnote: tps59124's baseline lands 9 here vs SR-297's 8 — both ×3
deterministic in their own environment (same FANOUT=0 harness; the delta is
era drift, not noise). The controlled comparison inside this experiment is
what the acceptance reads.

## Where this leaves the lane

- **KRT-as-arbiter is dead** for the SR-297 unlock. Do not re-litigate without a
  new KRT signal class (e.g. per-net congestion pressure, corridor occupancy).
  `placement_bound` stays useful as an absolute boxed-in-pad diagnostic.
- **FR-probe arbiter is the live path** — opt-in
  `select_by_routability="fr"`; ship-time cost is one ~30–60 s probe per
  candidate arm.
- The remaining alternative if probe cost ever binds: **escape-corridor
  reservation** on the strip-fallback edges (SR-297's other named path) — a
  placer-side fix at the mechanism instead of selecting around it.
