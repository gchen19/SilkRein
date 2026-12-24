#!/usr/bin/env bash
# sheet_tool.py with this checkout's packages on the path, for an arm that knows nothing about the repository.
# SHEET_REPO takes packages and drafting rules (experiments/rule_layout) from another checkout, always both from the same one.
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
own=$(cd "$here/../../.." && pwd)
repo=${SHEET_REPO:-$own}
paths=$(printf '%s:' "$repo"/packages/*/src)
unset KICAD_API_SOCKET
PYTHONPATH="$paths$repo/kicad_mcp:$repo/experiments/rule_layout" KICAD_MCP_NO_IPC=1 exec "${SHEET_PY:-$own/kicad_mcp/.venv/bin/python}" "$here/sheet_tool.py" "$@"
