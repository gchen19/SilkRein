#!/bin/bash
# SR-2389 — per-sheet judging of two hierarchical arms.
# usage: judge_pipeline.sh <tag> <armA>=<dirA> <armB>=<dirB> [render flags: --group-splits --root --stack --stack-only]
# env: NOJUDGE=1 stops after compose (free: eyeball the pairs first). Re-run without it to judge; renders are reused.
set -euo pipefail
S=/tmp/scratch
H=/home/user/SilkRoute/experiments/authoring_ab_1792/harness
PY=/home/user/SilkRoute/kicad_mcp/.venv/bin/python
TAG=$1; A=$2; B=$3; shift 3; FLAGS="$*"
STACK_ONLY=0; case " $FLAGS " in *" --stack-only "*) STACK_ONLY=1; FLAGS="${FLAGS/--stack-only/--stack}";; esac
NA=${A%%=*}; DA=${A#*=}; NB=${B%%=*}; DB=${B#*=}
W=$S/judge_$TAG; mkdir -p $W
if [ ! -d $W/pairs ]; then
  for arm in "$NA=$DA" "$NB=$DB"; do n=${arm%%=*}; d=${arm#*=}; mkdir -p $W/png/$n
    for proj in $d/*/; do ls $proj/*.kicad_pro >/dev/null 2>&1 || continue
      $PY $H/render_sheets.py $W/png/$n --project $FLAGS $proj; done
    [ $STACK_ONLY = 1 ] && rm -f $W/png/$n/*__*.png
  done
  $PY $H/compose_pairs.py $W/pairs --modality schematic --controls 4 $NA=$W/png/$NA $NB=$W/png/$NB
fi
[ "${NOJUDGE:-0}" = 1 ] && { echo "composed only: $W/pairs"; exit 0; }
for b in $W/pairs/batch*; do
  $PY $H/judge_api.py $b --out $W/j_std/$(basename $b) --judges j1=claude-opus-5-5          --max-usd 3 --key-file ~/.secrets/anthropic_key
  $PY $H/judge_api.py $b --out $W/j_mir/$(basename $b) --judges j1_mirrored=claude-opus-5-5 --max-usd 3 --key-file ~/.secrets/anthropic_key
done
$PY $H/judge_report.py $W/pairs --head $NB --runs $W/j_std $W/j_mir | tee $W/report.txt
