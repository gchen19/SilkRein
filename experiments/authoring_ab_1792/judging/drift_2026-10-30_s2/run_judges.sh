#!/bin/bash
# SR-2318 — re-judge under the amended judge_schematic.md. usage: run.sh [--dry-run|--no-wait]; idempotent, re-run collects
cd /home/user/SilkRoute/experiments/authoring_ab_1792; PY=../../kicad_mcp/.venv/bin/python; K="--key-file $HOME/.secrets/anthropic_key"; rc=0
STD=j1=claude-opus-5-5,j2_mirrored=claude-sonnet-5-5,j3=claude-fable-5-1
MIR=j1_mirrored=claude-opus-5-5,j2=claude-sonnet-5-5,j3_mirrored=claude-fable-5-1
R4=$HOME/silkroute-eval-data/r4_sch_pairs; D=$HOME/tmp/judge_2301
for b in batch1 batch2; do
  $PY harness/judge_api.py $R4/$b --out judging/r4_api/s2_std/$b --judges $STD --max-usd 5 $K "$@" || rc=1
  $PY harness/judge_api.py $R4/$b --out judging/r4_api/s2_mir/$b --judges $MIR --max-usd 5 $K "$@" || rc=1
done
$PY harness/judge_api.py $R4/identical/batch1 --out judging/r4_api/s2_ctrl_std/batch1 --judges $STD --max-usd 2 $K "$@" || rc=1
$PY harness/judge_api.py $R4/identical/batch1 --out judging/r4_api/s2_ctrl_mir/batch1 --judges $MIR --max-usd 2 $K "$@" || rc=1
for c in m1 r6; do for b in $D/pairs_$c/batch*; do bn=$(basename $b)
  $PY harness/judge_api.py $b --out judging/drift_2026-10-30_s2/$c/j_std/$bn --judges j1=claude-opus-5-5          --max-usd 3 $K "$@" || rc=1
  $PY harness/judge_api.py $b --out judging/drift_2026-10-30_s2/$c/j_mir/$bn --judges j1_mirrored=claude-opus-5-5 --max-usd 3 $K "$@" || rc=1
done; done; exit $rc
