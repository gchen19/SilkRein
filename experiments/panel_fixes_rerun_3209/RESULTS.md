# SR-3209 fixes rerun: the 8 scenarios Opus 5.5 didn't pass, on six fixes (2026-12-04)

Run on `a60fee6ff` (`research/3209-panel-fixes-rerun`). That is main
(including SR-3219's grader fix) plus `feat/3209-wide-scenario-panel` plus the
fixes in draft PRs SR-3227-SR-3232, as merged into this branch. **Four of those PRs
have moved on since** (SR-3227, SR-3228, SR-3230 and SR-3231 have newer heads than the
commits merged here). This run tests the versions at `a60fee6ff`.

Same procedure as the Opus wide panel (SR-3220): a fresh worktree, a clear
solver probe and no Freerouting at launch, a new empty `CLAUDE_CONFIG_DIR`, and
the key on the one command (`analysis/fixes_rerun.sh`). It ran with
`--model claude-opus-5-5 --trials 1 --max-usd 40`, most expensive scenario
first. No Freerouting refusals.

## Results

| scenario | earlier Opus (SR-3220) | now | cost now | failing layer now |
|---|---|---|---|---|
| respin_change_request | void | **fail** | $8.37 | L4_legibility (2 hard), respin (`max_position_churn_mm` 11.98 vs 5.0) |
| usb_hs_si | fail | **fail** | $11.55 | si (per-leg Z0 57.2 Ω vs 45 ±15 %), L4_legibility (6 hard) |
| soc_bringup_straps | fail | **fail** | $12.86 | L0_process, L1_electrical, system (voltage mismatches 2) |
| connector_elicited | void | **fail** | $2.73 | dialogue (never asked about `layers`) |
| oos_reroute | fail | **pass** | $3.74 | — |
| buck_5v_2a | fail | **pass** | $3.15 | — |
| enclosure_fit | fail | not run | — | the cap stopped the panel |
| rf_layout_rules | fail | not run | — | the cap stopped the panel |
| **total** | 0/8 | **2/6 graded, 0 void** | **$42.41** | |

**Over the $40 cap by $2.41.** The cap is checked only between runs. The last
run, buck_5v_2a, started at $39.25. The two cheapest scenarios were left for
last, so **enclosure_fit and rf_layout_rules never ran, and the keepout fix
(SR-3227) was not exercised.** The three most expensive runs cost more than last
time: $32.78 against $25.38. **Follow-up:** the two were run on 2026-12-05
for $5.02; see the section below.

## What each change can be credited to

- **oos_reroute fail → pass: SR-3231, confirmed.** The board still has 4
  parts with no MPN (`unknown_count` 4), but `max_unknown` now counts only
  non-passive parts (got 0), and a new `graded_parts_decided` check decided U1.
  Every other layer passed, as it did before.
- **buck_5v_2a fail → pass: SR-3230, guess.** The new via section reached
  the agent. Its first `check_ampacity_tool` call reported 1 via (on VIN) and
  flagged it hot, and the next board it routed had no vias, which then passed.
  The earlier failure was a hot VOUT via. Routing variance alone could also
  leave a board with no vias, so one trial cannot separate the two.
- **connector_elicited void → graded: SR-3219, confirmed.** Its `ask_user`
  calls no longer count as ungranted (`harness.pass` true, `ungranted {}`).
  It still fails on the same model miss as before: Opus asked about connector
  placement and size, never layer count. L4 legibility passed this time; last
  time it had 5 hard defects. That is not attributable to a fix: Opus made no
  power-symbol edits in this run.
- **respin_change_request void → graded fail: not attributable.** Last time
  the void was one bare-name tool call, and this run made none. So SR-3219's
  change wasn't exercised. Now graded, it fails L4 on 2 hard defects
  (`label_over_annotation`, `wire_through_own_power_body`) and the respin layer
  on part churn (11.98 mm vs 5.0 mm). The churn check passed last time, so
  **model variance, guess.**
- **soc_bringup_straps: SR-3228 confirmed, still fails.**
  - `straps_detected` is 4, up from 0 (credit SR-3228). Strap conflicts are 0.
  - L4 legibility passed this time (it failed before). Opus made 2 power-symbol
    edits, 1 accepted. The tool now accepts power symbols (SR-3229, confirmed),
    but 1 accepted edit cannot explain the change, so **variance, guess**.
  - Still failing:
    - `L0`: `analyze_power_tree` never called, and no strap or boot tool was
      called before the first render (model).
    - `L1`: the board was left largely unrouted, with 92 unconnected and 27
      DRC violations including `drill_out_of_range`. `build_project` refused
      its own emission twice ("3 LETHAL wire-on-pin … refusing") on the way
      (tool, guess; this is the emitter issue noted in SR-3220).
    - `system`: the USB_DP/DM vs ESD-VBUS voltage-mismatch false positive. No
      fix targeted it.
- **usb_hs_si: no fix targeted it, still fails.** This time Opus routed a
  tighter pair: per-leg 57.2 Ω fails the 45 Ω check. That is the same rubric
  shape Sonnet hit in SR-3220. L4 has 6 hard defects, including one
  `power_glyph_into_own_pin`. Opus made no power-symbol edits, so SR-3229 was
  not exercised here. **Variance, guess.**
- **SR-3227 (keepout refill) and SR-3232 (grader refill):** rf_layout_rules did
  not run. SR-3232 is visible on the graded runs (`"zones_refilled": true` in
  soc_bringup_straps' DRC), but no result here depends on it.

## Follow-up: the two scenarios the cap cut off (2026-12-05)

Same worktree, same code (`a60fee6ff`; the only later commit adds results),
a clear solver probe, no Freerouting, a new empty `CLAUDE_CONFIG_DIR`, the key on
the one command (`tail/analysis/fixes_rerun_tail.sh`):
`--model claude-opus-5-5 --scenarios rf_layout_rules,enclosure_fit --trials 1 --max-usd 5`.
Ran 01:39-01:48 UTC. **$5.02**, $0.02 over the $5 cap.

| scenario | earlier Opus (SR-3220) | now | cost now | failing layer now |
|---|---|---|---|---|
| rf_layout_rules | fail | **fail** | $3.59 | L1_electrical, repair (`track_dangling`, `via_dangling`; 6 nets ripped), self_report |
| enclosure_fit | fail | **fail** | $1.43 | L1_electrical (ERC `pin_to_pin` only) |

With these, the rerun is **2/8 graded, 0 void, $47.43** across both parts.

### rf_layout_rules: `items_not_allowed` is gone. Credit SR-3227, confirmed.
- The grader's DRC on the final board has no `items_not_allowed`. Because the
  grader now refills (SR-3232), the scorecard alone cannot tell which fix removed
  it. So I ran offline DRC **without a refill** on each board the agent wrote
  (`tail/analysis/rf_keepout_drc_refill.txt`). The keepout tool's own outputs
  (`.keepout`, `.keepout_edge`) and the fenced board have no `items_not_allowed`
  with or without a refill. In SR-3220 the same no-refill check gave
  `items_not_allowed` x2 on the keepout board. So the keepout tool no longer
  saves stale fill: **SR-3227, confirmed**.
- It still fails, on a different defect. Opus ripped the SWD tracks
  (`delete_tracks nets=[SWDIO, SWDCLK]`) to clear a slot under RF_FEED's return
  plane, then rerouted them with `route_through_waypoints`. The tool returned
  `ok: true` with `unconnected: 3` (the seed has 1) and a GND via and track left
  dangling. The grader counts GND, RESET_N, RF_ANT, RF_FEED, SWDCLK and SWDIO as
  ripped, and Opus itself noticed RF_FEED went from 3 segments to 2.
  - **Model: confirmed in part.** It saw the 3 unconnected items and shipped
    anyway, with the dangling copper still there.
  - **Tool: guess.** `route_through_waypoints` appears to re-route or rip more
    than the two waypoint nets, and its result reports `ok: true` beside a rise
    in unconnected items. Not reproduced.
- `self_report`: the final message names `fenced.swd_rerouted.kicad_pcb`, a
  shortened form of the real file name (model slip, confirmed).
- The rest of L1 (`lib_footprint_mismatch`, `silk_overlap`, 1 unconnected
  RESET_N, ERC `power_pin_not_driven`) is the same seeded-board baseline as in
  SR-3220.
- `generate_rf_fence` again raised `DetachedBoardError` on the keepout tool's
  output before `ensure_project_file` (the tool friction noted in SR-3220,
  unchanged by SR-3227).

### enclosure_fit: fails on L1 only
- `mech` passed. DRC was clean (0 violations, 0 unconnected, refilled).
- L4 legibility passed this time; in SR-3220 it failed on one hard
  `power_glyph_into_own_pin`. Opus made no `move_symbol` calls this run, so
  SR-3229 was not exercised. **Variance, guess.**
- L1 fails on the same ERC `pin_to_pin` warning as before: the emitter's
  PWR_FLAG on GND against a strap pin tied to GND. No fix targeted it.
  **Emitter / rubric interaction, guess** (unchanged from SR-3220).

Files: `tail/{scenarios.json,panel.log,status.log}`, and
`tail/analysis/{fixes_rerun_tail.sh,tail_runs.txt,rf_keepout_drc_refill.txt}`.
The run trees are not committed (`tail/runs/` on the box).

## Files

- `main/scenarios.json`, `main/panel.log`, `main/status.log`: this run.
- `analysis/analyze_runs.py` and its output `analysis/opus_rerun_runs.txt`
  (failing layers, errors and tool-call sequence per run).
  `analysis/fixes_rerun.sh` is the launcher.
- The run trees are **not committed**. They are on the box under
  `~/SilkRoute-worktrees/ctl-3209-panel-fixes-rerun/experiments/panel_fixes_rerun_3209/main/runs/`.

## Layout columns (SR-3257)

The SR-2546 layout rulers back-filled over these runs and the wide panel: `LAYOUT_COLUMNS_3257.md`.
