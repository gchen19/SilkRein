| case #build | SR-3260 passes | SR-3260 CPU s (run1 / run2) | SR-3260 orient | main: passes | load, CPU s | sweep | orient gate | head: passes | load, CPU s | sweep | orient gate | files head = main | outcome |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| ne555_pwm_tht #0 | 42 | 103 / 39 | 38 % | 42 | 19→60, 115 | 92 % | 43 % | 42 | 12→24, 67 | 82 % | 42 % | yes | ok |
| connector_constrained #0 | 17 | 129 / 52 | 0 % | 36 | 60→53, 331 | 85 % | 14 % | 36 | 25→14, 170 | 87 % | 11 % | yes | ok |
| connector_constrained #1 | 56 | 601 / 266 | 78 % | 561 | 53→19, 7100 | 50 % | 94 % | 554 | 14→14, 4199 | 52 % | 95 % | yes | ok |
| connector_elicited #0 | 44 | 513 / 276 | 43 % | 69 | 19→16, 417 | 91 % | 30 % | 67 | 16→14, 284 | 92 % | 25 % | yes | ok |
| connector_elicited #1 | 54 | 981 / 713 | 67 % | 54 | 16→13, 939 | 86 % | 85 % | 51 | 14→19, 683 | 86 % | 81 % | yes | ok |
| buck_5v_2a #0 | 93 | 802 / 672 | 79 % | 178 | 13→9, 1260 | 96 % | 60 % | 174 | 19→10, 1026 | 97 % | 54 % | yes | ok |
| respin_change_request #0 | 28 | 106 / 138 | 9 % | 39 | 9→13, 150 | 86 % | 20 % | 39 | 10→10, 168 | 91 % | 24 % | yes | ok |
| respin_change_request #1 | 56 | 564 / 632 | 77 % | 305 | 13→7, 3054 | 97 % | 93 % | 300 | 10→41, 3174 | 98 % | 94 % | yes | ok |
| respin_change_request #2 | 40 | 187 / 254 | 23 % | 39 | 7→7, 157 | 86 % | 40 % | 39 | 41→38, 309 | 91 % | 42 % | yes | ok |
| usb_hs_si #0 | 1 | 61 / 78 | 0 % | 1 | 7→6, 49 | – | – | – | – | – | – | – | ok |
| usb_hs_si #1 | 1 | 63 / 60 | 0 % | 1 | 6→6, 54 | – | – | – | – | – | – | – | ok |
| usb_hs_si #2 | 1 | 65 / 52 | 0 % | 1 | 6→6, 57 | – | – | – | – | – | – | – | ok |
| usb_hs_si #3 | 11 | 342 / 492 | 0 % | 6 | 6→6, 222 | 51 % | – | – | – | – | – | – | ok |
| soc_bringup_straps #0 | 111 | 179 / 261 | 19 % | 117 | 6→9, 209 | 81 % | 17 % | – | – | – | – | – | ok=false |
| soc_bringup_straps #1 | 111 | 183 / 228 | 19 % | 66 | 9→12, 191 | 81 % | 9 % | – | – | – | – | – | ok=false |
| soc_bringup_straps #2 | 109 | 91 / 108 | 31 % | 125 | 12→11, 180 | 67 % | 34 % | – | – | – | – | – | ok |

- SR-3260 (mean of run1, run2): 775 passes, 4648 CPU s; sweep 82 %, orient gate 50 % of CPU
- main: 1640 passes, 14487 CPU s; sweep 70 %, orient gate 79 % of CPU
- head: 1302 passes, 10079 CPU s; sweep 77 %, orient gate 83 % of CPU
- every head file byte-identical to main's: True
