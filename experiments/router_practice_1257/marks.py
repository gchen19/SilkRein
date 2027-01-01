"""Grade a router of the trial (#1257).

    marks.py try <cell> <board> <cpu seconds> [note]

As ``router_brief_1054/trial/judge.py``, but the router reads the agent's own files, while the
list of judged pairs and the bare board's report stay in a folder that no agent has.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "router_brief_1054"
sys.path[:0] = [str(HERE), str(OLD / "trial"), str(OLD / "pilot")]

import final
import grade
import judge


def attempt(cell: Path, mine: Path, held: Path, seconds: float, note: str = "") -> dict:
    """``mine``: the folder that the router reads; ``held``: the same board for the grader."""
    routes, how = grade.run(cell, mine, seconds)
    empty: dict = {"tracks": [], "vias": []}
    row = {"at": time.strftime("%H:%M:%S"), "board": mine.name, "limit_s": seconds, **how}
    try:
        if how["cpu_s"] > seconds + judge.GRACE_S:
            routes, row["no_routes"] = None, "over the time limit"
        if (good := final.finite(routes)) is None:
            row.setdefault("no_routes", "a number in routes.json is not finite")
        got, where = judge.judge(held, good or empty, cell / "last" / f"{mine.name}.kicad_pcb")
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        row["bad_routes"] = str(exc)[:200]
        got, where = judge.judge(held, empty)
    except grade.subprocess.SubprocessError:
        row["bad_routes"] = "KiCad cannot read the board with these routes"
        got, where = judge.judge(held, empty)
    row |= got | {"note": note}
    (cell / "last" / f"{mine.name}.details.json").write_text(json.dumps(where, indent=1))
    with (cell / "history.jsonl").open("a") as f:
        f.write(json.dumps(row) + "\n")
    return row


def main() -> int:
    _, cell, board, seconds, *note = sys.argv[1:]
    cell = Path(cell).resolve()
    held = json.loads((Path(os.environ["TRIAL_GRADER"]) / f"{cell.name}.json").read_text())
    if board not in held:
        print(f"boards here: {', '.join(held)}")
        return 2
    row = attempt(cell, cell / "boards" / board, Path(held[board]), float(seconds),
                  " ".join(note))
    print(json.dumps({k: x for k, x in row.items() if k != "beside"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
