# SR-3115 — the proposed PCB judge wording, measured on the second engineer ballot's pairs (2026-12-10)

The results note is `../../RESULTS_PROMPT3_3115.md`. `PREREGISTRATION.md` (committed before the
first ballot) fixes the wording, the pairs, what was cut to fit the spend rule, and the adoption
rule. The production prompt `../../prompts/judge_pcb.md` is not changed here.

| | |
|---|---|
| `prompts/judge_pcb.md` | the proposed wording: the production prompt with the four lines of `experiments/human_anchor_2547/RESULTS.md` applied |
| `run_judge.py` | `harness/judge_api.py` pointed at that prompt; refuses any other hash |
| `assemble.py` | builds the 24-pair batch from the regenerated pair images of the committed sets |
| `pairs/p10_current/` | sealed key and manifest of ballot pair p10 (`compose_pairs.py --seed 3115`) |
| `pairs/proposed/` | sealed key, manifest, `images.json` (pixel size and sha256 of each image sent), `fable_order.json` |
| `ballots/p10_current/{std,mir}/batch1/` | p10 under the current prompt, three judges, both orders |
| `ballots/proposed/{std,mir}/batch1/` | the 24 pairs under the proposed prompt (Opus and Sonnet on all; Fable on the pairs the pre-registration names) |
| `score_3115.py` | the scorer; runs from the repo alone; `analysis.md` is its verbatim output |
| `judge.log` | the paid runs' output |

No PNG is committed. Each `api_run.json` carries per-ballot tokens, USD, the pixels sent,
`system_sha256.pcb` and `stimulus_kind.pcb`.

## Reproduce

From the repo root, `PY="env PYTHONPATH=$PWD/kicad_mcp kicad_mcp/.venv/bin/python"`, `W` any scratch
directory, `X=experiments/authoring_ab_1792`, `D=$X/judging/prompt3_3115`:

```bash
W=$W/natural bash $X/judging/stimulus_2541/judge_pipeline.sh render      # the committed arm boards, re-rendered
W=$W/natural bash $X/judging/stimulus_2541/judge_pipeline.sh compose
P="$PY experiments/judge_planted_defects_2542/planted.py"; S=experiments/judge_planted_defects_2542/subset_stack.json
for st in build render compose; do $P $st --out $W/planted --boards rp2040_min daq_node --subset $S; done
mkdir -p $W/p10/png/E5_fable $W/p10/png/E7_opus
cp $W/natural/png/r6_ref/daq_node__E5_fable.png $W/p10/png/E5_fable/daq_node.png
cp $W/natural/png/r7_E7/daq_node__opus.png      $W/p10/png/E7_opus/daq_node.png
$PY $X/harness/compose_pairs.py $W/p10/pairs --modality pcb --controls 0 --seed 3115 E5_fable=$W/p10/png/E5_fable E7_opus=$W/p10/png/E7_opus
$PY $D/assemble.py $W           # refuses unless keys and pixel sizes are the committed ones
# judging: harness/judge_api.py for p10_current, $D/run_judge.py for proposed; the commands and
# their --max-usd are in judge.log. Every run is idempotent: nothing already answered is re-bought.
$PY $D/score_3115.py > $D/analysis.md
```
