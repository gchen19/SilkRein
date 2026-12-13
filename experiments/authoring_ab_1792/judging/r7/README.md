# SR-2378 round 7 judging (arms 2026-11-02, ballots 2026-11-04)

**Pair sets** live in `pairs/<root>/`.
- `key.json` is the sealed side key written by `compose_pairs.py`: seeds 2378–2381 for primary_sch, primary_pcb, secondary_sch and secondary_pcb, with 4 pixel-identical controls per set.
- `batch1/manifest.json` lists the composed images.
- The PNGs are not committed. To regenerate them, run `judge_pipeline.sh render compose` over the graded arm copies listed in `arms_r7.json`. The sides are seeded, so the key will match.

**Ballots** live in `ballots/<root>/{std,mir}/batch1/` and are `judge_api.py` output.
- STD = `j1=claude-opus-5-5,j2_mirrored=claude-sonnet-5-5,j3=claude-fable-5-1`; MIR is each judge in the other orientation. Effort is high.
- `api_run.json` carries per-ballot tokens, USD and the prompt hashes. The schematic prompt is `4568f3f98581…` (SR-2318); the PCB prompt is `a7faabd7bdac…`.
- `ballots/primary_sch_oldprompt/` is the continuity pass under the rounds 1–6 schematic prompt (`dc8ddb5c834e…`). It is reported but is not the gate.

**Other files**
- `analysis.md` is the verbatim output of `judge_pipeline.sh report`: `judge_report.py` per root, then `harness/analyze_r7.py`.
- `arms_r7.json` and `forfeits.json` (empty: every arm delivered) are the analysis inputs. Their paths point at the scratch copies that were graded. The arms themselves are in `runs_r7/`, `runs_r6/`, `runs/<c>/A`, `runs_r3/<c>/A_<model>` and `runs_r3/daq_node/A`.
- `grade_all.sh` / `grade_all.log` hold the `evaluate.py` re-grade of all 25 projects.
- `judge.log` is the API run log.
- `run.log` is the coordinator's timeline: wave launches, arm reports with their friction notes, the SR-2386 check, and spend.
