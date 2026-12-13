# Cross-caller judging of the round-7 arms (ballots 2026-11-06, SR-2437 / SR-1852)

Round 7 (`../r7`) judged each caller's E7 against its own A. This set re-pairs the **same round-7 renders across callers**: for each circuit and modality, Fable vs Opus, Fable vs Sonnet and Opus vs Sonnet, once for the E7 arms and once for the A arms. daq_node's A arm is one Fable build shared by every caller, so the A sets hold rp2040_min and afe4ch only. The results note is `../../RESULTS_XCALLER.md`.

**Pair sets** live in `pairs/<modality>_<arm>_<a>_vs_<b>/` (12 sets).
- `key.json` is the sealed side key written by `compose_pairs.py` (seeds 3101–3112 in the order `scripts/xcaller_compose.sh` runs them); `batch1/manifest.json` lists the composed images.
- The PNGs are not committed. `scripts/xcaller_compose.sh` regenerates them from the round-7 renders (`~/tmp/judge_r7/png/{sch,pcb}_{E7,A}/<circuit>__<caller>.png`, which `../r7/judge_pipeline.sh render` rebuilds from the graded arms); the sides are seeded, so the key matches.
- Each 3-fixture set carries 3 pixel-identical controls, each 2-fixture set 2 (`compose_pairs.py` caps controls at the fixture count): 30 real pairs, 30 controls.

**Ballots** live in `ballots/<set>/{std,mir}/batch1/` and are `judge_api.py` output, effort high.
- STD = `j1=claude-opus-5-5,j2_mirrored=claude-sonnet-5-5,j3=claude-fable-5-1`; MIR is each judge in the other orientation. `api_run.json` carries per-ballot tokens, USD and the prompt hashes (schematic `4568f3f9…` SR-2318, PCB `a7faabd7…` SR-2145).
- Spend: $7.60 across the 24 runs. `--max-usd 2` refused the 6-pair sets on their worst case ($2.21); the second pass in `judge.log` used 3.

**`report.txt`** is `judge_report.py --head <second caller>` per set: the tally, the control false preferences (0 per judge in every set) and one line per pair with every judge's ballots and the first reason.

**`scripts/`** hold the two drivers as run (`xcaller_compose.sh`, `xcaller_judge.sh`); paths point at the session's control worktree (`~/SilkRoute-worktrees/ctl-1852-xcaller`, main 56e65498).
