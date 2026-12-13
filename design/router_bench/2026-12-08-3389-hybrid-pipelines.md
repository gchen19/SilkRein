# SR-3389: hybrid router pipelines on the router bench (2026-12-08)

**Question.** `krt_then_fr` was the only two-stage arm. With Trouting and GridLess registered as engines (SR-3283), which other "router A routes, router B finishes around A's copper" pipelines are worth having? Does Trouting respect fixed copper? Should any pipeline join `DEFAULT_BEST_ARMS`?

**Answer.**

- **`trouting_then_krt` is the one pipeline that wins a board no single arm wins.** On tps65263 Trouting leaves VIN open (1u), and KRT, handed only VIN with all of Trouting's copper pinned, closes it in 3.5 s. The result is **0u / 0e with no plane cuts on 3 of 3 runs**. No arm has routed that board clean before: FR 2u, KRT 4u/3e, `krt_then_fr` 2u/3e, Trouting 1u.
- **It joins `DEFAULT_BEST_ARMS` after `trouting`, and costs almost nothing there.** Inside `best` it starts from the `trouting` arm's board instead of running Trouting a second time (`_route_arm`, `first_result`). So it adds one DRC plus a KRT finish on the boards Trouting leaves open (3.5-20 s here), and nothing on the others.
- **Trouting honours fixed copper.** In all 19 runs where Trouting finished another router's board, it kept 100 % of the locked copper (`first_copper_kept.all_kept`). It does not always keep its own distance from that copper: a few runs add a `hole_to_hole` against a locked via (see Next). It also uses that copper as connection points: it routes only what is missing (`trouting/board.py`, f8c9a95).
- **Every other pipeline is registered as an engine but stays out of the defaults:**
  - `fr_then_trouting` gave solar_charger's only fully clean board (0u / 0e / no plane cut) once. Its two reps gave 1u/1e/21 plane segments and 1u/5e/16 plane segments. The FR stage runs into its 450 s share on that board, so where it stops moves with box load.
  - `krt_then_trouting` beats FR on tps546c23 by one via (2u/0e/23v against 24v, 2 of 2 runs). That is a near tie on the tie-breaker.
  - `trouting_then_fr` closes nothing that Trouting leaves open.
  - `gridless_then_*` win only where GridLess alone is already clean (lm2662 track, tps25810 vias). Everywhere else they carry clearance or `hole_to_hole` errors.

Raw rows, the run log and the summariser: `2026-12-08-3389-hybrid-pipelines/`.

## Method

- **Inputs:** `~/silkroute-eval-data/router_bench_3283_pre/<board>/`, the 10 boards plus solar_charger, as in SR-3283/SR-3296/SR-3297/SR-3323/SR-3324. Each was copied to a private work dir and run with `--reuse-pre`.
- **Grade:** the bench's own, unchanged: recipe pours, refill, `kicad-cli pcb drc` in place, pre-route violations subtracted. `u` = unconnected items, `e` = net-new error violations.
  - `P<n>` = signal segments on a SR-1824 plane layer, computed post hoc on every routed board (`plane_segs.json`). Under `best` that is the SR-3323 plane veto.
- **Command:**

      router_bench.py run <11 boards> --engines <arms> --reuse-pre --timeout 900

  - Default arms: `fr`, `krt_pin`, `krt_then_fr`, `ext:trouting`.
  - The pipelines are new `router_bench.py` arms named after the engines. They run `engines.route_with_engine(engine=<pipeline>)` exactly as `autoroute` does, with the bench's FR closure and the pinned KRT.
- **Code:** a frozen copy of this branch, so the edits made while the bench ran did not reach it.
- **Versions:** Freerouting 2.5.0 (pinned jar, JDK 25), KRT 0.22.1 (pinned submodule), Trouting f8c9a95 through the SR-3323 planes shim, GridLess 22e9a10.
- **Box:** shared with other agents.
  - Load (1 min) was 9-92 over the runs: the Trouting run ended at 92 and the `hyb_fast` run started at 78 (`run_log.txt`). Wall times are indicative only.
  - The nightly openEMS solver was not running (`ci_solver_job`: free at every start).
  - Every run held `/tmp/silkroute-router-bench-3283.lock`; another agent's bench queued between runs.
