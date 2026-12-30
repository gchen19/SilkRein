"""Grade a router of the pilot (#1054): run it, write its copper into the board, ask KiCad.

    grade.py try  <cell> <board folder> <cpu seconds> [note]    run <cell>/router/route, grade, log
    grade.py base <board folder>                                 the unrouted board, once
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(REPO / "kicad_mcp"), str(REPO / "kicad_mcp/scripts")]

from router_bench import census, mask_bridge_is_error, net_new_errors
from silkrein.core.cli import find_kicad_cli

#: KiCad runs with many threads: at most this many at once, over all cells.
SLOTS = 3
WALL = 12           # a busy machine gives a process a share: wall limit = this x CPU limit


@contextlib.contextmanager
def slot():
    folder = Path(tempfile.gettempdir()) / "router-brief-pilot"
    folder.mkdir(exist_ok=True)
    files = [(folder / f"slot{k}").open("w") for k in range(SLOTS)]
    try:
        while True:
            for f in files:
                with contextlib.suppress(BlockingIOError):
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    yield
                    return
            time.sleep(0.3)
    finally:
        for f in files:
            f.close()


def drc(pcb: Path) -> dict:
    rep = pcb.with_suffix(".drc.json")
    with slot():
        subprocess.run([find_kicad_cli(), "pcb", "drc", "--refill-zones", "--format", "json",
                        "--severity-all", "-o", str(rep), str(pcb)], check=True,
                       capture_output=True, timeout=900)
    return json.loads(rep.read_text())


def copper(problem: dict, routes: dict) -> str:
    """The routes as KiCad text; raises on anything that is not a plain track or via."""
    nets, layers = [n["name"] for n in problem["nets"]], {ly["name"] for ly in problem["layers"]}
    quote = lambda s: '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
    out = []
    for net, layer, x1, y1, x2, y2, width in routes["tracks"]:
        if layer not in layers or not width > 0 or not 0 <= net < len(nets):
            raise ValueError(f"bad track {[net, layer, x1, y1, x2, y2, width]}")
        out.append(f"\t(segment (start {x1:.5f} {y1:.5f}) (end {x2:.5f} {y2:.5f}) "
                   f'(width {width:.5f}) (layer "{layer}") (net {quote(nets[net])}))\n')
    for net, x, y, size, drill in routes["vias"]:
        if not 0 < drill < size or not 0 <= net < len(nets):
            raise ValueError(f"bad via {[net, x, y, size, drill]}")
        out.append(f"\t(via (at {x:.5f} {y:.5f}) (size {size:.5f}) (drill {drill:.5f}) "
                   f'(layers "F.Cu" "B.Cu") (net {quote(nets[net])}))\n')
    return "".join(out)


def grade(folder: Path, routes: dict, keep: Path | None = None) -> tuple[dict, dict]:
    """``(score, where everything is)`` for ``routes`` on the board in ``folder``."""
    problem = json.loads((folder / "problem.json").read_text())
    text = (folder / "board.kicad_pcb").read_text().rstrip()
    base = json.loads((folder / "base.json").read_text())
    with tempfile.TemporaryDirectory() as tmp:
        pcb = Path(tmp) / "board.kicad_pcb"
        pcb.write_text(text[:-1] + copper(problem, routes) + ")\n")
        for ext in (".kicad_pro", ".kicad_dru"):
            if (side := (folder / "board.kicad_pcb").with_suffix(ext)).exists():
                shutil.copy(side, pcb.with_suffix(ext))
        rep = drc(pcb)
        if keep:
            shutil.copy(pcb, keep)
    got = census(rep)
    size = sum(n["pads"] - 1 for n in problem["nets"])
    new = net_new_errors(got, base)
    score = {"open": got["unconnected"], "new_errors": new, "connections": size,
             "score": round((got["unconnected"] + new) / size, 4), "kinds": got["drc_kinds"],
             "vias": len(routes["vias"]), "track_mm": round(sum(
                 ((t[2] - t[4]) ** 2 + (t[3] - t[5]) ** 2) ** 0.5 for t in routes["tracks"]), 1)}
    where = {"open": rep.get("unconnected_items", []),
             "errors": [v for v in rep.get("violations", []) if v["severity"] == "error" and (
                 v["type"] != "solder_mask_bridge" or mask_bridge_is_error(v))]}
    return score, where


def run(cell: Path, folder: Path, seconds: float) -> tuple[dict | None, dict]:
    """The routes of the cell's router on that board, and how the run went."""
    out = cell / "last" / f"{folder.name}.routes.json"
    out.parent.mkdir(exist_ok=True)
    out.unlink(missing_ok=True)
    def limit() -> None:
        os.nice(10)
        resource.setrlimit(resource.RLIMIT_CPU, (int(seconds) + 5, int(seconds) + 10))
    t0, c0 = time.time(), resource.getrusage(resource.RUSAGE_CHILDREN)
    log = (cell / "last" / f"{folder.name}.log").open("w")
    try:
        rc = subprocess.run([str(cell / "router" / "route"), str(folder / "problem.json"),
                             str(folder / "figures.json"), str(out), str(seconds)], cwd=cell,
                            stdout=log, stderr=log, preexec_fn=limit,
                            timeout=seconds * WALL, check=False).returncode
    except (OSError, subprocess.TimeoutExpired) as exc:
        rc = type(exc).__name__
    c1 = resource.getrusage(resource.RUSAGE_CHILDREN)
    how = {"exit": rc, "cpu_s": round(c1.ru_utime + c1.ru_stime - c0.ru_utime - c0.ru_stime, 1),
           "wall_s": round(time.time() - t0, 1)}
    try:
        return json.loads(out.read_text()), how
    except (OSError, ValueError) as exc:
        return None, how | {"no_routes": str(exc)[:120]}


def attempt(cell: Path, folder: Path, seconds: float, note: str = "") -> dict:
    routes, how = run(cell, folder, seconds)
    row = {"at": time.strftime("%H:%M:%S"), "board": folder.name, "limit_s": seconds, **how}
    where: dict = {}
    try:
        got, where = grade(folder, routes or {"tracks": [], "vias": []},
                           cell / "last" / f"{folder.name}.kicad_pcb")
        row |= got
    except (KeyError, TypeError, ValueError) as exc:
        row["bad_routes"] = str(exc)[:200]
        got, _ = grade(folder, {"tracks": [], "vias": []})
        row |= got
    (cell / "last" / f"{folder.name}.details.json").write_text(json.dumps(where, indent=1))
    row["note"] = note
    with (cell / "history.jsonl").open("a") as f:
        f.write(json.dumps(row) + "\n")
    return row


def main() -> int:
    what, *rest = sys.argv[1:]
    if what == "base":
        folder = Path(rest[0])
        (folder / "base.json").write_text(json.dumps(census(drc(folder / "board.kicad_pcb"))))
    else:
        cell, folder, seconds, *note = rest
        print(json.dumps(attempt(Path(cell).resolve(), Path(folder).resolve(), float(seconds),
                                 " ".join(note))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
