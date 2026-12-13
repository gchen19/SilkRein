# SR-2577 — the extended fab veto over the recorded rounds (2026-11-16)

The results note is `../../RESULTS_FAB_VETO_2577.md`. No ballot was bought and no board was
routed.

- `rows.json` — `harness/veto_sweep.py measure` on the 68 committed arm boards
  (`runs*/<circuit>/<arm>/<circuit>.kicad_pcb`), keyed by project directory: the recorded DRC
  verdict, every `validate_against_fab` violation, the via size/drill census, every
  `check_placement` courtyard overlap with its class, KiCad's own `courtyards_overlap` with
  the rule forced to `error`, and the pad conflicts.
- `tables.md` — `veto_sweep.py report` over that file, verbatim. The recorded verdicts are
  read from `../{main,d2,r3,r3_supp,r4}/verdicts.json` and
  `../{r5,r6,r7,r5_api_p2,stimulus_2541}/analysis.md`.

To regenerate, from the repo root with `PYTHONPATH=kicad_mcp` and the repo's venv python:

    experiments/authoring_ab_1792/harness/veto_sweep.py measure
    experiments/authoring_ab_1792/harness/veto_sweep.py report --md experiments/authoring_ab_1792/judging/veto_2577/tables.md

About 12 minutes for `measure` at `--jobs 4`.