- **Reps:** one rep per (board, arm), plus reps where a decision hinged:
  - `trouting_then_krt` on tps65263, x3;
  - `fr_then_trouting` on solar_charger, x3;
  - `krt_then_trouting` on tps546c23, x2.

## The pipeline (`autorouter/hybrid.py`)

1. **Stage A** routes the board with its engine and is graded (KiCad DRC; always, even under `verify=False`, because the next steps read it).
2. **Rip-up.** The copper stage A ADDED on every net named by a net-new DRC error is removed. The input's own copper (stamped escapes, return vias) is never touched.
3. If nothing is open and nothing was ripped, stage A's board is the result and stage B does not run (`first_complete_second_skipped`).
4. **Stage B** finishes around stage A's copper, locked:
   - FR: DSN `(type fix)`, the `krt_then_fr` mechanism and jar floor.
   - KRT: only the open nets are routed, everything else pinned.
   - Trouting: `--keep-tracks`.
5. The locks are released (SR-2106), and the board is graded against the caller's input.

**Budget:** stage B is promised 30 % of `timeout_s` (FR capped at 180 s, like `krt_then_fr`; 50 % for Trouting, for its SR-3324 headroom). Stage A gets the rest, and B runs on whatever A leaves. Under `best`, a pipeline whose first router already ran as an arm reuses that arm's board.

## Result: one rep, 900 s

`u/e [P] · vias track-mm · wall s`.

| board | FR | KRT | krt_then_fr | Trouting | fr→trouting | krt→trouting | gridless→fr | gridless→trouting | trouting→fr | **trouting→krt** |
|---|---|---|---|---|---|---|---|---|---|---|
| ams1117 | 0/0 · 2v 14.2 · 15 | 0/0 · 2v 14.2 · 8 | 0/0 · 2v 14.2 · 23 | 0/0 · 3v 13.3 · 8 | 0/0 · 2v 14.2 · 21 | 0/0 · 2v 14.2 · 28 | 0/0 · 2v 15.8 · 13 | 0/0 · 2v 15.8 · 13 | 0/0 · 3v 13.3 · 12 | 0/0 · 3v 13.3 · 13 |
| lm2662 | 0/0 · 2v 23.0 · 14 | 0/0 · 2v 23.2 · 8 | 0/0 · 2v 23.3 · 24 | 0/0 · 4v 17.4 · 8 | 0/0 · 2v 23.0 · 21 | 0/0 · 2v 23.2 · 26 | **0/0 · 2v 20.3** · 13 | **0/0 · 2v 20.3** · 13 | 0/0 · 4v 17.4 · 12 | 0/0 · 4v 17.4 · 12 |
| lmr33630 | **0/0 · 15v 39.5** · 16 | 0/0 · 15v 44.6 · 9 | 0/0 · 15v 45.3 · 25 | 0/0 · 15v 40.1 · 10 | 0/0 · 15v 39.5 · 22 | 0/0 · 15v 44.6 · 28 | 0/0 · 23v 39.2 · 14 | 0/0 · 23v 39.2 · 14 | 0/0 · 15v 40.1 · 12 | 0/0 · 15v 40.1 · 12 |
| max38641 | **0/0 · 6v 21.7** · 15 | 0/0 · 7v 36.4 · 8 | 0/0 · 7v 37.3 · 25 | 0/0 · 9v 14.0 · 10 | 0/0 · 6v 21.7 · 26 | 0/0 · 7v 36.4 · 25 | 0/0 · 13v 11.8 · 13 | 0/0 · 13v 11.8 · 14 | 0/0 · 9v 14.0 · 11 | 0/0 · 9v 14.0 · 11 |
| tps25810 | 0/0 · 6v 28.6 · 17 | 0/0 · 8v 25.1 · 9 | 0/0 · 8v 25.8 · 24 | 0/0 · 6v 21.1 · 9 | 0/0 · 6v 28.6 · 29 | 0/0 · 8v 25.1 · 22 | **0/0 · 5v 36.8** · 12 | **0/0 · 5v 36.8** · 13 | 0/0 · 6v 21.1 · 11 | 0/0 · 6v 21.1 · 11 |
| tps61235 | 2/0 · 8v · 22 | **0/0 · 10v 53.1** · 9 | 0/0 · 10v 53.4 · 27 | 0/0 · 12v 39.9 · 10 | 1/0 · 8v · 54 | 0/0 · 10v 53.1 · 24 | 2/3 · 54 | 0/1 · 29 | 0/0 · 12v 39.9 · 11 | 0/0 · 12v 39.9 · 11 |
| bq25622 | 2/0 · 12v · 22 | **1/0 · 16v** · 17 | 1/0 · 16v · 44 | 2/0 · 16v · 19 | 1/0 · 17v · 51 | 1/0 · 20v · 45 | 3/2 · 46 | 2/0 · 17v · 37 | 2/0 · 16v · 31 | 1/0 · 19v · 26 |
| adp5052 | 3/0 · 41 | 2/18 · 57 | 2/17 · 87 | **0/0 · 61v 169.1** · 135 | 1/0 · 126 | 0/1 · 157 | 0/1 · 59 | 0/1 · 59 | 0/0 · 61v 169.1 · 73 | 0/0 · 61v 169.1 · 92 |
| tps65263 | 2/0 · 47 | 4/3 · 38 | 2/3 · 79 | 1/0 · 66v · 677 | 2/0 · 140 | 5/0 · 129 | 6/7 · 198 | 0/1 · 208 | 1/0 · 66v · 536 | **0/0 · 66v 219.9** · 404 |
| tps546c23 | 2/0 · 24v 143.3 · 29 | 0/8 · 10 | 0/8 · 39 | 2/0 · 31v · 514 | 2/0 · 24v · 42 | **2/0 · 23v 158.6** · 155 | 8/8 · 49 | 2/1 · 223 | 2/0 · 31v · 283 | 1/4 · 269 |
| solar_charger | 121/16 · 586 | 16/82 · 540 | 14/82 · 586 | 0/0 P6 · 241v · 693 | **0/0 · 232v 2058** · 685 | 3/26 P5 · 617 | 102/19 · 438 | 0/0 P2 · 262v · 610 | 0/0 P7 · 242v · 400 | 0/0 P7 · 242v · 395 |

