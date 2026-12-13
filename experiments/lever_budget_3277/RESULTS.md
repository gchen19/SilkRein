# SR-3277 — `lever_budget_seconds`: predicted against measured seconds per pass

Measured 2026-12-06 on the 12-core / 24-thread box. The box was busy throughout:
1-minute load 7-10 for the first two cases, 15-40 for the rest (two gate trains ran
beside the replay), and it is beside every row. A loaded CPU second buys less here, so
CPU seconds stretch with load as wall seconds do; nothing below is a quiet-box figure.

`replay_budget.py` replays the seven chains SR-3260 cut out of the paid panel
(`cases/`, 16 builds) in one fresh process per chain and times every
`_build_candidate` call. `report.py` prints the table. `baseline_probe.py` times only
the baseline pass. `results/main` is `origin/main` @ eb2b422b1 (a control worktree);
`results/fix*` is this branch.

## The overrun, before (main)

`usb_hs_si` build #3, 21 parts, 106 connected pins, `lever_budget_seconds=120`, load
9.8 → 7.3:

| | |
|---|---|
| price per pass (part-count model) | 12.3 s |
| candidates bought | 9 |
| measured per pass | 53.1, 52.6, 32.4, 34.6, 45.6, 19.2, 13.0, 35.8, 35.6 s (mean 35.8 s; the baseline is the first) |
| search | 322 s |
| whole build | 421 s (342 s and 492 s in SR-3260's two runs, 484 s in the panel) |
| selected | `{}` |

## The same build, after (this branch)

| run | budget | load 1 min | baseline pass | candidates run | search | whole build | `lever_selection` | sheet |
|---|---|---|---|---|---|---|---|---|
| `fix` | 120 s | 40 → 61 | 83.8 s | 1 (the baseline) | 84 s | 305 s | `ran: false`, `budget_too_small` | same bytes as main |
| `fix2` | 120 s | 20 → 16 | 66.6 s | 1 (the baseline) | 67 s | 228 s | `ran: false`, `budget_too_small` | same bytes as main |
| `fix_budget300` | 300 s | 14 → 23 | 52.8 s | 8 | 288 s | 450 s | `ran: true`, `budget_exhausted` / `budget_spent`, combo `{}` | same bytes as main |

At the load this box had, one pass of the sheet cost 53-84 s, so 120 s does not cover
the baseline and one candidate more: the search is not run and the result says "The
plain build took 67 s, and one candidate more is estimated at 67 s, which does not fit
the 120 s budget. The plain build was emitted; a budget of about 134 s buys the first
candidate." At SR-3260's quieter 27 s a pass the same code runs 4 candidates in 109 s
(the stubbed-clock regression test). With 300 s the search ran 8 candidates and
stopped 12 s inside the budget. (`fix_budget300` was recorded before
`candidates_afforded` was redefined as "run plus what the seconds left still buy"; it
reads 5 in that file and would read 8 now.)

The whole build is longer than the search: the baseline candidate is not the emitted
build, so after the search the selected combo is built once more and once again for
the ship repair (62 s + 63 s in `fix2`). The budget does not cover those two passes.

## Bytes with no budget

The five replayed builds that set no budget and were run on both trees wrote the same
`.kicad_sch` (sha-256 prefix): `usb_hs_si` #0 `ccdeb9d3a2f22beb`, #1
`ccdeb9d3a2f22beb`, #2 `86ec48b5a1d1b899`, `ne555_pwm_tht` #0 `87c58ec58f31cdf5`
(42 pipeline passes on both). The budgeted #3 is `59cba6052f15afc7` on main and in
all three runs of this branch.

## Predicted against measured, per sheet (main)

*old price* is `selection.estimated_pass_seconds(parts)`; *pin model* is
`lever_budget.prior_pass_seconds(pins)`, the price before any pass has run;
*baseline* is the measured first pass, which is the price afterwards. A multi-sheet
build has one row per sub-sheet.

| case #build | sheet parts, pins | load 1 min | old price s | pin model s | baseline s | pin model / baseline | later plain passes: n, median s, min-max s | slowest plain / baseline | orient passes: n, median s, priced s |
|---|---|---|---|---|---|---|---|---|---|
| ne555_pwm_tht #0 | 9, 27 | 7.33→9.51 | 1.0 | 1.7 | 1.0 | 1.78 | 18, 0.8, 0.5-1.1 | 1.16 | 4, 2.6, 20 |
| connector_constrained #0 | 10, 46 | 9.79→18.73 | 1.4 | 6.5 | 3.7 | 1.75 | 6, 2.3, 2.2-3.2 | 0.87 | – |
| connector_constrained #1 | 11, 48 | 18.73→16.10 | 1.8 | 7.2 | 7.4 | 0.97 | 11, 6.6, 4.4-7.9 | 1.07 | 4, 18.5, 185 |
| connector_elicited #0 | 9, 45 | 39.01→24.84 | 1.0 | 6.1 | 4.6 | 1.33 | 13, 6.0, 5.4-7.9 | 1.71 | 5, 9.6, 97 |
| connector_elicited #1 | 11, 49 | 24.84→19.77 | 1.8 | 7.6 | 4.4 | 1.71 | 13, 4.7, 3.8-6.7 | 1.52 | 5, 4.0, 110 |
| buck_5v_2a #0 | 17, 42 | 19.71→14.66 | 6.6 | 5.1 | 7.9 | 0.65 | 16, 6.2, 2.5-9.4 | 1.20 | 5, 32.4, 299 |
| respin_change_request #0 | 9, 43 | 15.85→24.18 | 1.0 | 5.5 | 3.4 | 1.60 | 13, 2.5, 1.6-3.6 | 1.06 | 1, 8.8, 72 |
| respin_change_request #1 | 10, 45 | 24.18→36.45 | 1.4 | 6.1 | 7.6 | 0.81 | 13, 7.2, 5.7-10.4 | 1.37 | 2, 33.6, 174 |
| respin_change_request #2 | 10, 45 | 36.45→24.60 | 1.4 | 6.1 | 8.2 | 0.74 | 5, 7.0, 6.5-8.2 | 0.99 | – |
| usb_hs_si #0 | 20, 104 | 6.66→6.93 | 10.7 | 49.6 | no search (emitted pass 55.9 s) | – | – | – | – |
| usb_hs_si #1 | 20, 104 | 6.93→10.22 | 10.7 | 49.6 | no search (emitted pass 60.9 s) | – | – | – | – |
| usb_hs_si #2 | 20, 104 | 10.22→9.84 | 10.7 | 49.6 | no search (emitted pass 60.0 s) | – | – | – | – |
| usb_hs_si #3 | 21, 106 | 9.84→7.33 | 12.3 | 52.1 | 53.1 | 0.98 | 8, 35.1, 13.0-52.6 | 0.99 | – |
| soc_bringup_straps #0 | 11, 34 | 24.60→25.87 | 1.8 | 3.0 | 4.7 | 0.65 | 9, 3.7, 2.5-4.7 | 1.01 | 3, 4.9, 116 |
| soc_bringup_straps #0 | 8, 19 | 24.60→25.87 | 0.7 | 0.7 | 0.8 | 0.91 | 7, 0.7, 0.6-0.8 | 1.00 | 2, 0.1, 14 |
| soc_bringup_straps #0 | 4, 10 | 24.60→25.87 | 0.1 | 0.2 | 0.6 | 0.35 | 5, 0.7, 0.6-0.8 | 1.32 | – |
| soc_bringup_straps #0 | 4, 25 | 24.60→25.87 | 0.1 | 1.4 | 0.6 | 2.36 | 10, 0.6, 0.4-0.8 | 1.36 | 4, 0.1, 5 |
| soc_bringup_straps #0 | 4, 17 | 24.60→25.87 | 0.1 | 0.5 | 1.8 | 0.30 | 4, 1.3, 1.2-1.3 | 0.73 | 3, 1.4, 16 |
| soc_bringup_straps #0 | 3, 7 | 24.60→25.87 | 0.0 | 0.2 | 0.3 | 0.69 | 5, 0.3, 0.2-0.3 | 1.20 | – |
| soc_bringup_straps #1 | 11, 34 | 25.87→31.54 | 1.8 | 3.0 | 4.4 | 0.70 | 9, 3.8, 2.7-4.7 | 1.09 | 3, 4.4, 109 |
| soc_bringup_straps #1 | 8, 19 | 25.87→31.54 | 0.7 | 0.7 | 0.8 | 0.90 | 7, 0.8, 0.8-0.8 | 1.03 | 2, 0.2, 14 |
| soc_bringup_straps #1 | 4, 10 | 25.87→31.54 | 0.1 | 0.2 | 0.7 | 0.28 | 5, 0.7, 0.6-0.9 | 1.20 | – |
| soc_bringup_straps #1 | 4, 25 | 25.87→31.54 | 0.1 | 1.4 | 0.5 | 2.61 | 11, 0.7, 0.6-0.9 | 1.59 | 5, 0.1, 5 |
| soc_bringup_straps #1 | 4, 17 | 25.87→31.54 | 0.1 | 0.5 | 1.3 | 0.43 | 4, 1.3, 1.2-1.4 | 1.08 | 3, 2.3, 11 |
| soc_bringup_straps #1 | 3, 7 | 25.87→31.54 | 0.0 | 0.2 | 0.4 | 0.53 | 5, 0.4, 0.4-0.4 | 1.03 | – |
| soc_bringup_straps #2 | 11, 34 | 31.54→39.01 | 1.8 | 3.0 | 4.2 | 0.72 | 6, 3.6, 2.9-4.3 | 1.03 | – |
| soc_bringup_straps #2 | 8, 19 | 31.54→39.01 | 0.7 | 0.7 | 0.9 | 0.80 | 7, 1.0, 0.8-1.1 | 1.27 | 3, 0.2, 16 |
| soc_bringup_straps #2 | 4, 10 | 31.54→39.01 | 0.1 | 0.2 | 0.6 | 0.31 | 5, 0.6, 0.6-0.6 | 0.98 | – |
| soc_bringup_straps #2 | 4, 25 | 31.54→39.01 | 0.1 | 1.4 | 0.6 | 2.37 | 10, 0.9, 0.6-1.0 | 1.73 | 4, 0.1, 5 |
| soc_bringup_straps #2 | 4, 17 | 31.54→39.01 | 0.1 | 0.5 | 1.3 | 0.41 | 4, 1.3, 1.3-1.5 | 1.13 | 3, 3.1, 12 |
| soc_bringup_straps #2 | 3, 7 | 31.54→39.01 | 0.0 | 0.2 | 0.4 | 0.50 | 8, 0.4, 0.4-0.6 | 1.47 | 2, 0.5, 3 |

pin model / measured baseline over 28 sheets: median 0.77, range 0.28-2.61
sheets whose baseline is 5 s or more (5): median 0.81, range 0.65-0.98

Reading it:

* **Baseline as the price.** The slowest later plain pass is 0.73 to 1.73 times the
  baseline (median 1.1). The budget prices at the slowest plain pass measured so far,
  so a slow later pass raises the price for the rest of the search.
* **Pin model.** On the sheets where a pass is 5 s or more it is 0.65 to 0.98 of the
  measured baseline, at load 10-36. The old price is 0.17 to 0.84 of it on the same
  sheets (0.23 on the panel sheet). Under 5 s the pin model is off by up to 3x either
  way, on passes of about a second.
* **Orient candidates** are still priced by SR-816's part-count multiple of a plain
  pass and are over-priced on every sheet here (2.6 s measured against 20 s priced on
  the 555, 32 s against 299 s on the buck). Not changed by this PR.
* `usb_hs_si` #0-#2 are over the pin gate and set no budget: one emitted pass, no
  search.
