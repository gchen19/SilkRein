# SR-2478: the whole-residual cooperative KRT finish on solar_charger — plane-layer copper and run-to-run variance

**2026-11-08.** Branch `fix/2478-…`, off `origin/main` @ `a7673dd8`, which includes SR-2480 (SR-2472, per-net fallback).

- Setup: Freerouting 2.5.0, JDK 25. KRT v0.22.1: the pin `518f1486` ("before"), and the fork commit `61b4f018` on `silkroute-0.22.1-2478` ("after", the pointer this branch bumps to).
- One Freerouting job on the box at a time. `pgrep -af 'java.*[f]reerouting'` was empty before every route.
- The box was shared with other sessions, at load 5 to 25. The load is given per run because it matters (see below).
- Raw rows and the drivers are in `2026-11-08-2478-coop-finish-variance/`.
- The offline runs use one saved Freerouting board: the SR-2430 arm A board after `neck_repair` (`pre_sha cffa1e4a05541ef5`). Its copper is identical to the board the end-to-end runs here handed to the finish (canonical sha `4ed1d7ffda8553d9`, 223 items).

## 1. Signal tracks on plane layers

### Root cause: KRT's stub layer swap ignores the FORBIDDEN layer cost

We hand KRT `--layers F.Cu In1.Cu In2.Cu B.Cu --layer-costs 1.0 -1 -1 1.0`. `-1` is KRT's documented FORBIDDEN cost: the layer is an obstacle and carries no routed copper. The A* search honours it. The stub layer swaps that run **before** routing do not read it:

- `layer_swap_optimization._assign_multipoint_net_per_cluster` runs a set cover over `config.layers`;
- `_collapse_multipoint_net_to_common_layer` ranks candidates over `config.layers`;
- `validate_single_swap` / `validate_swap` check geometry only.

Repro, about 8 s: route VBUS alone over the Freerouting board, with all other copper locked (`script_one.py.txt`, `vbus_alone_pin.krt.stdout`).

- Freerouting left two VBUS tracks on In2.Cu. That is legal: it is VBUS's own plane layer.
- KRT logs `Multi-point per-cluster: VBUS -> 2 layer(s) (1 stub(s) moved)` and `Applied 2 segment layer modifications`.
- The board comes back with **3 VBUS tracks, 42 mm, on the In1.Cu GND plane**. These are the same 3 tracks the SR-2472 runs shipped.

No flag of our invocation can fix this. `--no-stub-layer-swap` would turn every swap off, on every board. So the fix is in the fork:

- `validate_single_swap` / `validate_swap` refuse a forbidden destination. Every swap path goes through these two.
- The per-cluster cover and the common-layer collapse no longer offer a forbidden destination.
- Code: `stub_layer_switching.layer_is_forbidden`; test: `tests/test_2478_no_swap_onto_forbidden_layer.py`.
- KRT's own swap tests still pass: `test_multipoint_per_cluster_swap`, `test_multipoint_layer_swap`, `test_layer_swap_via_leak`, `test_bare_pad_via_fit`, `test_orangecrab_ext_pll_swap`, `test_stub_swap_foreign_pad`, `test_581_same_net_pad_via_clearance`.
- After the fix, the same VBUS-alone run routes all 11 pads with nothing on a plane layer (`vbus_alone_fixed.krt.stdout`).

**There is a second leak, which this fix does not close.** In the head end-to-end run below, `TPS61235P_SW` came back with 7 tracks on In2.Cu. It is a zone net, and on this board it was in the finish list. Its zone is not on In2.Cu, so on In2.Cu its tracks are signal copper. The KRT log of that run was not kept, so the step that laid them is not identified. Freerouting's board has no such copper. The backstop below caught it.

### The guard, on the batch path (and shared with the per-net path)

`finish_adoption.judge_finish_off_planes` wraps `judge_finish` and is used on both batch call sites:

- `autoroute(cooperative=True)`, which is the orchestrator;
- the standalone `cooperative_route`.

It works in three steps:

1. Before the finish is judged, every net it gave a signal track on a plane layer goes back to its Freerouting copper (`rollback_nets`).
2. The stripped board is what the DRC grades, so the verdict is a fresh DRC of exactly the copper that would ship.
3. After judging, the adopted board is checked once more. A board that still carries added plane-layer signal tracks is refused. This cannot fire unless something upstream changes.

The opt-in (`allow_plane_layer_routing`) and plane-less boards are judged exactly as before.

**Strip-and-regrade, not refuse.** On solar the offending copper is one or two nets out of about 60 closures. Refusing would throw away a 114 → 17 finish because of 7 tracks. Rolling back the whole net keeps the verdict honest: the board KiCad grades is the board that ships, with no partial dangling copper left from a cut track.

