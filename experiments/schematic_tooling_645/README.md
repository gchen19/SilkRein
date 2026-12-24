# #645: what should the schematic tools let the agent decide?

- `FINDINGS.md`: the audit of the claims, the other tools, today's latency and what the tools accept, and the recommendation.
- `PREREGISTRATION.md`: the paid test, its decision rules and cost. **Stage 1 (P against A, 12 cells) has been run: not separated** ([`results/stage1`](results/stage1/README.md)). Nothing further is approved.
- `arms/sheet_tool.py`: prototype of the agent-controlled arm. `example/` shows its input. Tests: `arms/test_sheet_tool.py`.

## Rerun for a new commit (free, no model)

    git fetch origin
    kicad_mcp/.venv/bin/python experiments/schematic_tooling_645/harness/run_free.py WORK <full sha> [<full sha 2>]

`WORK` is a directory outside every checkout. The script exports each commit there; it checks out no branch. It writes
`WORK/table.md`, `WORK/scores/<sha>.json` and, for two commits, sealed blind pairs in `WORK/pairs/`. Finished builds are kept.
Main's one-shot search needs many minutes per sheet, so run its commit once and keep `WORK`.

When the rule-layout work is finished, for look 1:

    pip install pyarrow fsspec aiohttp      # in a scratch environment, only for the download
    python <WORK/trees/<branch sha>>/experiments/open_schematics_366/corpus.py fetch WORK/held_out/open_schematics_366_test --split test
    ... run_free.py WORK <main sha> <branch sha> --look small1
    ... run_free.py WORK <main sha> <branch sha> --look large1

and then, only with the user's approval, once per pairs directory:

    ... judge_paid.py WORK/pairs/<a>_vs_<b> --max-usd 10                       # prints the plan, spends nothing
    ... judge_paid.py WORK/pairs/<a>_vs_<b> --max-usd 10 --key-file F --user-approved "who, when"

## The paid arms

    ... make_prompts.py WORK 1        # fills the prompts and prints the arm commands; starts nothing
    ... run_free.py WORK --stage 1 --extern P=WORK/arms/P_opus A=WORK/arms/A_opus    # grade and pair what they drew
