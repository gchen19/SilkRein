# SR-3297: Trouting on solar_charger (2026-12-07)

**Question.** Trouting timed out at 900 s on solar_charger (115 parts, 4 layers) without writing a board (SR-3283 record, `2026-12-06-3283-external-routers.md`). Is it slow, stuck, or unable to save a partial board? How long does `best` need to give it on a board this size?

**Answer.**

- **The timeout came from our argv, not from Trouting being slow.** The adapter asked for one wave too many, described below.
- **The fix is one flag.** The adapter now passes `--tries <jobs>`: one wave of setups, so the run ends close to `--max-minutes`.
- **With the fix, 900 s gives a graded board: 0u / 1e** (one `starved_thermal`) in 810 s.
- **1800 s gives 0u / 0e** in 1427 s, the first board on solar_charger with no unconnected items and no net-new errors from any arm measured.
- **Without the fix,** 1800 s times out again, and 3600 s is needed (0u / 0e, 2998 s).
- **How long `best` needs on a board this size:** at least 900 s for a board, and 1800 s for a fab-clean one. The tool's default `timeout_s=600` (`--max-minutes 8`) was not measured; it is marginal, because Trouting overran its own deadline by ~90 s here.

Raw rows: `2026-12-07-3297-trouting-solar-charger/`. The diagnostic run's log (a log-only patched copy of Trouting, without the per-round lines) is `trouting_diag_900s_log.txt`.

## Why the 900 s run wrote nothing

Read from Trouting `f8c9a95` (`trouting/cli.py`, `trouting/router.py`) and confirmed with the diagnostic run.

1. **Ten setups, four at a time.** `--plane-cost 1000` collapses Trouting's 12 setups to 10 distinct via costs. `--jobs 4` runs them in three waves.
2. **`--max-minutes` is one deadline for all setups.** Each setup gets `max(60 s, 0.9 x time left)`. The first wave uses up the whole deadline.
3. **Late setups still run a whole round.** Each setup in waves 2 and 3 still gets the 60 s floor. The router reads its clock only between negotiation rounds, and one first round on solar_charger takes 124-256 s.
4. **Nothing is written until the last setup ends.** The board is written only after every setup finishes. There is no SIGTERM handler and no partial save, so killing the process group loses everything.

Diagnostic run (`--max-minutes 12`, no outer kill):

| phase | ends at |
|---|---|
| dump + board read | 5 s |
| wave 1 (via 11, 8, 6, 10), 4-7 rounds each, "out of time" | 692-768 s |
| wave 2 (via 15, 7, 13, 9), 1 round each | 926-1000 s |
| wave 3 (via 12, 5), 1 round each | 1094-1132 s |
| apply, write | **1140 s** |

The 900 s kill always landed before the write.

The setup that won (via 10: 0 unrouted, 311 vias) was in wave 1. The two later waves cost 6 minutes and changed nothing.

**Trouting cannot save a partial board,** and its install is not ours to patch. The cheap fix is on our side: run one wave, so every setup that runs gets the whole deadline.

## Fix

`autorouter/external.py`:

- The Trouting argv gains `--tries {tries}`.
- `_tries(options, jobs)` gives `options["tries"]`, else `jobs`.
- `options={"tries": 10}` restores the full portfolio when the budget allows it.

Hermetic tests are in `tests/test_external_routers_3283.py`:

- the built-in spec passes `--tries`, defaulting to `--jobs`;
- a fake portfolio router that sleeps one wave per `--jobs` setups times out without a board at 10 tries, and writes one at a single wave.

## Result: solar_charger

Bench grade, unchanged: recipe pours, refill, KiCad DRC in place, pre-route violations subtracted. One rep. The box was at load 24-31 from other sessions, so wall times are indicative only. `u` = unconnected items, `e` = net-new error violations.

| arm | budget | result | vias | track mm | wall |
|---|---|---|---|---|---|
| Trouting, before (10 tries) | 900 s | timed out, no board (12-06) | — | — | 900 s |
| Trouting, before | 1800 s | **timed out, no board** | — | — | 1800 s |
| Trouting, before | 3600 s | **0u / 0e** | 308 | 1736 | 2998 s |
| **Trouting, `--tries 4`** | 900 s | **0u / 1e** (`starved_thermal` x1) | 350 | 1852 | 810 s |
| **Trouting, `--tries 4`** | 1800 s | **0u / 0e** | 323 | 1756 | 1427 s |
| FR 2.5.0 (nightly, 12-06) | — | 121u / 16e (all `starved_thermal`) | 1 | 406 | — |
| KRT (nightly, 12-06) | — | 14u / 81e | 316 | 2364 | — |
| GridLess (12-06) | 900 s | 5u / 288e (199 `hole_clearance`, 10 shorts) | 236 | 1864 | 189 s |

