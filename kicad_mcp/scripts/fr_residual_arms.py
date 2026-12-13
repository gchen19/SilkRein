#!/usr/bin/env python3
"""SR-118 — ``fr_residual_count.py``'s named arms, graded for DRC by type and vias.

``fr_residual_count.py`` reports ``unconnected_items`` only (it is DRC-blind by
design and discards the routed board). SR-118's acceptance needs more: a named
arm, DRC-error-clean, ×3 stable. This driver runs the SAME code path — best
seed → ``build_project`` → ``_route_best(try_fanout=False, try_coop=True)`` →
recipe local power pours → refill — and grades BOTH boards one route produces:

* ``fr_alone`` — the Freerouting baseline board (= ``FANOUT=0``)
* ``fr+coop``  — what ``_route_best`` returned (= ``FANOUT=0 COOP=1``)

with ``router_bench._drc_census`` (DRC in place against the placed board's
rules). Boards are kept under ``WORK/rep<i>/``; rows go to ``WORK/rows.jsonl``.

    cd kicad_mcp
    PYTHONPATH=$PWD FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java \\
        .venv/bin/python scripts/fr_residual_arms.py tps65263 3 /tmp/w118
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
for p in (str(PKG), str(HERE), str(PKG / "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

import kicad_mcp  # noqa: E402
from render_nogold_placements import PARTS  # noqa: E402
from render_nogold_wiring import (_apply_local_power_pours, _best_seed,  # noqa: E402
                                  _count_unrouted, _route_best)
from router_bench import _drc_census  # noqa: E402
from kicad_mcp.authoring import build_project  # noqa: E402
from kicad_mcp.authoring.pcb.toys import _count_copper  # noqa: E402
from kicad_mcp.autorouter import FreeroutingJarBackend  # noqa: E402
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend  # noqa: E402
from kicad_mcp.cli import KiCadCli  # noqa: E402


def main(name: str, n: int, work: Path) -> int:
    work.mkdir(parents=True, exist_ok=True)
    cli = KiCadCli()
    fr, krt = FreeroutingJarBackend(), KiCadRoutingToolsBackend()
    if not fr.available()[0]:
        print(f"FR unavailable: {fr.available()[1]}", file=sys.stderr)
        return 3
    fh = (work / "rows.jsonl").open("a")

    def emit(d: dict) -> None:
        line = json.dumps(d, default=str)
        print(line, flush=True)
        fh.write(line + "\n")
        fh.flush()

    sha = subprocess.run(["git", "-C", str(PKG), "rev-parse", "--short", "HEAD"],
                         capture_output=True, text=True).stdout.strip()
    emit({"event": "start", "kicad_mcp": kicad_mcp.__path__[0], "git": sha,
          "fr": fr.version, "krt": krt.version, "krt_dir": str(krt.dir)})
    module = next((m for nm, _s, m, *_ in PARTS if nm == name), None)
    for i in range(n):
        t0 = time.time()
        spec, rec, lib, seed, _q, build_kw, _strip = _best_seed(name, name, module)
        rd = work / f"rep{i}"
        shutil.rmtree(rd, ignore_errors=True)
        rd.mkdir()
        res = build_project(spec, rd / name, project_name=name, place_board=True,
                            layout_recipes=[rec], extra_lib_symbols=lib, refine_seed=seed,
                            signal_taxonomy=True, **build_kw)
        placed = Path(res["files"]["pcb"])
        build_s = round(time.time() - t0, 1)
        pre = {**_drc_census(cli, placed, placed), **_count_copper(placed)}
        t1 = time.time()
        routed, before, _after, variant = _route_best(
            placed, spec, name, fr, rd, name, try_fanout=False, krt_backend=krt, try_coop=True)
        route_s = round(time.time() - t1, 1)
        for arm, pcb in (("fr_alone", rd / f"{name}_routed.kicad_pcb"), ("fr+coop", Path(routed))):
            graded = rd / f"graded_{arm.replace('+', '_')}.kicad_pcb"
            shutil.copy(pcb, graded)
            for ext in (".kicad_pro", ".kicad_dru"):
                if placed.with_suffix(ext).exists():
                    shutil.copy(placed.with_suffix(ext), graded.with_suffix(ext))
            lpp = _apply_local_power_pours(graded, spec, name, cli)
            harness_after = _count_unrouted(graded, cli)
            c = {**_drc_census(cli, graded, placed), **_count_copper(graded)}
            emit({"board": name, "rep": i, "arm": arm, "variant": variant, "seed": seed,
                  "before": before, "harness_after": harness_after, **c,
                  "pre_errors": pre["drc_errors"], "pre_vias": pre["vias"],
                  "router_vias": c["vias"] - pre["vias"], "lpp": lpp,
                  "build_s": build_s, "route_s": route_s})
    fh.close()
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 4:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1], int(sys.argv[2]), Path(sys.argv[3]).resolve()))
