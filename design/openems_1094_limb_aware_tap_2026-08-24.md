# SR-1094 — the limb-aware tap search, and what the tight fold measured

**2026-08-24.** The joint arm+tap search (`tune_ifa(tune_tap=True)`, SR-837)
could not match the 868 MHz `n_limbs=8, amplitude=4` fold: a `feed_frac`
0.25 → 0.40 request snapped the tap across a limb boundary (20 → 43 mm of
arc — a different antenna, +40.8 % f_res), and the tap-law guard stopped the
search unmatched at 6 solves. This doc records the fix and the two
acceptance runs.

## 1. The mechanism

`_limb_bound_tap_step` wraps every tap step when a meander is present:

* want inside the tap's current reachable segment → pass through (the sin²
  law's locality);
* want beyond it, segment has room → **clamp to the segment edge**, with
  `r_predicted_ohm` re-evaluated at the arc actually taken so the in-flight
  guard grades the move made;
* already at the edge → **deliberate segment cross** to the adjacent
  reachable segment's near edge, prediction dropped — a different segment is
  a fresh bracket, not a sin² extrapolation.

`_cross_on_law_break` adds the second-order move the first live run proved
necessary: when the law breaks **within** a segment, the search probes the
adjacent *unvisited* segment as a fresh anchor (outward first) instead of
stopping with budget unspent; the plain stop remains when every reachable
segment has been visited. Straight arms keep SR-837's behavior exactly.

## 2. Run 1 (bounding only) — the law is wrong even inside a segment

| solve | tap arc | f_res | R | note |
|---|---|---|---|---|
| 1–3 | 20.16 mm (held) | 845.4 MHz (−2.6 %) | 13.0 Ω | arm loop converging |
| 4–5 | 27.45 mm (limb-bounded edge) | 859.5 (−1.0 %) | **4.0 Ω** | law predicted 17.4 → 4.3× miss, guard stopped |

No teleport — the bounding worked — but R *fell* where sin² says rise. On a
tight fold the anti-parallel limbs restructure the current; the law's
direction is dead even locally.

## 3. Run 2 (with escalation) — the physical verdict in 8 solves

| solve | tap arc | arm | f_res | R |
|---|---|---|---|---|
| 4 | 27.45 (bounded) | 94.25 | 858.9 (−1.0 %) | 4.0 |
| 5 | **43.24 (cross)** | 94.25 | 1196.1 (+37.8 %) | 130.2 |
| 6–7 | 37.1 / 33.5 (re-snapped as the arm grew) | 125.1 → 113.7 | 739.5 → 807.2 | 7.3 → 10.4 |
| — | `_tap_step` from the fresh anchor | | | R_ref 25.7 ⇒ ceiling **23.6 Ω < 26.0** (the −10 dB window's lower edge) |

Stop: **`tap saturated` — radiation resistance, not the feed.** The tight
fold on the 60 × 90 mm counterpoise at height 5 mm cannot reach the −10 dB
window from any reachable tap; the honest fix is a bigger counterpoise,
more height, or a matching network (out of SR-1094's scope). This is
consistent with SR-744's original measurement (R = 2.5–4.5 Ω at 868 MHz,
straight arm included) — the tight fold has the worst R of the family.

The coarse folds are untouched: 868/915 n4/a8 match without the tap moving
(SR-744, re-verified through SR-1127's polish + gate PASS), and the SR-836/SR-837
unit suites pass unchanged (44 tests).

## 4. What "acceptance" means here

The issue offered: match at −10 dB within 12 solves, OR refuse before
spending solves. The measurement says the first branch is physically closed
for this geometry, and the second was impossible to know pre-search (the R
landscape needed solves: 13 → 4 → 130-at-detune → 10-retuned). What ships
is the third outcome the issue's mechanism section actually asked for:
every move is either bounded to its segment or a recorded deliberate cross,
and the search terminates with a *physical* verdict naming the remedy —
in 8 of 12 solves, where the old behavior burned 6 on an uninformative law
break.

## 5. Traps

* A limb foot POINT segment can share its arc with a run's edge — the
  cross must skip coincident segments (`> a_hi + eps`), or it "crosses"
  zero millimetres.
* After a cross the arm re-tune re-snaps the tap arc as the arm grows
  (43.2 → 37.1 → 33.5 mm above): the *held* arc is a fixed request, but
  pitch scales with the arm, so the built tap walks. That is the SR-1047 hold
  doing its job — the tap stays on its segment.
* `simulate_ifa` still runs a fixed 60 k budget: run 1's solve 3 came back
  `under_integrated` and fed the laws anyway — filed as **SR-1157**.
