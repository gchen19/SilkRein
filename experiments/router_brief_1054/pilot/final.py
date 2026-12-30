"""Grade the finished routers of the pilot (#1054), as PILOT.md says, and print its tables.

    final.py run    <work folder> <boards folder> <key.json> <rows.jsonl> [--jobs 3]
    final.py report <rows.jsonl> <work folder> <key.json> <folder of the agents' transcripts>

``run`` works on copies of the agents' folders: three runs on the own board, one on each of the
six other boards, 120 CPU seconds each, with the figures of the router's own arm.

The score is the one PILOT.md fixed beforehand. Two columns came after a review of the grader,
before any final run: ``strict_new``, the new errors when KiCad reports every error along a
track and not just the first, and ``shorts``, the pairs of nets that are joined.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import statistics as st
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE)]

from silkrein.core.cli import DRC_COMPLETENESS_ARGS

SECONDS, RUNS, FAR = 120, 3, [f"far{k}" for k in range(1, 7)]
ARMS = ("base", "legal", "strategic", "both")


def strict(pcb: Path) -> dict:
    """KiCad's census of ``pcb`` with every error along each track, and the nets it joins."""
    import grade
    rep = pcb.with_suffix(".strict.json")
    with grade.slot():
        subprocess.run([grade.find_kicad_cli(), "pcb", "drc", "--refill-zones", "--format", "json",
                        "--severity-all", *DRC_COMPLETENESS_ARGS, "-o", str(rep), str(pcb)],
                       check=True, capture_output=True, timeout=900)
    return counts(rep)


def counts(rep: Path) -> dict:
    from router_bench import census
    got = json.loads(rep.read_text())
    pairs, holes = set(), 0
    for v in got.get("violations", []):
        holes += v["type"] in ("hole_to_hole", "holes_co_located")
        if v["type"] in ("shorting_items", "tracks_crossing"):
            nets = {m[1] for it in v["items"] if (m := re.search(r"\[(.*?)\]", it["description"]))}
            pairs |= {tuple(sorted(nets))} if len(nets) > 1 else set()
    return census(got) | {"shorts": len(pairs), "hole_warnings": holes}


def signal_mm(folder: Path, routes: Path) -> dict[str, float]:
    """Track on each layer of the nets that have no pour, mm."""
    problem, mm = json.loads((folder / "problem.json").read_text()), {}
    poured = {z["net"] for z in problem["zones"]}
    for net, layer, x1, y1, x2, y2, _ in json.loads(routes.read_text())["tracks"]:
        if net not in poured:
            mm[layer] = mm.get(layer, 0.0) + math.hypot(x1 - x2, y1 - y2)
    return {k: round(x, 1) for k, x in sorted(mm.items())}


def finite(routes: dict | None) -> dict | None:
    """``routes``, or nothing when a number in it is no number: KiCad cannot read those."""
    if routes and any(isinstance(x, float) and not math.isfinite(x)
                      for k in ("tracks", "vias") for row in routes.get(k, ()) for x in row):
        return None
    return routes


def one(job: tuple[str, str, str, str]) -> dict:
    import grade
    from router_bench import net_new_errors
    cell, folder, name, arm = Path(job[0]), Path(job[1]), *job[2:]
    first = grade.run
    grade.run = lambda *a: (lambda r, how: (finite(r), how))(*first(*a))
    row = {"cell": name, "arm": arm, "board": folder.name}
    try:
        row |= grade.attempt(cell, folder, SECONDS, "graded")
        routed = cell / "last" / f"{folder.name}.kicad_pcb"
        for ext in (".kicad_pro", ".kicad_dru"):    # else KiCad judges it by its own defaults
            if (side := (folder / "board.kicad_pcb").with_suffix(ext)).exists():
                shutil.copy(side, routed.with_name(f"{folder.name}{ext}"))
        got = strict(routed)
        base = json.loads((folder / "strict.json").read_text())
        row |= {"strict_new": net_new_errors(got, base), "shorts": got["shorts"],
                "hole_warnings": got["hole_warnings"] - base["hole_warnings"],
                "capped": got["unconnected"] >= 499 or max(got["drc_kinds"].values(), default=0)
                >= 199, "over_time": row["cpu_s"] > SECONDS,
                "signal_mm": signal_mm(folder, cell / "last" / f"{folder.name}.routes.json")}
    except (OSError, subprocess.SubprocessError, LookupError, TypeError, ValueError) as exc:
        row["failed"] = f"{type(exc).__name__}: {exc}"[:200]
    return row


