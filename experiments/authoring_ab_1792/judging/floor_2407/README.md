# SR-2407 — does a three-part page floor help? (no)

Spec: `runs/rp2040_min/C/rp2040_min.spec.json` (40 parts, 4 authored sheets), `engine="sch_gd"`, both arms built on main e88d84ce.

- **split** — main as is: the planner splits flash_debug 5/4/1 and usb_power 6/3/2 (9 pages, J2 alone on a page).
- **floor** — the same planner plus `MIN_PARTS_PER_PAGE = 3` (fold a sub-floor bin into its best-bonded neighbour): flash_debug 5/5, usb_power 6/5 (7 pages). Built from PR SR-2459 at cbda70a7 with `auto_split="force"`.

Protocol: `render_sheets.py --project --group-splits` (one image per authored sheet, its pages stacked), `compose_pairs.py --controls 4`, `claude-opus-5-5` on the image and its mirror, `judge_report.py --head floor`. $0.22.

Result: **floor 0 / ties 2 / split 2**, controls 4/4 TIE. The two untouched sheets (mcu, gpio_headers) tie as identical; both merged sheets lose RR in both orders — the merged page crowds ("LED_STAT sits on top of the SWCLK label, and the J2 pin-2 ground wire runs through LED_STAT"; "+3V3 symbol overlapping the VBUS label, ground symbols floating detached"), while the 1-part J2 page is "apart and cleanly wired". The floor was removed from SR-2459.

`build_arm.py` and `judge_pipeline.sh` are the scratch scripts that produced this (paths are the producing session's).