- Bold is the `best` pick over all ten arms: zero errors and no plane cut first, then `(u, e, vias, mm)`.
- Error kinds:
  - KRT arms: `hole_clearance` (adp5052 17-18, tps65263 3, tps546c23 8).
  - `gridless→fr`: `clearance`.
  - `gridless→trouting` and `krt→trouting`: `hole_to_hole` (1 per board, 25 on solar).
  - `trouting→krt` on tps546c23: 4 `hole_clearance`, KRT's known graze.

### Reps

| arm | board | runs | result |
|---|---|---|---|
| `trouting_then_krt` | tps65263 | 3 | **0u / 0e, no plane cut, every run** (66v 219.9 mm; 67v 227.7 mm twice). Wall 395-447 s |
| `fr_then_trouting` | solar_charger | 3 | 0u/0e/P0 232v · **1u/1e/P21** 259v · **1u/5e/P16** 239v. Stage A (FR, 450 s share) left 121 open every time, at a different point each time |
| `krt_then_trouting` | tps546c23 | 2 | 2u/0e/23v 158.6 mm, both runs |
| `ext:trouting` | solar_charger | 2 | 0u/0e, P6 then P7, 241-242v (deterministic up to one via) |

## Reading

**Where the second router helps is narrow.** In the 66 (pipeline, board) runs, stage B ran on 27. Every other run was finished by stage A, so the pipeline returned stage A's board.

- **`trouting_then_krt`** helps where Trouting leaves one or two nets open on a board that is otherwise clean.
  - tps65263: KRT closes VIN. Trouting's stage A was the same board it gives as an arm (66v 213.08 mm in all three cases where B ran), so the win is KRT's finish.
  - bq25622: KRT closes one of SCL/VBUS, giving 1u/0e/19v. That ties KRT alone on opens and loses on vias.
  - tps546c23: KRT closes one of ADDR0/PMB_CLK with 4 `hole_clearance` grazes (1u/4e), so the fab veto drops it.