def strict_base(folder: Path) -> None:
    if not (folder / "strict.json").exists():
        with tempfile.TemporaryDirectory() as tmp:
            for ext in ("kicad_pcb", "kicad_pro"):
                shutil.copy(folder / f"board.{ext}", tmp)
            got = strict(Path(tmp) / "board.kicad_pcb")
        (folder / "strict.json").write_text(json.dumps(got))


def run(a: argparse.Namespace) -> None:
    key, jobs = json.loads(a.key.read_text()), []
    bench = a.rows.resolve().parent / "graded"
    sources = sorted({n.split("-")[0] for n in key.values()} | set(FAR))
    with ProcessPoolExecutor(a.jobs) as pool:
        list(pool.map(strict_base, [a.boards / x for x in sources]))
    for cell, name in key.items():
        if not (a.work / cell / "router" / "route").exists():
            print(cell, "has no router")
            continue
        own, arm = name.split("-")
        copy = bench / cell
        shutil.copytree(a.work / cell, copy, dirs_exist_ok=True)
        for tag, source in [*((f"own{k}", own) for k in range(1, RUNS + 1)),
                            *((far, far) for far in FAR)]:
            folder = copy / "graded" / tag
            folder.mkdir(parents=True, exist_ok=True)
            for f in ("board.kicad_pcb", "board.kicad_pro", "problem.json", "base.json",
                      "strict.json"):
                shutil.copy(a.boards / source / f, folder / f)
            shutil.copy(a.boards / source / f"figures.{arm}.json", folder / "figures.json")
            jobs.append((str(copy), str(folder), name, arm))
    done = {(r["cell"], r["board"]) for r in read(a.rows)} if a.rows.exists() else set()
    jobs = [j for j in jobs if (j[2], Path(j[1]).name) not in done]
    with ProcessPoolExecutor(a.jobs, max_tasks_per_child=1) as pool, a.rows.open("a") as out:
        for f in as_completed([pool.submit(one, j) for j in jobs]):
            out.write(json.dumps(f.result()) + "\n")
            out.flush()


def read(rows: Path) -> list[dict]:
    return [json.loads(line) for line in rows.read_text().splitlines()]


def started(transcripts: Path) -> dict[str, datetime]:
    """When the agent of each cell got its task."""
    out = {}
    for f in transcripts.glob("agent-*.jsonl"):
        with f.open() as lines:
            head = [next(lines, "") for _ in range(3)]
        cell = re.search(r"/work/(w\d+)", "".join(head))
        at = re.search(r'"timestamp":\s*"([^"]+)"', "".join(head))
        if cell and at:
            out[cell[1]] = datetime.fromisoformat(at[1].replace("Z", "+00:00")).astimezone()
    return out


def history(cell: Path, start: datetime | None) -> dict:
    """Minutes are from the agent's start; only tries held to the graded time count."""
    rows = read(cell / "history.jsonl") if (cell / "history.jsonl").exists() else []
    if not rows or start is None:
        return {"tries": len(rows)}
    minute = [((datetime.strptime(r["at"], "%H:%M:%S").replace(
        year=start.year, month=start.month, day=start.day, tzinfo=start.tzinfo) - start)
        .total_seconds() / 60) % 1440 for r in rows]
    real = [(m, r) for m, r in zip(minute, rows, strict=True)
            if (r.get("vias") or r.get("track_mm")) and r["limit_s"] <= SECONDS]
    return {"tries": len(rows),
            "first_clean": next((round(m) for m, r in real if r["score"] == 0), None),
            "best_by_30": min((r["score"] for m, r in real if m <= 30), default=None)}


