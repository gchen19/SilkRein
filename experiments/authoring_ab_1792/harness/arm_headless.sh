#!/usr/bin/env bash
# SR-2082 — run ONE arm as a headless `claude -p` process billed to an API key, instead of an
# in-session sub-agent. Prices an arm; it is not a round.
#
# usage: arm_headless.sh <filled_prompt.md> <out_dir> <model_id> <max_usd> <key_file>
#
# Writes <out_dir>/_headless/{transcript.jsonl, stderr.log, cmd.txt}; the last transcript line
# is the CLI's result record (total_cost_usd, usage, num_turns, duration_ms).
#
# The key is set on THIS process's environment only. The agent gets no MCP server (the arm
# prompts call the tool functions from Python) and none of the invoking user's settings.
set -euo pipefail
prompt=$1 out=$2 model=$3 max_usd=$4 key_file=$5
mkdir -p "$out/_headless"
echo '{"mcpServers": {}}' > "$out/_headless/mcp.json"
cmd=(claude -p --model "$model" --output-format stream-json --verbose
     --max-budget-usd "$max_usd"
     --mcp-config "$out/_headless/mcp.json" --strict-mcp-config
     --setting-sources project,local
     --allowedTools "Bash,Read,Write,Edit,Glob,Grep")
printf '%q ' "${cmd[@]}" > "$out/_headless/cmd.txt"
cd "$out"
ANTHROPIC_API_KEY="$(cat "$key_file")" "${cmd[@]}" < "$prompt" \
    > "$out/_headless/transcript.jsonl" 2> "$out/_headless/stderr.log"
