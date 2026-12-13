#!/bin/bash
# usage: run.sh <script.py> [args...]  — always this worktree's kicad_mcp on PYTHONPATH
cd "$(dirname "$0")"
export PYTHONPATH=/home/user/SilkRoute/kicad_mcp
exec /home/user/SilkRoute/kicad_mcp/.venv/bin/python "$@"
