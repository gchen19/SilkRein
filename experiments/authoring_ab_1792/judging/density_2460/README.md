# SR-2460 — which authored sheets should take the planner's pages? (the ones whose labels collide whole)

Main dc4edb2f (2026-11-25), `engine="sch_gd"`. Arms: **whole** = `auto_split=False` (the author's
sheets), **split** = the default before SR-2460 (the planner's pages inside each authored sheet).
`b30/` is both arms at `lever_budget_seconds=30` (the condition PR SR-2459 judged), `d0/` is the
default build (no budget). Corpus: every tracked spec that authors >= 2 sheets and builds —
rp2040_min, rp2040_flash_gpio, the four `cross_sheet` fixtures, two_stage_divider (the two asset_tag
specs do not build). The planner proposes a split on three distinct authored sheets.

| authored sheet | parts | label collisions whole, b30 / d0 | judge b30 | judge d0 |
|---|---|---|---|---|
| rp2040_min flash_debug | 10 | 17 / 17 | pages (LL) | pages (LL) |
| rp2040_flash_gpio flash_debug | 10 | 15 / 15 | pages (LL) | pages (LL) |
| rp2040_min usb_power | 11 | 12 / 12 | pages (LL) | pages (LL) |
| rp2040_min mcu | 17 | 1 / 0 | **whole (RR)** | **whole (RR)** |

Label collisions = eyeball-lens LETHAL/HARD/SOFT violations whose kind starts with `label_`, plus
`wire_across_label_flag` and `same_net_label_overlap` (`authored_split_gate.label_collisions`).
Every sheet, whole or split, is A4 at `paper="auto"`; production-lens SOFT ranks mcu densest (51);
eyeball HARD is 0 on usb_power. Per-sheet lex and kinds: the `build_log_*.json` files.

Protocol: `render_sheets.py --project --group-splits` (one image per authored sheet, its pages
stacked), pixel-identical sheets dropped (gpio_headers), `compose_pairs.py --controls 4`,
`claude-opus-5-5` on the image and its mirror, `judge_report.py --head split`. Both runs: pages 3 /
ties 0 / whole 1, controls 4/4 TIE. $0.45 for the two runs.

The rule pre-registered on the issue before the head was built (split iff the planner proposes it
AND >= 6 label collisions whole) ships mcu whole and the other three split. Against main the head
changes one sheet (mcu): head 1 / ties 0 / base 0 — one pair, evidence not a gate (< 8 sheets).
`b30/build_log_head.json` and `d0/build_log_head.json` are the head on that rule: on both builds
its sheets are byte-identical to the whole arm's mcu and the split arm's other pages, so the mcu pair
above IS head vs main. netlist_partition ok, ERC 0 errors on rp2040_min. Default-build wall time,
box at load 9-12: main 1227 s, whole 1811 s, head 1437 s (1354 s of it the whole-sheet probe; the
final emit reuses the probe's layouts in process).

`measure.py`, `sig.py` and `judge_pipeline.sh` are the scratch scripts that produced this (paths
are the producing session's).
