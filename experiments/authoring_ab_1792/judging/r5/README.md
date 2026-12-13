# SR-2005 round 5 judging (2026-10-18)

Pair sets (`pairs/<root>/`): `key.json` is the sealed side key written by `compose_pairs.py` (seeds 2005–2008, 4 pixel-identical controls per set); `batch1/manifest.json` lists the composed pair images. The composed PNGs (45 MB) are not committed — regenerate with `judge_pipeline.sh render compose` from `runs_r5/` and the round-4 / A projects; sides are seeded so the key matches.

Ballots (`ballots/<root>/{std,mir}/batch1/`): `judge_api.py` output, STD = `j1=claude-opus-5-5,j2_mirrored=claude-sonnet-5-5,j3=claude-fable-5-1`, MIR = the other orientation per judge; effort high; `api_run.json` carries per-ballot tokens and USD.

`analysis.md` is the verbatim output of `judge_pipeline.sh report` (judge_report.py per root, then `harness/analyze_r5.py`). `arms_r5.json` / `forfeits.json` are the analysis inputs; `judge.log` is the API run log; `grade_all.sh` regraded the 25 arms with `harness/evaluate.py`.
