#!/bin/bash
# Round-gate panel (3 judges, both orders) on the cross-caller pair sets. Phase 1 submits every batch (--no-wait), phase 2 collects.
set -u
J=$HOME/tmp/judge_xcaller; H=$HOME/SilkRoute-worktrees/ctl-1852-xcaller/experiments/authoring_ab_1792/harness
PY=$HOME/SilkRoute/kicad_mcp/.venv/bin/python; export PYTHONPATH=$HOME/SilkRoute-worktrees/ctl-1852-xcaller/kicad_mcp
STD=j1=claude-opus-5-5,j2_mirrored=claude-sonnet-5-5,j3=claude-fable-5-1
MIR=j1_mirrored=claude-opus-5-5,j2=claude-sonnet-5-5,j3_mirrored=claude-fable-5-1
for phase in submit collect; do
  extra=""; [ $phase = submit ] && extra="--no-wait"
  for set in $J/pairs/*; do sn=$(basename $set); for b in $set/batch*; do bn=$(basename $b)
    echo "== $phase $sn $bn std"; $PY $H/judge_api.py $b --out $J/ballots/$sn/std/$bn --judges $STD --effort high --max-usd 3 --key-file ~/.secrets/anthropic_key $extra
    echo "== $phase $sn $bn mir"; $PY $H/judge_api.py $b --out $J/ballots/$sn/mir/$bn --judges $MIR --effort high --max-usd 3 --key-file ~/.secrets/anthropic_key $extra
  done; done
done
echo JUDGE_DONE
