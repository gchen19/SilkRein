#!/bin/bash
# Cross-caller blind pairs from the round-7 renders (E7 and A arms): Fable vs Opus vs Sonnet per circuit.
set -u
J=$HOME/tmp/judge_xcaller; H=$HOME/SilkRoute-worktrees/ctl-1852-xcaller/experiments/authoring_ab_1792/harness
PY=$HOME/SilkRoute/kicad_mcp/.venv/bin/python; export PYTHONPATH=$HOME/SilkRoute-worktrees/ctl-1852-xcaller/kicad_mcp
rm -rf $J/pairs; mkdir -p $J/pairs
seed=3100
for mod in sch pcb; do m=schematic; [ $mod = pcb ] && m=pcb
  for arm in E7 A; do
    # daq_node's A arm is one Fable build shared by every caller — drop it from the A sets (identical sides are controls, not pairs)
    for pr in fable:opus fable:sonnet opus:sonnet; do a=${pr%:*}; b=${pr#*:}
      da=$J/png/${mod}_${arm}_$a; db=$J/png/${mod}_${arm}_$b
      if [ $arm = A ]; then mkdir -p $J/png_A_nodaq; for x in $a $b; do rm -rf $J/png_A_nodaq/${mod}_$x; cp -r $J/png/${mod}_${arm}_$x $J/png_A_nodaq/${mod}_$x; rm -f $J/png_A_nodaq/${mod}_$x/daq_node.png; done; da=$J/png_A_nodaq/${mod}_$a; db=$J/png_A_nodaq/${mod}_$b; fi
      seed=$((seed+1))
      $PY $H/compose_pairs.py $J/pairs/${mod}_${arm}_${a}_vs_${b} --modality $m --controls 4 --seed $seed $a=$da $b=$db
    done
  done
done
ls $J/pairs | wc -l; find $J/pairs -name '*.png' ! -name '*_m.png' | wc -l
