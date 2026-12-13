# SR-2949: an escape-aware pitch-first plan for back-side decouplers under a BGA

**2026-11-26/27.** Branch `feat/2949-pcb-pitch-first-back-side-decoupler`, off `origin/main` @ `b05c2287`. Follow-up to SR-2947 (`2026-11-25-2947-cap-pose-pitch.md`). The control is the same arm run from a detached `origin/main` worktree at `b05c2287` (`ctl-2949-main`, with its own KRT provision). Each row records the tree it ran from.

**Short version.** On main, `board.backside_decoupler_plan: "pitch_first"` packed caps near the balls. They landed across the tracks KRT's fanout escapes on: KRT treats an unlocked two-pad `C*` part as movable, so it lays the track anyway, and the fanout's oracle refuses it (a's `J3` escape against `C9.2`). Each cap pose is now scored by the **escape lanes** it blocks. A lane runs from a ball's escape via site to the nearest edge of the ball field (`decap_underside_lanes`).
- A pitch-first candidate must block no lane, and its pads must sit inside the box the fanout's cap step searches.
- A cap left to the fill takes the pose that blocks the fewest new lanes, within 4 lattice steps of its nearest pose.
- Plans are compared on lanes blocked, right after caps placed.

**Routed, with 2 runs per arm, the escape-aware `pitch_first` is no worse than the main control on any fixture.**

| fixture | control (main) | escape-aware `pitch_first` |
|---|---|---|
| a | 3 / 0, 3 / 0 | **2 / 0, 2 / 0** |
| b | 19 / 0, 6 / 0 | **8 / 0, 8 / 0** |
| c | 13 / 0, 13 / 0 | same board as main, byte for byte: 13 / 0 |

Every cap is connected on every board. The plan stays **opt-in**: b's two control runs disagree (19 vs 6), so b is a tie within noise, and a clear win on one fixture is not enough to flip the default. The default `"ref_order"` path is unchanged, and its boards are byte-identical to main's on all three fixtures (checked with `cmp`).

## Setup
- Freerouting 2.5.0 on JDK 25 (`FREEROUTING_JAR`). KRT v0.22.1 at the pin `2c56cd5f` in both trees. KiCad 10 `kicad-cli`. `SILKROUTE_FR_PASS_CAPS=off` (route.py).
- `autoroute(engine="best", fanout="bga", fanout_options={allow_via_in_pad: True, fab_profile, timeout_s: 1200})`. Route budgets: 900 s for a and c, 1200 s for b.
  - These budgets are wider than SR-2947's 600 / 900 s, and so is the fanout timeout (KRT default 180 s), because the box was loaded. Load1 at start ran from **22 to 63**, and up to ~110 during the fanout-only work; the SR-2947 record was at 4–17.
  - At the default 180 s fanout timeout, b's KRT fanout timed out at this load. So did the first control queue: the `ctl` tree's KRT was not yet provisioned, its fanout never ran, and b came back 78 open. That row is kept as `rows_control_INVALID_krt_unprovisioned.jsonl` and is not used.
- One routing job at a time, arms interleaved (`ctl b, arm b, ctl b, arm b, ctl a, arm a, …`). route.py refuses while another session's Freerouting is live; it waited ~25 min for one.
- Fixtures: `kicad_mcp/tests/datasets/bga_2549/*.spec.json` with `board.backside_decouplers: true`. Board-only builds use the SR-2549 kwargs, and `PLAN=pitch_first` sets the plan (`experiments/backside_caps_2925/build.py`).

## The planner

The planner was measured on the three fixtures with `tests/test_bga_decap_pitch_2947._ctx`. Lanes are modelled by `decap_underside_lanes`.

| | plan | placed | supply in pitch | ground in reach | lanes blocked |
|---|---|---|---|---|---|
| a bga100 | ref_order (= main default) | 10 | 5 | 5 | 5 |
| a | pitch_first on main (SR-2947) | 10 | 8 | 5 | 12 |
| a | **pitch_first, escape-aware** | 10 | 5 | 4 | **0** |
| b bga216 | ref_order | 23 | 10 | 8 | 29 |
| b | pitch_first on main | 24 | 16 | 8 | 34 |
| b | **pitch_first, escape-aware** | 24 | 13 | 6 | **20** |
| c ufbga81 | ref_order | 6 | 1 | 1 | 7 |
| c | pitch_first on main | 6 | 3 | 1 | 12 |
| c | **pitch_first, escape-aware** | 6 (the ref-order plan) | 1 | 1 | 7 |

- The in-pitch gain SR-2947 bought came from poses that block lanes. Escape-aware keeps 13 of b's 16 and none of a's 8.
- On c, no lane-clear and fanout-visible alternative beats ref order, so the ref-order plan is kept. Its board is byte-identical to main's.
- The model's prediction is checked against the fanout below. On a, main's pitch-first lost `H3` and `J3` to C9's pads, and the model named C9 as blocking exactly those two lanes.

## Fanout only (`fanout_board`, consent, 1200 s KRT timeout), DRC on the fanned board

| | tree / plan | escaped / to escape | KRT failed | unconnected after | cap pads found / connected |
|---|---|---|---|---|---|
| a | main | 32 / 35 | — | 68 | 20 / 15 |
| a | pitch_first on main | 30 / 35 | — | 69 | 18 / 16 |
| a | **escape-aware** | **33 / 35** | — | 69 | 18 / 15 |
| b | main | 93 / 100 | 2 | 145 | 44 / 26 |
| b | pitch_first on main | 85 / 100 | 8 | 148 | 48 / 25 |
| b | **escape-aware** | 89 / 100 | 8 | **142** | 48 / 27 |
| c | main | 26 / 36 | — | 80 | 12 / 3 |
| c | **escape-aware** (= main board) | 26 / 36 | — | 80 | 12 / 3 |

On b, escape-awareness gets back 4 of the 8 escapes the SR-2947 plan lost. `H6`, `K7` and `N1` were GND drops the oracle had refused against cap pads, and the fourth is `G6`. Against main the arm also gains `F6` and `G6`, which main's C7 blocks. It does not recover the other 6. **KRT itself fails** `SD_A10`, `SD_BA0`, `SD_DQ0`, `SD_DQ2`, `SD_DQ8` and `SD_NCAS`. Its under-pad escape drops from 56/58 to 50/58 with 29 vias instead of 35. The cause is not local:
- the caps around those balls (B7, B12, L12, N7, N12, P10) sit where main has them, on both boards;
- moving C18, the one cap main leaves unfit, off the array changes nothing (89 / 100, the same 8 nets);
- on b, KRT's B.Cu escape copper on main is only 3 nets (power stubs). The signal escapes run on In3/In4, where no cap is.

KRT marks movable caps as **soft** keep-outs in its under-pad engine (`underpad.py`, SR-278). How a soft keep-out on B.Cu shifts that engine's global layer choices is the residual. The lane model cannot see it.

Still, the fanned board is no worse: 142 unconnected after the fanout against main's 145, and 27 cap pads connected against 26.

## Routed: `autoroute(engine="best", fanout="bga", allow_via_in_pad=True)`

| | arm | run | wall s (load) | engine chosen | unconnected | DRC errors | vias | track mm | census in pitch | engines (unconnected / errors, timed out) |
|---|---|---|---|---|---|---|---|---|---|---|
| b | control | 1 | 1837 (63) | krt | 19 | 0 | 179 | 2072 | 15 / 23 | fr 48/0, krt 19/0 (t/o) |
| b | **escape-aware** | 1 | 1574 (51) | freerouting | **8** | 0 | 171 | 2156 | 21 / 24 | fr 8/0 (t/o), krt 20/0 (t/o) |
| b | control | 2 | 1461 (47) | freerouting | 6 | 0 | 180 | 2247 | 17 / 23 | fr 6/0 (t/o), krt 16/70 (t/o) |
| b | **escape-aware** | 2 | 1348 (25) | freerouting | **8** | 0 | 168 | 2166 | 21 / 24 | fr 8/0 (t/o), krt 16/12 (t/o) |
| a | control | 1 | 880 (29) | freerouting | 3 | 0 | 62 | 827 | 9 / 10 | fr 3/0, krt 4/10, krt_then_fr 4/11 |
| a | **escape-aware** | 1 | 942 (31) | freerouting | **2** | 0 | 66 | 910 | 9 / 10 | fr 2/0, krt 6/0, krt_then_fr 6/0 |
| a | control | 2 | 854 (25) | freerouting | 3 | 0 | 62 | 827 | 9 / 10 | fr 3/0, krt 4/10 |
| a | **escape-aware** | 2 | 796 (40) | freerouting | **2** | 0 | 66 | 910 | 9 / 10 | fr 2/0, krt 6/0 |
| c | control | 1 | 1050 (22) | freerouting | 13 | 0 | 49 | 657 | 3 / 6 | fr 13/0, krt 4/45, krt_then_fr 4/46 |
| c | control | 2 | 1071 (37) | freerouting | 13 | 0 | 49 | 657 | 3 / 6 | fr 13/0, krt 4/46 |
| c | **escape-aware** (= main board) | 1 | 967 (31) | freerouting | 13 | 0 | 49 | 657 | 3 / 6 | fr 13/0, krt 4/45, krt_then_fr 4/43 |

No routed board has a cap pad among its open items. Every run connects every cap: 10/10 on a, 23/23 or 24/24 on b, 6/6 on c.

Reading the rows:
- **a: better on both runs.** 2 / 0 against 3 / 0. The routes are deterministic per arm: both runs of each arm have the same track length.
- **b: no worse.** The arm repeats exactly at 8 / 0. The control gave 19 / 0 at load 63, where KRT won after Freerouting starved, and 6 / 0 at load 47. SR-2947's control at load 8 was 3 / 0. The arm sits inside the control's spread. On this box b is load-bound, and Freerouting timed out partial on 3 of the 4 runs. The arm's census in pitch is 21 / 24 against 15–17 / 23.
- **c: unchanged by construction.** The plan keeps the ref-order poses, so the board is main's.
- **SR-2947's item 2 is moot here.** That item was c's `track_width` errors from Freerouting on the pitch-first board. The escape-aware c board is main's board, which routes 13 / 0 on both runs.

## Decision

Merge behind the existing opt-in knob, and keep `"ref_order"` as the default:
- the escape-aware plan clears the bar the issue set (no worse than main on unconnected and DRC errors, 2 runs), and wins on a;
- b is within the control's run-to-run spread at this load, and c is unchanged, so it does not "clearly win";
- a default flip wants a b control at low load. SR-2947's 3 / 0 at load 8 is better than the arm's 8.

## Not done / follow-ups
- KRT's under-pad engine still fails 6 more SD nets on b with the escape-aware caps. Possible next steps: model the under-pad engine's soft keep-outs, or a fanout-only guard (the issue's second option). Neither is in the planner.
- The lane is a straight line from the via to the nearest field edge. It misses KRT's 45° jog onto a channel: a's G3 track against C2.1 under the fanout-visible variant.
- `fanout_caps.backside_caps` still misses caps in the courtyard margin (b's C31, a cap on a under pitch_first). These remain strict xfails in `test_the_fanout_finds_every_placed_cap`.
- SR-2947's item 3 (should `autoroute` run `fanout_caps` by default) is untouched. It is a decision, not code.

Raw rows: `2026-11-26-2949-escape-aware-pitch-first/rows_{control_main,escape_aware}.jsonl`, plus the fanout-only rows `fanout_only.jsonl`. In those, `def` = main, `pf0` = pitch_first on main, `pf1` = the final escape-aware plan (its a and b boards are byte-identical to the routed ones; its c board predates the fanout-box candidate filter, and the final c board is main's), `v1c` = a discarded variant that ranked fanout visibility above lanes in the fill (b: 89 / 100, 141, 48 / 28), `x18` = pf1's b with C18 moved off.

**Correction (SR-3001, 2026-11-27).** The b residual above is not KRT's soft keep-outs. The `pitch_first` build moves the whole layout 0.3 mm in x, and KRT's escape count depends on the array's absolute x (SR-3016). On main's layout, the escape-aware caps escape 55/57 in KRT and 95/100 in the fanout. See `2026-11-27-3001-krt-escape-translation.md`.

**Re-measured (SR-3021, 2026-11-27).** On main `d1c21065`, with KRT translation-invariant (`c52f53b6`, SR-3020 + SR-3024) and SR-3019's re-plan, both plans escape 55/57 in KRT on b. The fanout still favours the escape-aware `pitch_first`: a 35 against 34 of 35, b 97 against 95 of 100. Routed, 2 interleaved runs per arm, each board at its own position, it is **worse**: a 2 / 0 against 1 / 0, b 4 / 0 against 1 / 0. The routed rows and the "wins on a" reading above are superseded. The plan stays opt-in, and the default stays `ref_order`. See `2026-11-27-3021-pitch-first-remeasure.md`.
