#!/usr/bin/env bash
# The agent of .github/workflows/agent-review.yml: reads the PR's files in $PR_DIR
# and the checkout it runs in, and prints the CLI's result JSON.
#
# To try a prompt change on a real PR (it posts nothing), write diff.patch,
# files.txt, index.txt and pr.json as the workflow does, then:
#   PR_DIR=<dir> .github/agent_review/run.sh > review.json
#   python3 .github/agent_review/post.py --dry-run review.json
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cd "$here/../.."
: "${PR_DIR:?the directory holding the PR as text}"

# --restricted confines the file tools to the checkout and PR_DIR and ignores
# settings files; --strict-mcp-config loads no MCP server; dontAsk refuses
# whatever would prompt. Widening --tools changes what an injected PR can do.
{ echo "The pull request is in $PR_DIR."; echo; cat "$here/prompt.md"; } |
  command "${CLAUDE_BIN:-claude}" -p \
    --restricted --strict-mcp-config --permission-mode dontAsk \
    --tools "Read,Grep,Glob" \
    --add-dir "$PR_DIR" \
    --model "${REVIEW_MODEL:-claude-opus-5-6}" \
    --max-budget-usd "${REVIEW_MAX_USD:-5}" \
    --no-session-persistence \
    --output-format json --json-schema "$(cat "$here/schema.json")"
