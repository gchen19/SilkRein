"""The route table of the README, from data/: python total.py [board to leave out …]"""

import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).parent
#: not a placement's doing, so left out for both arms: see the README
FOOTPRINT = {"invalid_outline", "drill_out_of_range"}
RUNS = "routed_2 routed_2_again routed_merged routed_final routed_final_again".split()

sets = {n: b["set"] for n, b in json.loads((HERE / "boards.json").read_text()).items()}
rows = {}
for run in RUNS:  # a later run replaces the rows of its boards
    for line in (HERE / "data" / f"{run}.jsonl").read_text().splitlines():
        row = json.loads(line)
        rows[row["board"], row["arm"]] = row
total = {}
for (board, arm), row in rows.items():
    if "failed" in row or board in sys.argv[1:]:
        continue
    errors = sum(n for kind, n in row["errors"].items() if kind not in FOOTPRINT)
    clean = not (row["open"] or errors or row["cut_off"])
    for name in ("all", sets[board]):
        total.setdefault((name, arm), Counter()).update(
            boards=1, open=row["open"], errors=errors, clean=clean, vias=row["vias"]
        )
for key, value in sorted(total.items()):
    print(*key, dict(value))
