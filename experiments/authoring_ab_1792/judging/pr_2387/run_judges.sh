#!/bin/bash
# usage: run_judges.sh [extra judge_api args]   — idempotent: re-run collects
cd /home/user/SilkRoute/experiments/authoring_ab_1792
W=/home/user/tmp/judge_2387; PY=../../kicad_mcp/.venv/bin/python; rc=0
for c in main r6; do for b in $W/pairs_$c/batch*; do bn=$(basename $b)
  $PY harness/judge_api.py $b --out $W/j_${c}_std/$bn --judges j1=claude-opus-5-5          --max-usd 4 --key-file ~/.secrets/anthropic_key "$@" || rc=1
  $PY harness/judge_api.py $b --out $W/j_${c}_mir/$bn --judges j1_mirrored=claude-opus-5-5 --max-usd 4 --key-file ~/.secrets/anthropic_key "$@" || rc=1
done; done; exit $rc