**Under `best`'s key, Trouting is the chosen arm on solar_charger at either budget.**

- At 1800 s it is the only board with zero errors, and that is a fab veto over every other arm.
- At 900 s no arm is error-free. Trouting's 0 unconnected then beats GridLess's 5, KRT's 14 and FR's 121.

**Plane layers:** the adapter's `plane_layers` report counts 374-413 signal segments on solar_charger's plane layers in all three boards, despite `--plane-cost 1000` (it was 7 on adp5052). KiCad's DRC does not flag them, and the pours refill around them.

- This is the next thing to look at before trusting Trouting's solar_charger board for fab.
- `allow_plane_layer_routing` cannot steer an external router; the report only counts.

## Result: the corpus with `--tries 4` (900 s)

Does one wave keep Trouting's corpus wins? Compared with the 12-06 10-try rows and the nightly FR / KRT outputs from the same inputs:

| board | Trouting 10 tries (12-06) | **Trouting 4 tries** | FR | KRT | `best` pick, 4 tries |
|---|---|---|---|---|---|
| ams1117 | 0u/0e 2v 15.0 mm | 0u/0e 3v 13.3 mm | 0u/0e 2v 14.2 | 0u/0e 2v 14.2 | FR (was FR) |
| lm2662 | 0u/0e 4v | 0u/0e 4v | 0u/0e 2v | 0u/0e 2v | FR (same) |
| lmr33630 | 0u/0e 15v 40.1 | 0u/0e 15v 40.1 | 0u/0e 15v 39.5 | 0u/0e 15v 44.6 | FR (same) |
| max38641 | 0u/0e 8v | 0u/0e 9v | 0u/0e 6v | 0u/0e 7v | FR (same) |
| **tps25810** | 0u/0e **4v** | 0u/0e **4v** 27.2 | 0u/0e 6v | 0u/0e 8v | **Trouting (kept)** |
| **tps61235** | 0u/0e **10v 43.1** | 0u/0e 12v 39.9 | 2u/0e 8v | 0u/0e 10v 53.1 | **KRT (lost, by 2 vias)** |
| bq25622 | 2u/0e 15v | 2u/0e 16v | 2u/0e | 1u/0e | KRT (same) |
| **adp5052** | **0u/0e** 61v | **0u/0e** 62v 169.6 · 131 s | 3u/0e | 2u/16e | **Trouting (kept)** |
| **tps65263** | **1u/0e** 62v | **1u/0e** 67v 215.8 · 401 s | 2u/0e | 4u/3e | **Trouting (kept)** |
| tps546c23 | 2u/0e 29v · 613 s | 2u/0e 31v · 536 s | 2u/0e 24v | 0u/8e | FR (same) |

- **Wins kept:** adp5052, tps65263 and tps25810 (vias).
- **Win lost:** tps61235, where 12 vias against KRT's 10 hands it back to KRT. The 12-06 log was not kept, so which of the six dropped setups (via 13, 7, 15, 9, 12, 5) made the 10-via board is unknown.
- **No other `best` pick moves.**
- **Wall times fall:** 401 vs 440 s on tps65263, and 536 vs 613 s on tps546c23.
- **Caveat:** one rep each. Trouting's run-to-run variance is unmeasured, so the 1-2 via differences on the small boards may be noise.
- **Trade:** a graded board on the one large board (and a fab-clean one at 1800 s), against two vias on tps61235. `options={"tries": 10}` keeps the old behaviour for a caller with time to spare.

## Method

- **Inputs:** `~/silkroute-eval-data/router_bench_3283_pre/<board>/`, the same pre-route boards as the 12-06 record.
- **Command:** `scripts/router_bench.py run <boards> --engines ext:trouting --reuse-pre --timeout <T>`.
- **"Before" rows** ran from a control worktree at origin/main 7da3f84b1. **"`--tries 4`" rows** ran from this branch.
- **Bench lock:** every run held `/tmp/silkroute-router-bench-3283.lock`.
- **Trouting** `f8c9a95` from `.github/provision_trouting.py`, KiCad 10.0.4's Python 3.11.
- **FR / KRT / GridLess columns** are the 12-06 rows (`2026-12-06-3283-external-routers/`).

## Next

1. **Trouting's plane-layer segments on solar_charger** (374-413): find out whether they are real signal tracks through the planes, and whether `--plane-cost` needs to be higher or Trouting needs a hard keep-off.
2. **Three reps of `ext:trouting` on tps61235 and solar_charger,** to tell variance from the tries change.
3. **A budget-aware `tries`** if the tps61235 loss is real. The small boards finish all 10 setups in seconds, so a size heuristic (nets x cells) could keep 10 tries below a threshold.
