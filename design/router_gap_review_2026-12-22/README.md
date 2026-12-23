# Data and scripts for the router gap review (2026-12-22)

Rows and code behind [`../router_gap_review_2026-12-22.md`](../router_gap_review_2026-12-22.md).

| file | what |
|---|---|
| `sweep_rows.jsonl` | One row per route: baselines, the dial sweep, the KRT global-plan arms, `confirm_pour`, and the rp2040 runs |
| `holdout_and_defaults_rows.jsonl` | Unseen-board checks, plan runs with jitter (`q_*`), 900 s Trouting runs (`base900`), and the shipped defaults (`ship_coop`, `ship_4setups`) |
| `search_time_trouting.jsonl` | Time inside the search per board (`astar`, and `bigwin` for windows of 250,000 cells or more) |
| `lib.py`, `boards.py`, `oat.py`, `run_*.py`, `gp.py`, `hold.py` | Harness, board lists and arm definitions |
| `noise_table.py` | Recomputes the noise table from the rows. It still counts two arms that turned out to be defaults (`undir1`, `order_logic`, 12 trials), which the review leaves out |
| `escape_table.py` | Recomputes the ball-pitch table with the product's own fit checks |
| `krt_profile.py` | Wrapper that times KRT's Rust core |

Row fields: `unconnected` and `net_new_errors` come from KiCad's DRC after a refill, net of the stripped board. Tags `R:eps1` to
`R:eps3` are the jitter runs (+1, +2, +3 µm clearance). Other `R:` tags change geometry. The rest are router dials, defined in `oat.py`.
The tag `iter3x` is five times the default iterations, not three.

The scripts are a record, not a tool. They need `STUDY_DIR` set to a work folder with the stripped boards, `features.json`, and a
copy of Trouting patched to read its options from `TR_OPT`. The boards are not included: they belong to their authors.
