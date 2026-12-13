#!/usr/bin/env bash
here=$(cd "$(dirname "$0")/.." && pwd)
for n in 0 1; do for tree in $HOME/SilkRoute-worktrees/ctl-3447-replay $HOME/SilkRoute-worktrees/3447-fit-first; do
  pp=$tree/kicad_mcp; for d in $tree/packages/*/src; do pp=$pp:$d; done
  echo "== tree $tree build $n $(uptime)"
  (cd $tree/kicad_mcp && PYTHONPATH=$pp .venv/bin/python -W ignore $here/soc_timing.py $n 2>&1 | grep "^SOC")
done; done
echo ALL DONE
