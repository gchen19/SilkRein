"""Which boards no router has run on have pairs that a person routed as pairs (#1054, trial)?

    scan.py <out.jsonl> [--jobs 6]

The held-out half of the benchmark and the open-hardware boards that ``causes/`` did not use.
Reads sizes, pairs and the person's own tracks. Nothing is routed.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "causes"),
                str(HERE.parent / "pilot")]

import backtest as bt
import facts
import pair_score
from silkrein.layout.authoring.pcb.router_brief.problem import problem


def person(pcb: Path, v) -> list[list]:
    """The tracks a person drew, in the form of a router's answer."""
    number = {n: k for k, n in enumerate(v.nets)}
    return [[number[s.net], s.layer, *s.a, *s.b, s.width]
            for s in bt.human(pcb, v)[0] if s.net in number]


def one(job: tuple[str, str]) -> dict:
    pcb = Path(job[0])
    row = {"board": pcb.parent.name, "list": pcb.parent.parent.name}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            v = bt.stripped_view(pcb, Path(tmp))
            p = problem(v)
            got = pair_score.measure(p, person(pcb, v), p["pairs"])
        good = [g for g in got if pair_score.kept(g) and max(g["mm"]) >= pair_score.LEAST_MM]
        return row | facts.facts(p, v) | {"pairs": len(p["pairs"]), "judged": len(good),
                                          "cutout_or_slot": bool(p["cutouts"])}
    except Exception as exc:                        # a board that cannot be read is not chosen
        return row | {"error": f"{type(exc).__name__}: {exc}"[:200]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("out", type=Path)
    ap.add_argument("--jobs", type=int, default=6)
    a = ap.parse_args()
    import kit
    used = {*kit.OWN.values(), *kit.FAR.values(), *(b["board"] for b in json.loads(
        (HERE.parent / "causes/chosen.json").read_text())["boards"])}
    jobs = [j for name in ("corpus.json", "outside.json")
            for j in bt.board_files(HERE.parent / name)
            if Path(j[0]).parent.name not in used
            and (name == "outside.json" or bt.half(j[1]) == "held")]
    with ProcessPoolExecutor(a.jobs) as pool, a.out.open("w") as out:
        for f in as_completed([pool.submit(one, j) for j in jobs]):
            out.write(json.dumps(f.result()) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