"Signal track" is the SR-1824 gate's definition, read through one function, `plane_layers.signal_tracks_added_by_net`: a track whose net is not one of that layer's own plane nets. The per-net fallback (SR-2472) now reads its refusals through the same function. One consequence: a net that taps **its own** plane layer is no longer refused per-net. SR-1824 never counted that copper as signal.

## 2. The variance

### Root cause A (the large one): the finish's net list hung on a 180 s wall clock

`krt_finish_residual` and `cooperative_route` classify the residual with `diagnose_routability` and **its default `timeout_s=180`**. On solar that probe needs about 280 s on this loaded box:

| probe budget | load | result |
|---|---|---|
| 180 s (main) | 12–14 | `KRT timed out after 180.0s`; no classification, so every residual net is finished |
| 1800 s | 12–14 | ok in 285.9 s; `placement_bound = ['BQ25622_CE']` |
| finish budget (head, 4 batch runs) | 14–22 | ok in 285.7, 278.3, 295.9, 276.8 s |

A probe that dies puts BQ25622_CE into the finish. That is a different KRT job, and a different board:

- raw finish 10–13 unconnected with the probe dead;
- raw finish 51 with it alive;
- the issue's 51 / 53 / 14 spread is these two populations.

On a quiet box the probe beats 180 s; under load it does not. The fix:

- both finish call sites hand the probe the finish's own budget (`timeout_s`: 600 by default, 1200 under `autoroute`);
- `classification["diagnosis"] = {ok, elapsed_s[, reason]}` is reported, as is `cooperative.diagnosis` on `autoroute`, so a dead probe is never silent.

### Root cause B (smaller, not removed): KiCad's DRC inside KRT's plane-finalize oracle

With the net list fixed, KRT itself is repeatable. Six KRT-only runs on the same board with the same net list all laid identical copper (`a6d9584a6a9b05be`, `ko_*.log`), and that copper also equals the SR-2472 offline finish of 2026-11-07:

- `PYTHONHASHSEED` 0, 0, 1 and unset;
- two runs with the board's copper blocks shuffled into a random order;
- four of them concurrent, at load 11–15.

Through the full backend, which adds the zone refill and KRT's own plane finalize, two runs of the same job can still differ. The KRT logs are identical up to `KiCad-oracle recheck: fetching exact fill islands`, and then one link routes differently. That oracle reads `kicad-cli pcb drc`'s `unconnected_items` and turns them into repair links, in report order and with KiCad's chosen anchor items. kicad-cli is not repeatable there: three DRCs of the same bytes gave the same counts, but different item anchors and a different order (`kicad_drc_repeat.txt`). This is the SR-2092 effect, one level down. The tractable lever would be a KiCad thread count of 1 for the oracle's kicad-cli. It was not reachable from the static kicad-cli build on this box, so it is not fixed here.

### Per-run table: the batch finish on the one saved Freerouting board

`raw` is the KRT board refilled and graded. `judged` is after the closure / net rollbacks (and, on head, after the plane strip). Errors are absolute counts; the Freerouting board has `starved_thermal` 14. `ships` is what `pcb_out` would carry.

| run | code / KRT | load | probe | raw u (errors) | judged u (errors) | verdict | ships u · vias · track | plane-layer signal tracks shipped |
|---|---|---|---|---|---|---|---|---|
| SR-2472 offline (11-07) | main / pin | 15–19 | timed out | 13 (hc 18, st 2) | 51 (st 24) | refused | 114 · 1 · 407.3 mm | 0 (the finish had In1 3) |
| before 1 | main / pin | 5.5 | ok | 51 (aw 2, hc 22, st 2) | 62 (st 14) | adopted | 62 · 221 · 1997.9 mm | **In1.Cu 1** |
| before 2 | main / pin | 5.3–8.2 | ok | identical copper to before 1 | 62 | adopted | 62 · 221 · 1997.9 mm | **In1.Cu 1** |
| before 3 | main / pin | 8.2–11.5 | ok | 51 (aw 2, hc 23, st 3) | 86 (st 22) | **refused** | 114 · 1 · 407.3 mm | 0 |
| before 4 | main / pin | 11.5–16.2 | ok | identical copper to before 3 | 86 | **refused** | 114 · 1 · 407.3 mm | 0 |
| after 1 | head / 61b4f018 | 14–18 | ok 285.7 s | 51 (aw 2, hc 24, st 2) | 66 (st 14) | adopted | 66 · 221 · 1991.9 mm | 0 |
| after 2 | head / 61b4f018 | 16–18 | ok 278.3 s | 51 | 66 (st 14) | adopted | 66 · 225 · 2051.6 mm | 0 |
| after 3 | head / 61b4f018 | 16–22 | ok 295.9 s | identical copper to after 2 | 66 (st 14) | adopted | 66 · 225 · 2051.6 mm | 0 |
| after 4 | head / 61b4f018 | 15–22 | ok 276.8 s | 51 | 66 (st 14) | adopted | 66 · 221 · 1991.5 mm | 0 |

