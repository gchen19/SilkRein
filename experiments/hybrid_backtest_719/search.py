"""The search engine (sch_gd) on the same DEV circuits, through ``build_project`` (#719 item 4).

    RULE_TREE=<#366 checkout> python search.py DEV_DIR OUT_DIR --jobs 2 [--sample 40] > data/search.jsonl

``build_project(spec, sheet_layout="search")`` with the board left as the spec gives it
(``place_board=False``, ``strict_footprints=False``: the corpus specs name footprints of other
people's libraries). Each circuit runs in its own process with a wall-clock limit
(``--timeout``); a circuit over it is ``timeout``. Then KiCad's netlist against the spec
(``check_netlist_partition``) and ERC errors, as ``score.py`` does for the rule layout.
``--sample N`` takes a seeded sample (seed 719) of the circuits, the same at every run.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import random
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import _env

SEED = 719


def build_one(folder: Path, out: Path) -> dict:
    """In a fresh process: build the circuit, check its sheet."""
    _env.setup()
    from silkrein.authoring.authoring.project_builder import build_project
    from silkrein.core.authoring.netlist_partition import check_netlist_partition
    from silkrein.core.cli import find_kicad_cli
    spec = json.loads((folder / "spec.json").read_text())
    home = out / folder.name
    home.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    res = build_project(spec, home, project_name="search", sheet_layout="search",
                        strict_footprints=False, place_board=False)
    said = {"seconds": round(time.monotonic() - start, 1),
            "drawn_by": (res.get("sheet_layout") or {}).get("drawn_by")
            if isinstance(res.get("sheet_layout"), dict) else res.get("sheet_layout")}
    sheet = home / "search.kicad_sch"
    if not sheet.is_file():
        return {**said, "result": "no sheet", "why": str(res.get("error") or res.get("ok"))[:300]}
    nets = [(n["name"], [tuple(x) for x in n["nodes"]]) for n in spec["nets"]]
    same = check_netlist_partition(sheet, nets)
    erc = home / "erc.json"
    subprocess.run([find_kicad_cli(), "sch", "erc", "--format", "json", "--severity-error",
                    "-o", str(erc), str(sheet)], capture_output=True, timeout=120, check=False)
    errors = collections.Counter(v["type"] for s in json.loads(erc.read_text())["sheets"]
                                 for v in s["violations"])
    return {**said, "result": "drawn", "netlist_ok": same.get("ok"), "erc": dict(errors)}


def run(folder: Path, out: Path, timeout: float) -> dict:
    load0 = os.getloadavg()[0]
    start = time.monotonic()
    try:
        done = subprocess.run([sys.executable, __file__, "--one", str(folder), str(out)],
                              capture_output=True, text=True, timeout=timeout, check=False,
                              env=os.environ)
        line = (done.stdout.strip().splitlines() or [""])[-1]
        said = json.loads(line) if line.startswith("{") else {
            "result": "crashed", "why": (done.stderr or "")[-300:]}
    except subprocess.TimeoutExpired:
        said = {"result": "timeout", "seconds": timeout}
    said["wall"] = round(time.monotonic() - start, 1)
    return {"id": folder.name, **said, "load": [round(load0, 1), round(os.getloadavg()[0], 1)]}


def main() -> None:
    if sys.argv[1:2] == ["--one"]:
        try:
            print(json.dumps(build_one(Path(sys.argv[2]), Path(sys.argv[3]))))
        except Exception as e:  # noqa: BLE001
            print(json.dumps({"result": "crashed", "why": f"{type(e).__name__}: {e}"[:300]}))
        return
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("circuits", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--timeout", type=float, default=900)
    p.add_argument("--sample", type=int)
    p.add_argument("--only", nargs="+")
    a = p.parse_args()
    folders = sorted(q.parent for q in a.circuits.glob("dev*/spec.json")
                     if not a.only or q.parent.name in a.only)
    if a.sample:
        folders = sorted(random.Random(SEED).sample(folders, a.sample))
    with ThreadPoolExecutor(a.jobs) as pool:
        for said in pool.map(lambda f: run(f, a.out, a.timeout), folders):
            print(json.dumps(said), flush=True)


if __name__ == "__main__":
    main()