def score(r: dict) -> float:
    """The fixed score; a run that could not be graded left every connection open."""
    return r.get("score", 1.0)


def _own(a: argparse.Namespace, rows: list[dict], key: dict, cells: list[str]) -> dict:
    primary, start = {}, started(a.transcripts)
    print("| board | arm | open / new errors, three runs | score, median | strict new, shorts "
          "| vias | mm | mm on each layer | tries | first clean, min | best by 30 min |")
    print("|---" * 11 + "|")
    for name in cells:
        board, arm = name.split("-")
        own = [r for r in rows if r["cell"] == name and r["board"].startswith("own")]
        if not own:
            print(f"| {board} | {arm} | no router |")
            continue
        cell = next(c for c, n in key.items() if n == name)
        h = history(a.work / cell, start.get(cell))
        primary[board, arm] = st.median(map(score, own))
        mid = sorted(own, key=score)[len(own) // 2]
        print(f"| {board} | {arm} | " + ", ".join(f"{r.get('open')}/{r.get('new_errors')}"
                                                  for r in own)
              + ("" if len(own) == RUNS else " (incomplete)")
              + f" | {primary[board, arm]:.4f} | {mid.get('strict_new')}, {mid.get('shorts')} | "
              f"{mid.get('vias')} | {mid.get('track_mm')} | "
              + ", ".join(f"{k} {x:.0f}" for k, x in (mid.get("signal_mm") or {}).items())
              + f" | {h.get('tries')} | {h.get('first_clean')} | {h.get('best_by_30')} |")
    return primary


def _far(rows: list[dict], cells: list[str]) -> dict:
    """Means only over the boards that every cell was graded on."""
    by = {(r["cell"], r["board"]): r for r in rows if r["board"].startswith("far")}
    full = [f for f in FAR if all((c, f) in by for c in cells)]
    print(f"\nOther boards, open / new errors (strict new, shorts); means over {', '.join(full)}\n")
    print("| cell | " + " | ".join(FAR) + " | mean score | clean |\n" + "|---" * 9 + "|")
    out = {}
    for c in cells:
        row = []
        for f in FAR:
            r = by.get((c, f))
            row.append("-" if r is None else r["failed"][:40] if "open" not in r else
                       f"{r['open']}/{r['new_errors']} ({r.get('strict_new')}, {r.get('shorts')})"
                       + " capped" * bool(r.get("capped")) + " late" * bool(r.get("over_time")))
        got = [score(by[c, f]) for f in full]
        out[tuple(c.split("-"))] = st.mean(got) if got else float("nan")
        print(f"| {c} | " + " | ".join(row) + f" | {out[tuple(c.split('-'))]:.4f} | "
              f"{sum(x == 0 for x in got)} of {len(got)} |")
    return out


def report(a: argparse.Namespace) -> None:
    rows, key = read(a.rows), json.loads(a.key.read_text())
    cells = sorted(key.values(), key=lambda n: (n.split("-")[0], ARMS.index(n.split("-")[1])))
    tables = {"own board": _own(a, rows, key, cells), "other boards": _far(rows, cells)}
    print()
    for what, table in tables.items():
        for board in sorted({b for b, _ in table}):
            v = [table.get((board, arm)) for arm in ARMS]
            if None in v:
                print(what, board, "incomplete")
                continue
            base, legal, strategic, both = v
            print(f"{what}, {board}: legal {(legal + both - base - strategic) / 2:+.4f}, "
                  f"strategic {(strategic + both - base - legal) / 2:+.4f}  (minus is better)")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="what", required=True)
    p = sub.add_parser("run")
    for name in ("work", "boards", "key", "rows"):
        p.add_argument(name, type=Path)
    p.add_argument("--jobs", type=int, default=3)
    p = sub.add_parser("report")
    for name in ("rows", "work", "key", "transcripts"):
        p.add_argument(name, type=Path)
    a = ap.parse_args()
    {"run": run, "report": report}[a.what](a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
