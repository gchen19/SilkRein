#!/bin/bash
# usage: judge_pipeline.sh <tag> <armA>=<dirA> <armB>=<dirB> <projects comma list>   (B is "head" in the report)
set -euo pipefail
S=/tmp/scratch
W=/home/user/SilkRoute
H=$W/experiments/authoring_ab_1792/harness
PY=/home/user/SilkRoute/kicad_mcp/.venv/bin/python
export PYTHONPATH=$W/kicad_mcp
TAG=$1; A=$2; B=$3; PROJ=$4
NA=${A%%=*}; DA=${A#*=}; NB=${B%%=*}; DB=${B#*=}
J=$S/judge_$TAG; mkdir -p $J
if [ ! -d $J/pairs ]; then
  for arm in "$NA=$DA" "$NB=$DB"; do n=${arm%%=*}; d=${arm#*=}; mkdir -p $J/png/$n
    for p in ${PROJ//,/ }; do $PY $H/render_sheets.py $J/png/$n --project --group-splits $d/$p; done
  done
  # drop sheets whose two arms are pixel-identical (guaranteed TIEs; controls cover the floor)
  for f in $J/png/$NA/*.png; do b=$(basename $f); if cmp -s $f $J/png/$NB/$b; then echo "identical, dropped: $b"; rm $f $J/png/$NB/$b; fi; done
  $PY $H/compose_pairs.py $J/pairs --modality schematic --controls 4 $NA=$J/png/$NA $NB=$J/png/$NB
fi
[ "${NOJUDGE:-0}" = 1 ] && { echo "composed only: $J/pairs"; exit 0; }
for b in $J/pairs/batch*; do
  $PY $H/judge_api.py $b --out $J/j_std/$(basename $b) --judges j1=claude-opus-5-5          --max-usd 1.5 --key-file ~/.secrets/anthropic_key
  $PY $H/judge_api.py $b --out $J/j_mir/$(basename $b) --judges j1_mirrored=claude-opus-5-5 --max-usd 1.5 --key-file ~/.secrets/anthropic_key
done
$PY $H/judge_report.py $J/pairs --head $NB --runs $J/j_std $J/j_mir | tee $J/report.txt
