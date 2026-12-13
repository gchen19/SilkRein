# SR-3324: Trouting's budget on solar_charger at 600 s and 750 s (2026-12-07)

**Question.** `autoroute` defaults to `timeout_s=600`, which reaches Trouting as `--max-minutes 8`. Trouting writes its board only at the very end, saves nothing when killed, and overran its own limit by ~90 s at 900 s (SR-3297 record, `2026-12-07-3297-trouting-solar-charger.md`). Does 600 s (or 750 s) give a board on solar_charger? How does `best` hand out the budget, and what does an arm killed at its deadline leave behind?

**Answer.**

- **600 s gives a board on solar_charger even before the fix: 0u / 2e** (`hole_to_hole` x2), written at 547 s. That is 53 s before the kill, under load 19-27. **750 s gives 0u / 0e** at 667 s, 83 s to spare.
- **The margin is the problem, not the result.** Trouting overran its own `--max-minutes` by **67 s** in both runs. It reads its clock only between negotiation rounds, and each round takes 1-2 min here. The plain 80 % rule leaves 120 s at 600 s, which is about one overrun. A busier box, or a board with slower rounds, would push the write past the kill and lose the arm's whole board.
- **The fix:** `--max-minutes` now always leaves at least **180 s** before the kill (`RouterSpec.deadline_headroom_s`, which Trouting declares). It changes nothing at 900 s and above: 600 s becomes 7 min (was 8) and 750 s becomes 9 min (was 10).
- **With the fix, both budgets still give a fully connected board, now with 2-3x the slack.** 600 s gives **0u / 0e** at 454 s (146 s to spare); 750 s gives **0u / 2e** at 552 s (198 s to spare).
- **A size-aware default `timeout_s` is not needed.** 600 s gives a routed board on the largest board we have. The `router_backends` docstring now carries the advice: 600 s for a routed board, 1800 s for a fab-clean one on a board this size. (`autoroute`'s own docstring is frozen by the SR-2196 ratchet.)
- **Caveat: SR-3338 (SR-3323) was not in these runs.** That PR, not yet merged, runs Trouting through a shim that prices In1/In2 as planes. With it, solar_charger converged in 444 s. Every row above is without the shim except the one marked below. On SR-3338's branch, 600 s gave **0u / 0e at 411 s**: it finished 69 s *before* its own 8-minute limit, so there was no overrun at all. The shim makes the 600 s default comfortable on this board; the headroom still guards the boards that run to their limit.

Raw rows and Trouting's timestamped logs: `2026-12-07-3324-trouting-budget/`.

## How `best` budgets an arm, and what a killed arm leaves

Read from `autorouter/engines.py::_route_best` and `autorouter/external.py`.

- **Arms run one after another, and each non-KRT arm gets the whole `timeout_s`** (`rule: "full timeout_s"` in `arm_budgets`). Only the KRT arms are cut, by `krt_arm_budget` (SR-2186). The default arms are `freerouting`, `krt`, `krt_then_fr` and `trouting`, so a `best` run with them can take up to about 4 x `timeout_s` of wall time.
- **A killed external arm leaves nothing behind.** `run_router` kills the whole process group with SIGKILL at `timeout_s`. Trouting has no signal handler and writes nothing until its last setup is done, so the arm becomes a census row (`stage: "timed_out"`, `ok: false`) and `select_best` never sees a board from it. That is why the fix moves Trouting's own deadline rather than our kill: the budget is the caller's contract, and the other arms are waiting.

## Where the overrun comes from

From Trouting `f8c9a95` `trouting/cli.py` / `router.py`, and the timestamped logs here:

1. `--max-minutes M` starts counting after the board dump, at about 3-6 s.
2. Each setup gets `max(60 s, 0.9 x time left)`, but checks the clock only after a whole negotiation round. Round 1 on solar_charger takes 108-194 s; later rounds take 60-80 s, longer under load.
3. Then come the endgame, thermal spokes and stitching, the apply, KiCad's DRC and the write: another 5-20 s.

| run | `--max-minutes` | setups' limit (0.9 M) | slowest setup ends | written | past M | spare before kill |
|---|---|---|---|---|---|---|
| 600 s, before | 8 (480 s) | 432 s | 541 s | 547 s | +67 s | **53 s** |
| 750 s, before | 10 (600 s) | 540 s | 660 s | 667 s | +67 s | 83 s |
| 900 s, SR-3297 | 12 (720 s) | 648 s | ~800 s | 810 s | +90 s | 90 s |
| **600 s, fix** | **7 (420 s)** | 378 s | 449 s | 454 s | +34 s | **146 s** |
| **750 s, fix** | **9 (540 s)** | 486 s | 547 s | 552 s | +12 s | **198 s** |

The overrun is about one round plus 10-20 s. It ran up to 106 s past the setups' own limit (base 600 s). The fixed 180 s headroom is the slack that left 90 s to spare at 900 s, now applied to every smaller budget.

## Result: solar_charger

Bench grade, unchanged: recipe pours, refill, KiCad DRC in place, pre-route violations subtracted. `u` = unconnected items, `e` = net-new error violations. One rep each. The load average is shown because wall times move with it.

| arm | budget | `--max-minutes` | result | vias | track mm | wall | load (1 min) |
|---|---|---|---|---|---|---|---|
| Trouting, before (origin/main c89bd34f) | 600 s | 8 | **0u / 2e** (`hole_to_hole` x2) | 311 | 1744 | 547 s | 19-27 |
| Trouting, before | 750 s | 10 | **0u / 0e** | 316 | 1736 | 667 s | 27-56 |
| **Trouting, headroom fix** | 600 s | 7 | **0u / 0e** | 330 | 1816 | 454 s | ~22 |
| **Trouting, headroom fix** | 750 s | 9 | **0u / 2e** (`hole_to_hole` x2) | 311 | 1744 | 552 s | ~20 |
| Trouting + SR-3338 planes shim (no headroom fix) | 600 s | 8 | **0u / 0e**, 7 plane-layer segments | 242 | 1936 | 411 s | ~21 |
| Trouting, `--tries 4` (SR-3297) | 900 s | 12 | 0u / 1e (`starved_thermal`) | 350 | 1852 | 810 s | 24-31 |
| Trouting, `--tries 4` (SR-3297) | 1800 s | 24 | 0u / 0e | 323 | 1756 | 1427 s | 24-31 |

- **Every run is fully connected.** The error count swings between 0 and 2 with no pattern by budget. The 600 s "before" board and the 750 s "fix" board are identical: setup via 10, 6 rounds, 311 vias, 1743.91 mm, the same two `hole_to_hole`. So which setup wins, and after how many rounds, depends on the box's speed during the run. The fix did not cause the grade difference, and one rep cannot tell 0e from 2e.
- **What the fix buys is the margin column, not the grade.** The board is written 2-3x further from the kill. The cost is 1 minute less routing at 600 s and 750 s, which did not lose connectivity on this board.
- **Under `best`,** Trouting at 600 s is fully connected either way. FR leaves 121 unconnected and KRT 14 (SR-3297 record), so Trouting stays the chosen arm. The risk the fix removes is the case where the write lands after the kill and the arm drops out entirely.

## Fix

`autorouter/external.py`:

- `RouterSpec.deadline_headroom_s` (default 0; a `$SILKROUTE_ROUTERS` JSON spec can declare it too) is the part of the budget that `{minutes}` always leaves unused.
- `_minutes(timeout_s, headroom_s)` = `max(1, floor(min(0.8 x T, T - headroom) / 60))`. The 80 % rule stays, and the headroom only bites where 20 % < headroom. The router still gets one minute on a budget smaller than the headroom.
- The built-in Trouting spec declares `deadline_headroom_s=180.0`.
- The adapter's stats carry `deadline`: `{timeout_s, router_minutes, headroom_s, spare_s, tight}`. `tight` flags an explicit `options["minutes"]` that eats the headroom.
- The `router_backends` docstring states the rule and the budget advice.

Hermetic tests are in `tests/test_external_routers_3283.py`:

- the `_minutes` table at 60 s to 3600 s;
- the Trouting spec's headroom and the `deadline` stats;
- a JSON spec declaring its headroom;
- the adapter deriving `{minutes}` from the spec;
- a fake router on a 100x-scaled clock that overruns its own limit by "200 s". It is killed with no board under the plain 80 % rule, and writes its board when the headroom covers the overrun.

## Method

- **Inputs:** `~/silkroute-eval-data/router_bench_3283_pre/solar_charger/`, copied to a scratch work dir. This is the same pre-route board as the SR-3283 and SR-3297 records (`pre_sha 32dccf7393bd388e`).
- **Command:** `scripts/router_bench.py run solar_charger --engines ext:trouting --reuse-pre --timeout <T>`, under `flock /tmp/silkroute-router-bench-3283.lock`.
- **"Before" rows:** 600 s ran from this branch before the change (= origin/main c89bd34f). 750 s ran from a detached control worktree at c89bd34f. **"Fix" rows** ran from this branch.
- **Timing:** `$TROUTING` pointed at `trouting_tee.py` (in the raw folder). It runs the real `trouting.py` through its launcher and timestamps every line, which is where the timeline columns come from. It changes nothing Trouting sees.
- **The SR-3338 row** ran from a detached worktree at `origin/fix/3323-routing-trouting-routes-374-413-signal` (d5f6977e). That branch has no headroom fix (`--max-minutes 8`) and was run without the tee, because its shim runs `{exe}` itself.
- **Load:** the box was shared, with other agents' benches and tests running, at load 18-56. The SR-3297 runs were at 24-31.
- **Trouting** `f8c9a95` from `.github/provision_trouting.py`, KiCad 10.0.4's Python 3.11.

## Next

1. **Re-measure the margin once SR-3338 lands.** The planes shim converges sooner (411 s at 600 s here, 444 s in SR-3323's runs), so solar_charger may stop running to its limit at all. Both PRs edit `external.py`'s Trouting spec, so whichever lands second rebases (a textual conflict only: the shim changes the argv, and this PR adds `deadline_headroom_s`).
2. **Three reps per budget** would show whether 0e vs 2e at 600-750 s is anything but run-to-run variance (SR-3296 measures Trouting's variance).
