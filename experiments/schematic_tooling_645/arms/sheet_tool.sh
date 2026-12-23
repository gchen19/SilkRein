#!/usr/bin/env bash
# sheet_tool.py with this checkout's packages on the path, for an arm that knows nothing about the repository.
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$here/../../.." && pwd)
paths=$(printf '%s:' "$repo"/packages/*/src)
unset KICAD_API_SOCKET
PYTHONPATH="$paths$repo/kicad_mcp" KICAD_MCP_NO_IPC=1 exec "${SHEET_PY:-$repo/kicad_mcp/.venv/bin/python}" "$here/sheet_tool.py" "$@"
