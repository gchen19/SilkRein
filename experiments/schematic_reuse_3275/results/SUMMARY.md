## Goldens

101 fixtures; 100 completed, 1 did not (timeout or error: ['tps546c25']).

| | fixtures | sheet byte-identical across search / rebuild / kept | result dict identical | passes: search | rebuild | kept | CPU s: search | rebuild | kept |
|---|---|---|---|---|---|---|---|---|---|
| selection ran: rebuilt from the recorded combo | 98 | 98 | 98 | 1739 | 112 | 0 | 11255 | 433 | 0 |
| size- or pin-gated: rebuilt by its one pass | 2 | 2 | 2 | 2 | 2 | 0 | 166 | 165 | 0 |

Not identical: none.

## The 16 replayed panel builds

| case #build | chain build = main's bytes | = forced search | repeat = search | rebuilt from combo = search | kept = search | how: chain, repeat, rebuilt, kept | passes: chain, repeat, rebuilt, kept (forced search: chain, repeat) |
|---|---|---|---|---|---|---|---|
| buck_5v_2a #0 | yes | yes | yes | yes | yes | searched, pinned, pinned, kept | 93, 5, 5, 0 (10, 10) |
| connector_constrained #0 | yes | yes | yes | yes | yes | searched, pinned, pinned, kept | 17, 1, 1, 0 (2, 2) |
| connector_constrained #1 | yes | yes | yes | yes | yes | searched, pinned, pinned, kept | 56, 6, 6, 0 (7, 7) |
| connector_elicited #0 | yes | yes | yes | yes | yes | searched, pinned, pinned, kept | 44, 1, 1, 0 (2, 2) |
| connector_elicited #1 | yes | yes | yes | yes | yes | searched, pinned, pinned, kept | 54, 2, 2, 0 (3, 3) |
| ne555_pwm_tht #0 | yes | yes | yes | yes | yes | searched, pinned, pinned, kept | 42, 1, 1, 0 (2, 2) |
| respin_change_request #0 | yes | yes | yes | yes | yes | searched, pinned, pinned, kept | 28, 2, 2, 0 (3, 3) |
| respin_change_request #1 | yes | yes | yes | yes | yes | searched, kept, pinned, kept | 56, 0, 6, 0 (9, 9) |
| respin_change_request #2 | yes | yes | yes | yes | yes | reused SR-1231, reused SR-1231, reused SR-1231, reused SR-1231 | 0, 0, 0, 0 (0, 0) |
| soc_bringup_straps #0 | yes | yes | yes | yes | yes | searched, pinned, pinned, kept | 111, 6, 6, 0 (10, 10) |
| soc_bringup_straps #1 | yes | yes | yes | yes | yes | searched, kept, pinned, kept | 57, 0, 6, 0 (58, 10) |
| soc_bringup_straps #2 | yes | yes | yes | yes | yes | refused, refused, refused, refused | 109, 1, 6, 0 (10, 10) |
| usb_hs_si #0 | yes | yes | yes | yes | yes | searched, searched, searched, kept | 1, 1, 1, 0 (1, 1) |
| usb_hs_si #1 | yes | yes | yes | yes | yes | searched, kept, searched, kept | 1, 0, 1, 0 (1, 1) |
| usb_hs_si #2 | yes | yes | yes | yes | yes | searched, kept, searched, kept | 1, 0, 1, 0 (1, 1) |
| usb_hs_si #3 | yes | yes | yes | yes | yes | searched, pinned, pinned, kept | 11, 2, 2, 0 (2, 2) |

16 of 16 builds identical at every step.

## The whole panel, replayed with and without reuse

| run | calls | passes: forced search | with reuse | CPU s: forced search | with reuse | kept / pinned / searched (sheets) | load |
|---|---|---|---|---|---|---|---|
| 00_buck_5v_2a | 6 | 235 | 235 | 1004 | 1022 | 0 / 0 / 6 | 15-32 |
| 01_connector_elicited | 3 | 131 | 131 | 405 | 390 | 0 / 0 / 3 | 5-7 |
| 02_oos_reroute | 7 | 126 | 126 | 122 | 105 | 0 / 0 / 7 | 15-36 |
| 03_respin_change_request | 6 | 124 | 124 | 1108 | 1082 | 0 / 0 / 3 | 15-31 |
| 04_soc_bringup_straps | 10 | 359 | 310 | 816 | 757 | 0 / 4 / 14 | 14-20 |
| 05_usb_hs_si | 13 | 19 | 18 | 1804 | 1457 | 1 / 0 / 8 | 13-24 |
| 06_enclosure_fit | 2 | 34 | 34 | 92 | 97 | 0 / 0 / 2 | 8-9 |
| 07_buck_5v_2a | 2 | 93 | 93 | 387 | 386 | 0 / 0 / 1 | 5-5 |
| 08_connector_constrained | 3 | 80 | 79 | 560 | 722 | 0 / 1 / 2 | 16-32 |
| 09_connector_elicited | 3 | 101 | 100 | 1526 | 1399 | 0 / 1 / 2 | 14-23 |
| 10_enclosure_fit | 3 | 40 | 40 | 82 | 92 | 0 / 0 / 3 | 9-16 |
| 11_ldo_breakout | 4 | 90 | 90 | 138 | 140 | 0 / 0 / 3 | 15-17 |
| 12_mcu_blink_swd | 2 | 26 | 25 | 110 | 108 | 0 / 1 / 1 | 24-28 |
| 13_ne555_pwm_tht | 1 | 42 | 42 | 101 | 87 | 0 / 0 / 1 | 29-35 |
| 14_ne555_sourced | 1 | 12 | 12 | 49 | 46 | 0 / 0 / 1 | 33-34 |
| 15_oos_reroute | 4 | 59 | 59 | 34 | 32 | 0 / 0 / 4 | 8-9 |
| 16_rc_filter_masked | 2 | 12 | 12 | 10 | 10 | 0 / 0 / 2 | 19-24 |
| 17_respin_change_request | 9 | 162 | 161 | 665 | 1009 | 1 / 0 / 6 | 8-27 |
| 18_soc_bringup_straps | 6 | 491 | 239 | 533 | 274 | 5 / 9 / 12 | 5-10 |
| 19_usb_hs_si | 5 | 3 | 2 | 263 | 207 | 1 / 0 / 2 | 22-34 |
| **total** | 92 | 2239 | 1932 | 9811 | 9425 | 8 / 16 / 83 | |

Passes 2239 -> 1932 (14 % fewer); CPU 9811 s -> 9425 s (4 % less).

