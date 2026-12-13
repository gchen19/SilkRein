#!/usr/bin/env bash
# start.sh <ITEM> — arm a KRT ralph loop for the current Claude Code session.
#
# Writes the ralph-loop state file the plugin's Stop hook watches. The hook reads
# ".claude/ralph-loop.local.md" RELATIVE TO THE SESSION'S PROJECT ROOT, so this
# script writes there. By default that's $PWD — run start.sh from your session's
# project root, or set RALPH_STATE_DIR to override.
#
#   ./start.sh A1            # arm A1 in the current session, then let it run
#   RALPH_STATE_DIR=/home/user/SilkRoute ./start.sh A1
#
# After arming, the loop begins when the session next tries to stop: the SAME
# prompt is re-fed each iteration until the item's <promise> fires or max_iterations.
# Stop early with /cancel-ralph (or delete the state file).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ITEM_RAW="${1:-}"
[ -n "$ITEM_RAW" ] || { echo "usage: start.sh <A1|B1|V|CI|#5|C|T3>" >&2; exit 1; }

# Normalize item -> prompt file, promise, max_iterations (safety backstop).
case "$(echo "$ITEM_RAW" | tr 'a-z' 'A-Z')" in
  A1)        PROMPT=A1_dogbone.prompt.md;        PROMISE="A1 LOOP COMPLETE";    MAXIT=40 ;;
  B1)        PROMPT=B1_parser.prompt.md;         PROMISE="B1 LOOP COMPLETE";    MAXIT=30 ;;
  V)         PROMPT=V_validate.prompt.md;        PROMISE="V LOOP COMPLETE";     MAXIT=30 ;;
  CI)        PROMPT=CI_gate.prompt.md;           PROMISE="CI LOOP COMPLETE";    MAXIT=25 ;;
  H5|"#5"|5) PROMPT=H5_escape_rules.prompt.md;   PROMISE="H5 LOOP COMPLETE";    MAXIT=25 ;;
  C)         PROMPT=C_inner_congestion.prompt.md;PROMISE="C LOOP COMPLETE";     MAXIT=20 ;;
  T3)        PROMPT=T3_backlog.prompt.md;        PROMISE="T3 SUBITEM COMPLETE"; MAXIT=25 ;;
  *) echo "unknown item '$ITEM_RAW' (expected A1|B1|V|CI|#5|C|T3)" >&2; exit 1 ;;
esac

PROMPT_PATH="$SCRIPT_DIR/$PROMPT"
[ -f "$PROMPT_PATH" ] || { echo "prompt file missing: $PROMPT_PATH" >&2; exit 1; }

STATE_DIR="${RALPH_STATE_DIR:-$PWD}"
STATE_FILE="$STATE_DIR/.claude/ralph-loop.local.md"
if [ -f "$STATE_FILE" ]; then
  echo "⚠ a ralph loop is already armed at $STATE_FILE" >&2
  echo "  cancel it first (/cancel-ralph or rm that file) before arming another." >&2
  exit 1
fi
mkdir -p "$STATE_DIR/.claude"

{
  echo "---"
  echo "active: true"
  echo "iteration: 1"
  echo "session_id: ${CLAUDE_CODE_SESSION_ID:-}"
  echo "max_iterations: $MAXIT"
  echo "completion_promise: \"$PROMISE\""
  echo "started_at: \"$(date -u +%Y-%m-%dT%H:%M:%SZ)\""
  echo "---"
  echo ""
  cat "$PROMPT_PATH"
} > "$STATE_FILE"

echo "🔄 Armed ralph loop: $ITEM_RAW"
echo "   prompt:   $PROMPT_PATH"
echo "   promise:  <promise>$PROMISE</promise>  (output ONLY when truly DONE/NO-GO)"
echo "   max iter: $MAXIT (safety backstop; the item's honest STOP should fire first)"
echo "   state:    $STATE_FILE"
echo "   session:  ${CLAUDE_CODE_SESSION_ID:-<none — legacy mode: blocks ALL sessions in this project>}"
echo
echo "The loop runs in THIS session. Monitor: grep '^iteration:' '$STATE_FILE'"
echo "Cancel: /cancel-ralph"