Reading:

- **Before.** Even with the probe alive, the verdict flipped: 2 adopted and 2 refused, with the copper changing where root cause B forks the run. With the probe dead, as in every loaded run before today, the job is a different one again.
- **After.** 4 of 4 adopted at 66 unconnected, adding no DRC error over Freerouting's board, with no plane-layer track. The copper still varies (3 distinct boards, 221–225 vias, 1991–2052 mm): that is root cause B. The verdict, the unconnected count and the error census did not move.
- On head the plane guard had nothing to strip in these four runs. The KRT fix removed the VBUS swap, and TPS61235P_SW is not in this board's finish list: the saved board carries a zone fill that connects it, so it does not read open here. See the end-to-end section below.

## solar_charger end to end, `autoroute(cooperative=True)`, Freerouting 2.5.0 (`script_e2e.py.txt`)

| side | load | Freerouting board | probe | batch (raw → judged) | plane guard | shipped u / errors | vias | track | wall |
|---|---|---|---|---|---|---|---|---|---|
| main @ a7673dd8, KRT pin | 15–25 | `4ed1d7ff` (= the saved board) | timed out | 10 → 53, +19 `starved_thermal`, refused; then the SR-2472 per-net fallback: 53 tried, 30 adopted | — | **76** / `starved_thermal` 14 | 24 | 643.0 mm | 2397 s |
| head, KRT 61b4f018 | 14–25 | same | ok 273.5 s | 9 → 17, adopted, adds nothing | stripped TPS61235P_SW (7 tracks on In2.Cu) | **17** / `starved_thermal` 14 | 269 | 2619.3 mm | 1460 s |

- Both shipped boards have 0 signal tracks on plane layers.
- `starved_thermal` 14 is the Freerouting board's own count.
- The end-to-end finish list has 64 nets and the offline one 62. `list_unrouted_nets` runs DRC on the board's stored fill, and the end-to-end copy carries no fill, so +BATT and TPS61235P_SW read open there.

## SR-2117 bench, 10 boards, `autoroute(cooperative=True)` (`script_bench_one.py.txt` from SR-2472)

The comparison side is the SR-2472 bench's head rows: the code now on main (PR SR-2480), same pre boards, same jar, same KRT pin. tps65263 was re-checked on the final code there. Copper is compared as a sorted multiset of track and via blocks without uuids.

| board | main u/e · vias · mm | head u/e · vias · mm | copper |
|---|---|---|---|
| ams1117 | 0/0 · 2 · 9.75 | 0/0 · 2 · 9.75 | identical |
| lm2662 | 0/0 · 2 · 23.0 | 0/0 · 2 · 23.0 | identical |
| lmr33630 | 0/0 · 15 · 43.39 | 0/0 · 15 · 43.39 | identical |
| max38641 | 0/0 · 6 · 21.7 | 0/0 · 6 · 21.7 | identical |
| tps25810 | 0/0 · 6 · 28.62 | 0/0 · 6 · 28.62 | identical |
| tps61235 | 0/0 · 5 · 52.59 | 0/0 · 5 · 52.59 | identical |
| bq25622 | 1/0 · 13 · 65.81 | 1/0 · 13 · 65.81 | identical (the zone-fill polygon text differs, the copper does not) |
| adp5052 | 2/0 · 54 · 165.88 | 2/0 · 54 · 165.88 | identical |
| tps65263 | 1/0 · 64 · 335.84 | 1/0 · 64 · 335.84 | identical |
| tps546c23 | 1/0 · 26 · 153.74 | 1/0 · 26 · 153.74 | identical |
| **total** | **5u / 0e · 193 · 900.3 mm** | **5u / 0e · 193 · 900.3 mm** | |

## Not run

- **The gate train.** No schematic-writer file changed.
- **The full `@freerouting` suite.** Only the two tests on the cooperative path were run, serially.
- **A main-side re-run of the 10-board bench.** The comparison side is the SR-2472 rows of the same code.
- **KiCad single-thread DRC for root cause B.**
- **Repeated end-to-end solar runs.** There is one per side; the variance table is the offline batch.
