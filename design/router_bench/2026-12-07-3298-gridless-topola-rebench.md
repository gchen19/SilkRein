# SR-3298: GridLess and Topola re-benched at upstream HEAD (2026-12-07)

**Question.** Has either router changed since the 2026-12-06 bench (SR-3283, `2026-12-06-3283-external-routers.md`)? Has either one stopped adding DRC errors? Is either now a `best` candidate?

**Answer.**

- **Neither project has moved.** Upstream HEAD on 2026-12-07 is the same commit the 12-06 bench measured:
  - GridLess `22e9a10` (tag v0.2.0, `main`, 2026-11-23);
  - Topola `2d92f8d` (topola-cli 0.1.0, `develop`, 2026-12-01). Its only newer branch is `rewrite` (`08a6eff`, also 2026-12-01), which is not HEAD.

  So this run is a **repeat at the same commits**. It measures run-to-run variance, which the 12-06 record did not.
- **Adapter:** no change needed. Both CLIs ran unchanged.
- **GridLess is deterministic.** Every board gave the same copper (same vias, same track mm to 0.01). One count moved: tps61235 went from 3 to 2 `clearance` errors on identical copper, which is grading noise from the pour refill. It still adds errors on 5 of 10 boards plus solar_charger.
- **Topola is not deterministic.** Same commit, same input, and the errors moved a lot: tps61235 went from 33e to 363e, tps546c23 from 167e to 83e, lmr33630 from 1u/4e to 2u/2e. It still ignores clearance on most boards.
- **Verdicts (`best`'s fab key against FR/KRT/Trouting on 12-06):**
  - **GridLess: candidate, on one board.** On lm2662 it ties 0u/0e/2 vias and has the shortest track: 20.29 mm against FR's 23.0 mm. It keeps the netclass widths there (0.3-0.5 mm power tracks). It already met the bar on 12-06; that record did not apply the track tie-break.
  - **Topola: still not a `best` arm.** By the letter of the rule it also wins lm2662: 0u/0e, 2 vias, 22.4 mm against FR's 23.0 mm. That 0.6 mm (2.6 %) margin is within noise. It also routes every net at the DSN default 0.2 mm, under the 0.3-0.5 mm netclass widths, which KiCad's DRC does not check (min track is 0.127 mm). On top of that it is non-deterministic and adds errors on 7 of 11 boards.
  - `DEFAULT_BEST_ARMS` is unchanged. Whether a one-board, track-length win justifies GridLess's cost in `best` is a user decision (see "Reading").

Raw rows: `2026-12-07-3298-gridless-topola-rebench/rows.jsonl`.

## Method

- **Same inputs as 12-06:** `~/silkroute-eval-data/router_bench_3283_pre/<board>/` (pre-route board, project and baseline DRC), copied to a private work dir and run with `--reuse-pre`.
- **Builds:** clones at upstream HEAD, `cargo build --release`:
  - `~/.local/opt/gridless-src`;
  - `~/.local/opt/topola-src`. Its CLI is not a default workspace member, so it needs `-p topola-cli`, without `--locked`.

  `GRIDLESS_BIN` / `TOPOLA_BIN` pointed at `target/release/`.
- **Command:**

      router_bench.py run <11 boards> --engines ext:gridless,ext:topola --reuse-pre --work <dir> --out rows.jsonl --timeout 900

  The command ran under the box-wide bench flock. The adapter code is `main` at `3895520cc` (SR-3285).
- **Grade:** the bench's, unchanged from 12-06. Recipe pours, refill, `kicad-cli pcb drc` in place, pre-route violations subtracted. `u` = unconnected items; `e` = net-new error violations.
- **Box:** load 23-31 from other sessions. Wall times are 2-3× the 12-06 ones and indicative only.
- **One rep.** The 12-06 rows serve as rep 0, so each router has two reps.

## Result

12-06 → 12-07 (`u/e · vias · track mm`). For Topola the 12-06 values are the fixed-clearance rerun (`rows_topola_fixed_clearance.jsonl`). solar_charger was not in that rerun, so its 12-06 Topola row is from `rows_ext.jsonl`.

| board | GridLess 12-06 | GridLess 12-07 | Topola 12-06 | Topola 12-07 | best of FR/KRT/Trouting (12-06) |
|---|---|---|---|---|---|
| ams1117 | 0u/0e · 2v 15.80 | same | 1u/0e · 2v 11.41 | same | FR 0u/0e · 2v 14.21 |
| lm2662 | 0u/0e · 2v **20.29** | same | 0u/0e · 2v 22.40 | same | FR 0u/0e · 2v 23.00 |
| lmr33630 | 0u/0e · 23v 39.22 | same | 1u/4e · 17v 34.00 | 2u/2e · 15v 32.81 | FR 0u/0e · 15v 39.54 |
| max38641 | 0u/0e · 13v 11.80 | same | 0u/51e · 6v 26.97 | same | FR 0u/0e · 6v 21.70 |
| tps25810 | 0u/0e · 5v 36.76 | same | 0u/40e · 3v 29.83 | same | Trouting 0u/0e · 4v 27.24 |
| tps61235 | 0u/3e · 15v 74.72 | 0u/2e · same copper | 2u/33e · 7v 53.52 | 2u/363e · 8v 47.13 | Trouting 0u/0e · 10v 43.06 |
| bq25622 | 1u/5e · 24v 45.68 | same | 0u/428e · 17v 67.57 | 0u/425e · 15v 63.19 | KRT 1u/0e · 16v 41.86 |
| adp5052 | 0u/1e · 72v 153.03 | same | 37u/1e · 48v 37.12 | 36u/0e · 48v 29.28 | Trouting 0u/0e · 61v 172.79 |
| tps65263 | 0u/32e · 83v 317.13 | same | 30u/107e · 28v 99.55 | 31u/95e · 28v 72.68 | Trouting 1u/0e · 62v 217.30 |
| tps546c23 | 0u/29e · 36v 116.20 | same | 31u/167e · 7v 35.65 | 31u/83e · 7v 32.74 | FR 2u/0e · 24v 143.25 |
| **total (10)** | **1u / 70e** | **1u / 69e** | **103u / 831e** | **103u / 1059e** | — |
| solar_charger | 5u/288e · 236v | same | 138u/313e · 2v 686 mm | 138u/313e · 2v 654 mm | KRT 14u/81e (FR 121u/16e) |

**Error kinds on 12-07:**

- GridLess:
  - tps65263: 26 `clearance`, 4 `hole_clearance`, 1 `shorting_items`, 1 `copper_edge_clearance`.
  - tps546c23: 26 `clearance`, 2 `shorting_items`, 1 `solder_mask_bridge`.
  - solar_charger: 200 `hole_clearance`, 69 `clearance`, 10 `shorting_items`, 9 `starved_thermal`.
- Topola: almost all `clearance`, plus `track_width` (199 on solar_charger) and shorts on tps61235 and tps546c23.

**Route time (12-07, loaded box):**

- GridLess: 0.0-0.4 s on the five small boards, 4.6-104 s on the dense ones, 469 s on solar_charger.
- Topola: 1-64 s; 60 s on solar_charger.

## Reading

- **Fab key, board by board.** Zero net-new errors first, then `(unconnected, errors, vias, track mm)`. The FR/KRT/Trouting numbers are those in the 12-06 record.
  - **lm2662:** GridLess is first (0/0/2/20.29), then Topola (0/0/2/22.40), then FR (0/0/2/23.00).
  - **ams1117:** GridLess loses to FR on track (15.80 vs 14.21 mm).
  - **lmr33630, max38641, tps25810:** GridLess is clean but loses on vias (23 vs 15, 13 vs 6, 5 vs 4).
  - **Every other board:** both routers have net-new errors, and a clean FR/KRT/Trouting board exists (or KRT's 1u/0e on bq25622), so the veto drops them.
- **GridLess's lm2662 win is a real one.** It is reproducible (byte-identical copper in both reps) and 12 % shorter than FR. Every segment keeps its netclass width: GND/VOUT 0.4, N_CAPP/N_CAPM 0.5 and VIN 0.3 mm. It is still only a track tie-break on a 5-net, 2-via board.
- **What adding GridLess to `best` would cost:**
  - **Time:** about 0-1 s on small boards and up to about 100 s on dense ones (about 470 s on solar_charger), alongside FR's 10-35 s and Trouting's minutes.
  - **Risk:** the fab-key veto keeps its errored boards from winning while a clean arm exists. When every arm has errors, though, it competes on M5, where its low unconnected count (0u on boards where it shorts nets) would rank it first. On 12-06 that case only arises on solar_charger: GridLess 5u/288e would beat KRT 14u/81e and FR 121u/16e.

  That is the decision this record hands back. It is not taken here.
- **Topola, same commit, two reps:** the rows disagree by up to 11× in error count. Its rubber-band output depends on something that is not fixed between runs, probably hash-map iteration order. A bench of one rep cannot rank it.

## Next

- Re-bench when either project tags a release, or when Topola's `rewrite` branch lands on `develop`.
- If GridLess goes into `best`, guard the all-arms-errored case first: GridLess's shorts should not win on unconnected count alone. That is a fab-key question, not a GridLess one.
