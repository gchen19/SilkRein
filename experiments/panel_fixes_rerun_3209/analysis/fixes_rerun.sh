#!/usr/bin/env bash
W=~/SilkRoute-worktrees/ctl-3209-panel-fixes-rerun; R=$W/experiments/panel_fixes_rerun_3209/main; mkdir -p $R; cd $W/kicad_mcp
S=respin_change_request,usb_hs_si,soc_bringup_straps,connector_elicited,oos_reroute,buck_5v_2a,enclosure_fit,rf_layout_rules
CC=$(mktemp -d ~/tmp/paidruns/claude-config-fixes.XXXX); TD=$(mktemp -d ~/tmp/paidruns/tmp-fixes.XXXX)
echo "start $(date -u +%FT%TZ) head=$(git rev-parse --short=9 HEAD)" > $R/status.log
CLAUDE_CONFIG_DIR=$CC TMPDIR=$TD PYTHONPATH=$W/kicad_mcp ANTHROPIC_API_KEY="$(cat ~/.secrets/anthropic_key)" \
  .venv/bin/python ../evals/paid/scenario_panel.py --model claude-opus-5-5 --scenarios $S --trials 1 \
  --max-usd 40 --runs-dir $R/runs --out $R/scenarios.json > $R/panel.log 2>&1
echo "exit=$? end $(date -u +%FT%TZ)" >> $R/status.log
echo PANEL_DONE >> $R/status.log
