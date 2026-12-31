"""Run the pipeline on the benchmark projects and score what comes out (#812).

    python corpus.py fetch CORPUS
    python run.py all CORPUS OUT [--jobs 3] [--repeats 2] [--only S M1]
    python run.py score CORPUS OUT               # score again what is already built

Each build is its own process with a wall limit. ``shipped`` is ``build_project`` with its defaults;
``relaxed`` and ``open`` run only when the rung before them left no schematic (PROTOCOL.md section 5).
One JSON row per build goes to ``OUT/rows.jsonl``. ``all`` refuses an OUT that already holds one of its
builds: an old bundle and its lock file would shape the new one. Nothing runs unless ``scorer.py`` has
the hash in ``scorer.lock.json``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
import traceback
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
WALL_SECONDS = 1800
SCORE_SECONDS = 1200
GATES = ("strict_wire_on_pin", "strict_visual_short", "strict_wire_on_body", "strict_net_merge",
         "strict_supply_pins")
ARMS = {"shipped": {}, "relaxed": {"strict_footprints": False},
        "open": {"strict_footprints": False, "strict_isolation": False, **dict.fromkeys(GATES, False)}}
#: Keys that would hand the original drawing to the pipeline.
POSES = ("at_mm", "rotation_deg", "sch_at_mm", "sch_rotation_deg", "pcb_at_mm", "pcb_rotation_deg",
         "mirror")


def check_frozen() -> str:
    """The scorer's hash, or an exit when it is not the frozen one."""
    lock = json.loads((HERE / "scorer.lock.json").read_text())
    got = hashlib.sha256((HERE / "scorer.py").read_bytes()).hexdigest()
    if got != lock["sha256"]:
        raise SystemExit(f"scorer.py is not the frozen scorer: {got} != {lock['sha256']}")
    return got


def build_one(root: Path, out: Path, arm: str) -> None:
    """One build in this process; leaves ``build.json`` in ``out``."""
    from silkrein.authoring.authoring.project_builder import build_project
    from silkrein.schematic.authoring.sch_to_spec import sch_to_spec
    said: dict = {"arm": arm, "stage": "sch_to_spec"}
    start = time.monotonic()
    try:
        got = sch_to_spec(root)
        said["intake"] = {k: got.get(k) for k in ("ok", "reason", "netlist_check", "warnings")}
        if got.get("ok"):
            spec = got["spec"]
            said["poses_stripped"] = sum(p.pop(k, None) is not None for p in spec["parts"] for k in POSES)
            (out / "spec.json").write_text(json.dumps(spec, indent=1))
            said["stage"] = "build_project"
            result = build_project(spec, out / "bundle", project_name="regen", **ARMS[arm])
            (out / "result.json").write_text(json.dumps(result, default=str))
            said["stage"] = "done"
    except Exception as e:  # noqa: BLE001 -- a refused or crashed build is a result
        said["error"] = f"{type(e).__name__}: {e}"
        said["traceback"] = traceback.format_exc()
    said["seconds"] = round(time.monotonic() - start, 1)
    (out / "build.json").write_text(json.dumps(said, indent=1, default=str))


def _build(root: Path, home: Path, arm: str) -> dict:
    """:func:`build_one` in a child process, stopped with its children at the wall limit."""
    home.mkdir(parents=True)     # never over an earlier build
    env = {**os.environ, "KICAD_API_SOCKET": "/nonexistent"}     # never a KiCad that is open
    start, load = time.monotonic(), os.getloadavg()[0]
    with (home / "log.txt").open("w") as log:
        p = subprocess.Popen([sys.executable, __file__, "one", str(root), str(home), arm],
                             stdout=log, stderr=log, env=env, start_new_session=True)
        try:
            p.wait(WALL_SECONDS)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
            (home / "build.json").write_text(json.dumps(
                {"arm": arm, "stage": "wall limit", "error": f"stopped after {WALL_SECONDS} s"}))
    if not (home / "build.json").is_file():
        (home / "build.json").write_text(json.dumps(
            {"arm": arm, "stage": "died", "error": f"exit code {p.returncode}"}))
    said = json.loads((home / "build.json").read_text())
    return {**said, "wall_seconds": round(time.monotonic() - start, 1), "load_at_start": round(load, 1)}


