# SR-197 S6-b2 — `_annotation_overrides` invariance probe: NO-GO

Branch `feat/sch-gd-heldout-corpus`. Answers the go/no-go the S6-b kickoff
(`design/sch_gd_197_s6_b_kickoff_2026-07-13.md` §1 "S6-b2") deferred to
measurement: is `_annotation_overrides` invariant often enough under a cap
nudge to be worth an O(k) incremental (locality) scheme, like the connectivity
globals got in S6-a?

**Decision: NO-GO.** Keep `_annotation_overrides` FRESH per score. Move to
S6-c/d (pairwise-violation delta + canonical re-sum — the bulk).

## The question

`_annotation_overrides` (serialize.py:684) is GLOBAL and SEQUENTIAL: one shared
`Occupancy` seeded with every body / power glyph / label / wire, and each part's
chosen Reference/Value slot ACCUMULATES into it (`occ.add(..., kind="ann")`)
before the next part in sorted-ref order reads it. So moving one cap — which
relocates the cap's own Reference/Value boxes — can flip a LATER part's slot.
The kickoff hypothesized this "almost never" happens for cap nudges. This
measures it.

## Method

`scratchpad/s6b2_ann_overrides_invariance.py` monkeypatches
`_annotation_overrides` to run the real pass, then diffs its output against the
previous call incrementally (O(1) memory). For each consecutive frame-pair it
classifies by how many PARTS moved (default anchor = `at_mm`+rotation changed)
and counts how many UNMOVED parts nonetheless changed their override answer
(present/absent/value, `%.3f`-rounded). "Unmoved-part invariance" = fraction of
pairs with ZERO unmoved-part change — the soundness rate of a "recompute moved
parts, reuse the rest" fast path. Run over a full `_run_once` descent per board.

## Results (real descents)

| board | calls | overall invariance | bucket-1 cascade (1 part moved) | frame mix |
|---|---|---|---|---|
| mcu_decoupling_congestion | 1 529 | **38.4 %** | 64 % (891/1394) | part-move dominated |
| tps61235 | 281 | **65.4 %** | 81 % (83/103) | mixed |
| sonde_u | 937 | **83.4 %** | 12 % (12/102) | glyph-slide dominated |
| interf_u | 6 252 | **94.0 %** | 63 % (238/648) | 89 % glyph-only frames |

Per-bucket detail lives in `scratchpad/s6b2_big_out.txt` +
`s6b2_*` foreground logs.

### Reading the numbers

- **The part-move cascade is common, not rare.** On the frames that actually
  move a part (the cap-nudge candidates the scheme most needs to serve), a
  DIFFERENT part's slot flips 63–81 % of the time on 3 of 4 boards. The lone
  low-cascade board (sonde_u, 12 %) has few part-move frames.
- **interf_u's 94 % is a frame-mix artifact, not part-move locality.** 89 % of
  its `_annotation_overrides` calls are PHASE-2 label slides that move NO part
  (bucket 0), where invariance is ~98 %. On its part-move frames the cascade is
  63 %. So the one board above the 90 % bar clears it because its descent is
  mostly label-slides, not because cap nudges leave overrides fixed.
- **Even glyph-only frames cascade.** A moved label/wire is in `occ`, so it can
  flip a part's override without any part moving: 2 % (interf_u) – 17 %
  (sonde_u) of bucket-0 frames are dirty. So "no part moved" is not a sound
  invariance certificate either.

## Why NO-GO

1. **Bar not met.** 3 of 4 boards are below the kickoff's ≥90 % invariance bar;
   the fourth clears it only by frame-mix. There is no robust cross-board
   invariance to exploit.
2. **A sound test would be expensive to build and fragile.** Unlike the
   union-find (one clean coincidence-graph isomorphism), `_annotation_overrides`
   is branch-heavy — narrow-clear early-out, `pick`, `ref_faithful_escape`,
   extended outward rings, stack-below — and each branch issues its own
   `occ.collides` / `occ.count` / `_foreign_body_area` queries. A byte-identical
   O(k) invalidation test must capture EVERY decision-relevant region each part
   queried and prove no moved glyph entered/left any of them. High surface area,
   easy to get subtly wrong, and it still full-recomputes on the 40–60 % of
   part-move frames that cascade.
3. **Small payoff.** `_annotation_overrides` is ~30 % of the build share ≈
   ~4.5 % of `_score`. The a0/a scoping already called this: b1 ceiling ~2× on
   the build "unless `_annotation_overrides` gets its own incremental scheme
   (research-grade)." The research says the scheme isn't there.

## Corollary for the SHIPPED S6-b1 (good news)

The cascade costs b1's per-part registration memo only ~1 extra miss per
candidate: a cap nudge misses the moved cap (1) plus the ~1 cascade-flipped
downstream part whose override changed (b1's key includes the override
position, so it correctly misses and recomputes that part — the cascade cannot
make b1 unsound, only slightly less hit-rich). On interf_u (25 parts here; 160
on the larger interf variant) that is still a ~90–98 % part hit rate. b1's value
is intact; only the b2 output-reuse scheme is dead.

## A smaller SOUND alternative (not pursued now)

An EXACT-INPUT memo (the S6-a0 analog) for `_annotation_overrides` — cache the
full output keyed on the exact (all part positions + all glyph positions) input;
reuse byte-identically by purity on identical frames (revert-to-baseline
re-scores, no-op frames). Zero soundness risk, no locality test. Payoff is
bounded to exact-repeat frames and it duplicates state the ScoreCache already
threads; worth revisiting only if c+d+e leave `_annotation_overrides` as the
dominant residual. Not this session.

## Next

S6-c (pairwise-violation delta, keyed on ascending (i,j)) + S6-d (canonical
re-sum for bit-exact float totals) — the bulk of the remaining `_score` ceiling,
per the impl kickoff §1. Then S6-e (hygiene/CA delta). The deferred a0+a
interf_u re-wall + honest b1 perf A/B still await a quiet box.
