"""How many connections does KiCad miss on the bare board, and does the brief say so? (#1054)

``planes`` and ``nets`` forecast it: groups of pads that the pours leave apart. KiCad fills the
pours of the stripped board and counts. One row per board.

    cd kicad_mcp
    .venv/bin/python ../experiments/router_brief_1054/bare_boards.py rows.jsonl --jobs 3
    .venv/bin/python ../experiments/router_brief_1054/bare_boards.py rows.jsonl --report
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import backtest
import backtest_report
from silkrein.core.cli import find_kicad_cli
from silkrein.core.escape_plan import BoardUnreadable
from silkrein.layout.authoring.pcb.router_brief import sets

HERE = Path(__file__).resolve().parent


def one(job: tuple[str, str]) -> dict:
    pcb = Path(job[0])
    row = {"board": pcb.parent.name,
           "half": "outside" if pcb.parent.parent.name == "outside" else backtest.half(job[1])}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            v = backtest.stripped_view(pcb, Path(tmp))
            planes = sets.planes_set(v)
            left = {p["net"]: p["vias_or_tracks_needed"] for p in planes["pours"]}
            left |= {p["net"]: p["connections_left"] for p in planes["local_pours"]}
            want = {n: left.get(n, len(v.pieces[n]) - 1) for n in v.nets}
            rep = Path(tmp) / "drc.json"
            subprocess.run([find_kicad_cli(), "pcb", "drc", "--refill-zones", "--format", "json",
                            "--severity-all", "-o", str(rep), str(v.pcb)], check=True,
                           capture_output=True, timeout=600)
            got = Counter()
            for u in json.loads(rep.read_text())["unconnected_items"]:
                name = u["items"][0]["description"]
                got[name.split("[", 1)[1].split("]", 1)[0] if "[" in name else "?"] += 1
        off = {n: [w, got[n]] for n, w in want.items() if w != got[n]}
        row |= {"connections": sum(len(v.pieces[n]) - 1 for n in v.nets),
                "forecast": sum(want.values()), "kicad": sum(got.values()),
                "nets": len(want), "nets_off": len(off),
                "worst": dict(sorted(off.items(), key=lambda kv: -abs(kv[1][0] - kv[1][1]))[:5])}
    except (BoardUnreadable, OSError, subprocess.SubprocessError, LookupError, ValueError,
            AssertionError) as exc:
        row["error"] = f"{type(exc).__name__}: {exc}"[:200]
    return row


def report(rows: list[dict]) -> None:
    for half in ("dev", "held", "outside"):
        part = [r for r in rows if r["half"] == half and r.get("kicad")]
        capped = [r for r in part if r["kicad"] >= 499]
        part = [r for r in part if r["kicad"] < 499 and r["board"] not in backtest_report.COPIES]
        for name in ("forecast", "connections"):
            off = [abs(r[name] / r["kicad"] - 1) for r in part]
            print(f"{half:8} {name:12} off by, median {backtest_report.boot(off)}; "
                  f"within 10 %: {sum(x <= .1 for x in off)}")
        print(f"{half:8} nets with another count: {sum(r['nets_off'] for r in part)} of "
              f"{sum(r['nets'] for r in part)}; not counted, KiCad stops at 499: {len(capped)}")
    print("failed:", [(r["board"], r["error"]) for r in rows if "error" in r])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rows", type=Path)
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args()
    if a.report:
        report([json.loads(x) for x in a.rows.read_text().splitlines()])
        return 0
    jobs = [j for f in ("corpus.json", "outside.json") for j in backtest.board_files(HERE / f)]
    with ProcessPoolExecutor(a.jobs) as ex, a.rows.open("w") as f:
        for row in ex.map(one, jobs):
            f.write(json.dumps(row) + "\n")
            f.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
