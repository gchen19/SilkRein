"""Grade a router of the trial (#1054): the pilot's grader, and pairs that must run as pairs.

    judge.py try  <cell> <board folder> <cpu seconds> [note]

``pairs.json`` in a board folder lists the pairs that are judged. A run that leaves no usable
answer, or a board so open that KiCad stops counting, has every connection open.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "pilot")]

import final
import grade
import pair_score

#: KiCad lists no more open connections than this.
KICAD_STOPS = 499
#: The limit sends its signal 5 s after the time given.
GRACE_S = 8


def judge(folder: Path, routes: dict, keep: Path | None = None) -> tuple[dict, dict]:
    p = json.loads((folder / "problem.json").read_text())
    got, where = grade.grade(folder, routes, keep)
    if got["open"] >= KICAD_STOPS or not (routes["tracks"] or routes["vias"]):
        got["open"] = got["connections"]
    broken = pair_score.broken_nets({"unconnected_items": where["open"]}, p)
    pairs = pair_score.measure(p, routes["tracks"], json.loads(
        (folder / "pairs.json").read_text()))
    bad = [r for r in pairs if not pair_score.kept(r, broken)]
    name = [n["name"] for n in p["nets"]]
    where["pairs_not_kept"] = [r | {"nets": [name[i] for i in r["pair"]],
                                    "open": bool(broken & set(r["pair"]))} for r in bad]
    size = got["connections"]
    return got | {"pairs": len(pairs), "pair_faults": len(bad),
                  "beside": [r["beside"] for r in pairs],
                  "score": round((got["open"] + got["new_errors"] + len(bad)) / size, 4)}, where


def attempt(cell: Path, folder: Path, seconds: float, note: str = "") -> dict:
    routes, how = grade.run(cell, folder, seconds)
    empty: dict = {"tracks": [], "vias": []}
    row = {"at": time.strftime("%H:%M:%S"), "board": folder.name, "limit_s": seconds, **how}
    try:
        if how["cpu_s"] > seconds + GRACE_S:            # it went on after the signal to stop
            routes, row["no_routes"] = None, "over the time limit"
        if (good := final.finite(routes)) is None:
            row.setdefault("no_routes", "a number in routes.json is not finite")
        got, where = judge(folder, good or empty, cell / "last" / f"{folder.name}.kicad_pcb")
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        row["bad_routes"] = str(exc)[:200]
        got, where = judge(folder, empty)
    except grade.subprocess.SubprocessError:
        row["bad_routes"] = "KiCad cannot read the board with these routes"
        got, where = judge(folder, empty)
    row |= got | {"note": note}
    (cell / "last" / f"{folder.name}.details.json").write_text(json.dumps(where, indent=1))
    with (cell / "history.jsonl").open("a") as f:
        f.write(json.dumps(row) + "\n")
    return row


def main() -> int:
    what, *rest = sys.argv[1:]
    cell, folder, seconds, *note = rest
    row = attempt(Path(cell).resolve(), Path(folder).resolve(), float(seconds), " ".join(note))
    print(json.dumps({k: x for k, x in row.items() if k != "beside"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
