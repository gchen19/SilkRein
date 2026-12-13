#!/bin/bash
# runset.sh <worktree> <outroot> <jobs> <listfile>: copy of i3000/runset3.sh (round-4 harness), default builds, 8 h each
WT=$1; OUT=$2; J=$3; L=$4
mkdir -p $OUT; export PYTHONPATH=$WT/kicad_mcp; cd $WT/kicad_mcp; git -C $WT rev-parse HEAD > $OUT/commit.txt 2>/dev/null
xargs -a $L -P$J -I{} sh -c 's="{}"; n=${s##*=}; date +%s > '$OUT'/$n.start; nice -n8 timeout 28800 .venv/bin/python /home/user/tmp/i3000/bld.py ${s%%=*} '$OUT' $n >> '$OUT'/log.txt 2>'$OUT'/$n.err; echo "$n rc=$? t=$(( $(date +%s) - $(cat '$OUT'/$n.start) ))" >> '$OUT'/done.txt'
echo ALLDONE >> $OUT/done.txt
