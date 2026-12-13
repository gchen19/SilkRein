#!/bin/bash
# usage: drive.sh <timeout_s> <engines> <arms-comma> <board>...
S=/tmp/scratch
PY=/home/user/SilkRoute/kicad_mcp/.venv/bin/python
CACHE=$HOME/.runner-cache/router_bench
declare -A TREE=( [base]=$HOME/SilkRoute-worktrees/ctl-3436-base [base2]=$HOME/SilkRoute-worktrees/ctl-3436-base [head]=$HOME/SilkRoute-worktrees/3436-krt-drc-all-track-errors [head2]=$HOME/SilkRoute-worktrees/3436-krt-drc-all-track-errors )
TMO=$1; ENG=$2; IFS=, read -ra ARMS <<< "$3"; shift 3
export FREEROUTING_JAVA=/home/user/.local/opt/jdk25/bin/java
export SILKROUTE_FR_PASS_CAPS=off
export SILKROUTE_REAL_KICAD_CLI=$S/kcli_logger.sh
gate() {
  while :; do
    l=$(cut -d' ' -f1 /proc/loadavg)
    fr=$(pgrep -f 'java.*freerouting' | head -1)
    $PY ${TREE[head]}/kicad_mcp/kicad_mcp/ci_solver_job.py >/dev/null 2>&1; sj=$?
    if awk "BEGIN{exit !($l < 12)}" && [ -z "$fr" ] && [ $sj -eq 0 ]; then return; fi
    echo "$(date +%T) WAIT load=$l fr=${fr:-none} solverjob=$sj" >> $S/drive.log
    sleep 60
  done
}
for b in "$@"; do
  key=$(ls -d $CACHE/$b-* | while read d; do echo $d; done)
  for arm in "${ARMS[@]}"; do
    w=$S/$arm/work/$b; mkdir -p $w
    src=$(cat $S/cache_dirs/$b)
    for f in pre.kicad_pcb pre.kicad_pro pre.kicad_prl pre.kicad_dru; do [ -f $src/$f ] && cp $src/$f $w/$f; done
    gate
    l0=$(cat /proc/loadavg)
    echo "$(date +%T) START $arm $b load=[$l0]" >> $S/drive.log
    ( cd ${TREE[$arm]}/kicad_mcp && KCLI_LOG=$S/$arm/kcli_$b.log nice -n 10 $PY scripts/router_bench.py run $b --engines $ENG --reuse-pre --timeout $TMO --work $S/$arm/work --out $S/$arm/rows.jsonl ) > $S/$arm/run_$b.log 2>&1
    rc=$?
    l1=$(cat /proc/loadavg)
    echo "$(date +%T) END   $arm $b rc=$rc load=[$l1]" >> $S/drive.log
    echo "{\"arm\":\"$arm\",\"board\":\"$b\",\"rc\":$rc,\"load_start\":\"$l0\",\"load_end\":\"$l1\",\"t_end\":\"$(date -Is)\"}" >> $S/loads.jsonl
  done
done
echo "$(date +%T) DONE $*" >> $S/drive.log
