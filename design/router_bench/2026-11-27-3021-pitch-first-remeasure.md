# SR-3021: `pitch_first` against `ref_order`, re-measured on a translation-invariant KRT

**2026-11-27.** Branch `feat/3021-pcb-re-measure-pitch-first-vs-ref-order`, off `origin/main` @ `d1c21065`, which includes SR-3020 (KRT translation fix), SR-3019 (fanout re-plan of the balls KRT drops) and SR-3026 (SR-3024: the channel engine drops runs that graze the BGA's own balls). KRT v0.22.1 at pin `c52f53b6`, provisioned with `.github/provision_krt.py`. Freerouting 2.5.0 on JDK 25 (`FREEROUTING_JAR`), KiCad 10 `kicad-cli`, `SILKROUTE_FR_PASS_CAPS=off`.

Both arms run from the same tree. The only difference is `board.backside_decoupler_plan`. Each board was built at the position its own build gives it, with no transplants and no shifts: on b, `pitch_first` puts U1 at (165.31, 85.51) and `ref_order` puts it at (165.01, 83.51).

**Short version.** **`pitch_first` should not become the default.** With the x-position noise gone, it still escapes more balls in the fanout (a 35 against 34 of 35, b 97 against 95 of 100). Routed, though, it is **worse on both fixtures where it differs, on both runs**:
- a: 2 / 0 against 1 / 0.
- b: 4 / 0 against 1 / 0. On b a cap ground pad is open on both runs. A third b run at twice the budget lets Freerouting finish and gives the same 4 / 0, so the loss is not a time budget.

c's two builds are byte-identical. The default stays `ref_order`, and no follow-up issue is filed for a flip.

## Fanout only (`fanout_board`, consent, 1200 s KRT timeout)

| fixture | plan | escaped / to escape | KRT escaped / requested (unescaped) | unconnected after | cap pads found / connected | census: supply in pitch / supply via / ground via |
|---|---|---|---|---|---|---|
| a bga100 | ref_order | 34 / 35 | 19 / 21 (PA0, PA1) | **68** | 20 / 15 | 9 / 9 / 6 of 10 |
| a | pitch_first | **35 / 35** | 19 / 21 (PA1, PA5) | 69 | 18 / 15 | 9 / 9 / 6 of 10 |
| b bga216 | ref_order | 95 / 100 | 55 / 57 (PA1, SD_A11) | 144 | 46 / 27 | 14 / 18 / 9 of 23 |
| b | pitch_first | **97 / 100** | 55 / 57 (PA1, SD_A11) | **142** | 46 / 27 | 16 / 18 / 9 of 24 |
| c ufbga81 | both (byte-identical boards) | 26 / 36 | 27 / 27 | 77 | 12 / 5 | 4 / 4 / 1 of 6 |

- **KRT no longer separates the plans.** On b both arms escape 55/57 and leave the same two nets unescaped. Before SR-3020, pitch_first escaped 49 because its board sits 0.3 mm further right (SR-3001).
- **The fanout's +2 on b is the plan's own gain.** It is +1 on a. These are the same +1/+2 that SR-3001 measured at matched x.
- **Matched-x check on b.** This is `experiments/backside_caps_2925/shift_fanout_3001.py`, rows in `shift_bga216.jsonl`.
  - ref_order shifted by dx 0 / +0.1 / +0.3 / +0.8, and by (+0.3, +2.0) to pf's position, gives 95 / 96 / 95 / 95 / 95.
  - pitch_first shifted by dx 0 / −0.3 / −0.2 / +0.5, and by (−0.3, −2.0) to ref's position, gives 97 at every point.
  - KRT gives 55/57 at every point on both arms. The single 96 is one ball in SilkRoute's oracle, not a KRT mode flip.
- The cap pads `pitch_first` misses on a (C9) and b (C31) are still outside `fanout_caps.backside_caps`'s box. Both are still the strict xfails `_FANOUT_MISSES` in `tests/test_bga_decap_pitch_2947.py`. That file passes on this tree: 31 passed, 2 xfailed.

## Routed: `autoroute(engine="best", fanout="bga", fanout_options={allow_via_in_pad: True, fab_profile, timeout_s: 1200})`, 900 s

Interleaved one job at a time, in the order b ref, b pf, b ref, b pf, a ref, a pf, a ref, a pf. Before every start, `route.py` refused while another session's Freerouting was live, and `queue.sh` waited and retried. The first start waited ~12 min behind another agent's job. Load1 at start was 8–15. The nightly openems-solver CI job was running on the box throughout.

| fixture | plan | run | wall s (load) | chosen | unconnected | DRC errors | vias | track mm | FR timed out | engines (unconnected / errors) | open items |
|---|---|---|---|---|---|---|---|---|---|---|---|
| b | ref_order | 1 | 915 (12.7) | freerouting | **1** | 0 | 183 | 2437.2 | no | fr 1/0, krt 17/14 (t/o) | SD_BA1 U4–U1 |
| b | pitch_first | 1 | 1071 (12.7) | freerouting | 4 | 0 | 184 | 2471.1 | **yes** | fr 4/0, krt 19/0 (t/o) | **C3.2–C2.2 GND**, SD_BA1, SD_DQ10 ×2 (split track) |
| b | ref_order | 2 | 923 (13.8) | freerouting | **1** | 0 | 183 | 2437.2 | no | fr 1/0, krt 16/154 (t/o) | SD_BA1 |
| b | pitch_first | 2 | 1054 (14.1) | freerouting | 4 | 0 | 184 | 2471.1 | **yes** | fr 4/0, krt 19/0 (t/o) | same four |
| a | ref_order | 1 | 660 (8.4) | freerouting | **1** | 0 | 66 | 935.6 | no | fr 1/0, krt 5/0, krt_then_fr 5/0 | PA2 J3–U1 |
| a | pitch_first | 1 | 805 (12.4) | freerouting | 2 | 0 | 62 | 934.8 | no | fr 2/0, krt 5/0, krt_then_fr 5/0 | PA4, PA6 J3–U1 |
| a | ref_order | 2 | 726 (13.6) | freerouting | **1** | 0 | 66 | 935.6 | no | fr 1/0, krt 5/0, krt_then_fr 5/0 (t/o) | PA2 |
| a | pitch_first | 2 | 832 (15.0) | freerouting | 2 | 0 | 62 | 934.8 | no | fr 2/0, krt 5/0, krt_then_fr 5/0 (t/o) | PA4, PA6 |

On b, `krt_then_fr` was skipped on every run: its KRT stage is the `krt` arm's run, which timed out inside the same budget (SR-2186).

Routed cap census (vias on cap pads after the route):
- b: ref_order 23/23 supply and **23/23** ground; pitch_first 24/24 supply and **18/24** ground (C2/C3 GND open).
- a: 10/10 and 10/10 on both arms.
- Supply pads within a pitch of their ball: a 9/10 on both; b 17/23 against 19/24.

Reading the rows:
- **Every arm repeats exactly.** Both runs of an arm give the same counts, vias and track length. The A/B is not within noise: both fixtures go the same way on both runs.
- **a: ref_order wins, 1 against 2.** This reverses SR-2949, which had 3 against 2. SR-3019's re-plan and SR-3024's own-ball clearance lifted the default to 34/35 fanned and 1 open routed. pitch_first's extra escape (35/35) does not survive the route: PA4 and PA6 to the J3 header are left open instead of PA2.
- **b: ref_order wins, 1 against 4.** ref_order's Freerouting finishes in ~590 s inside the 900 s budget. pitch_first's reports a time-out (~730 s) on both runs and leaves a back-side cap's ground pad (C3.2–C2.2) and a split SD_DQ10 open. At 1800 s it finishes and leaves the same four open (below).
  - The 1 / 0 here is also better than every earlier b control: SR-2947's 3 / 0 at load 8, and SR-3001's 3 and 4 open at matched x.
- **c:** no A/B. On this tree the escape-aware plan keeps the ref-order poses (`cmp` identical builds), as in SR-2949.

### One extra pitch_first b run at 1800 s (outside the protocol)

This asks whether b's loss is only a time budget.

| fixture | plan | budget | wall s (load) | chosen | unconnected | DRC errors | vias | track mm | FR | open items |
|---|---|---|---|---|---|---|---|---|---|---|
| b | pitch_first | 1800 s | 1446 (10.4) | freerouting | 4 | 0 | 184 | 2471.1 | **finished at 828 s, no time-out** | C2.2 GND, SD_BA1, SD_DQ10 ×2 |

The loss is not a time budget. Given twice the budget, Freerouting finishes on the `pitch_first` board and ends at the **same** 4 / 0 with the same vias and track length as the 900 s runs. The 900 s runs report a time-out, but they had already converged on this result. With pitch_first's caps on b, Freerouting cannot route a back-side cap's ground (C2/C3) or SD_DQ10. On ref_order's board it routes both. KRT gave 14 / 1 here, so `best` still picks Freerouting.

## Decision

**Keep `ref_order` as the default. Do not flip it to `pitch_first`.** The SR-2949 question was whether `pitch_first` clearly wins once the comparison is fair. With KRT translation-invariant and both boards at their own positions, it loses on every routed comparison (a 2 against 1, b 4 against 1, two runs each, 0 DRC errors everywhere). On b the loss holds at twice the budget. It wins only on what the fanout and the placer count: +1 / +2 escapes, and +2 supply pads in pitch on b.

`pitch_first` stays an opt-in knob, for a board where in-pitch decoupling matters more than the last few routed nets.

Draft PR SR-3025 (SR-3017, lane jog) is a held change to `decap_underside_lanes` for `pitch_first`. It is not measured here, by request, so this verdict is for main's `pitch_first`.

Raw rows in `2026-11-27-3021-pitch-first-remeasure/`:
- `fanout_only.jsonl`: the fanout table.
- `shift_bga216.jsonl`: the matched-x check.
- `rows_routed.jsonl`: every routed run, with `plan`, `run`, the `engines` census and the KiCad `unconnected_items` after refill as `open_items`.
- `rows_routed_1800.jsonl`: the extra run.

Builds use `experiments/backside_caps_2925/build.py` with `PLAN=ref_order|pitch_first`. Fanouts use `fan.py WORK TAG 1` with `FAN_TIMEOUT=1200`. Routes use `queue.sh` → `route.py`.
