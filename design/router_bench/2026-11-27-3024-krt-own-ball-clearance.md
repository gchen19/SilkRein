# SR-3024: KRT's channel engine keeps --clearance to the BGA's own balls

KRT pin `80fd2c15` (silkroute-0.22.1-3016) -> `c52f53b6` (silkroute-0.22.1-3024).
Fanout only (`fanout_board(allow_via_in_pad=True, fab_profile=<fixture's>)`), no
Freerouting. Head and control (`origin/main` 0144d79d) fan **the same built board**:
each fixture was built once on main and both pins fanned that file.

## Root cause

`bga_fanout`'s channel engine has two pad guards: `route_clear_of_foreign_pads` and
`clear_escapes_of_foreign_pads` (SR-123). Both check only **other components'** pads
(`foreign_pads` excludes the BGA's own reference). Nothing checked a run against the
BGA's own balls. On LFBGA-100 (0.8 mm pitch, 0.5 mm balls) the gap between two ball
rows is 0.3 mm. A 0.2 mm track at 0.15 mm clearance needs 0.5 mm. The engine still
laid F.Cu channel runs there, 0.05 mm from the balls, and counted them as escaped.
The JSON_SUMMARY reported it (`drc_grazes.pad_segment: 20`), but nothing acted on it.

Both engine comparisons in `_generate_bga_fanout_core` compare dropped-ball counts:
channel vs under-pad (SR-288) and single pass vs escape priority (SR-129). On fixture a
under SR-3025's lane model, the escape-priority pass kept the channel engine: it dropped
1 ball (PA9) where the under-pad engine dropped 2. Six of the channel engine's
"escapes" were the grazing runs, and SilkRoute's oracle refused them (`does_not_fit`).

## Fix (KRT)

`bga_fanout/own_ball_clearance.py`: after the SR-123 pass, every written track is graded
against the BGA's own other-net balls. It uses check_drc's exact pad-segment geometry
at the run's `--clearance`, with check_drc's 5 % tolerance. A route that grazes a ball
is dropped the way SR-123 drops one: its tracks and its via-in-pad go, and a diff pair
goes together. A net left with no route goes to `failed_nets`. The engine comparisons
now count only escapes that pass clearance.

## Escape table (SilkRoute oracle `escaped / balls_to_escape`)

| board | plan | main (80fd2c15) | head (c52f53b6) | board changed? |
|---|---|---|---|---|
| bga100_stm32f103 | spec as-is | 33/35 | 33/35 | identical |
| bga100_stm32f103 | backside caps, default plan | 32/35 | 32/35 | identical |
| bga100_stm32f103 | pitch_first | 33/35 | 33/35 | identical |
| bga216_stm32f429_sdram | spec as-is | 98/100 | 98/100 | identical |
| bga216_stm32f429_sdram | backside caps, default plan | 93/100 | 93/100 | identical |
| bga216_stm32f429_sdram | pitch_first | 95/100 | 95/100 | identical |
| ufbga81_stm32u073_hdi | spec as-is | 26/36 | 26/36 | identical copper * |
| ufbga81_stm32u073_hdi | backside caps, default plan | 26/36 | 26/36 | identical copper * |
| ufbga81_stm32u073_hdi | pitch_first | 26/36 | 26/36 | identical copper * |
| **fixture a, SR-3025 head build** (pitch_first, SR-3025 cap poses) | pitch_first | **26/35** | **33/35** | yes |
| main pitch_first + SR-3025's C2/C3/C4 (transplanted) | pitch_first | 26/35 | 33/35 | yes |
| main pitch_first + C2/C3/C4 +1.2 mm x (the test's board) | pitch_first | 26/35 | 33/35 | yes |
| SR-3025 build + main's C11 | pitch_first | 26/35 | 33/35 | yes |
| SR-3025 build + main's C4 | pitch_first | 26/35 | 33/35 | yes |
| SR-3025 build + main's C6 | pitch_first | 26/35 | 33/35 | yes |
| SR-3025 build + main's C8,C9 | pitch_first | 26/35 | 33/35 | yes |
| SR-3025 build + main's C2 | pitch_first | 33/35 | 33/35 | - |
| SR-3025 build + main's C2,C3,C4 | pitch_first | 33/35 | 33/35 | - |
| SR-3025 build + main's C2,C3,C4,C11 | pitch_first | 33/35 | 33/35 | - |

"identical" means the fanned `.kicad_pcb` matches line for line once uuids are
stripped. Segment and via counts match too.

\* ufbga81: same copper and same count. The old pin shipped three runs that grazed
balls (F6 and G2 GND, G7 +3V3; against E7, F1, F8), and SilkRoute's oracle refused and
stripped them. The new pin drops them inside KRT, so those rows now read
`fanout_tool_dropped` instead of `does_not_fit`.

Fixture a on the SR-3025 head build, KRT run directly: the old pin left
`drc_grazes.pad_segment: 20` and the new pin leaves 0. The escape-priority pass now
reads "did not improve (2 vs 2)" and keeps the single-pass under-pad result.

## After merging main 6ad6b257 (SR-3019: the stage re-plans balls KRT drops)

Re-measured head and control on the same boards (control = 6ad6b257 at 80fd2c15).

| board | consent | main | head | board |
|---|---|---|---|---|
| bga100 as-is / default caps / pitch_first | yes | 35 / 34 / 35 of 35 | same | identical |
| bga216 as-is / default caps / pitch_first | yes | 100 / 95 / 97 of 100 | same | identical |
| ufbga81 all three | yes | 26/36 | 26/36 | identical |
| **fixture a, SR-3025 head build** | yes | **27/35** | **35/35** | changed |
| main pitch_first + C2/C3/C4 +1.2 mm | yes | 26/35 | 35/35 | changed |
| bga100 as-is / default caps / pitch_first | no | 6 / 7 / 9 of 35 | 16 / 13 / 19 | changed, no DRC added |
| fixture a SR-3025 build / moved caps | no | 9/35 | 19/35 | changed |
| bga216, ufbga81 | no | unchanged | unchanged | identical |

SR-3019's re-plan does not close the cliff alone: on the old pin it recovers 1 ball
(26 -> 27). The re-plan starts from KRT's copper, and that copper still held the
grazing channel runs.

## Without via-in-pad consent (`allow_via_in_pad=False`)

| board | plan | main | head | DRC added |
|---|---|---|---|---|
| bga100_stm32f103 | spec as-is | 6/35 | 16/35 | none, both pins |
| bga100_stm32f103 | backside caps, default plan | 7/35 | 13/35 | none, both pins |
| bga100_stm32f103 | pitch_first | 9/35 | 19/35 | none, both pins |
| bga216_stm32f429_sdram | all three | 17 / 16 / 17 of 100 | same | identical board |
| ufbga81_stm32u073_hdi | all three | 3/36 | 3/36 | identical board |

On fixture a without consent, the under-pad engine now wins. It gives some
planned-via-in-pad balls a clean top-layer escape with no via, where the old pin's
grazing channel runs were refused (`does_not_fit`).
`test_fanout_stage_2551::test_live_fanout_of_fixture_a_adds_no_drc_error[False]`
asserted that every planned ball is refused. It now asserts that a planned ball
either escapes with no via or is refused for one of the two reasons. The edited
test passes on both pins.

## Tests

* KRT `tests/test_3024_channel_own_ball_clearance.py`: a synthetic 6x6 0.8 mm BGA
  fanned at 0.2 / 0.15 with `--escape-method channel`. The old pin escapes 21 with 14
  pad-segment grazes. The new pin escapes 16 with 0 grazes. There is also a unit test
  of the helper. 2 of the 3 tests fail on the old pin.
* SilkRoute `kicad_mcp/tests/test_krt_channel_own_ball_clearance_3024.py`: fixture a
  pitch_first with C2/C3/C4 +1.2 mm (>= 33, no own-ball refusal) and ufbga81 as-is (no
  own-ball refusal). Both fail on the old pin and pass on the new one.
* KRT's 12 `tests/test_bga*.py` scripts pass on both pins.