def _score(root: Path, home: Path) -> dict:
    """The frozen scorer's word on what a build left. A build that refused may leave the sheet it
    refused: that one is scored too, but ``schematic`` stays false, for it was not delivered."""
    sheet = home / "bundle" / "regen.kicad_sch"
    build = home / "build.json"
    delivered = build.is_file() and json.loads(build.read_text()).get("stage") == "done"
    if not sheet.is_file():
        return {"schematic": False, "left_behind": False}
    try:
        p = subprocess.run([sys.executable, str(HERE / "scorer.py"), "compare", str(root), str(sheet)],
                           capture_output=True, text=True, timeout=SCORE_SECONDS, check=False)
        score = json.loads(p.stdout)
    except subprocess.TimeoutExpired:
        score = {"scorer_failed": f"stopped after {SCORE_SECONDS} s"}
    except ValueError:
        score = {"scorer_failed": p.stderr[-2000:]}
    (home / "score.json").write_text(json.dumps(score, indent=1))
    files = sorted((home / "bundle").glob("*.kicad_sch"))
    digest = hashlib.sha256(b"".join(f.read_bytes() for f in files)).hexdigest()
    return {"schematic": delivered, "left_behind": not delivered, "score": score, "sheet_files": len(files), "sheets_sha256": digest}


def run_project(slot: str, root: Path, out: Path, repeat: int) -> list[dict]:
    """The rungs for one project, up to the first that leaves a schematic."""
    rows = []
    for arm in ARMS:
        home = out / slot / f"{arm}_{repeat}"
        rows.append({"slot": slot, "repeat": repeat, **_build(root, home, arm), **_score(root, home)})
        if rows[-1]["schematic"]:
            break
    return rows


def _roots(corpus: Path, only: list[str] | None) -> dict[str, Path]:
    projects = json.loads((HERE / "manifest.json").read_text())["projects"]
    return {p["slot"]: corpus / p["slot"] / p["root"] for p in projects
            if not only or p["slot"] in only}


def check_unused(out: Path, slots: Iterable[str], repeats: int) -> None:
    """Exit, before anything is built, when ``out`` holds a build that this run would make."""
    old = [f"{s}/{arm}_{n}" for s in slots for arm in ARMS for n in range(1, repeats + 1)
           if (out / s / f"{arm}_{n}").exists()]
    if old:
        raise SystemExit(f"{out} already holds {', '.join(old)}: give a new folder")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="do", required=True)
    one = sub.add_parser("one")
    one.add_argument("root", type=Path)
    one.add_argument("out", type=Path)
    one.add_argument("arm", choices=ARMS)
    for name in ("all", "score"):
        p = sub.add_parser(name)
        p.add_argument("corpus", type=Path)
        p.add_argument("out", type=Path)
        p.add_argument("--only", nargs="+", metavar="SLOT")
        p.add_argument("--jobs", type=int, default=3)
        p.add_argument("--repeats", type=int, default=2)
    a = parser.parse_args()
    if a.do == "one":
        build_one(a.root, a.out, a.arm)
        return
    frozen, roots = check_frozen(), _roots(a.corpus.resolve(), a.only)
    a.out.mkdir(parents=True, exist_ok=True)
    if a.do == "score":
        for home in sorted(h for s in roots for h in (a.out / s).glob("*_*")):
            print(json.dumps({"build": f"{home.parent.name}/{home.name}",
                              **_score(roots[home.parent.name], home)}), flush=True)
        return
    check_unused(a.out, roots, a.repeats)
    todo = [(s, r, a.out.resolve(), n) for n in range(1, a.repeats + 1) for s, r in roots.items()]
    with ThreadPoolExecutor(a.jobs) as pool, (a.out / "rows.jsonl").open("a") as log:
        for rows in pool.map(lambda t: run_project(*t), todo):
            for row in rows:
                said = row.get("error") or (row.get("intake") or {}).get("reason") or ""
                log.write(json.dumps({"scorer": frozen[:12], **row}) + "\n")
                log.flush()
                print(row["slot"], row["arm"], row["repeat"], row["stage"], row["wall_seconds"],
                      "sheet" if row["schematic"] else said[:200], flush=True)


if __name__ == "__main__":
    main()
