#!/bin/bash
# #649 — judge the composed pairs: Opus in both orders, then the tally. PAID, about $0.025 a pair.
# usage: judge.sh <pairs_dir> <key_file>        DRY=1 prints the estimate and sends nothing
# The $3 cap holds for each judge_api.py call, so per order AND per batch. This set is one batch: $6 at most.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); ROOT=$(cd "$HERE/../../../.." && pwd); H=$HERE/../../harness
PY=${PY:-$ROOT/.venv/bin/python}; P=$(cd "$1" && pwd); OUT=$(dirname "$P")
for b in "$P"/batch*; do
  for run in j_std:j1 j_mir:j1_mirrored; do
    "$PY" "$H/judge_api.py" "$b" --out "$OUT/${run%%:*}/$(basename "$b")" \
      --judges "${run##*:}=claude-opus-5-5" --max-usd 3 --key-file "$2" ${DRY:+--dry-run} ||
      [ -n "${DRY:-}" ]          # an estimate exits 1: its ballots are not bought. A paid run stops; run it again
  done
done
[ -n "${DRY:-}" ] || "$PY" "$H/judge_report.py" "$P" --head head --runs "$OUT/j_std" "$OUT/j_mir" | tee "$OUT/report.txt"