- **`trouting_then_fr`** never closes Trouting's residual. FR, around Trouting's locked copper, finds no path for the same nets.
- **`fr_then_trouting` and `krt_then_trouting`** help FR's or KRT's partial board (tps61235 2→1u, bq25622 2→1u, adp5052 3→1u for FR), but never past what Trouting alone does. The one exception is solar_charger, where FR's copper keeps Trouting off the planes:
  - On the first run that gave 0u/0e with no plane cut. That is the only fully clean solar_charger board this bench has seen; Trouting alone lays 6-7 signal segments on In1.
  - It did not repeat. FR's stage A is cut by its budget on that board, and where it stops moves with load. The other two runs carried 16-21 plane segments and 1-5 errors.
  - Not a default. It is worth a follow-up: an uncut FR stage, at a larger `timeout_s` or with the FR stage reused from `best`'s FR arm.
- **`krt_then_trouting`:** when KRT's stage A has `hole_clearance` grazes, the rip-up takes those nets off and Trouting reroutes them (tps546c23 0u/8e → 2u/0e/23v, adp5052 2u/18e → 0u/1e). That is a cleaner board than KRT's, but on tps546c23 it is only one via better than FR, and FR is already the pick there.
- **`gridless_then_*`:**
  - Where GridLess's own board is clean, it wins on track or vias (lm2662, tps25810) and costs nothing (0.0-0.3 s). Those are wins for GridLess as an arm, not for the pipeline.
  - Where it is not clean, ripping the error nets leaves a skeleton that FR or Trouting cannot finish without new errors. `hole_to_hole` against GridLess's locked vias recurs on four boards, and one GridLess via is re-netted by the refill (`run_log.txt`).
  - `gridless_then_trouting` on tps65263 (0u/1e) comes closest.
  - A per-net mix that keeps only GridLess's clean nets is what these two arms already are: the rip-up removes every net that has an error.

## Recommendation

| pipeline | when to use it |
|---|---|
| **`trouting_then_krt`** | **Default `best` arm (after `trouting`).** Boards where Trouting leaves one or two nets open: the mid-size switchers (tps65263). Under `best` it costs only the KRT finish |
| `fr_then_trouting` | Large mixed boards where Trouting alone cuts the planes (solar_charger) and FR gets enough time to finish its own pass. Not repeatable at 900 s; opt-in via `best_arms` |
| `krt_then_trouting` | Boards where KRT's only defect is `hole_clearance` grazes (tps546c23, adp5052): it trades KRT's errors for a few open nets. Opt-in |
| `trouting_then_fr` | No board found. Registered for completeness; FR closes nothing Trouting leaves |
| `gridless_then_fr`, `gridless_then_trouting` | Fast drafts. They win only where GridLess alone is clean; elsewhere errors remain. Opt-in |

**`DEFAULT_BEST_ARMS` becomes `("freerouting", "krt", "krt_then_fr", "trouting", "trouting_then_krt")`.**

- **What it adds:** tps65263 goes from Trouting's 1u to the first 0u / 0e board (3/3 runs).
- **What it costs:** inside `best` the arm finishes the `trouting` arm's board, so it adds a DRC on every board and a KRT finish (3.5-20 s) on the three boards Trouting leaves open.
- **What it cannot change:** no other `best` pick moves (Bold column above), because an added arm can only change the pick when it beats every other arm's key.
- **Caveat:** the reuse path was not run through the router bench. Its stage A is the `trouting` arm's board at the full `timeout_s`, where the bench's stage A had 630 s. On the three boards where stage B ran, the two boards were identical (vias and mm). An end-to-end check of `best` with the reuse (`bestcheck.py` / `bestcheck.log`: tps65263, `best_arms=("trouting", "trouting_then_krt")`, 900 s, graded by `grade_routed`) picked `trouting_then_krt`. It ran Trouting once (694 s, 1u/0e) and added 13 s for the KRT finish and its grade, for 0u/0e/67v.

`best`'s wall time stays dominated by Trouting (up to ~11 min at 900 s on the largest boards) and by FR/KRT on solar_charger.

## Next

1. **`fr_then_trouting` with the FR stage taken from `best`'s FR arm** (the same reuse as `trouting_then_krt`). On solar_charger that hands Trouting FR's full-budget board, which may make the one clean run repeatable.
2. **The `hole_to_hole` that Trouting adds against foreign locked vias** (gridless→trouting x4, krt→trouting on solar x25). Trouting reads a locked via's hole clearance but evidently not hole-to-hole.
3. **Arcs are not locked.** `lock_routed_copper` locks segments and vias only. GridLess's arcs therefore reach an FR finish unlocked.
