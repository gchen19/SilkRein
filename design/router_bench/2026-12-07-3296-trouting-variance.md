# SR-3296: Trouting's run-to-run variance on the router bench (2026-12-07)

**Question.** PR SR-3285 (SR-3283) made `trouting` a default `best` arm after one rep per board. Trouting runs 4 parallel setups (`--jobs 4`) and keeps the best one, so its result might change between runs. Does it? Do its three wins from 2026-12-06 (adp5052, tps65263, tps61235) hold on every rep? Does any rep add a DRC error?

**Answer.**

- **Trouting's result did not change between runs.** On all 10 boards, its 3 reps gave the same unconnected count, net-new DRC errors and vias. Track length matched too, except one tps546c23 rep that was 0.47 mm longer (115.37 vs 114.90 mm, same 29 vias, same 2 unconnected). The 12-06 single rep matches these numbers exactly.
- **No rep added a DRC error, on any board, for either router.** That is 30 Trouting rows and 30 Freerouting rows, all `0e` net-new. No fab-veto risk showed up.
- **All three wins held on every rep:**
  - adp5052: Trouting 0u on all 3 reps, against FR 3u on all 3.
  - tps65263: Trouting 1u, against FR 2u.
  - tps61235: Trouting 0u with 10 vias and 43.1 mm. FR left 2u. KRT on 12-06 had 0u with 10 vias and 53.1 mm, so Trouting wins on track length.
- **A fourth win the 12-06 record missed: tps25810.** All three arms leave 0u there. Trouting uses 4 vias, against FR's 6 and KRT's 8 (KRT figure from 12-06). Under `best`'s key that is a Trouting pick.
- **Freerouting 2.5.0 did not change between runs either.** Its 3 reps per board are identical to each other and to the 12-06 nightly `fr.rep0`.
- **Wall time is the cost.** Trouting's spread between reps is small (≤ 17 % on any board). On a loaded box, though, the two biggest boards took 737-771 s. That is above Trouting's own `--max-minutes 12` cap (720 s) and 82-86 % of the 900 s budget. On 12-06 the same boards took 440 s and 613 s.

## Method

- **Inputs.** The pre-route boards saved from the SR-3283 bench (`~/silkroute-eval-data/router_bench_3283_pre/<board>/`), copied into a private work dir. Run with `router_bench.py run … --reuse-pre --reps 3 --timeout 900`. The 10 boards are the SR-3283 corpus minus solar_charger (that is SR-3297).
- **Arms.**
  - `ext:trouting`: Trouting `f8c9a95`, installed by `.github/provision_trouting.py` (verified). Run as `--keep-tracks --no-suggest --plane-cost 1000 --jobs 4 --max-minutes 12`.
  - `fr`: Freerouting 2.5.0, the pinned jar, verified by `provision_freerouting.py --check`, on JDK 25.
- **Grade.** The bench's own, unchanged: recipe pours, refill, `kicad-cli pcb drc` in place, with pre-route violations subtracted.
- **Order.** The two arms ran one after the other, each under `flock /tmp/silkroute-router-bench-3283.lock`, so neither competed with another bench for CPU.
  - Trouting: 06:43-08:22.
  - FR: 08:22-09:00.
- **Box.** Load averages were 24-62 on 24 cores from other sessions throughout. The nightly openEMS solver job was **not** running (`ci_solver_job.py`). Wall times are therefore pessimistic, and they compare fairly only with each other.
- **Raw rows.** `2026-12-07-3296-trouting-variance/`:
  - `rows_trouting.jsonl` and `rows_fr.jsonl`;
  - `run.log`, the driver log with load stamps.
  - Paths are redacted to `~`.

## Result: min / median / max over 3 reps

A single value means all three reps were equal. `u` = unconnected items; `e` = net-new error violations.

### Trouting (`ext:trouting`)

| board | unconnected | net-new err | vias | track mm | wall s |
|---|---|---|---|---|---|
| ams1117 | 0 | 0 | 2 | 15.0 | 8.9 / 9.1 / 9.2 |
| lm2662 | 0 | 0 | 4 | 17.4 | 8.5 / 8.6 / 9.8 |
| lmr33630 | 0 | 0 | 15 | 40.1 | 9.9 / 10.0 / 10.3 |
| max38641 | 0 | 0 | 8 | 15.3 | 8.8 / 9.3 / 9.6 |
| tps25810 | 0 | 0 | 4 | 27.2 | 10.1 / 10.4 / 10.9 |
| tps61235 | 0 | 0 | 10 | 43.1 | 11.4 / 11.8 / 12.1 |
| bq25622 | 2 | 0 | 15 | 32.8 | 34.9 / 37.4 / 39.1 |
| adp5052 | 0 | 0 | 61 | 172.7 | 250.3 / 278.8 / 292.7 |
| tps65263 | 1 (VIN) | 0 | 62 | 217.3 | 737.2 / 748.9 / 771.2 |
| tps546c23 | 2 (ADDR0, PMB_CLK) | 0 | 29 | 114.9 / 114.9 / 115.4 | 753.9 / 756.8 / 765.7 |
| **total** | **5u** | **0e** | | | |

- **Plane layers.** On adp5052, all 3 reps lay 7 signal segments on a plane layer, the same as on 12-06 (`signal_segments_on_plane_layers`). No other board has any.
- **Timeouts.** No rep timed out (`timed_out: false`).

