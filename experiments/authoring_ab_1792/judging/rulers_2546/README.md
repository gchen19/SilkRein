# SR-2546 — layout rulers back-filled over rounds 6 and 7 (2026-11-09)

The results note is `../../RESULTS_LAYOUT_RULERS_2546.md`. No ballot was bought here and no
board was routed.

- `rows.json` — `harness/layout_rulers.py` on the 34 committed boards a round-6 or round-7 PCB
  pair shows (`runs_r7/`, `runs_r6/`, `runs_r5/` E arms, `runs/<c>/A`, `runs_r3/<c>/A_<model>`,
  `runs_r3/daq_node/A`), keyed by project directory.
- `planted_rows.json` — the same on the 50 boards of the planted-defect set
  (`experiments/judge_planted_defects_2542`: 3 clean + 47 variants), keyed `<board>/<variant>`.
- `tables.md` — `backfill_rulers.py report` over those two files, verbatim. The verdicts it
  uses are read from `../r6/analysis.md`, `../r7/analysis.md` and `../stimulus_2541/analysis.md`.

To regenerate, from the repo root with `PYTHONPATH=kicad_mcp` and the repo's venv python:

    harness/backfill_rulers.py measure
    ../judge_planted_defects_2542/planted.py build --out <dir>      # no API, no router
    harness/backfill_rulers.py planted --boards <dir>
    harness/backfill_rulers.py report --md judging/rulers_2546/tables.md

(paths relative to `experiments/authoring_ab_1792/`). About 4 minutes for `measure` and 5 for
`planted` at `--jobs 3` on a loaded box. Two runs gave identical rows.
