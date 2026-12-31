"""Both engines on the same circuits, through ``build_project``, as a user gets the sheets (#1006).

    python draw.py CIRCUITS OUT --arm rule   --jobs 3 > rule.jsonl
    python draw.py CIRCUITS OUT --arm search --jobs 3 > search.jsonl
    python draw.py --summary rule.jsonl search.jsonl

``rule`` is ``sheet_layout="rule"`` and ``search`` is ``sheet_layout="search"``. When the run was
registered ``auto`` took the search engine above 15 parts; since #1006 it does so above 25. Each circuit runs in a process of its own. The sheet goes to
``OUT/<arm>/<id>.kicad_sch``, the directory that ``render_sheets.py`` of the judging harness reads.
A circuit the rule layout declines gets no ``rule`` sheet: a user would get the search engine's.
Run it on an otherwise idle machine: both engines work against the clock.
"""
from __future__ import annotations

import argparse
import collections
import json
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUDGET = 600.0                          # seconds the search may take; it then writes its best sheet
LIMIT = 1500.0                          # seconds until a process is stopped


def crossings(sheet: Path, spec: dict) -> int:
    """Places where wires of two nets cross."""
    sys.path.insert(0, str(HERE.parent / "rule_layout"))
    from owner_rules import View
    across, down, points = [], [], set()
    for net, runs in View(str(sheet), spec).segs.items():
        for a, b in runs:
            (across if abs(a[1] - b[1]) < 0.01 else down).append((net, a, b))
    for net, a, b in across:
        left, right = sorted((a[0], b[0]))
        for other, c, d in down:
            top, bottom = sorted((c[1], d[1]))
            inside = left + 0.01 < c[0] < right - 0.01 and top + 0.01 < a[1] < bottom - 0.01
            if net != other and inside:
                points.add((round(c[0], 2), round(a[1], 2)))
    return len(points)


def build(folder: Path, out: Path, arm: str) -> dict:
    from silkrein.authoring.authoring.project_builder import build_project
    from silkrein.core.authoring.netlist_partition import check_netlist_partition
    from silkrein.core.cli import find_kicad_cli
    from silkrein.core.sch_build_error import SchematicBuildError
    from silkrein.schematic.schematic_inspect import score_schematic_report
    spec = json.loads((folder / "spec.json").read_text())
    said = {"parts": len({p["ref"] for p in spec["parts"]})}
    home = out / "builds" / arm / folder.name
    home.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    how = {"project_name": folder.name, "sheet_layout": arm, "place_board": False,
           "strict_footprints": False, "build_budget_seconds": BUDGET}
    try:
        built = build_project(spec, home, **how)
    except SchematicBuildError as e:  # said before the sheet is begun; only the board minds it
        if e.code != "node_without_pad":
            raise
        said["pins_without_pad"] = True
        built = build_project(spec, home, strict_net_merge=False,
                              strict_supply_pins=False, **how)
    said["seconds"] = round(time.monotonic() - start, 1)
    block = built.get("sheet_layout") or {}
    if block.get("drawn_by") != arm:
        return {**said, "result": "declined", "why": str(block.get("reason"))[:300]}
    sheet = home / f"{folder.name}.kicad_sch"
    same = check_netlist_partition(sheet, [(n["name"], [tuple(x) for x in n["nodes"]])
                                           for n in spec["nets"]])
    erc = home / "erc.json"
    subprocess.run([find_kicad_cli(), "sch", "erc", "--format", "json", "--severity-error",
                    "-o", str(erc), str(sheet)], capture_output=True, timeout=120, check=False)
    errors = collections.Counter(v["type"] for s in json.loads(erc.read_text())["sheets"]
                                 for v in s["violations"])
    report = score_schematic_report(str(sheet))
    (out / arm).mkdir(parents=True, exist_ok=True)
    (out / arm / f"{folder.name}.kicad_sch").write_bytes(sheet.read_bytes())
    return {**said, "result": "drawn", "netlist_ok": same.get("ok"), "erc": dict(errors),
            "crossings": crossings(sheet, spec),
            "lethal": report["summary"]["lethal"], "hard": report["summary"]["hard"],
            "cut_short": str(block.get("cut_short") or "")}


def run(folder: Path, out: Path, arm: str) -> dict:
    """:func:`build` in a fresh process."""
    try:
        done = subprocess.run(
            [sys.executable, __file__, str(folder), str(out), "--arm", arm, "--one"],
            capture_output=True, text=True, timeout=LIMIT, check=False)
        lines = [x for x in done.stdout.splitlines() if x.startswith('{"')]
        said = json.loads(lines[-1]) if lines else {"result": "crashed", "why": done.stderr[-300:]}
    except subprocess.TimeoutExpired:
        said = {"result": "stopped", "seconds": LIMIT}
    return {"id": folder.name, "arm": arm, **said}


def summary(files: list[Path]) -> None:
    rows = [json.loads(line) for f in files for line in f.read_text().splitlines()]
    for band, size in (("16-25", range(16, 26)), ("26-40", range(26, 41))):
        for arm in ("rule", "search"):
            some = [r for r in rows if r["arm"] == arm and r.get("parts") in size]
            drawn = [r for r in some if r["result"] == "drawn"]
            if drawn:
                print(f"{band} {arm:6s} drawn {len(drawn)}/{len(some)}, netlist right "
                      f"{sum(bool(r['netlist_ok']) for r in drawn)}, ERC errors "
                      f"{sum(sum(r['erc'].values()) for r in drawn)}, crossings median "
                      f"{statistics.median(r['crossings'] for r in drawn)}, seconds median "
                      f"{statistics.median(r['seconds'] for r in drawn)}")
    print("not drawn:", [(r["id"], r["arm"], r["result"]) for r in rows if r["result"] != "drawn"])


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("paths", type=Path, nargs="+")
    p.add_argument("--arm", choices=("rule", "search"))
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--only", nargs="+", metavar="ID", default=())
    p.add_argument("--share", metavar="I/N", default="0/1", help="every N-th circuit from the I-th")
    p.add_argument("--one", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--summary", action="store_true")
    a = p.parse_args()
    if a.summary:
        summary(a.paths)
        return
    circuits, out = (x.resolve() for x in a.paths)
    if a.one:
        try:
            print(json.dumps(build(circuits, out, a.arm), default=str))
        except Exception as e:  # noqa: BLE001 — one circuit that crashes is a result too
            print(json.dumps({"result": "crashed", "why": f"{type(e).__name__}: {e}"[:300]}))
        return
    first, step = map(int, a.share.split("/"))
    folders = sorted(q.parent for q in circuits.glob("*/spec.json")
                     if not a.only or q.parent.name in a.only)[first::step]
    with ThreadPoolExecutor(a.jobs) as pool:
        for said in pool.map(lambda f: run(f, out, a.arm), folders):
            print(json.dumps(said), flush=True)


if __name__ == "__main__":
    main()
