# SR-3283: external routers on the router bench (2026-12-06)

**Question.** Can any other open-source router help `autoroute`, and how should it plug in?

**Answer.**

- **Trouting** routes the corpus with zero net-new DRC errors on every board it finished. It wins the fab key outright on three boards (adp5052, tps65263, tps61235) against both Freerouting and KRT.
- **GridLess** is fast, but it adds DRC errors on six boards (adp5052, bq25622, tps61235, tps65263, tps546c23, solar_charger).
- **Topola** is not usable yet.
- **gEDA PCB's routers** (via pcb-rnd/route-rnd) lose to FR and KRT everywhere.

`autoroute` is now engine-agnostic (SR-3283), so Trouting, GridLess and Topola are `engine=` / `best_arms` values. Trouting joined `DEFAULT_BEST_ARMS` in the same PR (user decision 2026-12-07), installed by `.github/provision_trouting.py`.

Raw rows: `2026-12-06-3283-external-routers/`.

## Method

- **Same inputs as the nightly lane.** These are the pre-route boards the nightly `router_bench` cached on 2026-12-06 (`~/.runner-cache/router_bench/<board>-<hash>/<board>/pre.kicad_pcb`). Each external arm routed a copy.
- **FR and KRT columns are the nightly's own outputs** (`fr.rep0`, `krt_pin.rep0`) from the same inputs on the same day, re-read with the bench's census (`rows_nightly_fr_krt.jsonl`, `pcbrnd_bridge/nightly_rows.py`).
- **Grade: the bench's, unchanged.** Recipe pours, refill, `kicad-cli pcb drc` in place, pre-route violations subtracted. `u` = unconnected items; `e` = net-new error violations.
- **External arms:** `scripts/router_bench.py --engines ext:<name>` with a 900 s budget.
  - Trouting ran `--jobs 4`, `--max-minutes 12`, `--keep-tracks --no-suggest --plane-cost 1000`.
  - GridLess ran `--keep-existing --project <pro>`.
  - Topola ran `MultilayerAutoroute` at the DSN's own width and clearance.
- **Versions:** Topola `2d92f8d` (topola-cli 0.1.0), GridLess `22e9a10` (0.2.0), Trouting `f8c9a95`. KiCad 10.0.4's Python 3.11 provided `pcbnew` for Trouting.
- **Box:** load 6-36 from other sessions; wall times are indicative only.
- **One rep.** Trouting's run-to-run variance is unmeasured; it picks the best of 4 parallel setups.

## Result (10 boards)

| board | FR 2.5.0 | KRT | **Trouting** | GridLess | Topola | gEDA classic |
|---|---|---|---|---|---|---|
| ams1117 | 0u/0e | 0u/0e | 0u/0e · 5 s | 0u/0e · 0.0 s | 1u/0e | 0u/0e |
| lm2662 | 0u/0e | 0u/0e | 0u/0e · 5 s | 0u/0e | 0u/0e | 0u/0e |
| lmr33630 | 0u/0e | 0u/0e | 0u/0e · 6 s | 0u/0e | 1u/4e | 0u/0e |
| max38641 | 0u/0e | 0u/0e | 0u/0e · 5 s | 0u/0e | 0u/51e | 1u/0e |
| tps25810 | 0u/0e | 0u/0e | 0u/0e · 6 s | 0u/0e | 0u/40e | 0u/0e |
| tps61235 | 2u/0e | 0u/0e · 10v 53.1 mm | **0u/0e · 10v 43.1 mm** | 0u/3e | 2u/33e | 1u/3e |
| bq25622 | 2u/0e | **1u/0e** | 2u/0e · 21 s | 1u/5e | 0u/428e | 3u/0e |
| adp5052 | 3u/0e | 2u/16e | **0u/0e** · 158 s | 0u/1e | 37u/1e | 6u/1e |
| tps65263 | 2u/0e | 4u/3e | **1u/0e** · 440 s | 0u/32e | 30u/107e | 11u/2e |
| tps546c23 | **2u/0e** · 24v | 0u/8e | 2u/0e · 29v · 613 s | 0u/29e | 31u/167e | — |
| **total** | **11u / 0e** | **7u / 27e** | **5u / 0e** | **1u / 70e** | **103u / 831e** | (9 boards) 22u / 6e |

- **solar_charger** (115 parts, 4 layers):
  - FR: 121u / 16e (all `starved_thermal`).
  - KRT: 14u / 81e.
  - GridLess: 5u / 288e (199 `hole_clearance`, 10 shorts).
  - Topola: 138u / 313e.
  - Trouting: timed out at 900 s without writing a board.
- **Topola rows** are the rerun after the `_dsn_rule` clearance fix (`rows_topola_fixed_clearance.jsonl`). The first run, at a 200 µm clearance, was no better.

## Reading

- **Under `best`'s fab key (zero errors first, then unconnected, vias, track), Trouting would be the chosen arm on three boards:**
  - adp5052: 0u, against FR 3u;
  - tps65263: 1u, against FR 2u;
  - tps61235: ties KRT on 0u and 10 vias, and wins on 43 vs 53 mm of track.
- **Elsewhere it ties or loses:**
  - bq25622 goes to KRT (1u vs 2u);
  - tps546c23 goes to FR, on vias (24 vs 29).
- **Trouting's cost** is minutes on 4 cores on the 30+ part boards (158-613 s), against FR's 10-35 s.
- **Trouting's plane-layer tracks:** it laid 7 signal segments on a plane layer on adp5052, despite `--plane-cost 1000`. The new `plane_layers` report on the `.kicad_pcb` adapter counted them; KiCad's DRC does not flag them.
- **GridLess** honours netclass widths and is the fastest router measured (0.0-35 s). It necks tracks down to 0.127-0.19 mm and leaves clearance and short violations on the denser boards. It could be a draft router, not a fab arm.
- **Topola's** rubber-band output ignores clearance on most boards, even at the board's own rule. Its CLI is "work in progress" by its own README.
- **gEDA PCB (pcb-rnd 3.1.4 / route-rnd 0.9.2)** needs a KiCad 10 → KiCad 5 downgrade; even pcb-rnd 3.1.10 reads only KiCad 5 boards. The scratch bridge is in `pcbrnd_bridge/`.
  - Classic `autoroute`: 22u / 6e, about twice FR's track.
  - With one route style per netclass: 25u / 24e (it mis-spaces mixed widths).
  - `topo_crbs` / `topo_trbs`: hang past 300 s or leave nets open.
  - `horver`: shorts nets.
  - Not proposed as an engine. gEDA PCB's own toporouter is unpackaged and dead since 4.3.0 (2021).
- **Not measured:**
  - OrthoRoute: Manhattan lattice, needs KiCad IPC; its README reports 30 % routability on small boards.
  - C-PCB: no SES writer.
  - tscircuit's capacity-autorouter: needs a KiCad→SimpleRouteJson converter.
  - DeepPCB and Quilter: closed cloud services.

## Next

1. **Trouting's repeatability.** It is a default `best` arm on one rep. Three reps on the 10 boards would show its variance (it parallelises setups). Its price is known: up to about 10 minutes and 4 cores per `best` call where it is installed; on a box without it the arm is a free `unavailable` row.
2. **Trouting on solar_charger with a 1800 s+ budget.**
3. **Re-bench GridLess and Topola** when they release; both are weeks old.
