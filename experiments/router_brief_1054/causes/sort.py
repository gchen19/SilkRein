"""Sort what went wrong in the runs of ``run.py`` by the fact behind it (#1054).

    sort.py <work> <rows.jsonl> [--form given] [--show KIND] [--board c01]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from functools import cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2] / "kicad_mcp/scripts")]

from router_bench import mask_bridge_is_error


def errors(rep: dict) -> list[dict]:
    return [v for v in rep.get("violations", rep.get("errors", [])) if v["severity"] == "error"
            and (v["type"] != "solder_mask_bridge" or mask_bridge_is_error(v))]


def key(v: dict) -> tuple:
    return v["type"], tuple(sorted((re.sub(r", length.*", "", i["description"]), i["pos"]["x"],
                                    i["pos"]["y"]) for i in v["items"]))


@cache
def bare(work: Path, board: str) -> Counter:
    rep = json.loads((work / "boards" / board / "board.drc.json").read_text())
    return Counter(map(key, errors(rep)))


def thing(text: str) -> str:
    """What an item is, without its net and part."""
    word = text.split(" [")[0].split(" of ")[0].split(" on ")[0]
    return re.sub(r"\s*\d+\S*$|\s+\S*\d\S*$", "", word) or word


def cause(v: dict) -> str:
    """The rule behind an error, and between what."""
    kind, what = v["type"], sorted(thing(i["description"]) for i in v["items"])
    own = re.search(r"\(([^;()]*?)\s*(?:clearance|width|spoke)?[^;()]*;?", v["description"])
    if kind in ("clearance", "hole_clearance", "copper_edge_clearance"):
        rule = (own[1] if own else "").strip()[:40]
        return f"{kind}: {' - '.join(what)} ({rule})"
    if kind == "starved_thermal":
        return kind + (": isolated island" if "isolated" in v["description"] else ": spokes")
    return kind


def report(work: Path, row: dict) -> dict:
    name = f"{row['board']}.{row['form']}.details.json"
    return json.loads((work / "routers" / row["router"] / "last" / name).read_text())


def new_errors(work: Path, row: dict) -> list[dict]:
    left, out = Counter(bare(work, row["board"])), []
    for v in errors(report(work, row)):
        if left[key(v)] > 0:
            left[key(v)] -= 1
        else:
            out.append(v)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("work", type=Path), ap.add_argument("rows", type=Path)
    for flag in ("--show", "--board"):
        ap.add_argument(flag)
    ap.add_argument("--form", default="given")
    a = ap.parse_args()
    rows = [r for r in map(json.loads, a.rows.read_text().splitlines())
            if r["form"] == a.form and a.board in (None, r["board"])]
    count, boards, runs = Counter(), defaultdict(set), defaultdict(set)
    for r in rows:
        for v in new_errors(a.work, r) if "kinds" in r else ():
            c = cause(v)
            count[c] += 1
            boards[c].add(r["board"]), runs[c].add((r["router"], r["board"]))
            if a.show and a.show in c:
                print(r["router"], r["board"], v["description"], "|",
                      " | ".join(f"{i['description']} @{i['pos']['x']},{i['pos']['y']}"
                                 for i in v["items"]))
    print(f"{len(rows)} runs of form {a.form}; failed: {sum('failed' in r for r in rows)}")
    for c, n in count.most_common():
        print(f"{n:6} {len(runs[c]):4} runs {len(boards[c]):3} boards  {c}")
    print("\nopen connections / new errors")
    who = sorted({r["router"] for r in rows})
    by = {(r["router"], r["board"]): r for r in rows}
    print("board " + " ".join(w.rjust(9) for w in who))
    for b in sorted({r["board"] for r in rows}):
        print(b.ljust(5), " ".join((f"{x['open']}/{x['new_errors']}" if (x := by.get((w, b)))
                                    and "open" in x else "-").rjust(9) for w in who))
    return 0


if __name__ == "__main__":
    sys.exit(main())