### Freerouting 2.5.0 (`fr`)

| board | unconnected | net-new err | vias | track mm | wall s |
|---|---|---|---|---|---|
| ams1117 | 0 | 0 | 2 | 14.2 | 15.3 / 15.8 / 16.1 |
| lm2662 | 0 | 0 | 2 | 23.0 | 16.1 / 16.4 / 16.7 |
| lmr33630 | 0 | 0 | 15 | 39.5 | 17.5 / 18.5 / 19.0 |
| max38641 | 0 | 0 | 6 | 21.7 | 18.4 / 19.1 / 19.7 |
| tps25810 | 0 | 0 | 6 | 28.6 | 21.9 / 21.9 / 22.7 |
| tps61235 | 2 | 0 | 8 | 52.8 | 24.9 / 25.7 / 25.8 |
| bq25622 | 2 | 0 | 12 | 59.5 | 24.1 / 25.4 / 26.8 |
| adp5052 | 3 | 0 | 54 | 172.6 | 44.2 / 47.3 / 53.5 |
| tps65263 | 2 | 0 | 60 | 275.2 | 56.8 / 63.0 / 64.6 |
| tps546c23 | 2 | 0 | 24 | 143.2 | 40.5 / 43.6 / 44.0 |
| **total** | **11u** | **0e** | | | |

## Reading: which arm `best` picks

`best` ranks every arm by the same fab key: any board with zero DRC errors beats one with errors, then lowest `(unconnected, errors, vias, track mm)`. The table applies that key to the three default arms. Trouting and FR are this run, stable on every rep. KRT is the 12-06 nightly `krt_pin` single rep, not re-measured here.

| board | Trouting | FR | KRT (12-06) | `best` picks |
|---|---|---|---|---|
| ams1117 | 0u 2v 15.0 | **0u 2v 14.2** | 0u 2v 14.2 | FR (track) |
| lm2662 | 0u 4v | **0u 2v 23.0** | 0u 2v 23.2 | FR (vias) |
| lmr33630 | 0u 15v 40.1 | **0u 15v 39.5** | 0u 15v 44.6 | FR (track) |
| max38641 | 0u 8v | **0u 6v** | 0u 7v | FR (vias) |
| tps25810 | **0u 4v** | 0u 6v | 0u 8v | **Trouting** (vias) |
| tps61235 | **0u 10v 43.1** | 2u | 0u 10v 53.1 | **Trouting** (track) |
| bq25622 | 2u 15v | 2u 12v | **1u 0e** | KRT |
| adp5052 | **0u 0e** | 3u | 2u **16e** | **Trouting** |
| tps65263 | **1u 0e** | 2u | 4u **3e** | **Trouting** |
| tps546c23 | 2u 29v | **2u 24v** | 0u **8e** | FR (KRT vetoed on errors) |

- **Trouting is the pick on 4 of the 10 boards, and the pick did not change on any rep.** Every one of those picks is `0e`. So none of Trouting's wins carries a fab-veto risk.
- **Two of the four are clear wins on routability.** On adp5052 Trouting leaves 3 fewer unconnected items than FR (0u vs 3u), and on tps65263 1 fewer (1u vs 2u). These are the only arms with zero errors on those boards: KRT's rows there have 16 and 3 errors.
- **The other two are cosmetic.** tps25810 wins on vias (4 vs 6), and tps61235 on track length against KRT. On tps61235, FR's 2u means `best` without Trouting would still have picked KRT's 0u route.
- **Its cost on the two slowest boards is ~12.5 min of 4 cores, under load.**
  - tps65263: that time buys a 1u route instead of 2u.
  - tps546c23: it buys nothing. FR's 24-via route wins, and Trouting's 2u/29v loses on vias.
  - Under this load, Trouting reached its own 12-minute cap on both boards. On a quiet box (12-06), they took 440 s and 613 s.

## Recommendation

**Keep `trouting` in `DEFAULT_BEST_ARMS`.**

- **Its wins are repeatable.** On this corpus Trouting gives the same route on every run. Its spread is wall time only, ≤ 17 % between reps. So `best`'s choice of Trouting is stable, not luck from one rep.
- **It never added a DRC error** in 30 rows here, or in the 10 on 12-06. Under the zero-error veto it can only displace another arm with a route that is at least as clean. On adp5052 and tps65263 it gives the only zero-error route with fewer unconnected items than FR's.
- **Freerouting is just as stable.** Equal reps did not change the 12-06 comparison anywhere.

Two caveats should be addressed in follow-ups, not by dropping the arm:

1. **Budget.** Under load, Trouting needs ~12.5 min on the 30+-part boards, close to the 900 s bench timeout. `best` runs every arm, so its wall time is Trouting's on these boards. On a busy box a slightly larger board would run out of time and return an `unavailable`/timeout row rather than a route. Where `best` is latency-sensitive, a caller can pass a smaller `best_arms`. Whether `best` should scale Trouting's `--max-minutes` to the caller's `timeout_s` deserves its own issue.
2. **Plane-layer tracks on adp5052.** The adp5052 win includes 7 signal segments on a plane layer, on every rep. KiCad's DRC does not flag them, so the fab key does not see them. Whether that route is one a designer would ship is a separate question from variance. The `plane_layers` report counts them, and the `best` key does not yet use that count.
