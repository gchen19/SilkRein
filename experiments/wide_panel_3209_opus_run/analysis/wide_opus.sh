#!/usr/bin/env bash
W=~/SilkRoute-worktrees/ctl-3209-wide-panel-opus; R=$W/experiments/wide_panel_3209_opus_run/main; mkdir -p $R; cd $W/kicad_mcp
CC=$(mktemp -d ~/tmp/paidruns/claude-config-wide.XXXX); TD=$(mktemp -d ~/tmp/paidruns/tmp-wide.XXXX)
echo "start $(date -u +%FT%TZ) cc=$CC" > $R/status.log
CLAUDE_CONFIG_DIR=$CC TMPDIR=$TD PYTHONPATH=$W/kicad_mcp ANTHROPIC_API_KEY="$(cat ~/.secrets/anthropic_key)" \
  .venv/bin/python ../evals/paid/scenario_panel.py --model claude-opus-5-5 --scenarios wide --trials 1 \
  --max-usd 45 --runs-dir $R/runs --out $R/scenarios.json > $R/panel.log 2>&1
echo "exit=$? end $(date -u +%FT%TZ)" >> $R/status.log
echo PANEL_DONE >> $R/status.log
