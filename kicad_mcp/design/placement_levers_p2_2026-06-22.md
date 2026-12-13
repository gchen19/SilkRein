# P2 — placement-quality levers on the genuine boards (2026-06-22)

Measure-first pass on the kickoff §P2 open misses (proximity 0.91, isolation
0.48). **Result: the kickoff's framing is wrong on both numbers. Isolation 0.48
is a package-pinout floor that placement CANNOT move; the "0.91" proximity figure
is stale (it's 0.83 now). The real signal is elsewhere — `loop` and `via_stitch`.**

Harness (reproducible, no scoring changes made):
- `_measure_bq_isolation_p2_2026-06-22.py` — finds the limiting pad pair behind
  the isolation metric.
- `_score_intent_breakdown_p2_2026-06-22.py` — full per-archetype score dump for
  bq25622 + adp5052 on the intent build.

## Finding 1 — isolation 0.48 is a PACKAGE FLOOR, not a placement lever
The isolation archetype (`datasheet_intent.py` §4) is the **min pad-center
distance** between the aggressor net (`SW`, *including the IC's own SW pad*) and
the victim nets (`SDA`/`SCL`, *including the IC's own SDA/SCL pads*). On bq25622
the limiting pair is:

```
SW ↔ [SDA,SCL]: MIN clearance 1.35 mm
   limiting pair: U1.16 ↔ U1.13   (same IC — package-fixed)
   ramp margin (good 2.5 / bad 0.3) = 0.48
```

Both pads are on **the same footprint** (U1's SW pin sits 1.35 mm from its SCL
pin). No placement move can change a distance between two pads on one package, so
**0.48 is structurally unreachable by placement** — pursuing it is rubric-gaming.

adp5052 corroborates: its isolation reads 0.80–1.00 *only because its pinout
spaces SWx and FBx farther apart* (2.07–2.97 mm) — again same-IC pairs. The metric
is dominated by package pin spacing, not by any placement decision.

Implication: the isolation archetype as written is a **package-pinout proxy**, not
a placement-quality signal. If it should be a placement lever, it must exclude
same-IC pad pairs (then the limiter becomes the nearest *external* pull-up, which
placement can move). That is a SCORING-SEMANTICS change touching the discrimination
gate + frozen `derived_reference.json` — deferred for an explicit decision, not
done here (kickoff: don't trade routability for a rubric tick).

## Finding 2 — the kickoff's proximity "0.91" is stale
Current intent-build proximity margins (after the R5 geometry-derived calibration):

| board    | proximity | note |
|----------|-----------|------|
| bq25622  | **0.83** (meas 1.97 mm vs thr 1.0) | a real, modest lever |
| adp5052  | 0.66 (meas 9.72 mm vs thr 1.0)     | looser — caps farther from pins |

Proximity IS a genuine placement lever (companion→pin distance), but bq is
already at 0.83, not 0.91; the 0.91 came from an older R4 doc on a different
calibration.

## Finding 3 — the real signal: `loop` (highest weight) and `via_stitch` (zero)
Full bq25622 breakdown (placement_score 0.758):

```
loop          0.61  meas 3.48 / thr 1.95   w=3.00   <-- biggest real lever
proximity     0.83  meas 1.97 / thr 1.0    w=2.00
side          0.81  meas 0.812 / thr 0.85  w=2.00
isolation     0.48  meas 1.35 / thr 2.5    w=1.00   <-- package floor (Finding 1)
via_stitch    0.00  meas 0    / thr 2      w=1.00   <-- 0 SW inner-drop vias
(placement_relation / conditional / conductor / layer all 1.00)
```

- **`loop` 0.61 (w=3.0, the heaviest archetype):** the hot input loop is 3.48
  vs a 1.95 target — ~1.8× too large. This is the highest-leverage *placement*
  lever on the board (tighter input-cap ↔ SW ↔ return-via loop). adp5052 is
  similar (0.69, 6.09 vs 3.75).
- **`via_stitch` 0.00 on BOTH boards (meas 0 vs thr 2):** the SW node gets no
  inner-drop stitching vias. This is a copper/via-STAMP gap, not placement —
  likely the routing/fab thread's surface (via stamping happens after the loop
  closes). Flagged for coordination; a cheap, concrete win if owned.

## Recommendation
1. **Do NOT chase isolation 0.48** — it's a package floor. If desired, fix the
   metric (exclude same-IC pairs) as a separate, gated scoring change.
2. The honest placement lever is **`loop`** (input hot-loop tightness, w=3.0).
   That's the next real P2 investigation — measure-first, eyeball via
   `preview_wiring.py`, protect routability and the loop gate.
3. **`via_stitch`=0** is a concrete miss but lives at the via-stamp stage — raise
   with the routing thread before touching (P3 coordination surface).
```
